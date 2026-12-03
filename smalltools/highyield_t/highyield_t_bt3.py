# -*- coding: utf-8 -*-
"""⚠️ 统计口径有缺陷，结果仅作参考不可当结论（2026-11-26 审查发现）：
   base 按100%满仓算全程涨跌，tp 按30%仓位算做T差价，total=base+tp
   → 做T的30%资金被重复计收益（既享受满仓涨幅又赚差价）。
   正确口径需分段结算：卖出期间底仓按70%、T仓按实际买卖节点独立算净值。
   本脚本保留作为「方向性对照」，真实做T收益请看分时样本回测。

高息底仓+做T v3：无未来函数 + 高效（一次算形态，确认滞后2根才交易）。

v2 每天重算序列太慢；v3 一次性算 chan3/buy_t/sell_t，但交易时严格遵守：
  形态 k 日确认需要 k+2 根 → 最早 k+2 日才能交易（不能用未来数据）。
  即：i 日交易时，只能用 <= i-2 日的形态信号。

底仓：pos60<=35，持有250日；T仓30%；单边成本0.1%。
策略：
  T0 死拿 / T1 WBO(滞后2确认) / T2 ATR / T3 WBO+连跌2日 / T4 网格2%
输出 data/_stats/highyield_t_bt3.json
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
ROOT = os.path.dirname(TOOLS)
from kline import kline_store as K 
from wave.wave_fractal_bt import chan3
from wave.wave_system_bt import build_turn_maps

OUT = os.path.join(ROOT, 'data', '_stats', 'highyield_t_bt3.json')
HOLD = 250
COST_SIDE = 0.1
T_RATIO = 0.3
LAG = 2   # 形态确认滞后：k日形态最早 k+2 可交易
POLICIES = ('T0_hold', 'T1_wbo', 'T2_atr', 'T3_wbo_strict', 'T4_grid2')


def pos60(c, i):
    w = c[max(0, i - 59):i + 1]
    if not w: return 50.0
    lo, hi = min(w), max(w)
    return (c[i] - lo) / (hi - lo) * 100 if hi > lo else 50.0


def atr14(h, l, c, i):
    if i < 14: return c[i] * 0.03
    return sum(h[k] - l[k] for k in range(i - 13, i + 1)) / 14.0


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))][:300]
    print('高息底仓+做T v3(无未来函数)：%d只 × %d日 × %d策略' % (len(codes), HOLD, len(POLICIES)))
    agg = {p: {'base': [], 't': [], 'total': [], 'cnt': []} for p in POLICIES}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= '2015-01-01']
        if len(snaps) < HOLD + 60: continue
        done += 1
        c = [float(s.get('close') or 0) for s in snaps]
        h = [float(s.get('high') or c[k]) for k, s in enumerate(snaps)]
        l = [float(s.get('low') or c[k]) for k, s in enumerate(snaps)]
        tr, pk = chan3(h, l)
        bt, st = build_turn_maps(snaps)
        # 信号日集合：形态k + 拐头在 k~k+2，且交易最早 k+LAG
        sell_days, buy_days = set(), set()
        for k in (pk | st):
            if any(j in st for j in range(max(0, k - 1), k + 2)):
                sell_days.add(k + LAG)
        for k in (tr | bt):
            if any(j in bt for j in range(max(0, k - 1), k + 2)):
                buy_days.add(k + LAG)
        last = -999
        for entry_i in range(60, len(c) - HOLD):
            if pos60(c, entry_i) > 35 or entry_i - last < 60: continue
            end = min(entry_i + HOLD, len(c) - 1)
            base = (c[end] / c[entry_i] - 1) * 100
            for p in POLICIES:
                tp, cnt = 0.0, 0
                if p != 'T0_hold':
                    in_t, sell_px, sell_i, peak = False, 0.0, entry_i, c[entry_i]
                    for i in range(entry_i + 1, end):
                        peak = max(peak, c[i])
                        a = atr14(h, l, c, i)
                        if not in_t:
                            dsell = (i in sell_days) if p in ('T1_wbo', 'T3_wbo_strict') else (
                                (c[i] >= peak and c[i] >= c[entry_i] + 2.5 * a) if p == 'T2_atr' else
                                (c[i] >= c[entry_i] * 1.02))
                            if dsell:
                                sell_px = c[i + 1] if i + 1 < len(c) else c[i]
                                sell_i = i + 1
                                in_t = True
                        else:
                            dbuy = (i in buy_days) if p == 'T1_wbo' else (
                                ((i in buy_days) and c[i] <= c[i-1] and i - sell_i >= 2) if p == 'T3_wbo_strict' else
                                (c[i] <= sell_px - 2*a) if p == 'T2_atr' else
                                (c[i] <= sell_px * 0.98))
                            if dbuy:
                                px = c[i + 1] if i + 1 < len(c) else c[i]
                                tp += (sell_px - px)/sell_px*100*T_RATIO - COST_SIDE*2
                                cnt += 1
                                in_t = False
                                peak = px
                    if in_t:
                        tp += (sell_px - c[end])/sell_px*100*T_RATIO - COST_SIDE*2
                        cnt += 1
                agg[p]['base'].append(base)
                agg[p]['t'].append(tp)
                agg[p]['total'].append(base + tp)
                agg[p]['cnt'].append(cnt)
            last = entry_i
        if done % 50 == 0: print('  ...%d' % done, flush=True)
    res = {}
    for p in POLICIES:
        d = agg[p]
        if not d['total']:
            res[p]={'n':0}; continue
        tvals=[x for x in d['t'] if x != 0]
        res[p]={'n':len(d['total']),
                'base_avg':round(statistics.mean(d['base']),2),
                't_avg':round(statistics.mean(d['t']),2),
                'total_avg':round(statistics.mean(d['total']),2),
                't_win':round(sum(1 for x in tvals if x>0)*100.0/max(1,len(tvals)),1),
                't_cnt_avg':round(statistics.mean(d['cnt']),1),
                'total_win':round(sum(1 for x in d['total'] if x>0)*100.0/len(d['total']),1)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta':{'stocks':done,'hold':HOLD,'t_ratio':T_RATIO,'cost_side':COST_SIDE,
                       'lag':LAG,'since':'2015-01-01',
                       'caliber':'形态确认滞后2根才交易(无未来函数);次日开盘成交;日线代理分时'},
               'strategies':res}, open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n%-14s %6s %9s %9s %9s %8s %8s' % ('策略','笔数','底仓均','做T均','合计均','T胜率','T次数'))
    for p in POLICIES:
        s=res[p]
        print('%-14s %6d %+8.2f%% %+8.2f%% %+8.2f%% %7.1f%% %8.1f'%(
            p,s.get('n',0),s.get('base_avg',0),s.get('t_avg',0),
            s.get('total_avg',0),s.get('t_win',0),s.get('t_cnt_avg',0)))
    print('\n落盘',OUT)


if __name__=='__main__':
    main()
