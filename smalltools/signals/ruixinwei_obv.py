# -*- coding: utf-8 -*-
"""瑞芯微 OBV 拐头向上 + 均线下方 形态验证（2026-11-23）。

用户问："瑞芯微 OBV 刚拐头向上，还在均线下方，历史上也应该是会上涨的吧？"

验证：
1. 当前状态：OBV 是否拐头向上？价格在哪条均线下方？
2. 历史统计：全市场"OBV拐头向上 + 收盘<MA20"形态，后续 5/10/20 日表现
3. 瑞芯微自身历史同类形态的表现
"""
from __future__ import print_function
import sys, os, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from phase import phase4_indicators as PI 
from sector.sector_extra_map import EXTRA_SECTORS


def obv_series(c, v):
    n = len(c)
    obv = [0.0] * n
    for i in range(1, n):
        obv[i] = obv[i - 1] + (v[i] if c[i] > c[i - 1] else (-v[i] if c[i] < c[i - 1] else 0))
    return obv


def analyze(sn, label=''):
    c = [s['close'] for s in sn]
    v = [s.get('volume') or 0 for s in sn]
    n = len(c)
    obv = obv_series(c, v)
    ma5 = PI.sma(c, 5); ma10 = PI.sma(c, 10); ma20 = PI.sma(c, 20); ma60 = PI.sma(c, 60)
    obv_ma10 = PI.sma(obv, 10)
    i = n - 1

    print('\n=== %s 当前状态（%s）===' % (label, sn[i]['date']))
    print('  收盘 %.2f' % c[i])
    for nm, ma in (('MA5', ma5), ('MA10', ma10), ('MA20', ma20), ('MA60', ma60)):
        if ma[i]:
            print('    %-5s %.2f  %s' % (nm, ma[i], '上方' if c[i] > ma[i] else '下方'))
    print('  OBV %.0f | OBV_MA10 %.0f | %s' % (
        obv[i], obv_ma10[i] if obv_ma10[i] else 0,
        'OBV在均线上' if obv_ma10[i] and obv[i] > obv_ma10[i] else 'OBV在均线下'))
    # OBV 拐头向上判定：连续2日上升 且 前期是下降
    obv_up = n >= 4 and obv[i] > obv[i - 1] > obv[i - 2] and obv[i - 2] <= obv[i - 3]
    obv_up2 = n >= 3 and obv[i] > obv[i - 1] > obv[i - 2]
    print('  OBV 连续2日上升: %s | 严格拐头(前期下跌): %s' % (
        '是' if obv_up2 else '否', '是' if obv_up else '否'))
    print('  价格在MA20下方: %s' % ('是' if ma20[i] and c[i] < ma20[i] else '否'))

    # 历史形态统计
    hits = []
    for t in range(80, n - 21):
        if not (obv[t] > obv[t - 1] > obv[t - 2]):
            continue
        if not (obv[t - 2] <= obv[t - 3]):
            continue
        if not (ma20[t] and c[t] < ma20[t]):     # 均线下方
            continue
        hits.append(t)

    if not hits:
        print('\n  ❌ 历史无同类形态样本')
        return None

    print('\n  === 历史同类形态（OBV严格拐头+MA20下方）后续表现 ===')
    res = {5: [], 10: [], 20: []}
    for t in hits:
        for d in (5, 10, 20):
            if t + d < n:
                res[d].append((c[t + d] / c[t] - 1) * 100)
    for d in (5, 10, 20):
        arr = res[d]
        if arr:
            win = sum(1 for x in arr if x > 0) * 100.0 / len(arr)
            print('    后%d日: n=%d 上涨概率%.1f%% 平均%+.2f%% 中位%+.2f%%' % (
                d, len(arr), win, statistics.mean(arr), statistics.median(arr)))
    return {'hits': len(hits), 'res': {d: (len(res[d]),
                                          round(sum(1 for x in res[d] if x > 0) * 100.0 / len(res[d]), 1) if res[d] else 0,
                                          round(statistics.mean(res[d]), 2) if res[d] else 0) for d in (5, 10, 20)}}


def main():
    from kline.kline_store import load_store
    st = load_store()
    # 瑞芯微
    sn = [s for s in (st.get('sh603893', {}).get('snaps') or []) if s.get('close')]
    if sn:
        analyze(sn, '瑞芯微 sh603893')
    # 全市场统计
    print('\n' + '=' * 56)
    print('全市场对照：OBV严格拐头 + 收盘<MA20 的后续表现')
    print('=' * 56)
    agg = {5: [], 10: [], 20: []}
    codes = [c for b in EXTRA_SECTORS.values() for c in b]
    for code in codes:
        s2 = [x for x in (st.get(code, {}).get('snaps') or []) if x.get('close')]
        if len(s2) < 150:
            continue
        c = [x['close'] for x in s2]
        v = [x.get('volume') or 0 for x in s2]
        n = len(c)
        obv = obv_series(c, v)
        ma20 = PI.sma(c, 20)
        for t in range(60, n - 21):
            if not (obv[t] > obv[t - 1] > obv[t - 2] and obv[t - 2] <= obv[t - 3]):
                continue
            if not (ma20[t] and c[t] < ma20[t]):
                continue
            for d in (5, 10, 20):
                if t + d < n:
                    agg[d].append((c[t + d] / c[t] - 1) * 100)
    for d in (5, 10, 20):
        arr = agg[d]
        if arr:
            win = sum(1 for x in arr if x > 0) * 100.0 / len(arr)
            print('  后%d日: n=%-5d 上涨概率%.1f%% 平均%+.2f%% 中位%+.2f%%' % (
                d, len(arr), win, statistics.mean(arr), statistics.median(arr)))


if __name__ == '__main__':
    main()
