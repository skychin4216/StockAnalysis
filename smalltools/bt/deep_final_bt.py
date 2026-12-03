# -*- coding: utf-8 -*-
"""最终配置深度回测（2026-11-23）—— 所有已验证的改进叠加后的真实表现。

配置：
1. 买点：wave（下跌趋势 + 折价≥板块阈值 + 共振≥2）
2. 科创50闸门：科创50距MA20 < -5%（实测胜率64.6% vs 49.0%）
3. 入场：次日走弱市价
4. 出场：ATR动态（3x卖半+2x追踪+2x止损+25日）
5. 成本：0.3%双边
6. 成交率：只算真实能成交的（次日开盘<前收）

输出分档统计：全样本 / 科创50闸门后 / 各板块
并做参数敏感性（折价阈值 2/3/4/5%）
输出：data/_stats/deep_final_bt.json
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
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr
from screen.kechuang_gate_verify import kc_states

OUT = os.path.join(ROOT, 'data', '_stats', 'deep_final_bt.json')
COST = 0.3


def stat(tr):
    if len(tr) < 10:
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
            'sum': round(sum(p), 0),
            'days': round(statistics.mean([t[1] for t in tr]), 1),
            'avg_trim': round(statistics.mean(trim), 2)}


def run(store, kc, disc_min=3.0, use_kc_gate=False):
    tr = []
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
                if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < disc_min:
                    i += 1; continue
                if not (op[i + 1] < c[i]):
                    i += 1; continue
                if use_kc_gate:
                    g = kc.get(snaps[i]['date']) or {}
                    dev = g.get('dev')
                    if dev is None or dev >= -5.0:
                        i += 1; continue
                pnl, d = exit_atr(A, i + 1, min(op[i + 1], c[i + 1]), 3, 2, 2, 25)
                tr.append((pnl - COST, d))
                i += d + 1
    return tr


def main():
    store = K.load_store()
    kc = kc_states(store) or {}
    print('科创50状态日数', len(kc))

    print('\n=== 折价阈值敏感性（无科创50闸门）===')
    sens = []
    for disc in (2.0, 2.5, 3.0, 4.0, 5.0):
        tr = run(store, kc, disc_min=disc)
        s = stat(tr)
        if s:
            sens.append({'disc': disc, **s})
            print('  折价≥%.1f%% n=%-5d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%% 盈亏比%.2f 持%.0f天' % (
                disc, s['n'], s['win'], s['avg'], s['median'], s['pl'], s['days']))

    print('\n=== 叠加科创50闸门(-5%)后 ===')
    kc_sens = []
    for disc in (2.0, 2.5, 3.0, 4.0, 5.0):
        tr = run(store, kc, disc_min=disc, use_kc_gate=True)
        s = stat(tr)
        if s:
            kc_sens.append({'disc': disc, **s})
            print('  折价≥%.1f%% n=%-5d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%% 盈亏比%.2f 持%.0f天' % (
                disc, s['n'], s['win'], s['avg'], s['median'], s['pl'], s['days']))

    print('\n=== 最终配置（折价≥3% + 科创50<-5%）===')
    final = run(store, kc, disc_min=3.0, use_kc_gate=True)
    fs = stat(final)
    if fs:
        print('  n=%d 胜%.1f%% 期望%+.2f%% 中位%+.2f%% 盈亏比%.2f 累计%+.0f%% 持%.1f天 剔除5%%后%+.2f%%' % (
            fs['n'], fs['win'], fs['avg'], fs['median'], fs['pl'], fs['sum'], fs['days'], fs['avg_trim']))
        # 年化估算
        turns = 244.0 / fs['days']
        print('  年化估算: 周转%.1f次 × %.2f%% = %.0f%%/年(不复利)' % (turns, fs['avg'], turns * fs['avg']))

    doc = {'sensitivity': sens, 'with_kc_gate': kc_sens, 'final': fs,
           'note': '折价≥3%+科创50<-5%+次日走弱+ATR动态出场+0.3%成本'}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
