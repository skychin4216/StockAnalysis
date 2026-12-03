# -*- coding: utf-8 -*-
"""六维 × 共振 × 波浪 三者结合回测（2026-11-25 用户口径）。

用户明确：三者不是互斥的 OR，而是【综合起来】：
  波浪定框架（波谷走向：抬高/下移/平移）→ 六维定质量 → 共振定时机。

对比策略（同一数据/成本/出场）：
  A0 仅共振(基线)
  A1 共振+六维
  A2 共振+波浪(仅向下)
  A3 共振+六维+波浪(向下) ← 三者结合
  A4 共振+六维+波浪(向下) + 做T出场
  A5 共振+六维+波浪(向下波谷抬高=反转起涨) 
  A6 三者结合但波浪用【波谷平移】(瑞芯微形态)

六维用 _wave_point6.buy_point（PC 生产同一算法），
共振用 _resonance_signals._signal_points，波浪用 _wave_trough_bt 的波谷走向。
输出 data/_stats/wave_combo_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse, json, os, sys, statistics

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
from kline import kline_store as K 
from wave import wave_trough_bt as WT 
from resonance.resonance_signals import _signal_points

try:
    from wave import wave_point6 as P6 
    HAS_P6 = True
except Exception:
    HAS_P6 = False

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_combo_bt.json')
COST = 0.3
POLICIES = ('A0_res', 'A1_res6d', 'A2_res_wave', 'A3_all3', 'A4_all3_T',
            'A5_all3_up', 'A6_all3_flat')


def six_at(snaps, i, ind=None):
    """六维买点：PC 生产同款 _wave_point6.buy_point。"""
    if not HAS_P6:
        return False, 0
    try:
        if ind is None:
            ind = P6.compute_all(snaps)
        r = P6.buy_point(snaps, i, ind=ind) if ind else {'ok': False}
        return bool(r.get('ok')), int(r.get('score') or 0)
    except Exception:
        return False, 0


def run_one(snaps, policy, min_sig, buy_map, sell_map, ts, low):
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or 0) for s in snaps]
    op = [float(s.get('open') or 0) for s in snaps]
    l = [float(s.get('low') or 0) for s in snaps]
    n = len(c)
    if n < 150:
        return []
    atr = [0.0] * n
    for i in range(14, n):
        atr[i] = sum(h[k] - l[k] for k in range(i - 13, i + 1)) / 14.0
    ma10 = [WT.sma(c[max(0, i - 9):i + 1], 10) if i >= 9 else None for i in range(n)]
    p6_ind = P6.compute_all(snaps) if HAS_P6 else None
    out = []
    i = 60
    while i < n - WT.MAX_HOLD - 2:
        r = WT.resonance_at(buy_map, sell_map, i, min_sig)
        if r < min_sig:
            i += 1
            continue
        direction = WT.trough_direction(ts, low, i)
        s6, sc = six_at(snaps, i, p6_ind)
        # 三者组合：波浪(方向) + 六维(质量) + 共振(时机)
        ok = False
        use_t = False
        if policy == 'A0_res':
            ok = True
        elif policy == 'A1_res6d':
            ok = s6
        elif policy == 'A2_res_wave':
            ok = direction == 'DOWN'
        elif policy == 'A3_all3':
            ok = s6 and direction == 'DOWN'
        elif policy == 'A4_all3_T':
            ok = s6 and direction == 'DOWN'
            use_t = True
        elif policy == 'A5_all3_up':
            ok = s6 and direction == 'UP'
        elif policy == 'A6_all3_flat':
            ok = s6 and direction == 'FLAT'
        if not ok:
            i += 1
            continue
        if i + 1 >= n:
            break
        entry_px = op[i + 1] if op[i + 1] > 0 else c[i]
        if entry_px <= 0:
            i += 1
            continue
        if use_t:
            pnl, d = WT.t_exit(c, atr, ma10, i + 1, entry_px)
        else:
            pnl, d = WT.atr_exit(c, atr, i + 1, entry_px)
        out.append((pnl - COST, d, {'dir': direction, 'res': r, 'six': sc}))
        i = i + 1 + d + 1
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--min-sig', type=int, default=2)
    ap.add_argument('--since', default='2018-01-01')
    a = ap.parse_args()
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))]
    if a.limit:
        codes = codes[:a.limit]
    print('三者结合回测：%d 只票，六维算法=%s' % (len(codes), 'ON' if HAS_P6 else 'OFF'))
    agg = {p: [] for p in POLICIES}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= a.since]
        if len(snaps) < 200:
            continue
        done += 1
        buy_map, sell_map = WT.resonance_maps(snaps)
        h = [float(s.get('high') or 0) for s in snaps]
        l = [float(s.get('low') or 0) for s in snaps]
        ts = WT.troughs(h, l, [float(s.get('close') or 0) for s in snaps])
        for pol in POLICIES:
            agg[pol] += run_one(snaps, pol, a.min_sig, buy_map, sell_map, ts, l)
        if done % 100 == 0:
            print('  ...%d 只' % done)
    res = {p: WT.stat(agg[p]) for p in POLICIES}
    meta = {'stocks': done, 'since': a.since, 'min_sig': a.min_sig,
            'cost': COST, 'has_sixdim': HAS_P6,
            'note': '六维定质量+波浪定框架+共振定时机，三者AND叠加；A4为向下波段做T。'}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta': meta, 'strategies': res}, open(OUT, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('\n%-14s %6s %7s %8s %6s' % ('策略', '笔数', '胜率', '均值', '盈亏比'))
    for p in POLICIES:
        s = res[p]
        print('%-14s %6d %6.1f%% %+7.2f%% %6.2f' % (
            p, s.get('n', 0), s.get('win', 0), s.get('avg', 0), s.get('pl', 0)))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
