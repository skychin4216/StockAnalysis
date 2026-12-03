# -*- coding: utf-8 -*-
"""闸门砍掉的信号盈亏分析（2026-11-22）—— 回答"砍掉的是不是亏损的"。

方法：对每个信号，记录 (是否被闸门保留, pnl)。
拆成四组对比：
  A 保留组：期望/胜率/盈亏比
  B 砍掉组：期望/胜率/盈亏比  ← 关键：如果B期望为负，闸门就是纯赚
  C 全部（基线）
输出：data/_stats/gate_cut_analysis.json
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
from wave.wave_regime_gate_bt import index_states

OUT = os.path.join(ROOT, 'data', '_stats', 'gate_cut_analysis.json')
COST = 0.3


def stat(tr):
    if not tr:
        return {'n': 0, 'win': 0, 'avg': 0, 'pl': 0, 'sum': 0}
    p = [t['pnl'] for t in tr]
    w = [x for x in p if x > 0]; l = [abs(x) for x in p if x < 0]
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(l), 2) if w and l else 0,
            'sum': round(sum(p), 1)}   # 累计收益（等价于总盈亏）


def main():
    store = K.load_store()
    ist = index_states(store)
    rows = []
    for board, codes in EXTRA_SECTORS.items():
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            A = build(sn) if len(sn) >= 250 else None
            if not A:
                continue
            c = A['c']; n = A['n']; op = A['open']
            i = 60
            while i < n - 25 - 1:
                if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                    i += 1; continue
                if not (op[i + 1] < c[i]):
                    i += 1; continue
                entry = i + 1; buy = min(op[i + 1], c[i + 1])
                pnl, d = exit_atr(A, entry, buy, 3, 2, 2, 25)
                g = ist.get(sn[i]['date']) or {}
                rows.append({'pnl': pnl - COST, 'no_low3': bool(g.get('no_new_low3')),
                             'above_ma20': bool(g.get('above_ma20')),
                             'day_chg': g.get('day_chg', 0)})
                i = entry + d + 1

    base = stat(rows)
    print('\n=== 全部信号 ===')
    print('  n=%d 胜%.1f%% 期望%+.2f%% 盈亏比%.2f 累计%+.0f%%' % (
        base['n'], base['win'], base['avg'], base['pl'], base['sum']))

    print('\n=== 按「三天不新低」闸门拆分 ===')
    keep = [t for t in rows if t['no_low3']]
    cut = [t for t in rows if not t['no_low3']]
    k = stat(keep); c_ = stat(cut)
    print('  ✅保留 n=%d(%.0f%%) 胜%.1f%% 期望%+.2f%% 盈亏比%.2f 累计%+.0f%%' % (
        k['n'], k['n'] * 100.0 / base['n'], k['win'], k['avg'], k['pl'], k['sum']))
    print('  ❌砍掉 n=%d(%.0f%%) 胜%.1f%% 期望%+.2f%% 盈亏比%.2f 累计%+.0f%%' % (
        c_['n'], c_['n'] * 100.0 / base['n'], c_['win'], c_['avg'], c_['pl'], c_['sum']))
    verdict1 = '砍掉的是亏损的，闸门纯赚' if c_['avg'] < 0 else (
        '砍掉的是微利的，闸门有代价' if c_['avg'] < k['avg'] else '砍掉的更好，闸门有害')
    print('  → %s' % verdict1)

    print('\n=== 按「站上MA20」闸门拆分 ===')
    keep2 = [t for t in rows if t['above_ma20']]
    cut2 = [t for t in rows if not t['above_ma20']]
    k2 = stat(keep2); c2 = stat(cut2)
    print('  ✅保留 n=%d(%.0f%%) 胜%.1f%% 期望%+.2f%% 累计%+.0f%%' % (
        k2['n'], k2['n'] * 100.0 / base['n'], k2['win'], k2['avg'], k2['sum']))
    print('  ❌砍掉 n=%d(%.0f%%) 胜%.1f%% 期望%+.2f%% 累计%+.0f%%' % (
        c2['n'], c2['n'] * 100.0 / base['n'], c2['win'], c2['avg'], c2['sum']))
    verdict2 = '砍掉的是亏损的，闸门纯赚' if c2['avg'] < 0 else '砍掉的是微利的，闸门有代价'
    print('  → %s' % verdict2)

    print('\n=== 按「三天不新低+MA20」双闸门拆分 ===')
    keep3 = [t for t in rows if t['no_low3'] and t['above_ma20']]
    cut3 = [t for t in rows if not (t['no_low3'] and t['above_ma20'])]
    k3 = stat(keep3); c3 = stat(cut3)
    print('  ✅保留 n=%d(%.0f%%) 胜%.1f%% 期望%+.2f%% 累计%+.0f%%' % (
        k3['n'], k3['n'] * 100.0 / base['n'], k3['win'], k3['avg'], k3['sum']))
    print('  ❌砍掉 n=%d(%.0f%%) 胜%.1f%% 期望%+.2f%% 累计%+.0f%%' % (
        c3['n'], c3['n'] * 100.0 / base['n'], c3['win'], c3['avg'], c3['sum']))

    doc = {'note': '闸门砍掉的信号盈亏分析', 'base': base,
           'no_low3': {'keep': k, 'cut': c_}, 'ma20': {'keep': k2, 'cut': c2},
           'both': {'keep': k3, 'cut': c3}}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
