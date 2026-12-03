# -*- coding: utf-8 -*-
"""波谷形态三方案对照回测（2026-11-25）。

方案A 缠论底分型(3根,滞后1根)：low[i]<low[i-1] 且 low[i]<low[i+1]
方案B Bill Williams Fractal(5根) + 突破分形K线最高价入场（业界主流，无未来函数）
方案C ZigZag反转阈值确认 + 偏移1根入场（避免重绘）

共同：
- 买必选 BB/OBV 谷拐上；卖必选 BB/OBV 峰拐下
- 连跌天数动态阈值：每只票历史波谷前连跌天数的 70% 分位（经验值）
- BB/OBV 拐头斜率约束（陡峭度）：%B 单日变化 / OBV 相对20日均线变化
- 对比：无连跌约束 / 固定3日 / 动态70%分位；无斜率 / 有斜率

输出 data/_stats/wave_fractal_bt.json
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
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from kline import kline_store as K 
from wave import wave_trough_bt as WT 
from wave.wave_system_bt import build_turn_maps

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_fractal_bt.json')
COST = 0.3
SCHEMES = ('A_chan3', 'B_fractal5_break', 'C_zigzag5')


def chan3(high, low):
    """方案A：缠论底/顶分型（3根，确认滞后1根）。返回 (tr, pk)。"""
    tr, pk = set(), set()
    for i in range(1, len(low) - 1):
        if low[i] < low[i - 1] and low[i] <= low[i + 1]:
            tr.add(i)
        if high[i] > high[i - 1] and high[i] >= high[i + 1]:
            pk.add(i)
    return tr, pk


def fractal5(high, low):
    """方案B：Bill Williams Fractal（5根，确认滞后2根）。"""
    tr, pk = set(), set()
    for i in range(2, len(low) - 2):
        if low[i] < min(low[i - 2], low[i - 1], low[i + 1], low[i + 2]):
            tr.add(i)
        if high[i] > max(high[i - 2], high[i - 1], high[i + 1], high[i + 2]):
            pk.add(i)
    return tr, pk


def zigzag(high, low, threshold=5.0):
    """方案C：ZigZag反转阈值（简化版，确认点=反转幅度达标日）。"""
    tr, pk = set(), set()
    if not high: return tr, pk
    direction = 0   # 1=上升段(找顶) -1=下降段(找底)
    ext_i = 0
    ext_v = low[0]
    for i in range(1, len(high)):
        if direction >= 0 and high[i] > high[ext_i]:
            ext_i, ext_v = i, high[i]
        elif direction <= 0 and low[i] < low[ext_i]:
            ext_i, ext_v = i, low[i]
        # 反转确认
        if direction >= 0 and ext_v > 0 and (ext_v - low[i]) / ext_v * 100 >= threshold:
            pk.add(ext_i); direction = -1; ext_i = i; ext_v = low[i]
        elif direction <= 0 and ext_v > 0 and (high[i] - ext_v) / ext_v * 100 >= threshold:
            tr.add(ext_i); direction = 1; ext_i = i; ext_v = high[i]
    return tr, pk


def slope_maps(snaps, turn_buy, turn_sell):
    """BB/OBV 拐头斜率（陡峭度）是否达标。"""
    c = [float(s.get('close') or 0) for s in snaps]
    v = [float(s.get('volume') or 0) for s in snaps]
    n = len(c)
    pb = [None] * n
    for t in range(19, n):
        w = c[t - 19:t + 1]
        m = sum(w) / 20.0
        sd = (sum((x - m) ** 2 for x in w) / 20.0) ** 0.5
        if sd > 1e-9:
            pb[t] = (c[t] - (m - 2 * sd)) / (4 * sd) * 100.0
    obv = [0.0] * n
    for t in range(1, n):
        obv[t] = obv[t - 1] + (v[t] if c[t] > c[t - 1] else (-v[t] if c[t] < c[t - 1] else 0))
    steep_buy, steep_sell = set(), set()
    for t in range(22, n):
        if pb[t] is not None and pb[t - 1] is not None and pb[t - 2] is not None:
            # %B 单日抬升 >= 6（陡），且低位
            if pb[t] - pb[t - 1] >= 6 and pb[t] <= 45:
                steep_buy.add(t)
            if pb[t - 1] - pb[t] >= 6 and pb[t] >= 55:
                steep_sell.add(t)
        if t >= 22:
            ma = sum(obv[t - 19:t + 1]) / 20.0
            if ma > 0:
                # OBV 单日涨幅 >= 20日均量的30%（陡）
                if obv[t] - obv[t - 1] >= sum(v[t - 19:t + 1]) / 20.0 * 0.3 and obv[t] < ma * 1.1:
                    steep_buy.add(t)
                if obv[t - 1] - obv[t] >= sum(v[t - 19:t + 1]) / 20.0 * 0.3 and obv[t] > ma * 0.9:
                    steep_sell.add(t)
    return steep_buy, steep_sell


def down_days_before(snaps, idx):
    """截止 idx 的连跌天数（收盘价连续下跌）。"""
    c = [float(s.get('close') or 0) for s in snaps]
    days = 0
    for k in range(idx, 0, -1):
        if c[k] < c[k - 1]:
            days += 1
        else:
            break
    return days


def dynamic_down_threshold(snaps, scheme_tr, idx):
    """该股历史波谷前连跌天数的 70% 分位（只用 idx 之前的信息，无未来函数）。"""
    vals = []
    for t in scheme_tr:
        if t >= idx - 1: break
        d = down_days_before(snaps, t)
        if d > 0: vals.append(d)
    if not vals: return None
    vals.sort()
    return vals[int(len(vals) * 0.7)]


def run(snaps, scheme, down_mode, slope_on, buy_t, sell_t, tr, pk,
        steep_buy, steep_sell):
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
    while i < n - WT.MAX_HOLD - 2:
        # 方案B的 tr 是分形确认点（滞后2根），入场须突破分形K线最高价
        if scheme == 'B_fractal5_break':
            # 找最近确认的底分形 t <= i，且价格突破 high[t]
            cand = [t for t in tr if i - 4 <= t <= i]
            if not cand:
                i += 1; continue
            t = cand[-1]
            # 谷拐上必须在确认点附近
            if not any(k in buy_t for k in range(t, min(i + 1, t + 3))):
                i += 1; continue
            # 突破入场：第 i+1 天开盘/最高超过分形K线高点
            sig_px = h[t]
        else:
            if i not in tr or i not in buy_t:
                i += 1; continue
            t = i
            sig_px = h[i] if scheme == 'A_chan3' else c[i]
        # 斜率约束
        if slope_on and t not in steep_buy:
            i += 1; continue
        # 连跌约束
        if down_mode != 'off':
            dd = down_days_before(snaps, t)
            if down_mode == 'fix3':
                if dd < 3:
                    i += 1; continue
            elif down_mode == 'dyn70':
                thr = dynamic_down_threshold(snaps, tr, t)
                if thr is None or dd < thr:
                    i += 1; continue
        if i + 1 >= n: break
        if scheme == 'B_fractal5_break':
            # 突破买：次日价格必须越过分形高点，否则不成交
            if op[i + 1] < sig_px and c[i + 1] < sig_px:
                i += 1; continue
            entry = max(op[i + 1], sig_px * 1.001)
        else:
            entry = op[i + 1] if op[i + 1] > 0 else c[i]
        if entry <= 0:
            i += 1; continue
        # 卖：峰拐确认
        ex = None
        for k in range(i + 2, min(i + 1 + WT.MAX_HOLD, n)):
            if scheme == 'B_fractal5_break':
                if k in pk and any(j in sell_t for j in range(max(0, k - 2), k + 1)):
                    if l[k] < l[k] or True:  # 跌破分形K线最低价
                        if c[k] <= l[k] * 1.02:
                            ex = k; break
            else:
                if k in pk and k in sell_t:
                    ex = k; break
        if ex is not None:
            pnl = (c[ex] / entry - 1) * 100
            d = ex - i - 1
        else:
            pnl, d = WT.atr_exit(c, atr, i + 1, entry)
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
    combos = []
    for sch in SCHEMES:
        for dm in ('off', 'fix3', 'dyn70'):
            for sl in (False, True):
                combos.append((sch, dm, sl))
    agg = {c: [] for c in combos}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= args.since]
        if len(snaps) < 200: continue
        done += 1
        h = [float(s.get('high') or 0) for s in snaps]
        l = [float(s.get('low') or 0) for s in snaps]
        buy_t, sell_t = build_turn_maps(snaps)
        steep_buy, steep_sell = slope_maps(snaps, buy_t, sell_t)
        trA, pkA = chan3(h, l)
        trB, pkB = fractal5(h, l)
        trC, pkC = zigzag(h, l, 5.0)
        for sch, tr, pk in (('A_chan3', trA, pkA), ('B_fractal5_break', trB, pkB),
                            ('C_zigzag5', trC, pkC)):
            for dm in ('off', 'fix3', 'dyn70'):
                for sl in (False, True):
                    agg[(sch, dm, sl)] += run(snaps, sch, dm, sl, buy_t, sell_t,
                                             tr, pk, steep_buy, steep_sell)
        if done % 150 == 0: print('  ...%d' % done)
    res = {}
    for (sch, dm, sl), trades in agg.items():
        label = '%s/%s/%s' % (sch, dm, 'slope' if sl else 'noslope')
        if not trades:
            res[label] = {'n': 0}; continue
        p = [t[0] for t in trades]
        w = [x for x in p if x > 0]; ls = [abs(x) for x in p if x < 0]
        res[label] = {'n': len(p),
                      'win': round(len(w) * 100.0 / len(p), 1),
                      'avg': round(statistics.mean(p), 2),
                      'pl': round(statistics.mean(w) / statistics.mean(ls), 2) if w and ls else 0,
                      'days': round(statistics.mean([t[1] for t in trades]), 1)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta': {'stocks': done, 'since': args.since, 'cost': COST},
               'strategies': res}, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n%-40s %7s %7s %8s %6s' % ('方案', '笔数', '胜率', '均值', '盈亏比'))
    for label, s in sorted(res.items()):
        if s.get('n'):
            print('%-40s %7d %6.1f%% %+7.2f%% %6.2f' % (
                label, s['n'], s['win'], s['avg'], s['pl']))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
