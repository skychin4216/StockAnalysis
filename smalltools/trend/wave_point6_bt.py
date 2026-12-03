# -*- coding: utf-8 -*-
"""六维波谷买点回测（2026-11-23）—— 对比旧逻辑(共振数)与新规则(六维波谷)。

旧：下跌趋势 + 折价>=3% + 共振>=2（错误：把下跌中继当买点）
新：六维>=5分 + OBV波谷回升 + MACD绿柱缩短（手册标准）
出场统一：ATR 3x卖半 + 2x追踪 + 2x止损 + 25日
输出：data/_stats/wave_point6_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
from kline import kline_store as K 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr
from wave import wave_point6 as P6 

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_point6_bt.json')
COST = 0.3


def stat(tr):
    if len(tr) < 5:
        return None
    p = [t[0] for t in tr]
    w = [x for x in p if x > 0]
    l = [abs(x) for x in p if x < 0]
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(l), 2) if w and l else 0,
            'sum': round(sum(p), 0),
            'days': round(statistics.mean([t[1] for t in tr]), 1)}


def main():
    store = K.load_store()
    old_tr = []
    new_tr = []
    both_tr = []
    print('扫描 %d 板块...' % len(EXTRA_SECTORS))
    for board, codes in EXTRA_SECTORS.items():
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            A = build(sn) if len(sn) >= 250 else None
            snaps = (A.get('snaps') if A else None) or sn
            if not A:
                continue
            c = A['c']
            n = A['n']
            op = A['open']
            i = 60
            while i < n - 25 - 1:
                if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                    i += 1
                    continue
                if not (op[i + 1] < c[i]):
                    i += 1
                    continue
                pnl, d = exit_atr(A, i + 1, min(op[i + 1], c[i + 1]), 3, 2, 2, 25)
                old_tr.append((pnl - COST, d))
                i += d + 1
            _ind = P6.compute_all(sn)
            i = 60
            while i < n - 25:
                try:
                    r = P6.buy_point(sn, i, ind=_ind)
                except Exception:
                    i += 1
                    continue
                if not r['ok']:
                    i += 1
                    continue
                pnl, d = exit_atr(A, i, c[i], 3, 2, 2, 25)
                new_tr.append((pnl - COST, d))
                # 组合：六维波谷 + 折价>=3%
                if A['disc'][i] >= 3.0 and A['islow'][i]:
                    both_tr.append((pnl - COST, d))
                i += d + 1

    so = stat(old_tr)
    sn_ = stat(new_tr)
    both = stat(both_tr)
    print('\n=== 旧逻辑（下跌+折价+共振>=2）===')
    if so:
        print('  n=%d 胜%.1f%% 期望%+.2f%% 盈亏比%.2f 累计%+.0f%% 持%.1f天' % (
            so['n'], so['win'], so['avg'], so['pl'], so['sum'], so['days']))
    print('\n=== 新逻辑（六维波谷>=5分+OBV波谷+MACD缩短）===')
    if sn_:
        print('  n=%d 胜%.1f%% 期望%+.2f%% 盈亏比%.2f 累计%+.0f%% 持%.1f天' % (
            sn_['n'], sn_['win'], sn_['avg'], sn_['pl'], sn_['sum'], sn_['days']))
    else:
        print('  无信号（条件过严，需放宽）')

    print('\n=== 组合（六维波谷>=5分 + 下跌趋势 + 折价>=3%）===')
    if both:
        print('  n=%d 胜%.1f%% 期望%+.2f%% 盈亏比%.2f 累计%+.0f%% 持%.1f天' % (
            both['n'], both['win'], both['avg'], both['pl'], both['sum'], both['days']))
    else:
        print('  无信号')

    doc = {'old': so, 'new': sn_, 'both': both}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
