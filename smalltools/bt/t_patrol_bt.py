# -*- coding: utf-8 -*-
"""做T巡诊数据回测：为什么做T决策会错 + 配对口径修正前后对照（2026-12-26）。

数据：
  · 信号台账 data/apk_picks/t_recs.jsonl（APK/PC 做T推荐；含 T_BUY / RT_SELL）
  · 日线 data/kline_store.json 分片（kline_store.load_store_for，按票轻量读取）
  · 前向收益：信号日后第 3 个交易日收盘 / 信号价 - 1；hit1% = 未来3日最高/最低相对信号价 >=1% / <=-1%

实证（本脚本实跑 n=85，2026-08-12~2026-12-21）：
  1) T_BUY 支撑低吸整体负期望（3日 -2.10%/方向胜43%），主要栽在「趋势:下跌中」子桶（-6.37%）；
     剔除「趋势:下跌中」后 T_BUY 3日均 -0.08%/方向胜55.6%（接近持平但不再接飞刀），
     低开缺口 T_BUY 为正（+0.30%/胜67%）。
  2) RT_SELL 反T方向有效（3日 -4.37%/方向胜72%/hit1% 88%），
     「早盘冲高」(100%/100%)「高开」(92%/92%)最强；「阻力高抛」60%/85%；
     「机构:拉升中」小样本偏弱（方向胜40%）。
  3) 巡诊配对：旧 FIFO 跨月先开先配把旧买单配到后来卖单 → 20 对 +1138.79；
     改为「同日优先 + 最近未配对(LIFO)」后 20 对 +1620.35（胜15→16，+481.56 元）。

用法：
  python smalltools/bt/t_patrol_bt.py
  每日收盘守护：publish_candidates.daemon_serve 15:35 槽位调用 `t_patrol_bt.run()`（进程内）
输出：控制台 + data/stats_archive/t_patrol_bt.json
"""
from __future__ import print_function

import argparse
import collections
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

T_RECS = os.path.join(ROOT, "data", "apk_picks", "t_recs.jsonl")
OUT = os.path.join(ROOT, "data", "stats_archive", "t_patrol_bt.json")


def norm_code(raw):
    s = str(raw or "").strip().lower()
    d = "".join(ch for ch in s if ch.isdigit())[-6:]
    if len(d) != 6:
        return ""
    if s.startswith("sh") or s.endswith(".sh"):
        return "sh" + d
    if s.startswith("sz") or s.endswith(".sz"):
        return "sz" + d
    if s.startswith("bj") or s.endswith(".bj"):
        return "bj" + d
    return ("sh" if d[0] in "569" else ("bj" if d[0] in "48" else "sz")) + d


def load_jsonl(path):
    out = []
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    return out


def stat_of(rows, is_buy):
    vals = [r["cl3"] for r in rows if r.get("cl3") is not None]
    if not vals:
        return {"n": 0}
    if is_buy:
        dir_win = sum(1 for v in vals if v > 0) / len(vals) * 100.0
        hit1 = sum(1 for r in rows if r.get("cl3") is not None
                   and (r.get("hi3") or 0) >= 1.0) / len(vals) * 100.0
    else:
        dir_win = sum(1 for v in vals if v < 0) / len(vals) * 100.0
        hit1 = sum(1 for r in rows if r.get("cl3") is not None
                   and (r.get("lo3") or 0) <= -1.0) / len(vals) * 100.0
    return {"n": len(vals),
            "mean_cl3": round(statistics.mean(vals), 2),
            "median_cl3": round(statistics.median(vals), 2),
            "dir_win_pct": round(dir_win, 1),
            "hit1_pct": round(hit1, 1)}


def pair_records(events, mode):
    """mode: 'fifo_old'（旧巡诊口径）| 'sameday_lifo_new'（2026-12-26 修正口径）。"""
    opens = []
    pairs = []
    for ev in events:
        opposite = [x for x in opens if x["side"] != ev["side"]]
        if opposite:
            if mode == "fifo_old":
                prior = opposite[0]
            else:
                same_day = [x for x in opposite if x["date"] == ev["date"]]
                prior = same_day[-1] if same_day else opposite[-1]
            opens.remove(prior)
            buy = prior if prior["side"] == "BUY" else ev
            sell = ev if prior["side"] == "BUY" else prior
            qty = min(int(buy.get("qty") or 100), int(sell.get("qty") or 100))
            pf = (sell["px"] - buy["px"]) * qty
            pairs.append({"buy_date": buy["date"], "sell_date": sell["date"],
                          "buy_px": round(buy["px"], 3), "sell_px": round(sell["px"], 3),
                          "profit": round(pf, 2), "same_day": buy["date"] == sell["date"]})
        else:
            opens.append(ev)
    tot = sum(p["profit"] for p in pairs)
    win = sum(1 for p in pairs if p["profit"] > 0)
    return {"n": len(pairs), "win": win, "profit": round(tot, 2),
            "win_pct": round(win / len(pairs) * 100.0, 1) if pairs else 0.0,
            "same_day_pairs": sum(1 for p in pairs if p["same_day"])}


def run(out_path=OUT, quiet=False):
    """进程内可调用入口（收盘守护 15:35 槽位调 run()）；返回结果 dict。"""
    from kline import kline_store as K
    recs = load_jsonl(T_RECS)
    rows = []
    by_code = collections.defaultdict(list)
    for r in recs:
        code = norm_code(r.get("stock_code") or r.get("qmt_code") or r.get("code"))
        if not code:
            continue
        name = str(r.get("stock_name") or r.get("name") or "")
        if "指数" in name or code in ("sh000001", "sh000688", "sz399001", "sz399006"):
            continue
        px = float(r.get("suggested_price") or 0)
        if code == "sz000001" and px > 100:      # 指数误标成平安银行
            continue
        by_code[code].append(r)
        rows.append((code, r))
    codes = sorted(by_code)
    store = K.load_store_for(codes, bars=400)
    bars_map = {}
    for code in codes:
        sn = (store.get(code) or {}).get("snaps") or []
        if not sn:
            for k, v in store.items():
                if str(k)[-6:] == code[-6:]:
                    sn = (v or {}).get("snaps") or []
                    break
        bars_map[code] = sn

    sig_rows = []
    for code, r in rows:
        sn = bars_map.get(code) or []
        if not sn:
            continue
        d = str(r.get("trade_date") or "")[:10]
        idx = next((i for i, s in enumerate(sn) if str(s.get("date") or "")[:10] >= d), None)
        if idx is None:
            continue
        p = float(r.get("suggested_price") or 0)
        if p <= 0:
            continue
        rec = {"code": code, "name": r.get("stock_name") or "",
               "date": d, "type": str(r.get("signal_type") or ""),
               "px": p, "reason": str(r.get("reason") or "")}
        j = idx + 3
        if j < len(sn):
            hi = max(float(sn[t].get("high") or sn[t].get("close") or 0)
                     for t in range(idx + 1, j + 1))
            lo = min(float(sn[t].get("low") or sn[t].get("close") or 0)
                     for t in range(idx + 1, j + 1))
            rec["cl3"] = (float(sn[j].get("close") or 0) / p - 1.0) * 100.0
            rec["hi3"] = (hi / p - 1.0) * 100.0
            rec["lo3"] = (lo / p - 1.0) * 100.0
        else:
            rec["cl3"] = None
        sig_rows.append(rec)

    buy_rows = [r for r in sig_rows if r["type"] == "T_BUY"]
    sell_rows = [r for r in sig_rows if r["type"] == "RT_SELL"]
    groups = []
    for key, sel, is_buy in (
        ("T_BUY 全部", buy_rows, True),
        ("T_BUY 剔除「趋势:下跌中」", [r for r in buy_rows if "下跌中" not in r["reason"]], True),
        ("T_BUY 含「趋势:下跌中」(剔除)", [r for r in buy_rows if "下跌中" in r["reason"]], True),
        ("T_BUY 支撑低吸", [r for r in buy_rows if "支撑" in r["reason"]], True),
        ("T_BUY 低开缺口", [r for r in buy_rows if "低开" in r["reason"]], True),
        ("RT_SELL 全部", sell_rows, False),
        ("RT_SELL 早盘冲高", [r for r in sell_rows if "早盘冲高" in r["reason"]], False),
        ("RT_SELL 高开缺口", [r for r in sell_rows if "高开" in r["reason"]], False),
        ("RT_SELL 阻力高抛", [r for r in sell_rows if "阻力" in r["reason"]], False),
        ("RT_SELL 机构:拉升中", [r for r in sell_rows if "拉升中" in r["reason"]], False),
    ):
        st = stat_of(sel, is_buy)
        groups.append(dict(bucket=key, **st))

    pairing = {}
    for mode in ("fifo_old", "sameday_lifo_new"):
        tot_profit = 0.0
        tot_n = 0
        tot_win = 0
        tot_sameday = 0
        details = []
        for code, rs in by_code.items():
            ev = []
            for r in sorted(rs, key=lambda x: str(x.get("trade_date") or "")):
                t = str(r.get("signal_type") or r.get("trade_type") or "").upper()
                side = "BUY" if ("BUY" in t or "买" in t) else (
                    "SELL" if ("SELL" in t or "卖" in t) else "")
                px = float(r.get("suggested_price") or r.get("price") or 0)
                if not side or px <= 0:
                    continue
                ev.append({"date": str(r.get("trade_date") or "")[:10], "side": side,
                           "px": px, "qty": int(float(r.get("quantity") or 100))})
            res = pair_records(ev, mode)
            tot_profit += res["profit"]
            tot_n += res["n"]
            tot_win += res["win"]
            tot_sameday += res["same_day_pairs"]
            if res["n"]:
                details.append({"code": code, **res})
        pairing[mode] = {"n": tot_n, "win": tot_win,
                         "win_pct": round(tot_win / tot_n * 100.0, 1) if tot_n else 0.0,
                         "profit": round(tot_profit, 2),
                         "same_day_pairs": tot_sameday,
                         "worst": sorted(details, key=lambda x: x["profit"])[:5]}
    diff = round(pairing["sameday_lifo_new"]["profit"] - pairing["fifo_old"]["profit"], 2)

    out = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "t_patrol_bt",
        "cmd": "python smalltools/bt/t_patrol_bt.py",
        "n": len(sig_rows),
        "window": [min((r["date"] for r in sig_rows), default=""),
                   max((r["date"] for r in sig_rows), default="")],
        "detail": "t_recs.jsonl 信号（剔除指数/误标 sz000001>100）；前向=信号日后第3交易日收盘/信号价-1；hit1%=未来3日最高/最低相对信号价>=1%",
        "rows": groups,
        "pairing": pairing,
        "pairing_delta": diff,
        "conclusion": (
            "T_BUY 整体3日%.2f%%胜%.1f%%，主要来自「趋势:下跌中」%.2f%%；剔除后%.2f%%；"
            "RT_SELL 方向胜%.1f%%/hit1%.1f%%；巡诊配对旧FIFO %.2f元 → 同日优先+LIFO %.2f元（差%+.2f）"
            % (groups[0].get("mean_cl3", 0), groups[0].get("dir_win_pct", 0),
               groups[2].get("mean_cl3", 0), groups[1].get("mean_cl3", 0),
               groups[5].get("dir_win_pct", 0), groups[5].get("hit1_pct", 0),
               pairing["fifo_old"]["profit"], pairing["sameday_lifo_new"]["profit"], diff)
        ),
    }
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(tmp, out_path)

    if not quiet:
        print("做T巡诊回测 n=%d (%s ~ %s)" % (len(sig_rows), out["window"][0], out["window"][1]))
        print("%-28s %4s %8s %8s %8s %8s" % ("分桶", "n", "3日均%", "3日中位", "方向胜%", "hit1%"))
        for g in groups:
            print("%-28s %4s %+8.2f %+8.2f %8.1f %8.1f" % (
                g["bucket"], g.get("n", 0), g.get("mean_cl3", 0.0),
                g.get("median_cl3", 0.0), g.get("dir_win_pct", 0.0), g.get("hit1_pct", 0.0)))
        print("\n配对口径：")
        for k, v in pairing.items():
            print("  %-18s n=%d 胜=%d(%.1f%%) 盈亏=%+.2f 同日=%d" % (
                k, v["n"], v["win"], v["win_pct"], v["profit"], v["same_day_pairs"]))
        print("  修正增益: %+.2f 元" % diff)
        print("saved:", out_path)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    run(out_path=a.out)


if __name__ == "__main__":
    main()
