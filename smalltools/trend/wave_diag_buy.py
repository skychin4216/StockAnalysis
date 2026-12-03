# -*- coding: utf-8 -*-
"""诊断：回测里 B2(波谷抬高+六维) 到底买在波谷还是追高。

对每个策略的每笔交易，记录：
  - 买入价 vs 最近波谷低点的溢价%
  - 六维确认日 i 与波谷 t 的间隔天数
  - 买入日距波谷天数
输出 data/_stats/wave_diag_buy.json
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
from wave import wave_trough_bt as WT 
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy
from wave.wave_system_bt import build_turn_maps, POLICIES, COST

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_diag_buy.json')


def diag_one(snaps, policy, min_sig, buy_map, sell_map, ts, low, ind):
    """返回该票该策略所有交易的 (premium_vs_trough, days_from_trough, pnl)。"""
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or 0) for s in snaps]
    op = [float(s.get('open') or 0) for s in snaps]
    n = len(c)
    if n < 150:
        return []
    atr = [0.0] * n
    for i in range(14, n):
        atr[i] = sum(h[k] - low[k] for k in range(i - 13, i + 1)) / 14.0
    buy_t, _ = build_turn_maps(snaps)
    out = []
    i = 60
    while i < n - WT.MAX_HOLD - 2:
        direction = WT.trough_direction(ts, low, i)
        r = WT.resonance_at(buy_map, sell_map, i, min_sig)
        s6 = P6_buy(snaps, i, ind=ind)
        six_ok = bool(s6.get('ok'))
        turn_buy = i in buy_t
        ok = False
        if policy == 'B2_up6d':
            ok = direction == 'UP' and six_ok and turn_buy
        elif policy == 'B4_down':
            ok = direction == 'DOWN' and turn_buy
        elif policy == 'B10_up6d_only':
            ok = direction == 'UP' and six_ok
        elif policy == 'B12_down_peak_res':
            ok = direction == 'DOWN' and turn_buy and r >= 3
        if not ok or i + 1 >= n:
            i += 1
            continue
        entry = op[i + 1] if op[i + 1] > 0 else c[i]
        # 最近波谷（i 之前）
        avail = [t for t in ts if t <= i]
        if not avail:
            i += 1
            continue
        tr = avail[-1]
        trough_px = low[tr]
        premium = (entry / trough_px - 1) * 100 if trough_px > 0 else 0
        days_from = i + 1 - tr
        pnl, d = WT.atr_exit(c, atr, i + 1, entry)
        out.append((round(premium, 2), days_from, round(pnl - COST, 2)))
        i = i + 1 + d + 1
    return out


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))][:200]
    policies = ('B2_up6d', 'B4_down', 'B10_up6d_only', 'B12_down_peak_res')
    agg = {p: [] for p in policies}
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= '2018-01-01']
        if len(snaps) < 200:
            continue
        buy_map, sell_map = WT.resonance_maps(snaps)
        h = [float(s.get('high') or 0) for s in snaps]
        l = [float(s.get('low') or 0) for s in snaps]
        ts = WT.troughs(h, l, [float(s.get('close') or 0) for s in snaps])
        ind = P6_compute(snaps)
        if not ind:
            continue
        for p in policies:
            agg[p] += diag_one(snaps, p, 2, buy_map, sell_map, ts, l, ind)
    res = {}
    for p, rows in agg.items():
        if not rows:
            res[p] = {'n': 0}
            continue
        prem = [r[0] for r in rows]
        days = [r[1] for r in rows]
        pnl = [r[2] for r in rows]
        res[p] = {
            'n': len(rows),
            'premium_vs_trough_avg': round(statistics.mean(prem), 2),
            'premium_median': round(statistics.median(prem), 2),
            'premium_gt3pct': round(sum(1 for x in prem if x > 3) * 100.0 / len(prem), 1),
            'premium_gt5pct': round(sum(1 for x in prem if x > 5) * 100.0 / len(prem), 1),
            'days_from_trough_avg': round(statistics.mean(days), 1),
            'pnl_avg': round(statistics.mean(pnl), 2),
        }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('%-20s %6s %10s %10s %9s %9s %8s' % (
        '策略', '笔数', '波谷溢价%', '溢价中位', '>3%占比', '>5%占比', '距波谷天'))
    for p, s in res.items():
        if not s.get('n'):
            continue
        print('%-20s %6d %10.2f %10.2f %8.1f%% %8.1f%% %8.1f' % (
            p, s['n'], s['premium_vs_trough_avg'], s['premium_median'],
            s['premium_gt3pct'], s['premium_gt5pct'], s['days_from_trough_avg']))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
