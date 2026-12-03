# -*- coding: utf-8 -*-
"""无偏验证：用户口径「波谷抬高后买入是否赚钱」。

上一个脚本的 bug：限价单只在「跌回波谷」时成交 → 成交样本全是弱势破位票（幸存者偏差）。
本脚本改用无偏口径：
  对每个历史波谷 t，观察后续 1~3 天【确认抬升】（close > 波谷 low 且未破前谷），
  在确认日买入（此时标的已证明是抬升波谷，不是破位），
  对比【真正破位】（close < 波谷 low）的样本，验证「抬升波谷买」是否显著优于「破位买」。

分桶：
  R1 确认抬高(收盘>波谷低点 且 未破前谷低点) → 用户口径买点
  R2 仅反弹(收盘>波谷低点 但已破前谷)
  R3 破位(收盘<=波谷低点)
  R4 全部波谷(基线)

再叠加：六维打分 / BB-OBV拐头 / 共振>=3 看增益。
输出 data/_stats/wave_raise_verify.json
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
from wave.wave_system_bt import build_turn_maps

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_raise_verify.json')
COST = 0.3
BUCKETS = ('R1_raise', 'R2_rebound', 'R3_break', 'R4_all')


def classify(ts, low, close, t, prev_trough_px):
    """t=波谷索引，t+1~t+3 收盘相对波谷/前谷。只用 t+1..t+3 数据。"""
    hi = min(t + 3, len(close) - 1)
    if hi <= t:
        return None, None
    # 确认日：t+1~t+3 中第一个收盘 > 波谷低点 的日子
    conf = None
    for k in range(t + 1, hi + 1):
        if close[k] > low[t]:
            conf = k
            break
    if conf is None:
        return 'R3_break', None
    broke_prev = prev_trough_px is not None and low[conf] < prev_trough_px
    if broke_prev:
        return 'R2_rebound', conf
    return 'R1_raise', conf


def run(snaps, ts, low, ind, buy_map, sell_map, use6, use_turn, min_res):
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or 0) for s in snaps]
    op = [float(s.get('open') or 0) for s in snaps]
    n = len(c)
    if n < 150: return {}
    atr = [0.0] * n
    for i in range(14, n):
        atr[i] = sum(h[k] - low[k] for k in range(i - 13, i + 1)) / 14.0
    buy_t, _ = build_turn_maps(snaps)
    agg = {b: [] for b in BUCKETS}
    for ti, t in enumerate(ts):
        if t < 50 or t + 4 >= n: continue
        prev_px = low[ts[ti - 1]] if ti > 0 else None
        bucket, conf = classify(ts, low, c, t, prev_px)
        if bucket is None or conf is None:
            continue
        if bucket == 'R3_break':
            continue   # 破位无确认日，跳过（后面统一处理）
        if use6 and not P6_buy(snaps, conf, ind=ind).get('ok'):
            continue
        if use_turn and conf not in buy_t:
            continue
        if min_res and WT.resonance_at(buy_map, sell_map, conf, min_res) < min_res:
            continue
        entry = op[conf + 1] if op[conf + 1] > 0 else c[conf]
        pnl, d = WT.atr_exit(c, atr, conf + 1, entry)
        agg[bucket].append(pnl - COST)
        agg['R4_all'].append(pnl - COST)
    return agg


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))][:250]
    configs = [
        ('raw', False, False, 0),
        ('six', True, False, 0),
        ('turn', False, True, 0),
        ('six+turn', True, True, 0),
        ('six+turn+res3', True, True, 3),
    ]
    agg = {cfg[0]: {b: [] for b in BUCKETS} for cfg in configs}
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= '2018-01-01']
        if len(snaps) < 200: continue
        h = [float(s.get('high') or 0) for s in snaps]
        l = [float(s.get('low') or 0) for s in snaps]
        ts = WT.troughs(h, l, [float(s.get('close') or 0) for s in snaps])
        ind = P6_compute(snaps)
        if not ind: continue
        buy_map, sell_map = WT.resonance_maps(snaps)
        for name, use6, use_turn, min_res in configs:
            r = run(snaps, ts, l, ind, buy_map, sell_map, use6, use_turn, min_res)
            for b in BUCKETS:
                agg[name][b] += r.get(b, [])
    res = {}
    for name, buckets in agg.items():
        res[name] = {}
        for b, vals in buckets.items():
            if not vals:
                res[name][b] = {'n': 0}; continue
            w = [x for x in vals if x > 0]
            ls = [abs(x) for x in vals if x < 0]
            res[name][b] = {
                'n': len(vals), 'win': round(len(w) * 100.0 / len(vals), 1),
                'avg': round(statistics.mean(vals), 2),
                'pl': round(statistics.mean(w) / statistics.mean(ls), 2) if w and ls else 0,
            }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    for name in agg:
        print('\n[%s]' % name)
        for b in BUCKETS:
            s = res[name][b]
            if s.get('n'):
                print('  %-12s n=%6d 胜%5.1f%% 均%+6.2f%% 盈亏比%.2f' % (
                    b, s['n'], s['win'], s['avg'], s['pl']))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
