# -*- coding: utf-8 -*-
"""588170 两年 QMT 分时做T回测 + 多档阶梯/斜率撤单重挂 A/B（2026-12-28）。

数据（全部来自今晚下载的 QMT 真实分时，不联网）：
  · 1m：data/minute_history/YYYYMMDD.json（QMT 60s DAT + minute_export 归档）
  · 5m：data/minute_history_5m/YYYYMMDD.json（QMT 300s DAT）
按 bar.t[:8] 真实日期归并（修复文件混日），1m/5m 各自全量做同口径 A/B。

口径（无未来函数，逐 bar 限价判定；ETF 保守计入万1+最低5元+卖出万5印花税，实际 ETF 免印花税）：
  A 基线：单档固定双向（低开正T / 高开反T，与 stock_t_stats --minute 同口径，未达目标收盘平仓）。
  B 阶梯：多档限价（首尾重中间轻）+ 1m/5m 斜率触发撤低档改挂高档（受最小停留、日撤单上限约束）
          + 回调买回 + Implementation Shortfall（IS）卖飞机会成本记账。

用法：
  python smalltools/bt/t_588170_1m5m_ab.py
  python smalltools/bt/t_588170_1m5m_ab.py --entry 0.005 --tgt 0.010
"""
from __future__ import annotations
import argparse
import glob
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SYM = "588170.SH"
H1 = os.path.join(ROOT, "data", "minute_history")
H5 = os.path.join(ROOT, "data", "minute_history_5m")
OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_1m5m_ladder_ab.json")
MIN_COMM = 5.0
COMM_RATE = 0.0001
STAMP_RATE = 0.0005
QTY = 20000
CUTOFF = 1500


def fee(notional, side):
    return max(MIN_COMM, notional * COMM_RATE) + (notional * STAMP_RATE if side == "S" else 0.0)


def load_days(folder, min_bars):
    """按 bar.t[:8] 真实日期归并，同日写多文件也能去重。"""
    by_day = {}
    for fp in sorted(glob.glob(os.path.join(folder, "????????.json"))):
        try:
            doc = json.load(open(fp, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        for r in (doc.get("bars") or {}).get(SYM) or []:
            t = str(r.get("t") or "")
            if len(t) < 12:
                continue
            day = t[:8]
            hhmm = int(t[8:12])
            if not (930 <= hhmm <= 1500):
                continue
            by_day.setdefault(day, {})[t] = {
                "t": t, "hhmm": hhmm,
                "o": float(r.get("o") or 0), "h": float(r.get("h") or 0),
                "l": float(r.get("l") or 0), "c": float(r.get("c") or 0),
                "v": float(r.get("v") or 0),
            }
    return {d: [bars[k] for k in sorted(bars)]
            for d, bars in sorted(by_day.items()) if len(bars) >= min_bars}


def _summary(trades, extra=None):
    n = len(trades)
    nets = [t["net"] for t in trades]
    win = sum(1 for x in nets if x > 0)
    gp = sum(x for x in nets if x > 0)
    gl = -sum(x for x in nets if x < 0)
    peak = acc = 0.0
    mdd = 0.0
    for x in nets:
        acc += x
        peak = max(peak, acc)
        mdd = min(mdd, acc - peak)
    iss = sorted(t.get("is", 0.0) for t in trades)
    out = {"n": n, "win_rate": round(100.0 * win / n, 1) if n else 0.0,
           "net": round(sum(nets), 2), "mean": round(sum(nets) / n, 2) if n else 0.0,
           "pf": round(gp / gl, 2) if gl > 0 else (99.0 if gp > 0 else 0.0),
           "max_dd": round(mdd, 2),
           "is_mean": round(sum(iss) / n, 2) if n else 0.0,
           "is_p95": round(iss[int(0.95 * (n - 1))], 2) if n else 0.0}
    if extra:
        out.update(extra)
    return out


def run_baseline(days, qty, entry, tgt):
    """A：单档固定双向（低开正T / 高开反T），与 stock_t_stats --minute 同口径。"""
    trades = []
    day_list = sorted(days)
    for i, day in enumerate(day_list):
        bars = [b for b in days[day] if b["hhmm"] <= CUTOFF]
        if len(bars) < 10:
            continue
        prev_close = 0.0
        if i > 0:
            pb = [b for b in days[day_list[i - 1]] if b["hhmm"] <= 1500]
            prev_close = pb[-1]["c"] if pb else 0.0
        op = bars[0]["o"]
        if prev_close <= 0 or op <= 0:
            continue
        gap = op / prev_close - 1.0
        if gap <= -0.002:      # 正T：低开买 → 反弹卖
            side, p1 = "B", round(op * (1 - entry), 4)
            p2 = round(p1 * (1 + tgt), 4)
            hit = next((b for b in bars if b["l"] <= p1), None)
            done = next((b for b in bars if b["t"] > hit["t"] and b["h"] >= p2), None) if hit else None
        elif gap >= 0.002:     # 反T：高开卖 → 回调买
            side, p1 = "S", round(op * (1 + entry), 4)
            p2 = round(p1 * (1 - tgt), 4)
            hit = next((b for b in bars if b["h"] >= p1), None)
            done = next((b for b in bars if b["t"] > hit["t"] and b["l"] <= p2), None) if hit else None
        else:
            continue
        if not hit:
            continue
        exit_px = p2 if done else bars[-1]["c"]
        sign = 1 if side == "B" else -1
        exit_side = "S" if side == "B" else "B"
        realized = sign * (exit_px - p1) * qty - fee(p1 * qty, side) - fee(exit_px * qty, exit_side)
        # IS：未达目标价的少赚（卖飞/踏空机会成本）
        unreal = 0.0 if done else max(0.0, sign * (p2 - exit_px)) * qty
        trades.append({"day": day, "side": side, "net": round(realized, 2),
                       "is": round(unreal, 2), "complete": bool(done), "qty": qty, "cancel": 0})
    return _summary(trades, {"trigger": len(trades),
                             "done_rate": round(100.0 * sum(t["complete"] for t in trades) / len(trades), 1) if trades else 0.0,
                             "cancels": 0})


def run_ladder(days, qty, entry, tgt, ladder=3, slope_thresh=0.25, min_hold=5, max_cancel=2):
    """B：双向多档阶梯（首尾重中间轻）+ 斜率撤单重挂 + 回补 + IS 卖飞/踏空记账。"""
    trades, cancels_total, replaced_total = [], 0, 0
    day_list = sorted(days)
    weights = {2: (0.6, 0.4), 3: (0.4, 0.2, 0.4)}
    w = weights.get(ladder, (1.0,))
    for i, day in enumerate(day_list):
        bars = [b for b in days[day] if b["hhmm"] <= CUTOFF]
        if len(bars) < max(12, min_hold + 3):
            continue
        prev_close = 0.0
        if i > 0:
            pb = [b for b in days[day_list[i - 1]] if b["hhmm"] <= 1500]
            prev_close = pb[-1]["c"] if pb else 0.0
        op = bars[0]["o"]
        if prev_close <= 0 or op <= 0:
            continue
        gap = op / prev_close - 1.0
        if gap <= -0.002:
            side, sign = "B", 1
            pxs = [round(op * (1 - entry * (1 + k)), 4) for k in range(ladder)]
        elif gap >= 0.002:
            side, sign = "S", -1
            pxs = [round(op * (1 + entry * (1 + k)), 4) for k in range(ladder)]
        else:
            continue
        qtys = [int(round(qty * f / 100.0)) * 100 for f in w]
        qtys[-1] = qty - sum(qtys[:-1])
        if min(qtys) <= 0:
            continue
        active = {k: {"px": pxs[k], "qty": qtys[k], "place_i": 0} for k in range(ladder)}
        filled, cancel_n, replaced = {}, 0, 0
        for bi, b in enumerate(bars):
            # 1) 已挂档成交（同 bar 内按挂单价成交，不假设先高后低）
            for k in sorted(active, reverse=(side == "B")):
                hit = (b["l"] <= active[k]["px"]) if side == "B" else (b["h"] >= active[k]["px"])
                if hit:
                    filled[k] = {"px": active[k]["px"], "qty": active[k]["qty"], "bi": bi}
                    del active[k]
            if not active:
                break
            # 2) 斜率撤单重挂：反T上冲撤低卖→挪高一档；正T下杀撤高买→挪低一档
            if cancel_n < max_cancel and len(active) > 1 and bi >= 5:
                edge_k = min(active) if side == "S" else max(active)
                a = active[edge_k]
                slope = (b["c"] / bars[bi - 5]["c"] - 1) * 100
                strong = slope > slope_thresh if side == "S" else slope < -slope_thresh
                close_to_px = abs(a["px"] - b["c"]) <= a["px"] * 0.003
                if bi - a["place_i"] >= min_hold and strong and close_to_px:
                    nxt_k = edge_k + 1 if side == "S" else edge_k - 1
                    if nxt_k in active:
                        active[nxt_k]["qty"] += a["qty"]
                        del active[edge_k]
                        cancel_n += 1
                        replaced += 1
        if not filled:
            continue
        done_qty = sum(x["qty"] for x in filled.values())
        avg_p1 = sum(x["px"] * x["qty"] for x in filled.values()) / done_qty
        p2 = round(avg_p1 * (1 + sign * tgt), 4)
        last_bi = max(x["bi"] for x in filled.values())
        exit_side = "S" if side == "B" else "B"
        done = next((b for b in bars[last_bi + 1:]
                     if (b["h"] >= p2 if side == "B" else b["l"] <= p2)), None)
        exit_px = p2 if done else bars[-1]["c"]
        realized = sign * (exit_px - avg_p1) * done_qty \
            - fee(avg_p1 * done_qty, side) - fee(exit_px * done_qty, exit_side)
        # IS：未成交档位机会成本（卖飞/踏空）+ 未回补成本
        unfilled = sum(a["qty"] * max(0.0, sign * (bars[-1]["c"] - a["px"])) for a in active.values())
        if not done:
            unfilled += max(0.0, sign * (p2 - exit_px)) * done_qty
        trades.append({"day": day, "side": side, "net": round(realized, 2),
                       "is": round(unfilled, 2),
                       "complete": bool(done), "qty": done_qty,
                       "cancel": cancel_n, "replace": replaced,
                       "unfilled_qty": sum(a["qty"] for a in active.values())})
        cancels_total += cancel_n
        replaced_total += replaced
    return _summary(trades, {"trigger": len(trades),
                             "done_rate": round(100.0 * sum(t["complete"] for t in trades) / len(trades), 1) if trades else 0.0,
                             "cancels": cancels_total, "replaced": replaced_total,
                             "avg_qty": round(sum(t["qty"] for t in trades) / len(trades), 0) if trades else 0})


def main():
    ap = argparse.ArgumentParser(description="588170 QMT 1m+5m 做T与多档斜率A/B回测")
    ap.add_argument("--entry", type=float, default=0.005)
    ap.add_argument("--tgt", type=float, default=0.010)
    ap.add_argument("--qty", type=int, default=QTY)
    ap.add_argument("--period", choices=("1m", "5m", "all"), default="1m",
                    help="2026-12-29 定稿：默认只用 QMT 1m；all=1m+5m 对照")
    ap.add_argument("--scheme", choices=("A", "all"), default="A",
                    help="2026-12-29 定稿：默认只用 A 单档固定；all=含 B 多档斜率 A/B")
    a = ap.parse_args()
    d1, d5 = load_days(H1, 100), load_days(H5, 30)
    print("1m 天数 %d（%s ~ %s） / 5m 天数 %d（%s ~ %s）"
          % (len(d1), min(d1) if d1 else "-", max(d1) if d1 else "-",
             len(d5), min(d5) if d5 else "-", max(d5) if d5 else "-"))
    periods = (("1m", d1), ("5m", d5)) if a.period == "all" else ((a.period, d1 if a.period == "1m" else d5),)
    rows = []
    for pname, days in periods:
        base = run_baseline(days, a.qty, a.entry, a.tgt)
        rows.append({"period": pname, "scheme": "A_单档固定", "params": {"entry": a.entry, "tgt": a.tgt},
                     **base})
        print("%s A_单档固定  n=%d 完成%.1f%% 胜%.1f%% 净%+0.0f PF=%.2f DD=%.0f IS均%.0f"
              % (pname, base["n"], base["done_rate"], base["win_rate"], base["net"],
                 base["pf"], base["max_dd"], base["is_mean"]))
        if a.scheme != "all":
            continue
        for ladder in (2, 3):
            for slope in (0.2, 0.4):
                r = run_ladder(days, a.qty, a.entry, a.tgt, ladder=ladder, slope_thresh=slope)
                rows.append({"period": pname, "scheme": "B_多档斜率撤单",
                             "params": {"entry": a.entry, "tgt": a.tgt, "ladder": ladder,
                                        "slope_thresh": slope, "min_hold": 5, "max_cancel": 2},
                             **r})
                print("%s B 档%d 斜%.1f  n=%d 完%.1f%% 胜%.1f%% 净%+0.0f PF=%.2f DD=%.0f IS均%.0f 撤%d"
                      % (pname, ladder, slope, r["n"], r["done_rate"], r["win_rate"], r["net"],
                         r["pf"], r["max_dd"], r["is_mean"], r["cancels"]))
    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
           "name": "588170 QMT 1m+5m 做T与多档斜率撤单 A/B",
           "cmd": "python smalltools/bt/t_588170_1m5m_ab.py",
           "chosen": {"period": a.period, "scheme": a.scheme, "entry": a.entry,
                      "tgt": a.tgt, "qty": a.qty, "rule": "低开正T/高开反T，单档限价，未达目标收盘平仓"},
           "n": {"1m_days": len(d1), "5m_days": len(d5), "schemes": len(rows)},
           "n_days": {"1m": len(d1), "5m": len(d5)},
           "conclusion": "2026-12-29 定稿：后续 588170 做T只用 QMT 1m | A 单档固定；多档阶梯+斜率撤单重挂全部跑输单档，不接生产订单。",
           "start": min(list(d1) + list(d5)) if (d1 or d5) else "",
           "end": max(list(d1) + list(d5)) if (d1 or d5) else "",
           "qty": a.qty, "fee": {"min_comm": MIN_COMM, "comm_rate": COMM_RATE, "stamp_rate": STAMP_RATE,
                                 "note": "ETF 实际免印花税，此处保守计入万5以与既有归档可比"},
           "data": {"1m": "data/minute_history/YYYYMMDD.json", "5m": "data/minute_history_5m/YYYYMMDD.json"},
           "notes": [
               "按 bar.t[:8] 真实日期归并并按 t 去重：1m 归档存在 197 根重复时间戳，且 20261228.json 内混入 249 根 20261225 的 bar；故 A 基线与按文件名分组的 stock_t_stats --minute（172 笔/+8795.69）略有差异，本口径为去重修正值。",
               "IS(Implementation Shortfall) = 未成交档位的顺势错过收益 + 已成交但未达目标价的未实现目标收益，仅作卖飞/踏空机会成本参考，不扣减 net。",
               "B 阶梯收盘对未成交挂单按收盘价强行平掉已成交仓位，未成交档只计 IS，不加仓。"
           ],
           "rows": rows}
    out = (os.path.join(ROOT, "data", "stats_archive", "t_588170_1m_A_track.json")
           if (a.period, a.scheme) == ("1m", "A") else OUT)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(doc, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved:", out)


if __name__ == "__main__":
    main()
