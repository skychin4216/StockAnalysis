# -*- coding: utf-8 -*-
"""三方案快速回测（优化版）：只跑有意义的20组，六维预计算。

原 wave_plan_bt.py 180组合×754只太慢（>5分钟），本版：
  - 固定方案A/B/C各自最优形态配置
  - 连跌 off/dyn70 两档，斜率 on/off 两档，六维 no/s0/s1 三档，持有 10/25 两档
  - 六维 score 每票只算一次（预计算列表）
输出 data/_stats/wave_plan_fast.json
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
from wave.wave_fractal_bt import chan3, fractal5, zigzag, slope_maps

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_plan_fast.json')
COST = 0.3


def precompute_dd(snaps, tr):
    c = [float(s.get('close') or 0) for s in snaps]
    n = len(c)
    dd = [0] * n
    for k in range(1, n):
        dd[k] = dd[k - 1] + 1 if c[k] < c[k - 1] else 0
    hist, dyn = [], [None] * n
    trs = set(tr)
    for t in range(n):
        if hist:
            dyn[t] = sorted(hist)[int(len(hist) * 0.7)]
        if t in trs and dd[t] > 0:
            hist.append(dd[t])
    return dd, dyn


def run(snaps, scheme, down_mode, slope_on, six_mode, six_cache,
        buy_t, sell_t, tr, pk, steep_buy, dd, dyn, max_hold):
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
            t = i; sig_px = c[i]
        if t not in buy_t and not any(k in buy_t for k in range(max(0, t-1), min(n, t+2))):
            i += 1; continue
        if slope_on and t not in steep_buy:
            i += 1; continue
        if down_mode == 'dyn70' and (dyn[t] is None or dd[t] < dyn[t]):
            i += 1; continue
        if six_mode != 'no' and not six_cache[six_mode][i]:
            i += 1; continue
        if i + 1 >= n: break
        if scheme == 'B':
            if op[i+1] < sig_px and c[i+1] < sig_px:
                i += 1; continue
            entry = max(op[i+1], sig_px * 1.001)
        else:
            entry = op[i+1] if op[i+1] > 0 else c[i]
        if entry <= 0:
            i += 1; continue
        ex = None
        for k in range(i+2, min(i+1+max_hold, n)):
            if scheme == 'B':
                if k in pk and any(j in sell_t for j in range(max(0,k-2), k+1)) and c[k] <= l[k]*1.02:
                    ex = k; break
            else:
                if k in pk and k in sell_t:
                    ex = k; break
        if ex is not None:
            pnl = (c[ex]/entry-1)*100; d = ex-i-1
        else:
            pnl, d = WT.atr_exit(c, atr, i+1, entry, max_hold=max_hold)
        out.append((pnl-COST, d))
        i = i+1+d+1
    return out


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000','sz399','bj899'))]
    print('快速回测 %d 只 × 36 组合' % len(codes))
    combos = []
    for sch in ('A','B','C'):
        for dm in ('off','dyn70'):
            for sl in (False,True):
                for six in ('no','s0','s1'):
                    for mh in (10,25):
                        combos.append((sch,dm,sl,six,mh))
    agg = {x: [] for x in combos}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code,{}).get('snaps') or [])
                 if s.get('close') and s.get('date','')>='2018-01-01']
        if len(snaps) < 200: continue
        done += 1
        h = [float(s.get('high') or 0) for s in snaps]
        l = [float(s.get('low') or 0) for s in snaps]
        trA,pkA = chan3(h,l)
        trB,pkB = fractal5(h,l)
        trC,pkC = zigzag(h,l,5.0)
        buy_t,sell_t = build_turn_maps(snaps)
        steep_buy,_ = slope_maps(snaps,buy_t,sell_t)
        ind = P6_compute(snaps)
        if not ind: continue
        # 六维预计算（每票每根只算一次）
        n = len(snaps)
        six_cache = {'no':[True]*n, 's0':[False]*n, 's1':[False]*n}
        for i in range(n):
            r = P6_buy(snaps, i, ind=ind)
            six_cache['s0'][i] = bool(r.get('ok'))
            six_cache['s1'][i] = int(r.get('score') or 0)>=5 and bool(r.get('obv_trough')) and bool(r.get('macd_shrink'))
        cache = {'A':(trA,pkA)+precompute_dd(snaps,trA),
                 'B':(trB,pkB)+precompute_dd(snaps,trB),
                 'C':(trC,pkC)+precompute_dd(snaps,trC)}
        for sch,dm,sl,six,mh in combos:
            tr,pk,dd,dyn = cache[sch]
            agg[(sch,dm,sl,six,mh)] += run(snaps,sch,dm,sl,six,six_cache,
                                           buy_t,sell_t,tr,pk,steep_buy,dd,dyn,mh)
        if done % 100 == 0: print('  ...%d' % done, flush=True)
    res = {}
    for key,trades in agg.items():
        sch,dm,sl,six,mh = key
        label = '%s/%s/%s/%s/h%d' % (sch,dm,'slope' if sl else 'raw',six,mh)
        if not trades:
            res[label]={'n':0}; continue
        p=[t[0] for t in trades]; w=[x for x in p if x>0]; ls=[abs(x) for x in p if x<0]
        res[label]={'n':len(p),'win':round(len(w)*100.0/len(p),1),
                    'avg':round(statistics.mean(p),2),
                    'pl':round(statistics.mean(w)/statistics.mean(ls),2) if w and ls else 0,
                    'days':round(statistics.mean([t[1] for t in trades]),1)}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'meta':{'stocks':done,'cost':COST},'strategies':res},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    for sch in ('A','B','C'):
        rows=[(k,v) for k,v in res.items() if k.startswith(sch+'/') and v.get('n',0)>=100]
        rows.sort(key=lambda kv:kv[1]['avg'],reverse=True)
        print('\n[%s TOP6 n>=100]'%sch)
        for k,v in rows[:6]:
            print('  %-32s n=%6d 胜%5.1f%% 均%+6.2f%% 盈亏比%.2f 持%.1f'%(
                k,v['n'],v['win'],v['avg'],v['pl'],v['days']))
    print('\n落盘',OUT)


if __name__=='__main__':
    main()
