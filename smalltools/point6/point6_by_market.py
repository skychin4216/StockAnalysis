# -*- coding: utf-8 -*-
"""六维波谷 分市场/分板块 优化（2026-11-23 用户要求）。

用户指正：不同票不同操作。兖矿是上证主板不该看科创50。
本脚本按【市场 × 板块】分别评估六维波谷买点效果，找出：
1. 六维在哪些市场/板块有效（胜率、盈亏比）
2. 叠加折价后是否更好
3. 各市场该用什么门槛

输出：data/_stats/point6_by_market.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics, collections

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

OUT = os.path.join(ROOT, 'data', '_stats', 'point6_by_market.json')
COST = 0.3


def stat(tr):
    if len(tr) < 15:
        return None
    p = [t[0] for t in tr]
    w = [x for x in p if x > 0]
    l = [abs(x) for x in p if x < 0]
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'median': round(statistics.median(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(l), 2) if w and l else 0,
            'days': round(statistics.mean([t[1] for t in tr]), 1)}


def collect(store):
    """收集六维波谷信号（带市场/板块/折价等特征）。"""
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
            mkt = market_of(code)
            c = A['c']; n = A['n']
            i = 60
            while i < n - 25:
                try:
                    r = P6.buy_point(sn, i, ind=ind)
                except Exception:
                    i += 1; continue
                if not r['ok']:
                    i += 1; continue
                pnl, d = exit_atr(A, i, c[i], 3, 2, 2, 25)
                rows.append({'pnl': pnl - COST, 'days': d, 'mkt': mkt, 'board': board,
                             'sc': r['score'], 'disc': round(A['disc'][i], 2),
                             'islow': A['islow'][i], 'res': A['res'][i],
                             'high_div': board in HIGH_DIV_BOARDS})
                i += d + 1
    return rows


def main():
    store = K.load_store()
    print('收集六维波谷信号...')
    rows = collect(store)
    print('六维ok信号总数', len(rows))
    base = stat([(r['pnl'], 0) for r in rows])
    if base:
        print('  基线: n=%d 胜%.1f%% 期望%+.2f%% 中位%+.2f%% 盈亏比%.2f 持%.1f天' % (
            base['n'], base['win'], base['avg'], base['median'], base['pl'], base['days']))

    out = {'base': base, 'markets': {}, 'boards': {}, 'variants': {}}

    print('\n=== 按市场 ===')
    for mkt in ('sh', 'sz', 'cyb', 'kcb'):
        sub = [r for r in rows if r['mkt'] == mkt]
        s = stat([(r['pnl'], 0) for r in sub])
        if s:
            out['markets'][mkt] = s
            print('  %-4s n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%% 盈亏比%.2f' % (
                mkt, s['n'], s['win'], s['avg'], s['median'], s['pl']))

    print('\n=== 按板块（n>=15）===')
    by_board = collections.defaultdict(list)
    for r in rows:
        by_board[r['board']].append((r['pnl'], 0))
    for board, tr in sorted(by_board.items(), key=lambda x: -len(x[1])):
        s = stat(tr)
        if s:
            out['boards'][board] = s
            print('  %-10s n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%% 盈亏比%.2f' % (
                board, s['n'], s['win'], s['avg'], s['median'], s['pl']))

    print('\n=== 变体：六维 + 不同附加条件 ===')
    variants = {
        '六维+折价>=3%': lambda r: r['disc'] >= 3,
        '六维+折价>=5%': lambda r: r['disc'] >= 5,
        '六维+下跌趋势': lambda r: r['islow'],
        '六维+下跌+折价>=3%': lambda r: r['islow'] and r['disc'] >= 3,
        '六维+下跌+折价>=5%': lambda r: r['islow'] and r['disc'] >= 5,
        '六维+共振>=3': lambda r: r['res'] >= 3,
        '六维>=6分': lambda r: r['sc'] >= 6,
        '六维>=6+折价>=3%': lambda r: r['sc'] >= 6 and r['disc'] >= 3,
        '六维+高息板块': lambda r: r['high_div'],
    }
    for name, fn in variants.items():
        sub = [r for r in rows if fn(r)]
        s = stat([(r['pnl'], 0) for r in sub])
        if s:
            out['variants'][name] = s
            print('  %-20s n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%% 盈亏比%.2f' % (
                name, s['n'], s['win'], s['avg'], s['median'], s['pl']))
        else:
            print('  %-20s 样本不足(%d)' % (name, len(sub)))

    print('\n=== 分市场 × 六维+折价>=3% ===')
    for mkt in ('sh', 'sz', 'cyb', 'kcb'):
        sub = [r for r in rows if r['mkt'] == mkt and r['disc'] >= 3]
        s = stat([(r['pnl'], 0) for r in sub])
        if s:
            print('  %-4s n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%%' % (
                mkt, s['n'], s['win'], s['avg'], s['median']))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
