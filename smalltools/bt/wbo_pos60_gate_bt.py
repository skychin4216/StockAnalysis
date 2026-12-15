# -*- coding: utf-8 -*-
"""短线「贴顶闸」A/B 回测（2026-12-15 用户口径「为啥选到跌的票」归因结论验证）。

## 归因结论（`smalltools/bt/loss_attribution.py`，599 笔 / 141 锚点 / 2015-2026）

「选到跌的票」的真实机制不是选到下跌股，而是**选到涨太多的股（追高）**：

| pos60（买入日收盘在 60 日区间位置） | n | 胜率 | 均收益 | PF |
|---|---|---|---|---|
| 极低 0~30 | 168 | **66.7%** | **+8.68%** | 4.46 |
| 中低 30~60 | 162 | 58.0% | +6.88% | 3.25 |
| 偏高 60~85 | 86 | 58.1% | +7.74% | 4.23 |
| **贴顶 85~100** | 182 | **44.0%** | **+2.41%** | **1.90** |

短线 A 档按大盘状态：**强势大盘时 81% 的选中票 pos60>85**（跌透时只 17%），
且强势大盘 pos60 均值 93 → 「短线低吸」在强势市场里实际变成了「追高」。

## 本脚本验证的问题

现有 `wbo_short._chase_risk()` 有两个缺口：
  ① 只查**末根**（锚点日），但信号日 `hit` 可能早于末根 1~3 日 → 贴顶票漏过；
  ② 默认 `WBO_CHASE_GATE=report`（只标注不拦截）。

本脚本对同一批锚点做 A/B：
  A = 现状（report，不拦截）
  B = 信号日 pos60 > 阈值（默认 85）则拦截
输出两组的 n / 胜率 / 均值 / PF / 峰值兑现率。

用法：
    python smalltools/bt/wbo_pos60_gate_bt.py --limit 400
产物：data/stats/wbo_pos60_gate_bt.json
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

import kline.kline_store as KS            # noqa: E402
from resonance import signal_combo_bt as S  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats", "wbo_pos60_gate_bt.json")


def _clean(snaps):
    out, prev = [], None
    for s in snaps:
        c = float(s.get("close") or 0)
        if c <= 0:
            prev = None
            continue
        if prev and prev > 0 and abs(c / prev - 1.0) > 0.21:
            prev = None
            continue
        out.append(s)
        prev = c
    return out


def _fwd(closes, i, hold, stop=0.05):
    """i 日收盘买入 → 持有 hold 日。返回 (收益%, 期间最高%)。"""
    if i + 1 >= len(closes) or closes[i] <= 0:
        return None, None
    e = closes[i]
    end = min(i + hold, len(closes) - 1)
    seg = closes[i + 1:end + 1]
    if not seg:
        return None, None
    hh = (max(seg) / e - 1) * 100
    lo = min(seg)
    ret = -stop * 100 if lo <= e * (1 - stop) else (closes[end] / e - 1) * 100
    return ret, hh


def _stat(vals):
    if not vals:
        return {"n": 0, "mean": 0.0, "win": 0.0, "pf": 0.0}
    win = sum(1 for v in vals if v > 0)
    g = sum(v for v in vals if v > 0)
    l = -sum(v for v in vals if v < 0)
    return {"n": len(vals), "mean": round(sum(vals) / len(vals), 3),
            "win": round(100.0 * win / len(vals), 1),
            "pf": round(g / l, 2) if l > 0 else 0.0}


def _pos60_at(closes, i):
    """i 日（含）收盘在近 60 日区间位置（0~100）。"""
    if i < 0 or i >= len(closes):
        return None
    win = closes[max(0, i - 59):i + 1]
    if len(win) < 2:
        return None
    lo, hi = min(win), max(win)
    if hi <= lo:
        return 50.0
    return (closes[i] - lo) / (hi - lo) * 100.0


def _mkt_state(closes, i):
    """大盘三态（与 market_env.state3 同口径的简化版：看 i 日及之前）。"""
    if i < 60 or i >= len(closes):
        return "NA"
    seg = closes[:i + 1]
    c = seg[-1]
    chg5 = (c / seg[-6] - 1) * 100 if len(seg) > 6 and seg[-6] > 0 else 0.0
    chg20 = (c / seg[-21] - 1) * 100 if len(seg) > 21 and seg[-21] > 0 else 0.0
    ma20 = sum(seg[-20:]) / 20.0
    ma60 = sum(seg[-60:]) / 60.0
    win = seg[-60:]
    lo, hi = min(win), max(win)
    pos = ((c - lo) / (hi - lo) * 100) if hi > lo else 50.0
    if chg5 <= -4.0 or (c < ma60 and pos <= 20 and chg20 <= -5.0):
        return "跌透"
    if c > ma20 > ma60 and chg20 >= 3.0:
        return "强势"
    return "中线"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", type=int, default=3000)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--limit", type=int, default=400)
    ap.add_argument("--step", type=int, default=5, help="锚点步长")
    ap.add_argument("--hold", type=int, default=5)
    ap.add_argument("--thr", type=float, default=85.0, help="信号日 pos60 拦截阈值")
    a = ap.parse_args(argv)

    store = KS.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(("sh000", "sz399", "bj899"))
             and len(e.get("snaps") or []) >= 150]
    if a.limit:
        codes = codes[:a.limit]

    # 复用 ABCD 的信号集合（锚点每 5 根）
    from bt.wbo_abcd_bt import _abcd_signals

    bench = _clean((store.get("sh000001") or {}).get("snaps") or [])
    bcloses = [float(x["close"]) for x in bench]

    A = []   # 现状（不拦截）
    B = []   # 信号日 pos60>thr 拦截
    picked = 0
    for code in codes:
        sn = _clean(store[code].get("snaps") or [])
        sn = sn[-a.bars:] if a.bars and len(sn) > a.bars else sn
        if len(sn) < 120:
            continue
        picked += 1
        c = [float(x["close"]) for x in sn]
        sigs = _abcd_signals(sn, code, store)
        # A 档为主力（与实际出票结构一致），B/C/D 合并看
        for name in ("A", "B", "C", "D"):
            for i in sorted(sigs.get(name) or ()):
                if i % a.step and i != len(c) - 2:
                    continue
                if not (60 <= i < len(c) - 1):
                    continue
                r, hh = _fwd(c, i, a.hold)
                if r is None:
                    continue
                rec = {"f": r, "hh": hh, "scheme": name, "i": i}
                A.append(rec)
                p60 = _pos60_at(c, i)
                if p60 is None or p60 <= a.thr:
                    B.append(rec)

    print("=== WBO 贴顶闸 A/B（%d 只，锚点每 %d 根，持 %d 日，−5%% 止损）===" % (
        picked, a.step, a.hold))
    print("阈值：信号日 pos60 > %.0f%% 拦截" % a.thr)
    rows = {}
    for label, recs in (("A_现状", A), ("B_加贴顶闸", B)):
        f = [x["f"] for x in recs]
        hh = [x["hh"] for x in recs]
        s = _stat(f)
        ge3 = round(100.0 * sum(1 for v in hh if v >= 3) / len(hh), 1) if hh else 0.0
        mx = round(sum(hh) / len(hh), 2) if hh else 0.0
        rows[label] = {"n": s["n"], "f5": s, "cash3": ge3, "avg_hh": mx}
        print("%-12s n=%-6d fwd%d %+6.2f%% 胜%5.1f%% PF%5.2f | 兑现>=3%% %5.1f%% | 均最高%+6.2f%%" % (
            label, s["n"], a.hold, s["mean"], s["win"], s["pf"], ge3, mx))

    sa, sb = _stat([x["f"] for x in A]), _stat([x["f"] for x in B])
    cut = len(A) - len(B)
    print("\n拦截 %d 笔（占 %.1f%%），胜率 %+.1fpp，均值 %+.2fpp，PF %+.2f" % (
        cut, 100.0 * cut / max(1, len(A)), sb["win"] - sa["win"],
        sb["mean"] - sa["mean"], sb["pf"] - sa["pf"]))

    # 分大盘状态看（验证「强势大盘追高」假设）
    print("\n── 分大盘状态（强势大盘追高最严重）──")
    for mk in ("跌透", "中线", "强势"):
        ra = [x for x in A if _mkt_state(bcloses, x["i"]) == mk]
        rb = [x for x in B if _mkt_state(bcloses, x["i"]) == mk]
        s1, s2 = _stat([x["f"] for x in ra]), _stat([x["f"] for x in rb])
        print("%-6s A: n=%-5d 胜%5.1f%% 均%+6.2f%% PF%5.2f  →  B: n=%-5d 胜%5.1f%% 均%+6.2f%% PF%5.2f" % (
            mk, s1["n"], s1["win"], s1["mean"], s1["pf"],
            s2["n"], s2["win"], s2["mean"], s2["pf"]))

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"built_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "codes": picked, "bars": a.bars, "step": a.step, "hold": a.hold,
                   "thr": a.thr, "rows": rows,
                   "cut_n": cut, "cut_pct": round(100.0 * cut / max(1, len(A)), 1),
                   "delta_win_pp": round(sb["win"] - sa["win"], 1),
                   "delta_mean_pp": round(sb["mean"] - sa["mean"], 2),
                   "delta_pf": round(sb["pf"] - sa["pf"], 2)}, f, ensure_ascii=False, indent=1)
    print("\n产物 → %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
