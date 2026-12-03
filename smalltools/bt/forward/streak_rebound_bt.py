"""
连跌8天+缩量 / 连跌9天 之后若出现「弱反弹」（首根阳线涨幅<=1.5%）的后续走势统计。

用法:
  python smalltools/streak_rebound_bt.py            # 全样本 + 光迅科技实例
  python smalltools/streak_rebound_bt.py --weak 0.01  # 弱反弹阈值 1%

数据: data/kline_store.json (714 只, 2008 起)
字段: snaps=[{date,open,high,low,close,volume,changePct,turnover}]
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import json
import argparse
import statistics

STORE = "data/kline_store.json"
FWD = (1, 3, 5, 10, 20)


def load():
    with open(STORE, encoding="utf-8") as f:
        return json.load(f)


def is_down(bars, i):
    return bars[i]["close"] < bars[i - 1]["close"]


def detect(store, weak_max, reb_window=10, vol_shrink=0.7):
    events = []
    for code, v in store.items():
        bars = v.get("snaps")
        if not bars or len(bars) < 40:
            continue
        n = len(bars)
        i = 9
        while i < n:
            # 连跌9天（含第 i 根）
            case_b = all(is_down(bars, j) for j in range(i - 8, i + 1))
            # 连跌8天（i-8..i-1）且第 i 根缩量
            avg_vol = 0.0
            if i >= 20:
                avg_vol = sum(bars[k]["volume"] for k in range(i - 20, i)) / 20.0
            case_a = (not case_b) and all(is_down(bars, j) for j in range(i - 8, i)) and \
                     (avg_vol > 0 and bars[i]["volume"] < vol_shrink * avg_vol)
            if not (case_a or case_b):
                i += 1
                continue
            # 向后找第一根阳线（反弹）
            reb_i = None
            for j in range(i + 1, min(i + 1 + reb_window, n)):
                if bars[j]["close"] > bars[j - 1]["close"]:
                    reb_i = j
                    break
            if reb_i is None:
                i += 1
                continue
            reb_gain = (bars[reb_i]["close"] - bars[reb_i - 1]["close"]) / bars[reb_i - 1]["close"]
            if not (0 < reb_gain <= weak_max):
                i = reb_i
                continue
            base = bars[reb_i]["close"]
            fwd = {}
            for k in FWD:
                if reb_i + k < n:
                    fwd[k] = (bars[reb_i + k]["close"] - base) / base
            lo = min((bars[x]["close"] for x in range(reb_i + 1, min(reb_i + 21, n))), default=base)
            new_low20 = lo < base
            peak = base
            maxdd = 0.0
            for x in range(reb_i + 1, min(reb_i + 21, n)):
                peak = max(peak, bars[x]["close"])
                dd = (bars[x]["close"] - peak) / peak
                maxdd = min(maxdd, dd)
            drop = (bars[i]["close"] - bars[max(0, i - 9)]["close"]) / bars[max(0, i - 9)]["close"]
            events.append(dict(code=code, name=v.get("name", ""), sig_i=i, reb_i=reb_i,
                               case="A" if case_a else "B", drop=drop, reb_gain=reb_gain,
                               fwd=fwd, new_low20=new_low20, maxdd20=maxdd))
            i = reb_i
    return events


def summarize(events, label):
    print("\n===== %s (n=%d) =====" % (label, len(events)))
    if not events:
        return
    case_a = sum(1 for e in events if e.get("case") == "A")
    case_b = sum(1 for e in events if e.get("case") == "B")
    print("  连跌8+缩量(A)=%d  连跌9天(B)=%d" % (case_a, case_b))
    drops = [e["drop"] for e in events if "drop" in e]
    rgs = [e["reb_gain"] for e in events if "reb_gain" in e]
    if drops:
        print("  平均前跌幅度=%.1f%%  平均反弹涨幅=%.2f%%" % (
            statistics.mean(drops) * 100, statistics.mean(rgs) * 100))
    for k in FWD:
        rets = [e["fwd"][k] for e in events if k in e["fwd"]]
        if not rets:
            continue
        mean = statistics.mean(rets) * 100
        med = statistics.median(rets) * 100
        win = sum(1 for r in rets if r > 0) * 100.0 / len(rets)
        print("  fwd%+3d: 均值 %+.2f%%  中位 %+.2f%%  胜率 %.1f%%  (n=%d)" % (k, mean, med, win, len(rets)))
    nl = sum(1 for e in events if e["new_low20"]) * 100.0 / len(events)
    mdd = statistics.mean(e["maxdd20"] for e in events) * 100
    print("  20日内创反弹价新低比例=%.1f%%  平均最大回撤(20日)=%.2f%%" % (nl, mdd))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weak", type=float, default=0.015, help="弱反弹阈值(默认1.5%%)")
    args = ap.parse_args()
    store = load()
    print("store codes=%d" % len(store))
    events = detect(store, args.weak)
    summarize(events, "弱反弹(<=%.1f%%)" % (args.weak * 100))

    # 对比：反弹更强(>阈值) 的情况
    strong = []
    for code, v in store.items():
        bars = v.get("snaps")
        if not bars or len(bars) < 40:
            continue
        n = len(bars)
        i = 9
        while i < n:
            case_b = all(is_down(bars, j) for j in range(i - 8, i + 1))
            avg_vol = sum(bars[k]["volume"] for k in range(i - 20, i)) / 20.0 if i >= 20 else 0
            case_a = (not case_b) and all(is_down(bars, j) for j in range(i - 8, i)) and \
                     (avg_vol > 0 and bars[i]["volume"] < 0.7 * avg_vol)
            if not (case_a or case_b):
                i += 1
                continue
            reb_i = None
            for j in range(i + 1, min(i + 1 + 10, n)):
                if bars[j]["close"] > bars[j - 1]["close"]:
                    reb_i = j
                    break
            if reb_i is None:
                i += 1
                continue
            reb_gain = (bars[reb_i]["close"] - bars[reb_i - 1]["close"]) / bars[reb_i - 1]["close"]
            if not (reb_gain > args.weak):
                i = reb_i
                continue
            base = bars[reb_i]["close"]
            fwd = {}
            for k in FWD:
                if reb_i + k < n:
                    fwd[k] = (bars[reb_i + k]["close"] - base) / base
            lo = min((bars[x]["close"] for x in range(reb_i + 1, min(reb_i + 21, n))), default=base)
            peak = base
            maxdd = 0.0
            for x in range(reb_i + 1, min(reb_i + 21, n)):
                peak = max(peak, bars[x]["close"])
                maxdd = min(maxdd, (bars[x]["close"] - peak) / peak)
            strong.append(dict(fwd=fwd, new_low20=lo < base, maxdd20=maxdd, reb_gain=reb_gain))
            i = reb_i
    summarize(strong, "反弹更强(>%.1f%%) 对比组" % (args.weak * 100))

    # 光迅科技(sz002281) 近期实例
    code = "sz002281"
    v = store.get(code)
    if not v:
        print("\n光迅科技不在 store")
        return
    bars = v["snaps"]
    n = len(bars)
    inst = []
    i = 9
    while i < n:
        case_b = all(is_down(bars, j) for j in range(i - 8, i + 1))
        avg_vol = sum(bars[k]["volume"] for k in range(i - 20, i)) / 20.0 if i >= 20 else 0
        case_a = (not case_b) and all(is_down(bars, j) for j in range(i - 8, i)) and \
                 (avg_vol > 0 and bars[i]["volume"] < 0.7 * avg_vol)
        if not (case_a or case_b):
            i += 1
            continue
        reb_i = None
        for j in range(i + 1, min(i + 1 + 10, n)):
            if bars[j]["close"] > bars[j - 1]["close"]:
                reb_i = j
                break
        if reb_i is None:
            i += 1
            continue
        reb_gain = (bars[reb_i]["close"] - bars[reb_i - 1]["close"]) / bars[reb_i - 1]["close"]
        if not (0 < reb_gain <= args.weak):
            i = reb_i
            continue
        inst.append((i, reb_i, case_a, case_b, reb_gain))
        i = reb_i
    print("\n===== 光迅科技(sz002281) 命中实例: %d 个 =====" % len(inst))
    for (si, ri, ca, cb, rg) in inst[-3:]:
        print("\n信号日 %s 连跌%s | 弱反弹日 %s 涨幅 %.2f%%" % (
            bars[si]["date"], ("8+缩量" if ca else "9天"), bars[ri]["date"], rg * 100))
        # 反弹后20日路径
        path = []
        for x in range(ri, min(ri + 21, n)):
            path.append((bars[x]["date"], (bars[x]["close"] - bars[ri]["close"]) / bars[ri]["close"] * 100))
        print("  反弹后走势(相对反弹价 %%):")
        for d, p in path:
            print("    %s  %+.2f%%" % (d, p))


if __name__ == "__main__":
    main()
