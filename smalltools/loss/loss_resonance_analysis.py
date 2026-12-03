# -*- coding: utf-8 -*-
"""亏损票条件分析（2026-11-23）—— 用户问：亏损的票哪些条件没满足？共振多少？

分析维度（对比盈利 vs 亏损）：
1. 共振数分布（2/3/4/5+）
2. 折价深度分布
3. 大盘指数状态（上证/创业板/科创50/深证 各自是否站上MA20、是否三天不新低）
4. 持有天数分布
输出：data/_stats/loss_resonance_analysis.json + 控制台报告
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics, collections

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr

OUT = os.path.join(ROOT, 'data', '_stats', 'loss_resonance_analysis.json')
COST = 0.3
IDX = {'上证': 'sh000001', '创业板': 'sz399006', '科创50': 'sh000688', '深证': 'sz399001'}


def idx_states(store):
    """各指数状态：{name: {date: {above_ma20, no_low3, d1}}}"""
    out = {}
    for name, code in IDX.items():
        sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
        if len(sn) < 80:
            out[name] = {}
            continue
        c = [s['close'] for s in sn]
        lo = [s.get('low') or s['close'] for s in sn]
        ma20 = PI.sma(c, 20)
        st = {}
        for i in range(60, len(sn)):
            no_low3 = all(lo[i - k] >= min(lo[max(0, i - k - 3):i - k]) for k in (1, 2, 3)) if i >= 4 else False
            st[sn[i]['date']] = {'above_ma20': bool(ma20[i] and c[i] > ma20[i]),
                                 'no_low3': no_low3,
                                 'd1': round((c[i] / c[i - 1] - 1) * 100, 2) if c[i - 1] else 0}
        out[name] = st
    return out


def main():
    store = K.load_store()
    ist = idx_states(store)
    print('指数状态可用:', {k: len(v) for k, v in ist.items()})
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
                entry = i + 1
                pnl, d = exit_atr(A, entry, min(op[i + 1], c[i + 1]), 3, 2, 2, 25)
                net = pnl - COST
                dt = sn[i]['date']
                rec = {'pnl': net, 'res': A['res'][i], 'disc': round(A['disc'][i], 2), 'days': d}
                for nm, st in ist.items():
                    g = st.get(dt) or {}
                    rec[nm + '_ma20'] = g.get('above_ma20')
                    rec[nm + '_nolow3'] = g.get('no_low3')
                rows.append(rec)
                i = entry + d + 1

    win = [r for r in rows if r['pnl'] > 0]
    los = [r for r in rows if r['pnl'] <= 0]
    print('\n盈利 %d 笔 / 亏损 %d 笔 / 共 %d 笔' % (len(win), len(los), len(rows)))

    def dist(sub, key):
        d = collections.Counter(r[key] for r in sub)
        return {k: round(v * 100.0 / len(sub), 1) for k, v in sorted(d.items())}

    print('\n=== 共振数分布（%）===')
    print('  盈利:', dist(win, 'res'))
    print('  亏损:', dist(los, 'res'))
    print('\n=== 折价深度（均值）===')
    print('  盈利: %.2f%% / 亏损: %.2f%%' % (statistics.mean([r['disc'] for r in win]),
                                          statistics.mean([r['disc'] for r in los])))
    print('\n=== 持有天数 ===')
    print('  盈利 %.1f 天 / 亏损 %.1f 天' % (statistics.mean([r['days'] for r in win]),
                                         statistics.mean([r['days'] for r in los])))

    print('\n=== 各指数「站上MA20」时的盈亏 ===')
    idx_res = {}
    for nm in IDX:
        k = nm + '_ma20'
        above = [r for r in rows if r.get(k) is True]
        below = [r for r in rows if r.get(k) is False]
        if above and below:
            wa = sum(1 for r in above if r['pnl'] > 0) * 100.0 / len(above)
            wb = sum(1 for r in below if r['pnl'] > 0) * 100.0 / len(below)
            ea = statistics.mean([r['pnl'] for r in above])
            eb = statistics.mean([r['pnl'] for r in below])
            idx_res[nm] = {'above': {'n': len(above), 'win': round(wa, 1), 'avg': round(ea, 2)},
                           'below': {'n': len(below), 'win': round(wb, 1), 'avg': round(eb, 2)}}
            print('  %-4s 站上: n%d 胜%.0f%% 期望%+.2f%% | 跌破: n%d 胜%.0f%% 期望%+.2f%%' % (
                nm, len(above), wa, ea, len(below), wb, eb))

    print('\n=== 各指数「三天不新低」时的盈亏 ===')
    for nm in IDX:
        k = nm + '_nolow3'
        yes = [r for r in rows if r.get(k) is True]
        no = [r for r in rows if r.get(k) is False]
        if yes and no:
            wy = sum(1 for r in yes if r['pnl'] > 0) * 100.0 / len(yes)
            wn = sum(1 for r in no if r['pnl'] > 0) * 100.0 / len(no)
            print('  %-4s 满足: n%d 胜%.0f%% 期望%+.2f%% | 不满足: n%d 胜%.0f%% 期望%+.2f%%' % (
                nm, len(yes), wy, statistics.mean([r['pnl'] for r in yes]),
                len(no), wn, statistics.mean([r['pnl'] for r in no])))

    doc = {'n': len(rows), 'win_n': len(win), 'loss_n': len(los),
           'res_dist': {'win': dist(win, 'res'), 'loss': dist(los, 'res')},
           'disc': {'win': round(statistics.mean([r['disc'] for r in win]), 2),
                    'loss': round(statistics.mean([r['disc'] for r in los]), 2)},
           'days': {'win': round(statistics.mean([r['days'] for r in win]), 1),
                    'loss': round(statistics.mean([r['days'] for r in los]), 1)},
           'index': idx_res}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
