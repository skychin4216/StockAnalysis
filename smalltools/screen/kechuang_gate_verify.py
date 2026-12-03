# -*- coding: utf-8 -*-
"""科创50闸门验证（2026-11-23）—— 回答用户疑问：大盘跌时个股跟跌，为何wave反而更好？

用户矛盾点：大盘一直跌，个股更容易跟跌才对 → 为什么跌破MA20时wave期望+4.17% vs 站上+2.19%？

严谨验证（防极值误导）：
1. 分档：科创50 距MA20的偏离度（-20%以下 / -10~-20% / -5~-10% / -5~0 / 0~5 / >5）
2. 每档：n / 胜率 / 期望 / 盈亏比 / 中位数 / 最差单笔 / 剔除最差5%后的期望
3. 加"跌破后是否企稳"（3天不新低）交叉
输出：data/_stats/kechuang_gate_verify.json
"""
from __future__ import print_function
import json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr

OUT = os.path.join(ROOT, 'data', '_stats', 'kechuang_gate_verify.json')
COST = 0.3
KC = 'sh000688'


def kc_states(store):
    """科创50 每日状态：距MA20偏离%、三天不新低。"""
    sn = [s for s in (store.get(KC, {}).get('snaps') or []) if s.get('close')]
    if len(sn) < 80:
        return None
    c = [s['close'] for s in sn]
    lo = [s.get('low') or s['close'] for s in sn]
    ma20 = PI.sma(c, 20)
    st = {}
    for i in range(60, len(sn)):
        if not ma20[i]:
            continue
        dev = (c[i] / ma20[i] - 1) * 100
        no_low3 = all(lo[i - k] >= min(lo[max(0, i - k - 3):i - k]) for k in (1, 2, 3)) if i >= 4 else False
        st[sn[i]['date']] = {'dev': round(dev, 2), 'no_low3': no_low3}
    return st


def stat(tr, note=''):
    if len(tr) < 10:
        return None
    p = sorted([t[0] for t in tr])
    w = [x for x in p if x > 0]; l = [abs(x) for x in p if x < 0]
    k = max(1, len(p) // 20)
    trim = p[k:len(p) - k] if len(p) > 2 * k else p
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'median': round(statistics.median(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(l), 2) if w and l else 0,
            'worst': round(p[0], 1), 'best': round(p[-1], 1),
            'avg_trim': round(statistics.mean(trim), 2)}


def main():
    store = K.load_store()
    st = kc_states(store)
    if not st:
        print('❌ 无科创50数据'); return
    print('科创50状态天数', len(st))

    rows = []
    for board, codes in EXTRA_SECTORS.items():
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            A = build(sn) if len(sn) >= 250 else None
            snaps = (A.get('snaps') if A else None) or sn
            if not A:
                continue
            c = A['c']; n = A['n']; op = A['open']
            i = 60
            while i < n - 25 - 1:
                if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                    i += 1; continue
                if not (op[i + 1] < c[i]):
                    i += 1; continue
                pnl, d = exit_atr(A, i + 1, min(op[i + 1], c[i + 1]), 3, 2, 2, 25)
                g = st.get(snaps[i]['date'])
                if g is None:
                    i += d + 1; continue
                rows.append({'pnl': pnl - COST, 'dev': g['dev'], 'no_low3': g['no_low3']})
                i += d + 1

    print('\n=== 按科创50 距MA20 偏离度分档（wave信号）===')
    buckets = [('跌超20%', -999, -20), ('跌10~20%', -20, -10), ('跌5~10%', -10, -5),
               ('跌0~5%', -5, 0), ('涨0~5%', 0, 5), ('涨超5%', 5, 999)]
    out = []
    for name, lo, hi in buckets:
        sub = [r for r in rows if lo <= r['dev'] < hi]
        s = stat([(r['pnl'], 0) for r in sub])
        if s:
            s['bucket'] = name
            out.append(s)
            print('  %-10s n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%% 盈亏比%.2f 剔除5%%后%+6.2f%% 最差%.1f' % (
                name, s['n'], s['win'], s['avg'], s['median'], s['pl'], s['avg_trim'], s['worst']))

    print('\n=== 科创50「三天不新低」交叉 ===')
    for flag, label in [(True, '满足'), (False, '不满足')]:
        sub = [r for r in rows if r['no_low3'] == flag]
        s = stat([(r['pnl'], 0) for r in sub])
        if s:
            print('  %-6s n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%% 剔除5%%后%+6.2f%%' % (
                label, s['n'], s['win'], s['avg'], s['median'], s['avg_trim']))

    print('\n=== 组合：科创50跌破MA20 且 三天不新低（企稳）===')
    sub = [r for r in rows if r['dev'] < 0 and r['no_low3']]
    s = stat([(r['pnl'], 0) for r in sub])
    if s:
        print('  n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%% 盈亏比%.2f 剔除5%%后%+6.2f%%' % (
            s['n'], s['win'], s['avg'], s['median'], s['pl'], s['avg_trim']))

    print('\n=== 组合：科创50跌破MA20 但 仍在创新低（继续跌）===')
    sub = [r for r in rows if r['dev'] < 0 and not r['no_low3']]
    s = stat([(r['pnl'], 0) for r in sub])
    if s:
        print('  n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%% 盈亏比%.2f 剔除5%%后%+6.2f%%' % (
            s['n'], s['win'], s['avg'], s['median'], s['pl'], s['avg_trim']))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'buckets': out}, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
