# -*- coding: utf-8 -*-
"""六维作为「加分项」叠加在折价信号上（2026-11-23 关键测试）。

此前测的是"六维独立策略"（期望+1.39%，差）。
本测试反过来：在【旧口径信号（下跌+折价+共振）】里，用六维评分做二次筛选，
看"折价信号 + 六维确认"是否比"纯折价信号"更好。

这是用户要的"用六维优化"，而不是"用六维替代"。
输出：data/_stats/point6_boost.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics

# 2026-12-02：搬到 point6/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = TOOLS
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

from kline import kline_store as K 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr
from wave import wave_point6 as P6 
from market.market_index_gate import market_of, HIGH_DIV_BOARDS

OUT = os.path.join(ROOT, 'data', '_stats', 'point6_boost.json')
COST = 0.3


def stat(tr):
    if len(tr) < 15:
        return None
    p = [t[0] for t in tr]
    w = [x for x in p if x > 0]
    l = [abs(x) for x in p if x < 0]
    srt = sorted(p)
    k = max(1, len(srt) // 20)
    trim = srt[k:len(srt) - k] if len(srt) > 2 * k else srt
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'median': round(statistics.median(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(l), 2) if w and l else 0,
            'avg_trim': round(statistics.mean(trim), 2)}


def collect(store):
    """旧口径信号（下跌+折价≥3%+共振≥2）+ 六维评分。"""
    rows = []
    for board, codes in EXTRA_SECTORS.items():
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            A = build(sn) if len(sn) >= 250 else None
            snaps = (A.get('snaps') if A else None) or sn
            if not A:
                continue
            ind = P6.compute_all(sn)
            if not ind:
                continue
            c = A['c']; n = A['n']; op = A['open']
            i = 60
            while i < n - 25 - 1:
                if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                    i += 1; continue
                if not (op[i + 1] < c[i]):
                    i += 1; continue
                pnl, d = exit_atr(A, i + 1, min(op[i + 1], c[i + 1]), 3, 2, 2, 25)
                try:
                    r6 = P6.buy_point(sn, i, ind=ind)
                    sc = r6['score']
                    parts = r6['parts']
                except Exception:
                    sc = 0; parts = []
                rows.append({'pnl': pnl - COST, 'days': d, 'sc': sc,
                             'parts': set(parts), 'mkt': market_of(code),
                             'board': board, 'high_div': board in HIGH_DIV_BOARDS,
                             'disc': round(A['disc'][i], 2)})
                i += d + 1
    return rows


def main():
    store = K.load_store()
    print('收集旧口径信号 + 六维评分...')
    rows = collect(store)
    base = stat([(r['pnl'], 0) for r in rows])
    print('\n=== 基线：旧口径全部 n=%d ===' % base['n'])
    print('  胜%.1f%% 期望%+.2f%% 中位%+.2f%% 盈亏比%.2f 剔除极值%+.2f%%' % (
        base['win'], base['avg'], base['median'], base['pl'], base['avg_trim']))

    out = {'base': base, 'by_score': {}, 'by_part': {}, 'by_market': {}}

    print('\n=== 按六维评分分档（关键：看是否单调递增）===')
    for lo, hi, lab in [(0, 2, '0-2分'), (2, 3, '2-3分'), (3, 4, '3-4分'),
                        (4, 5, '4-5分'), (5, 7, '5-6分'), (6, 99, '>=6分')]:
        sub = [r for r in rows if lo <= r['sc'] < hi]
        s = stat([(r['pnl'], 0) for r in sub])
        if s:
            out['by_score'][lab] = s
            print('  %-8s n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%% 盈亏比%.2f' % (
                lab, s['n'], s['win'], s['avg'], s['median'], s['pl']))
        else:
            print('  %-8s 样本不足(%d)' % (lab, len(sub)))

    print('\n=== 按六维具体条件（看哪一维真正加分）===')
    for part in ('OBV波谷回升', 'MACD绿柱缩短', 'WR1>WR2', 'BB抬升', 'RSI空头收窄', 'BIAS回升'):
        has = [r for r in rows if part in r['parts']]
        not_has = [r for r in rows if part not in r['parts']]
        s1 = stat([(r['pnl'], 0) for r in has])
        s2 = stat([(r['pnl'], 0) for r in not_has])
        if s1 and s2:
            out['by_part'][part] = {'has': s1, 'not': s2}
            print('  %-12s 有时 n=%-4d 胜%5.1f%% 期望%+6.2f%% | 无时 n=%-4d 胜%5.1f%% 期望%+6.2f%% %s' % (
                part, s1['n'], s1['win'], s1['avg'], s2['n'], s2['win'], s2['avg'],
                '✅加分' if s1['avg'] > s2['avg'] + 0.3 else ('❌减分' if s1['avg'] < s2['avg'] - 0.3 else '≈无效')))

    print('\n=== 分市场 × 六维≥4分 ===')
    for mkt in ('sh', 'sz', 'cyb', 'kcb'):
        sub = [r for r in rows if r['mkt'] == mkt and r['sc'] >= 4]
        s = stat([(r['pnl'], 0) for r in sub])
        if s:
            out['by_market'][mkt] = s
            print('  %-4s n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%%' % (
                mkt, s['n'], s['win'], s['avg'], s['median']))

    print('\n=== 高息板块 × 六维≥4分 ===')
    for flag, lab in ((True, '高息'), (False, '其他')):
        sub = [r for r in rows if r['high_div'] == flag and r['sc'] >= 4]
        s = stat([(r['pnl'], 0) for r in sub])
        if s:
            print('  %-4s n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%%' % (
                lab, s['n'], s['win'], s['avg'], s['median']))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
