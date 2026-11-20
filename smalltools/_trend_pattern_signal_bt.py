# -*- coding: utf-8 -*-
"""匹配趋势图（TrendPatternEngine.match）作为买/卖共振信号的有效性回测（2026-11-20）。

用户想：技术扫描「匹配趋势图」匹配理想上升/下跌图 → 生成买点/卖点，加入共振统计能否提升效益。
APK TrendPatternEngine.match() 只判最近20根当前形态（三白兵W3/看涨吞没W2/锤子线W1/上升趋势W3），
无逐日买卖点、无下跌形态（下跌只是 stateBull=false 状态）。本脚本 PC 复刻，逐日扫描：

  buy_signal  = match命中 且 stateBull=True（上升形态）
  sell_signal = stateBull=False（空头状态，用户说的"下跌图"实际只有这个）

对照：
  A 纯趋势形态买点 T+5/10 收益
  B 趋势形态 + 现有共振≥3 双重确认
  C 现有共振≥3（基线）
  D 共振 + 形态买点（合并成第9路信号）vs 基线共振

无未来函数：用 snaps[:i+1] 判形态，T+1开盘买。
用法：python -u smalltools/_trend_pattern_signal_bt.py [--max-codes 150] [--step 3]
输出：data/_stats/trend_pattern_signal_bt.json
"""
from __future__ import print_function
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import _kline_store as K
import _resonance_signals as S

OUT = os.path.join(ROOT, "data", "_stats", "trend_pattern_signal_bt.json")
HOLDS = (5, 10)


def state_of(closes, opens):
    """复刻 TrendPatternEngine.stateOf（简化版：MA5/MA20 + 最近方向）。"""
    last_bull = closes[-1] >= opens[-1]
    m5 = sum(closes[-5:]) / 5 if len(closes) >= 5 else float("nan")
    m20 = sum(closes[-20:]) / 20 if len(closes) >= 20 else float("nan")
    falling = len(closes) >= 5 and closes[-1] < closes[-5]
    if len(closes) >= 6 and closes[-1] < closes[-2] and closes[-2] >= closes[-3]:
        just_down = True
    else:
        just_down = False
    if len(closes) >= 6 and closes[-1] > closes[-2] and closes[-2] <= closes[-3]:
        just_up = True
    else:
        just_up = False
    bear = last_bull is False
    if bear:
        return ("红翻绿" if just_down else "空头"), False
    if falling and m5 < m20:
        return "空头", False
    if just_down:
        return "红翻绿", False
    if just_up and not falling and last_bull:
        return "绿翻红", True
    if last_bull:
        return "多头", True
    if m5 >= m20 and not falling:
        return "多头", True
    return "空头", False


def match_pattern(snaps):
    """PC 复刻 match()：返回 (tag, weight, stateLabel, stateBull) 或 None。"""
    if len(snaps) < 20:
        return None
    k = snaps[-20:]
    closes = [float(s["close"]) for s in snaps]
    opens = [float(s.get("open") or s["close"]) for s in snaps]
    st_label, st_bull = state_of(closes, opens)
    bearish = st_label in ("红翻绿", "空头")
    last3 = k[-3:]
    if all(float(s["close"]) > float(s.get("open") or s["close"]) for s in last3) and \
       float(last3[0]["close"]) < float(last3[1]["close"]) < float(last3[2]["close"]):
        return ("三白兵", 3, st_label, st_bull)
    prev, last = k[-2], k[-1]
    if float(prev["close"]) < float(prev.get("open") or prev["close"]) and \
       float(last["close"]) > float(last.get("open") or last["close"]) and \
       float(last["close"]) >= float(prev.get("open") or prev["close"]) and \
       float(last.get("open") or last["close"]) <= float(prev["close"]):
        return ("看涨吞没", 2, st_label, st_bull)
    body = abs(float(last["close"]) - float(last.get("open") or last["close"]))
    lower = min(float(last["close"]), float(last.get("open") or last["close"])) - float(last["low"])
    if body > 0 and lower >= 2 * body and float(last["close"]) >= float(last.get("open") or last["close"]):
        if bearish:
            return None
        return ("锤子线", 1, st_label, st_bull)
    m5 = sum(float(s["close"]) for s in k[-5:]) / 5
    m20 = sum(float(s["close"]) for s in k) / 20
    if m5 > m20 and float(last["close"]) > m5:
        return ("上升趋势", 3, st_label, st_bull)
    return None


def classify(rets):
    if not rets:
        return {"n": 0}
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r < 0]
    sr = sorted(rets)
    clip = [max(sr[int(len(sr)*.05)], min(sr[min(len(sr)-1, int(len(sr)*.95))], r)) for r in rets] if len(rets)>=20 else rets
    return {"n": len(rets), "win_rate": round(100.0*len(wins)/len(rets), 2),
            "avg": round(sum(rets)/len(rets), 3), "median": round(sr[len(sr)//2], 3),
            "pf": round((sum(wins)/len(wins))/abs(sum(losses)/len(losses)), 2) if wins and losses else None,
            "clipped": round(sum(clip)/len(clip), 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-codes", type=int, default=150)
    ap.add_argument("--step", type=int, default=3)
    ap.add_argument("--start", default="2022-01-01")
    a = ap.parse_args()
    store = K.load_store_sanitized()[0]
    codes = [c for c in store if len(store[c].get("snaps") or []) >= 300][:a.max_codes]
    buckets = {k: {h: [] for h in HOLDS} for k in
               ("pattern_buy", "pattern_buy_in_res", "res_baseline", "pattern_sell_after")}
    n_scan = 0
    for code in codes:
        snaps = [s for s in store[code]["snaps"] if s.get("close")]
        full = snaps
        sig = S._signal_points(full)
        buy_days = {}
        for nm, (bs, ss) in sig.items():
            for i in bs:
                buy_days[i] = buy_days.get(i, 0) + 1
        n = len(snaps)
        for i in range(250, n - max(HOLDS) - 1, a.step):
            d = str(snaps[i].get("date") or "")
            if d < a.start:
                continue
            n_scan += 1
            m = match_pattern(snaps[:i + 1])
            res_buy = buy_days.get(i, 0) >= 3
            entry = snaps[i + 1].get("open") or snaps[i + 1]["close"]
            if entry <= 0:
                continue
            if m and m[3]:    # 看多形态
                for h in HOLDS:
                    buckets["pattern_buy"][h].append((snaps[i+h]["close"] - entry) / entry * 100)
                    if res_buy:
                        buckets["pattern_buy_in_res"][h].append((snaps[i+h]["close"] - entry) / entry * 100)
            if res_buy:
                for h in HOLDS:
                    buckets["res_baseline"][h].append((snaps[i+h]["close"] - entry) / entry * 100)
            if m and not m[3]:   # 空头状态（用户说的"下跌图"）
                for h in HOLDS:
                    buckets["pattern_sell_after"][h].append((snaps[i+h]["close"] - entry) / entry * 100)
    out = {"note": "TrendPatternEngine.match复刻逐日扫描; pattern_buy=看多形态T+1开盘买; pattern_sell_after=空头状态下买入后的收益(验证是否该当卖点); 2022起",
           "start": a.start, "codes": len(codes), "scanned": n_scan,
           "results": {g: {str(h): classify(rs) for h, rs in hv.items()} for g, hv in buckets.items()}}
    print("扫描 %d 只 × %d 点" % (len(codes), n_scan))
    for g, hv in buckets.items():
        for h, rs in hv.items():
            c = classify(rs)
            print("%-18s T+%-2d n=%-6d 胜率=%5.1f%% 均=%+.3f%% 稳健=%+.3f%% PF=%s" % (
                g, h, c["n"], c.get("win_rate", 0), c.get("avg", 0), c.get("clipped", 0), c.get("pf")))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
