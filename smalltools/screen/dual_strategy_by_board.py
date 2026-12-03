# -*- coding: utf-8 -*-
"""按板块类型分策略（2026-11-23 定案）—— 用户口径"不同票不同操作"。

核心发现：
- 高息/防御板块（银行/煤炭/电力/石油/保险）抗跌 → 用【六维波谷确认】（右侧）
- 成长/周期/题材板块 波动大 → 用【深折价低吸】（左侧）
- 六维对非高息板块是减分的（+0.42% vs 折价口径+4%）

本脚本验证：双轨制（高息用六维、其他用折价）是否优于统一折价。
输出：data/_stats/dual_strategy_by_board.json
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
from wave import wave_point6 as P6 
from market.market_index_gate import HIGH_DIV_BOARDS

OUT = os.path.join(ROOT, 'data', '_stats', 'dual_strategy_by_board.json')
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
            'avg_trim': round(statistics.mean(trim), 2),
            'sum': round(sum(p), 0)}


def main():
    store = K.load_store()
    # 缓存每只票的指标
    print('准备指标...')
    cache = {}
    for board, codes in EXTRA_SECTORS.items():
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            A = build(sn) if len(sn) >= 250 else None
            snaps = (A.get('snaps') if A else None) or sn
            if not A:
                continue
            cache[code] = (A, sn, P6.compute_all(sn), board)
    print('有效票', len(cache))

    # 收集三种口径的候选
    disc_tr, p6_tr, dual_tr = [], [], []
    for code, (A, sn, ind, board) in cache.items():
        high_div = board in HIGH_DIV_BOARDS
        c = A['c']; n = A['n']; op = A['open']

        # ① 折价口径（下跌+折价≥3%+共振≥2+次日走弱）
        i = 60
        while i < n - 25 - 1:
            if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                i += 1; continue
            if not (op[i + 1] < c[i]):
                i += 1; continue
            pnl, d = exit_atr(A, i + 1, min(op[i + 1], c[i + 1]), 3, 2, 2, 25)
            disc_tr.append((pnl - COST, d))
            # 双轨：非高息用折价
            if not high_div:
                dual_tr.append((pnl - COST, d))
            i += d + 1

        # ② 六维波谷口径
        i = 60
        while i < n - 25:
            if not ind:
                break
            try:
                r = P6.buy_point(sn, i, ind=ind)
            except Exception:
                i += 1; continue
            if not r['ok']:
                i += 1; continue
            pnl, d = exit_atr(A, i, c[i], 3, 2, 2, 25)
            p6_tr.append((pnl - COST, d))
            # 双轨：高息用六维
            if high_div:
                dual_tr.append((pnl - COST, d))
            i += d + 1

    s1 = stat(disc_tr)
    s2 = stat(p6_tr)
    s3 = stat(dual_tr)
    print('\n=== ① 统一折价口径（下跌+折价3%+共振2）===')
    if s1:
        print('  n=%d 胜%.1f%% 期望%+.2f%% 中位%+.2f%% 盈亏比%.2f 累计%+.0f%%' % (
            s1['n'], s1['win'], s1['avg'], s1['median'], s1['pl'], s1['sum']))
    print('\n=== ② 统一六维波谷口径 ===')
    if s2:
        print('  n=%d 胜%.1f%% 期望%+.2f%% 中位%+.2f%% 盈亏比%.2f 累计%+.0f%%' % (
            s2['n'], s2['win'], s2['avg'], s2['median'], s2['pl'], s2['sum']))
    print('\n=== ③ 双轨制（高息→六维 / 其他→折价）===')
    if s3:
        print('  n=%d 胜%.1f%% 期望%+.2f%% 中位%+.2f%% 盈亏比%.2f 累计%+.0f%%' % (
            s3['n'], s3['win'], s3['avg'], s3['median'], s3['pl'], s3['sum']))

    print('\n=== 双轨 vs 统一折价 增量 ===')
    if s1 and s3:
        print('  期望 %+.2f%% → %+.2f%% (%+.2f%%)' % (s1['avg'], s3['avg'], s3['avg'] - s1['avg']))
        print('  胜率 %.1f%% → %.1f%% (%+.1f%%)' % (s1['win'], s3['win'], s3['win'] - s1['win']))
        print('  累计 %+.0f%% → %+.0f%%' % (s1['sum'], s3['sum']))

    print('\n高息板块清单:', sorted(HIGH_DIV_BOARDS))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'disc': s1, 'point6': s2, 'dual': s3}, open(OUT, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('落盘', OUT)


if __name__ == '__main__':
    main()
