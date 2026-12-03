# -*- coding: utf-8 -*-
"""用户定稿主战场回测：不分波谷方向，只用
  买 = 波谷形态 + BB/OBV 谷拐上
  卖 = 波峰形态 + BB/OBV 峰拐下
  叠加其它共振做加分/分层，验证是否提高准确率。

对比：
  C0 仅谷拐买 + ATR出场（无峰拐卖）
  C1 谷拐买 + 峰拐卖（清仓）
  C2 C1 + 共振>=2
  C3 C1 + 共振>=3
  C4 C1 + 共振>=3 + 六维
  C5 C1 + 共振>=3 + 指数双闸
波谷/波峰形态 = 局部极值（两侧各2根更低/更高）。
输出 data/_stats/wave_peak_trough_core.json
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
from wave.wave_system_bt import build_turn_maps, index_dev, index_gate, ma_of, IDX_OF

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_peak_trough_core.json')
COST = 0.3
POLICIES = ('C0_buy_only', 'C1_buy_peak', 'C2_res2', 'C3_res3', 'C4_res3_6d', 'C5_res3_idx')


def local_extreme(high, low, close, w=2):
    """波谷/波峰形态：low[t]是近w根最低 / high[t]是近w根最高。"""
    tr = set(); pk = set()
    n = len(close)
    for t in range(w, n - w):
        if low[t] <= min(low[t - w:t + w + 1]): tr.add(t)
        if high[t] >= max(high[t - w:t + w + 1]): pk.add(t)
    return tr, pk


def run(snaps, policy, min_sig, turn_buy, turn_sell, tr, pk,
        buy_map, sell_map, ind, ma, idx_cache, low):
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or 0) for s in snaps]
    op = [float(s.get('open') or 0) for s in snaps]
    n = len(c)
    if n < 150: return []
    atr = [0.0] * n
    for i in range(14, n):
        atr[i] = sum(h[k] - low[k] for k in range(i - 13, i + 1)) / 14.0
    out = []
    i = 60
    while i < n - WT.MAX_HOLD - 2:
        # 买：波谷形态 + 谷拐上
        if not (i in tr and i in turn_buy):
            i += 1; continue
        r = WT.resonance_at(buy_map, sell_map, i, min_sig)
        if policy in ('C2_res2', 'C3_res3', 'C4_res3_6d', 'C5_res3_idx'):
            need = 2 if policy == 'C2_res2' else 3
            if r < need:
                i += 1; continue
        if policy == 'C4_res3_6d':
            if not P6_buy(snaps, i, ind=ind).get('ok'):
                i += 1; continue
        if policy == 'C5_res3_idx':
            dt = snaps[i].get('date', '')
            dev, sh_dev = index_dev(None, ma, idx_cache, dt)
            if not index_gate(ma, dev, sh_dev):
                i += 1; continue
        if i + 1 >= n: break
        entry = op[i + 1] if op[i + 1] > 0 else c[i]
        if entry <= 0:
            i += 1; continue
        # 卖：波峰形态 + 峰拐下（清仓）；否则 ATR
        if policy == 'C0_buy_only':
            pnl, d = WT.atr_exit(c, atr, i + 1, entry)
        else:
            ex = next((k for k in range(i + 2, min(i + 1 + WT.MAX_HOLD, n))
                       if k in pk and k in turn_sell), None)
            if ex:
                pnl = (c[ex] / entry - 1) * 100
                d = ex - i - 1
            else:
                pnl, d = WT.atr_exit(c, atr, i + 1, entry)
        out.append((pnl - COST, d, {'res': r}))
        i = i + 1 + d + 1
    return out


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))]
    print('主战场回测：不分方向 波谷+谷拐买 / 波峰+峰拐卖，%d 只' % len(codes))
    agg = {p: [] for p in POLICIES}
    sh_snaps = list(store.get('sh000001', {}).get('snaps') or [])
    regs = {k: list(store.get(k, {}).get('snaps') or [])
            for k in ('sz399001', 'sz399006', 'sh000688', 'bj899050')}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= '2018-01-01']
        if len(snaps) < 200: continue
        done += 1
        h = [float(s.get('high') or 0) for s in snaps]
        l = [float(s.get('low') or 0) for s in snaps]
        tr, pk = local_extreme(h, l, [float(s.get('close') or 0) for s in snaps])
        tb, ts = build_turn_maps(snaps)
        buy_map, sell_map = WT.resonance_maps(snaps)
        ind = P6_compute(snaps)
        if not ind: continue
        ma = ma_of(code)
        idx_cache = {'sh000001': sh_snaps, IDX_OF.get(ma, ''): regs.get(IDX_OF.get(ma, ''), [])}
        for p in POLICIES:
            agg[p] += run(snaps, p, 2, tb, ts, tr, pk, buy_map, sell_map, ind, ma, idx_cache, l)
        if done % 150 == 0: print('  ...%d' % done)
    res = {}
    for p, trades in agg.items():
        if not trades:
            res[p] = {'n': 0}; continue
        pnls = [t[0] for t in trades]
        w = [x for x in pnls if x > 0]; ls = [abs(x) for x in pnls if x < 0]
        res[p] = {'n': len(pnls), 'win': round(len(w)*100.0/len(pnls), 1),
                  'avg': round(statistics.mean(pnls), 2),
                  'pl': round(statistics.mean(w)/statistics.mean(ls), 2) if w and ls else 0,
                  'days': round(statistics.mean([t[1] for t in trades]), 1)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta': {'stocks': done, 'since': '2018-01-01', 'cost': COST},
               'strategies': res}, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n%-16s %7s %7s %8s %6s %6s' % ('策略', '笔数', '胜率', '均值', '盈亏比', '持有'))
    for p, s in res.items():
        print('%-16s %7d %6.1f%% %+7.2f%% %6.2f %6.1f' % (
            p, s.get('n', 0), s.get('win', 0), s.get('avg', 0), s.get('pl', 0), s.get('days', 0)))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
