# -*- coding: utf-8 -*-
"""最终方案回测（2026-11-25）：性能优化版 + 六维放宽 + C短线/B中长线组合。

用户要求：
1) 六维硬前提（价格波谷）与谷拐上冲突导致只有230笔 → 放宽硬前提，提高笔数同时不降盈亏比
2) 方案C(ZigZag5%+dyn70+陡斜率) 笔数少但强 → 保留做「特殊标记」档
3) 多方案组合：C=短线 / B=中长线

六维变体：
  s0 原版(score>=5 + 价格波谷 + OBV + MACD)
  s1 去掉价格波谷硬前提(score>=5 + OBV + MACD)
  s2 分形波谷替代价格波谷(score>=4 + OBV + MACD + 近3日有底分型)
  s3 只保留OBV+MACD硬(不要求score)

形态：
  A=缠论3根  B=5根分形突破  C=ZigZag5%

连跌：off / fix3 / dyn70(预计算，无未来函数)
斜率：on / off(预计算)

输出 data/stats/wave_plan_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse, json, os, sys, statistics

sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from kline import kline_store as K 
from wave import wave_trough_bt as WT 
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy
from wave.wave_system_bt import build_turn_maps
from wave.wave_fractal_bt import fractal5, zigzag, slope_maps

OUT = os.path.join(ROOT, 'data', 'stats', 'wave_plan_bt.json')
COST = 0.3


def precompute(snaps, tr_all):
    """预计算连跌天数、动态70%阈值、分形集合（消除重复遍历）。"""
    c = [float(s.get('close') or 0) for s in snaps]
    n = len(c)
    dd = [0] * n
    for k in range(1, n):
        dd[k] = dd[k - 1] + 1 if c[k] < c[k - 1] else 0
    # 动态阈值：每个位置只用它之前的波谷连跌天数（无未来函数）
    hist = []
    dyn = [None] * n
    tr_set = set(tr_all)
    for t in range(n):
        if hist:
            srt = sorted(hist)
            dyn[t] = srt[int(len(srt) * 0.7)]
        if t in tr_set and dd[t] > 0:
            hist.append(dd[t])
    return dd, dyn


def six_ok(snaps, i, ind, mode, frac_tr):
    r = P6_buy(snaps, i, ind=ind)
    obv = bool(r.get('obv_trough'))
    macd = bool(r.get('macd_shrink'))
    sc = int(r.get('score') or 0)
    if mode == 's0':
        return bool(r.get('ok'))
    if mode == 's1':
        return sc >= 5 and obv and macd
    if mode == 's2':
        near = any(k in frac_tr for k in range(max(0, i - 3), i + 1))
        return sc >= 4 and obv and macd and near
    if mode == 's3':
        return obv and macd
    return False


def run(snaps, scheme, down_mode, slope_on, six_mode, ind, frac_tr,
        buy_t, sell_t, tr, pk, steep_buy, steep_sell, dd, dyn, max_hold):
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or 0) for s in snaps]
    l = [float(s.get('low') or 0) for s in snaps]
    op = [float(s.get('open') or 0) for s in snaps]
    n = len(c)
    if n < 150: return []
    atr = [0.0] * n
    for i in range(14, n):
        atr[i] = sum(h[k] - l[k] for k in range(i - 13, i + 1)) / 14.0
    out = []
    i = 60
    while i < n - max_hold - 2:
        if scheme == 'B':
            cand = [t for t in tr if i - 4 <= t <= i]
            if not cand:
                i += 1; continue
            t = cand[-1]
            sig_px = h[t]
        else:
            if i not in tr:
                i += 1; continue
            t = i
            sig_px = c[i]
        if t not in buy_t and not any(k in buy_t for k in range(max(0, t - 1), min(n, t + 2))):
            i += 1; continue
        if slope_on and t not in steep_buy:
            i += 1; continue
        if down_mode == 'fix3' and dd[t] < 3:
            i += 1; continue
        if down_mode == 'dyn70' and (dyn[t] is None or dd[t] < dyn[t]):
            i += 1; continue
        # 六维在确认日 i 计算（不是 ZigZag 过去的转折点 t），否则 C 方案永远 0 笔
        if six_mode and not six_ok(snaps, i, ind, six_mode, frac_tr):
            i += 1; continue
        if i + 1 >= n: break
        if scheme == 'B':
            if op[i + 1] < sig_px and c[i + 1] < sig_px:
                i += 1; continue
            entry = max(op[i + 1], sig_px * 1.001)
        else:
            entry = op[i + 1] if op[i + 1] > 0 else c[i]
        if entry <= 0:
            i += 1; continue
        ex = None
        for k in range(i + 2, min(i + 1 + max_hold, n)):
            if scheme == 'B':
                if k in pk and any(j in sell_t for j in range(max(0, k - 2), k + 1)) and c[k] <= l[k] * 1.02:
                    ex = k; break
            else:
                if k in pk and k in sell_t:
                    ex = k; break
        if ex is not None:
            pnl = (c[ex] / entry - 1) * 100
            d = ex - i - 1
        else:
            pnl, d = WT.atr_exit(c, atr, i + 1, entry, max_hold=max_hold)
        out.append((pnl - COST, d))
        i = i + 1 + d + 1
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--since', default='2018-01-01')
    args = ap.parse_args()
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))]
    if args.limit:
        codes = codes[:args.limit]
    # 组合：方案 × 连跌 × 斜率 × 六维 × 持有期(短线10/中长25)
    combos = []
    for sch in ('A', 'B', 'C'):
        for dm in ('off', 'fix3', 'dyn70'):
            for sl in (False, True):
                for six in (None, 's0', 's1', 's2', 's3'):
                    for mh in (10, 25):
                        combos.append((sch, dm, sl, six, mh))
    agg = {x: [] for x in combos}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= args.since]
        if len(snaps) < 200: continue
        done += 1
        h = [float(s.get('high') or 0) for s in snaps]
        l = [float(s.get('low') or 0) for s in snaps]
        # 2026-12-14：旧缠论档已彻底删除；A 改为分形5（确认日入场，与 B 的突破入场对照）
        trA, pkA = fractal5(h, l)
        trB, pkB = fractal5(h, l)
        trC, pkC = zigzag(h, l, 5.0)
        buy_t, sell_t = build_turn_maps(snaps)
        steep_buy, steep_sell = slope_maps(snaps, buy_t, sell_t)
        ind = P6_compute(snaps)
        if not ind: continue
        ddA, dynA = precompute(snaps, trA)
        ddB, dynB = precompute(snaps, trB)
        ddC, dynC = precompute(snaps, trC)
        cache = {'A': (trA, pkA, ddA, dynA), 'B': (trB, pkB, ddB, dynB),
                 'C': (trC, pkC, ddC, dynC)}
        for sch, dm, sl, six, mh in combos:
            tr, pk, dd, dyn = cache[sch]
            agg[(sch, dm, sl, six, mh)] += run(
                snaps, sch, dm, sl, six, ind, trA, buy_t, sell_t, tr, pk,
                steep_buy, steep_sell, dd, dyn, mh)
        if done % 150 == 0: print('  ...%d' % done)
    res = {}
    for key, trades in agg.items():
        sch, dm, sl, six, mh = key
        label = '%s/%s/%s/%s/hold%d' % (sch, dm, 'slope' if sl else 'raw',
                                        six or 'no6d', mh)
        if not trades:
            res[label] = {'n': 0}; continue
        p = [t[0] for t in trades]
        w = [x for x in p if x > 0]; ls = [abs(x) for x in p if x < 0]
        res[label] = {'n': len(p), 'win': round(len(w)*100.0/len(p), 1),
                      'avg': round(statistics.mean(p), 2),
                      'pl': round(statistics.mean(w)/statistics.mean(ls), 2) if w and ls else 0,
                      'days': round(statistics.mean([t[1] for t in trades]), 1)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta': {'stocks': done, 'since': args.since, 'cost': COST},
               'strategies': res}, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    # 打印各方案 TOP
    for sch in ('A', 'B', 'C'):
        rows = [(k, v) for k, v in res.items() if k.startswith(sch + '/') and v.get('n', 0) >= 50]
        rows.sort(key=lambda kv: kv[1]['avg'], reverse=True)
        print('\n[%s 方案 TOP8 (n>=50, 按均值)]' % sch)
        for k, v in rows[:8]:
            print('  %-40s n=%6d 胜%5.1f%% 均%+6.2f%% 盈亏比%.2f 持%.1f' % (
                k, v['n'], v['win'], v['avg'], v['pl'], v['days']))
    # 六维放宽效果（固定 C/dyn70/slope）
    print('\n[六维放宽对照 C/dyn70/slope/hold25]')
    for six in (None, 's0', 's1', 's2', 's3'):
        k = 'C/dyn70/slope/%s/hold25' % (six or 'no6d')
        v = res.get(k, {})
        print('  %-8s n=%6d 胜%5.1f%% 均%+6.2f%% 盈亏比%.2f' % (
            six or 'no6d', v.get('n', 0), v.get('win', 0), v.get('avg', 0), v.get('pl', 0)))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
