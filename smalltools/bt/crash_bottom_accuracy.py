#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""暴跌起点 / 见底信号 准确率实测（2026-10-03，v2 加入九转与连跌+不新低）

回答用户："之前我们有九转信号和连续跌7天(6/8)且三天不新低可以抄底"——
把这些本是个股抄底的信号**应用到指数(科创50优先/上证兜底)**，当 portfolio 见底触发器，
与上一轮"指数偏离MA20+斜率转升"同场 PK 未来20日准确率。

信号族（均在指数序列上算）：
  A. 见底-偏离+斜率：收盘相对 MA20 偏离 ≤ -8% 且 3 日斜率转升（上一轮，科创50/宽基）
  B. 九转 TD：连续 close[i] < close[i-4] 根数 ≥ 7（_oversold_relax.td_count 同口径）
  C. 连跌N天+三天不新低：down_streak(按low,从倒数第2根数) ≥ N 且 末3日 low ≥ 4日前low
     （_oversold_relax.down_streak / backtest_guangmo.three_day_no_new_low 同口径；N=6/7/8）

每个信号看之后20交易日指数收益：涨≥+5% 真 / 跌≤-5% 假 / 中间 模糊。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import json
from kline import kline_store as _kline_store 


def _load():
    return json.load(open(_kline_store.store_path(), encoding="utf-8"))


def series_of(cache, sec):
    snaps = cache.get(sec, {}).get("snaps") or []
    snaps = sorted(snaps, key=lambda s: s["date"])
    return [s["date"] for s in snaps], [s["close"] for s in snaps], [s["low"] for s in snaps]


def td_count_arr(close):
    n = len(close)
    td = [0] * n
    for i in range(n):
        if i < 4:
            continue
        c = 0
        for j in range(i, 4, -1):
            if close[j] < close[j - 4]:
                c += 1
            else:
                break
        td[i] = c
    return td


def down_streak_arr(low):
    n = len(low)
    ds = [0] * n
    for i in range(n):
        if i < 2:
            continue
        c = 0
        for j in range(i - 1, 0, -1):
            if low[j] < low[j - 1]:
                c += 1
            else:
                break
        ds[i] = c
    return ds


def three_nnl_arr(low):
    n = len(low)
    t = [False] * n
    for i in range(n):
        if i < 3:
            continue
        prev = low[i - 3]
        t[i] = (low[i - 2] >= prev) and (low[i - 1] >= prev) and (low[i] >= prev)
    return t


def dev_slope(close):
    n = len(close)
    dev = [None] * n
    slope = [None] * n
    for i in range(n):
        if i >= 20 and close[i] and all(close[i - 20:i + 1]):
            ma20 = sum(close[i - 19:i + 1]) / 20.0
            dev[i] = close[i] / ma20 - 1.0
        if i >= 3 and close[i] and close[i - 3]:
            slope[i] = close[i] / close[i - 3] - 1.0
    return dev, slope


def fwd(close, i):
    if i + 20 < len(close) and close[i] and close[i + 20]:
        return close[i + 20] / close[i] - 1.0
    return None


def report(name, close, idxs):
    fwds = [fwd(close, i) for i in idxs if fwd(close, i) is not None]
    if not fwds:
        print(f"  [{name}] 信号数 0")
        return
    up = sum(1 for x in fwds if x >= 0.05)
    dn = sum(1 for x in fwds if x <= -0.05)
    mid = len(fwds) - up - dn
    print(f"  [{name}] 信号数 {len(idxs)}（有前看护 {len(fwds)}）")
    print(f"      真起涨(≥+5%): {up} ({up*100//len(fwds)}%)  "
          f"假(≤-5%继续崩): {dn} ({dn*100//len(fwds)}%)  模糊: {mid}")
    print(f"      照信号持有20日 平均收益: {sum(fwds)/len(fwds)*100:+.2f}%  "
          f"胜率(20日为正): {sum(1 for x in fwds if x>0)*100//len(fwds)}%")


def main():
    cache = _load()
    mon = "sh000688" if "sh000688" in cache else "sh000001"
    dates, close, low = series_of(cache, mon)
    td = td_count_arr(close)
    ds = down_streak_arr(low)
    tnnl = three_nnl_arr(low)
    dev, slope = dev_slope(close)

    print("=" * 72)
    print(f"见底信号准确率 PK（监控指数: {mon}，历史 {dates[0]}~{dates[-1]}）")
    print("=" * 72)
    # A 偏离+斜率
    report(f"A.见底-偏离≤-8%+斜率转升({mon})",
           close, [i for i in range(len(close)) if dev[i] is not None and slope[i] is not None
                   and slope[i - 1] is not None and dev[i] <= -0.08 and slope[i] >= slope[i - 1]])
    # B 九转
    report(f"B.九转 TD≥7({mon})", close, [i for i in range(len(close)) if td[i] >= 7])
    # C 连跌+三天不新低
    for N in (6, 7, 8):
        report(f"C.连跌{N}天+三天不新低({mon})",
               close, [i for i in range(len(close)) if i >= 5 and ds[i - 2] >= N and tnnl[i]])

    # 宽基对照：偏离+斜率（平均三宽基）
    broad = ["sh000001", "sz399001", "sz399006"]
    bd, bc, _ = series_of(cache, broad[0])
    # 用上证自身做对照即可（全历史）
    bdev, bslope = dev_slope(bc)
    report("A'.见底-偏离≤-8%+斜率转升(上证)", bc,
           [i for i in range(len(bc)) if bdev[i] is not None and bslope[i] is not None
            and bslope[i - 1] is not None and bdev[i] <= -0.08 and bslope[i] >= bslope[i - 1]])
    # 上证对照：九转 + 连跌+不新低（科创50 太低波止跌，这两类在宽基慢指数上更典型）
    _, close1, low1 = series_of(cache, "sh000001")
    td1 = td_count_arr(close1)
    ds1 = down_streak_arr(low1)
    tnnl1 = three_nnl_arr(low1)
    report(f"B'.九转 TD≥7(上证)", close1, [i for i in range(len(close1)) if td1[i] >= 7])
    report(f"B''.九转 TD≥9(上证)", close1, [i for i in range(len(close1)) if td1[i] >= 9])
    for N in (6, 7, 8):
        report(f"C'.连跌{N}天+三天不新低(上证)",
               close1, [i for i in range(len(close1)) if i >= 5 and ds1[i - 2] >= N and tnnl1[i]])
    print("=" * 72)


if __name__ == "__main__":
    main()
