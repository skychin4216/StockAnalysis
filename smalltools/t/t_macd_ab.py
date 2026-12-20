# -*- coding: utf-8 -*-
"""MACD 大方向做T A/B 回测（2026-12-21）。

问题（用户口径）：ETF / 中线 / 长线 做T 大方向参考 MACD——
  · MACD 红转绿（死叉）→ 直接卖多留少；
  · MACD 红色区间 → 留多 T 少（怕飞）。
看这样能否提高做T 盈亏比。

方法（无未来函数，日线限价单口径，与 t_trade_backtest 同款）：
  · 分片行情（data/kline_shards，350 根/只）逐只读；
  · 用截至 t-1 的收盘算 MACD(12,26,9)，hist>0=红 / hist<=0=绿；
    hist[t-2]>0 且 hist[t-1]<=0 = 红转绿（死叉日）；
  · 第 t 日按 OHLC 模拟两条腿：
      反T：open*(1+entry) 挂卖，high 触及才成交；再挂 sell*(1-tgt) 接回，low 触及才算目标，
           否则收盘接回（不成交则记 0，不计入样本）
      正T：open*(1-entry) 挂买，low 触及才成交；再挂 buy*(1+tgt) 高抛，high 触及算目标，
           否则收盘卖出
  · 基线：每天两条腿都做，仓位比例各 0.5；
    MACD 版：按前一日 MACD 状态调仓位比例（红=留多T少 / 绿=卖多留少 / 红转绿=卖多留少加大）。

用法：
  python smalltools/t/t_macd_ab.py            # 全部分片
  python smalltools/t/t_macd_ab.py --limit 80 # 抽样快速验证
  python smalltools/t/t_macd_ab.py --json data/stats_archive/t_macd_ab_20261221.json
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import pickle
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SHARD_DIR = os.path.join(_ROOT, "data", "kline_shards")
COST = 0.15          # 单腿成本（%）
ENTRY = 0.01         # 挂单偏离开盘 1%
TGT = 0.015          # 目标 1.5%
MIN_BARS = 60


def _ema(xs, n):
    out = []
    k = 2.0 / (n + 1.0)
    prev = None
    for x in xs:
        prev = x if prev is None else (x * k + prev * (1.0 - k))
        out.append(prev)
    return out


def macd_hist(closes):
    """返回 (dif, dea, hist) 列表；hist = 2*(dif-dea) 红绿柱口径。"""
    if len(closes) < 35:
        return [], [], []
    e12 = _ema(closes, 12)
    e26 = _ema(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = _ema(dif, 9)
    hist = [2.0 * (a - b) for a, b in zip(dif, dea)]
    return dif, dea, hist


def clean_snaps(snaps):
    out = []
    for s in snaps or []:
        try:
            c = float(s.get("close") or 0)
            o = float(s.get("open") or 0)
            h = float(s.get("high") or 0)
            l = float(s.get("low") or 0)
        except (TypeError, ValueError):
            continue
        if c <= 0 or o <= 0 or h <= 0 or l <= 0:
            continue
        if h < l or c > h * 1.05 or c < l * 0.95:
            continue
        out.append({"date": str(s.get("date") or "")[:10], "open": o, "high": h,
                    "low": l, "close": c})
    # 去掉极端坏点（复权损坏）
    clean = []
    for i, s in enumerate(out):
        if clean and abs(s["close"] / clean[-1]["close"] - 1.0) > 0.21:
            continue
        clean.append(s)
    return clean


def leg_ret(o, h, l, c, entry=ENTRY, tgt=TGT, cost=COST, side="sell_first"):
    """单腿限价单收益（%）；未成交返回 None。"""
    if o <= 0 or c <= 0:
        return None
    if side == "sell_first":
        px = o * (1.0 + entry)
        if h < px:
            return None
        tp = px * (1.0 - tgt)
        if l <= tp:
            return tgt * 100.0 - cost
        return (px - c) / px * 100.0 - cost
    px = o * (1.0 - entry)
    if l > px:
        return None
    tp = px * (1.0 + tgt)
    if h >= tp:
        return tgt * 100.0 - cost
    return (c - px) / px * 100.0 - cost


def _stats(rets, weights=None):
    """rets: list[float]（%）；weights: 同长 list[float]（仓位比例）。"""
    if weights is None:
        weights = [1.0] * len(rets)
    n = len(rets)
    if not n:
        return {"n": 0, "win": 0.0, "mean": 0.0, "pf": 0.0, "sum_w": 0.0}
    wsum = sum(weights) or 1.0
    wr = sum(w for r, w in zip(rets, weights) if r > 0)
    wl = sum(w for r, w in zip(rets, weights) if r <= 0)
    gw = sum(r * w for r, w in zip(rets, weights) if r > 0)
    gl = sum(r * w for r, w in zip(rets, weights) if r <= 0)
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    aw = (sum(wins) / len(wins)) if wins else 0.0
    al = (sum(losses) / len(losses)) if losses else 0.0
    return {
        "n": n,
        "win": round(len(wins) / n * 100.0, 1),
        "mean": round(sum(r * w for r, w in zip(rets, weights)) / wsum, 4),
        "avg_win": round(aw, 3),
        "avg_loss": round(al, 3),
        "pf": round(gw / abs(gl), 3) if gl < 0 else 0.0,
        "pf_unweighted": round((aw * len(wins)) / abs(al * len(losses)), 3) if losses and al else 0.0,
        "sum_w": round(sum(r * w for r, w in zip(rets, weights)), 2),
        "wsum": round(wsum, 1),
    }


def classify(key, name):
    c6 = key[-6:]
    nm = str(name or "")
    if c6.startswith(("000", "399")) and key[:2] in ("sh", "sz"):
        return None          # 指数不算持仓标的
    if "ETF" in nm.upper() or "基金" in nm or c6.startswith(("51", "56", "58", "15", "16", "18")):
        return "etf"
    return "stock"


def run(limit=0, json_out=None, start="", end=""):
    files = sorted(glob.glob(os.path.join(SHARD_DIR, "*.pkl")))
    if limit:
        # 抽样：均匀取，保证 ETF 不丢
        etf_files = []
        rest = []
        for f in files:
            try:
                d = pickle.load(open(f, "rb"))
                nm = d.get("name") or ""
            except Exception:
                continue
            if "ETF" in nm.upper() or "基金" in nm or os.path.basename(f)[2:4] in ("51", "56", "58", "15", "16", "18"):
                etf_files.append(f)
            else:
                rest.append(f)
        step = max(1, len(rest) // max(1, limit - len(etf_files)))
        files = etf_files + rest[::step][:max(0, limit - len(etf_files))]
    # 分桶：group -> policy -> state -> [rets], weights
    acc = {}
    for f in files:
        try:
            d = pickle.load(open(f, "rb"))
        except Exception:
            continue
        key = os.path.basename(f)[:-4]
        name = d.get("name") or ""
        grp = classify(key, name)
        if not grp:
            continue
        snaps = clean_snaps(d.get("snaps") or [])
        if len(snaps) < MIN_BARS:
            continue
        closes = [s["close"] for s in snaps]
        _, _, hist = macd_hist(closes)
        for i in range(40, len(snaps)):
            dt = snaps[i]["date"]
            if start and dt < start:
                continue
            if end and dt > end:
                continue
            h = hist[i - 1]
            h_prev = hist[i - 2]
            if h > 0:
                state = "red"
            else:
                state = "green"
            cross = "none"
            if h_prev > 0 >= h:
                cross = "red_to_green"
                state = "red_to_green"
            elif h_prev <= 0 < h:
                cross = "green_to_red"
                state = "green_to_red"
            s = snaps[i]
            r_sell = leg_ret(s["open"], s["high"], s["low"], s["close"], side="sell_first")
            r_buy = leg_ret(s["open"], s["high"], s["low"], s["close"], side="buy_first")
            # 基线：两条腿都做，比例各 0.5
            # MACD 版：红=留多T少(反T 0.2/正T 0.5)；绿=卖多留少(反T 0.8/正T 0.2)；
            #           红转绿=卖多(反T 1.0/正T 0)；绿转红=反T 0.2/正T 0.5
            if state in ("red",):
                w_sell, w_buy = 0.2, 0.5
            elif state in ("green",):
                w_sell, w_buy = 0.8, 0.2
            elif state == "red_to_green":
                w_sell, w_buy = 1.0, 0.0
            else:  # green_to_red
                w_sell, w_buy = 0.2, 0.5
            buckets = acc.setdefault(grp, {})
            for pol, ws, wb in (("base", 0.5, 0.5), ("macd", w_sell, w_buy)):
                for st in ("ALL", state):
                    b = buckets.setdefault((pol, st), {"sell": [], "buy": [], "ws": [], "wb": []})
                    if r_sell is not None:
                        b["sell"].append(r_sell)
                        b["ws"].append(ws)
                    if r_buy is not None:
                        b["buy"].append(r_buy)
                        b["wb"].append(wb)
    # 汇总
    out = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "window": {"start": start or "shard_start", "end": end or "shard_end"},
           "params": {"entry_pct": ENTRY * 100, "tgt_pct": TGT * 100, "cost_pct": COST},
           "groups": {}}
    for grp in ("etf", "stock"):
        g = acc.get(grp) or {}
        gd = {}
        for pol in ("base", "macd"):
            for st in ("ALL", "red", "green", "red_to_green", "green_to_red"):
                b = g.get((pol, st))
                if not b:
                    continue
                both = b["sell"] + b["buy"]
                wboth = b["ws"] + b["wb"]
                gd.setdefault(pol, {})[st] = {
                    "sell_first": _stats(b["sell"], b["ws"]),
                    "buy_first": _stats(b["buy"], b["wb"]),
                    "all": _stats(both, wboth),
                }
        out["groups"][grp] = gd
    out["trim"] = run_trim(limit=limit)
    if json_out:
        os.makedirs(os.path.dirname(json_out), exist_ok=True)
        with open(json_out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    return out



def run_trim(limit=0):
    """补充口径（2026-12-21 修正）：MACD 红转绿后「卖多留少」是降仓不是当天反T。

    测三件事（全部无未来函数，用 t-1 收盘 MACD）：
      1) 红转绿后前向收益 fwd1/5/10（收盘→收盘）——验证「红转绿后是否下跌」；
      2) 固定降仓：信号日开盘卖、5 日后收盘接回（trim5）的收益与 PF；
      3) 状态机：红=满仓、绿=半仓（或 3 成），红转绿开盘减、绿转红开盘接回；
         统计每次减仓腿的收益/PF + 策略累计/回撤 vs 买入持有。
    """
    files = sorted(glob.glob(os.path.join(SHARD_DIR, "*.pkl")))
    if limit:
        files = files[::max(1, len(files) // limit)][:limit]
    out = {}
    for target_green in (0.5, 0.3):
        acc = {}
        for f in files:
            try:
                d = pickle.load(open(f, "rb"))
            except Exception:
                continue
            key = os.path.basename(f)[:-4]
            name = d.get("name") or ""
            grp = classify(key, name)
            if not grp:
                continue
            snaps = clean_snaps(d.get("snaps") or [])
            if len(snaps) < 60:
                continue
            closes = [s["close"] for s in snaps]
            _, _, hist = macd_hist(closes)
            g = acc.setdefault(grp, {"fwd": {}, "trim5": [], "legs": [], "strat": [], "hold": [], "mdd": [], "hmdd": []})
            pos, eq, hold, legs = 1.0, 1.0, 1.0, []
            peak = hpeak = 1.0
            mdd = hmdd = 0.0
            for i in range(40, len(snaps)):
                s = snaps[i]
                h = hist[i - 1]
                # 前向收益（仅 red_to_green 记）
                if hist[i - 2] > 0 >= h:
                    for H in (1, 5, 10):
                        if i + H < len(snaps):
                            g["fwd"].setdefault(H, []).append((snaps[i + H]["close"] / s["close"] - 1) * 100)
                    if i + 5 < len(snaps):
                        g["trim5"].append((s["open"] - snaps[i + 5]["close"]) / s["open"] * 100 - COST)
                tgt = 1.0 if h > 0 else target_green
                if abs(tgt - pos) > 1e-9:
                    px = s["open"]
                    if tgt < pos:
                        legs.append({"sell": px, "qty": pos - tgt})
                    else:
                        need = tgt - pos
                        while need > 1e-9 and legs:
                            lg = next((x for x in legs if "buy" not in x and x["qty"] > 1e-9), None)
                            if not lg:
                                break
                            q = min(need, lg["qty"])
                            g["legs"].append((lg["sell"] - px) / lg["sell"] * 100 - COST)
                            lg["qty"] -= q
                            if lg["qty"] <= 1e-9:
                                lg["buy"] = px
                            need -= q
                    pos = tgt
                if i > 40:
                    r = s["close"] / snaps[i - 1]["close"] - 1.0
                    eq *= (1.0 + pos * r)
                    hold *= (1.0 + r)
                    peak = max(peak, eq)
                    mdd = min(mdd, eq / peak - 1.0)
                    hpeak = max(hpeak, hold)
                    hmdd = min(hmdd, hold / hpeak - 1.0)
            last = snaps[-1]["close"]
            for lg in legs:
                if "buy" not in lg and lg["qty"] > 1e-9:
                    g["legs"].append((lg["sell"] - last) / lg["sell"] * 100 - COST)
            g["strat"].append((eq - 1.0) * 100)
            g["hold"].append((hold - 1.0) * 100)
            g["mdd"].append(mdd * 100)
            g["hmdd"].append(hmdd * 100)
        def _med(xs):
            xs = sorted(xs)
            return round(xs[len(xs) // 2], 2) if xs else 0.0
        doc = {}
        for grp, g in acc.items():
            doc[grp] = {
                "red_to_green_fwd": {str(H): {"n": len(v), "mean": round(sum(v) / len(v), 3)}
                                     for H, v in g["fwd"].items()},
                "trim5_open_to_close": _stats(g["trim5"]),
                "trim5_all": None,
                "state_machine": {
                    "target_green": target_green,
                    "legs": _stats(g["legs"]),
                    "strat_median_cum": _med(g["strat"]),
                    "hold_median_cum": _med(g["hold"]),
                    "strat_median_mdd": _med(g["mdd"]),
                    "hold_median_mdd": _med(g["hmdd"]),
                },
            }
        out["target_green_%.1f" % target_green] = doc
    return out

def _print(out):
    for grp in ("etf", "stock"):
        g = out["groups"].get(grp) or {}
        print("\n===== %s =====" % grp.upper())
        for pol in ("base", "macd"):
            for st in ("ALL", "red", "green", "red_to_green", "green_to_red"):
                d = (g.get(pol) or {}).get(st)
                if not d:
                    continue
                a = d["all"]
                sf = d["sell_first"]
                bf = d["buy_first"]
                print("  %-4s %-13s n=%-5d win=%5.1f%% mean=%+6.3f%% PF=%5.2f (unw %5.2f) | 反T n=%d mean=%+.3f PF=%.2f | 正T n=%d mean=%+.3f PF=%.2f"
                      % (pol, st, a["n"], a["win"], a["mean"], a["pf"], a["pf_unweighted"],
                         sf["n"], sf["mean"], sf["pf"], bf["n"], bf["mean"], bf["pf"]))


def main():
    ap = argparse.ArgumentParser(description="MACD 大方向做T A/B 回测")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--start", default="")
    ap.add_argument("--end", default="")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    out = run(limit=a.limit, json_out=a.json or None, start=a.start, end=a.end)
    _print(out)
    if a.json:
        print("\n归档 -> %s" % a.json)


if __name__ == "__main__":
    main()
