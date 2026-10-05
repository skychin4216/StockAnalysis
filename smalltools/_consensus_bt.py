# -*- coding: utf-8 -*-
"""
共识闸门验证（① 落地效果量化）：用多个「独立规则选择器」模拟多 agent 共识。

思路：真实 APK 共识闸门 = 多个独立 agent 各自选出股票，交集(≥N 同时选中)才进精选池。
本脚本用 4 个相互独立的「信号家族」(动量/趋势/反转/低波企稳) 充当 4 个 agent，
在历史每个交易日 t 对每个票算这 4 个布尔信号；则：
  - union      = 任一信号为真（≈ 单 agent 池，原行为）
  - ∩≥2 / ∩≥3 / ∩≥4 = 被 2/3/4 个独立家族同时选中的「共识票」
对每个子集用 simulate_trade(短线规则) 回测，比较 胜率/均值/盈亏比/净值，
验证「共识(交集)是否真提升精度」。

数据自包含（仅 kline_store），不依赖 LLM/网络。
"""
import os
import sys
from bisect import bisect_left

sys.path.insert(0, os.path.dirname(__file__))
from _full_cycle_backtest import load_cache, simulate_trade, SELL_RULES

RULE = SELL_RULES["短线"]          # streak 风格，maxHold=15，tp=0，sl=0
STEP = 5                           # 信号采样步长（交易日），控制回测规模


def feats(s):
    closes = [x["close"] for x in s]
    highs = [x["high"] for x in s]
    lows = [x["low"] for x in s]
    vols = [x["volume"] for x in s]
    c = closes[-1]
    gain5 = (c / closes[-6] - 1) * 100 if len(closes) >= 6 and closes[-6] > 0 else 0.0
    gain20 = (c / closes[-21] - 1) * 100 if len(closes) >= 21 and closes[-21] > 0 else 0.0
    mean_vol20 = sum(vols[-20:]) / 20.0
    volr = vols[-1] / mean_vol20 if mean_vol20 > 0 else 1.0
    pos60 = sum(1 for x in closes[-60:] if x <= c) / 60.0 * 100.0
    amp20 = 0.0
    cnt = 0
    for i in range(-20, 0):
        if closes[i] > 0:
            amp20 += (highs[i] - lows[i]) / closes[i]
            cnt += 1
    amp20 = amp20 / cnt * 100.0 if cnt else 0.0
    ma20 = sum(closes[-20:]) / 20.0
    ma60 = sum(closes[-60:]) / 60.0
    return dict(gain5=gain5, gain20=gain20, volr=volr, pos60=pos60,
                amp20=amp20, ma20=ma20, ma60=ma60, c=c)


# ── 4 个独立信号家族（充当 4 个 agent）──
def sel_mom(f):     # 强势动量（D5 高期望特征）
    return f["volr"] >= 1.38 and f["gain5"] >= 4.28 and f["pos60"] >= 80 and f["amp20"] >= 2.46


def sel_trend(f):   # 均线多头（中期趋势）
    return f["c"] > f["ma60"] and f["ma20"] > f["ma60"] and f["gain20"] > 0


def sel_rev(f):     # 超跌放量（均值回归）
    return f["c"] < f["ma60"] and f["amp20"] >= 3.0 and f["volr"] >= 1.2


def sel_lv(f):      # 低波企稳（安静基底）
    return f["amp20"] < 2.0 and f["volr"] < 1.1 and f["pos60"] < 40


SELECTORS = [sel_mom, sel_trend, sel_rev, sel_lv]
LABELS = ["动量", "趋势", "反转", "低波"]


def run_mode(entries, all_dates):
    rets = []
    for code, date, bidx in entries:
        try:
            r = simulate_trade(cache, all_dates, (code, code, date, bidx, ""), RULE)
            if r:
                rets.append(r["ret"])
        except Exception:
            pass
    if not rets:
        return None
    n = len(rets)
    win = sum(1 for x in rets if x > 0) / n * 100.0
    mean = sum(rets) / n
    gp = sum(x for x in rets if x > 0) / n
    gl = -sum(x for x in rets if x < 0) / n
    pl = gp / gl if gl > 0 else 0.0
    cum = sum(rets)  # 固定本金累计（等额逐笔累加，稳定可比）
    return dict(n=n, win=win, mean=mean, pl=pl, cum=cum)


def main():
    global cache
    cache = load_cache()
    all_codes = list(cache.keys())
    # 预处理：每 code 的 snaps 与日期序列（snaps 按日期升序）
    code_snaps = {c: cache[c]["snaps"] for c in all_codes}
    code_dates = {c: [s["date"] for s in code_snaps[c]] for c in all_codes}
    all_dates = sorted({d for c in all_codes for d in code_dates[c]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}

    idx0 = 250
    sample_dates = all_dates[idx0::STEP]

    union, cap2, cap3, cap4 = [], [], [], []
    per_sel = [[] for _ in SELECTORS]

    total = len(sample_dates)
    for di, date in enumerate(sample_dates):
        bidx = date_to_idx[date]
        for code in all_codes:
            ds = code_dates[code]
            j = bisect_left(ds, date)
            if j < 120:
                continue
            s = code_snaps[code][j - 120:j]
            f = feats(s)
            flags = [fn(f) for fn in SELECTORS]
            if not any(flags):
                continue
            union.append((code, date, bidx))
            for kk, fl in enumerate(flags):
                if fl:
                    per_sel[kk].append((code, date, bidx))
            k = sum(flags)
            if k >= 2:
                cap2.append((code, date, bidx))
            if k >= 3:
                cap3.append((code, date, bidx))
            if k >= 4:
                cap4.append((code, date, bidx))
        if di % 40 == 0:
            print(f"  .. {date} 已扫描 {di + 1}/{total} 日", flush=True)

    print("\n===== 共识闸门验证（短线规则，4 独立信号家族={%s}）=====" % "/".join(LABELS))
    print("信号采样日数=%d  全池代码=%d" % (total, len(all_codes)))
    print()

    def show(name, entries):
        st = run_mode(entries, all_dates)
        if not st:
            print("%-14s: 无样本" % name)
            return
        print("%-14s n=%-6d 胜率=%5.1f%%  均值=%+6.2f%%  盈亏比=%5.2f  固定本金累计=%+11.1f%%"
              % (name, st["n"], st["win"], st["mean"], st["pl"], st["cum"]))

    show("单agent(动量)", per_sel[0])
    show("union(任一)", union)
    show("∩≥2", cap2)
    show("∩≥3", cap3)
    show("∩≥4", cap4)
    print()
    print("解读：若 ∩≥N 的胜率/盈亏比/净值 单调高于 union，则证明「共识(交集)提升精度」，")
    print("      即 ① 硬闸门有效；否则闸门只是缩样本、不增质量。")


if __name__ == "__main__":
    main()
