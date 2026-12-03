# -*- coding: utf-8 -*-
"""日内分时做T回测（2026-11-26 用户口径：用分时参数做T，数据时效性）。

真正的做T是【日内】：底仓不动，盘中高位卖T仓、低位买回，当日闭环。
日线级做T（bt3）亏损是因为「隔夜反转」——卖出后次日低开买不回，或V反买更高。
日内做T用当日 high/low 限价单接近真实，且无隔夜风险。

严格口径（限价单，不假设买在最低卖在最高）：
  反T(先卖后买)：挂 open*(1+entry%) 卖出T仓；当日最低 <= 卖价*(1-tgt%) 才买回；
                  未触及则收盘按 close 买回（强平）。收益 = (卖价-买回价)/卖价*T_RATIO - 成本
  正T(先买后卖)：挂 open*(1-entry%) 买入T仓；当日最高 >= 买价*(1+tgt%) 才卖出；
                  未触及则收盘平。收益 = (卖价-买价)/买价*T_RATIO - 成本
触发条件（WBO过滤，避免无脑做T）：
  反T：当日出现 wave 卖信号(峰拐下) 或 ATR 高位 → 才做反T
  正T：当日出现 wave 买信号(谷拐上) 或 ATR 低位 → 才做正T
对照：
  I0 无脑每日反T(entry=1%, tgt=1%)
  I1 WBO信号反T
  I2 WBO信号正T
  I3 WBO双向(卖信号反T/买信号正T)
  I4 高波动日反T(振幅>=3%)
输出 data/_stats/highyield_intraday_t.json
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

OUT = os.path.join(ROOT, 'data', '_stats', 'highyield_intraday_t.json')
T_RATIO = 0.3
COST = 0.2  # 一次闭环双边成本(买+卖)
POLICIES = ('I0_random_sell', 'I1_wbo_sell', 'I2_wbo_buy', 'I3_wbo_both', 'I4_highamp')


def pos60(c, i):
    w = c[max(0, i-59):i+1]
    if not w: return 50.0
    lo, hi = min(w), max(w)
    return (c[i]-lo)/(hi-lo)*100 if hi > lo else 50.0


def anti_t(o, h, l, c, entry, tgt):
    """反T：先卖后买。返回本笔T收益%(占T仓)，未触发返回None。"""
    if o <= 0: return None
    sp = o * (1 + entry)          # 卖价
    if h < sp: return None        # 没摸到卖价，不做
    bp = sp * (1 - tgt)           # 目标买回价
    actual_bp = bp if l <= bp else c   # 触及则买回，否则收盘强平
    return (sp - actual_bp) / sp * 100 - COST


def pro_t(o, h, l, c, entry, tgt):
    """正T：先买后卖。"""
    if o <= 0: return None
    bp = o * (1 - entry)
    if l > bp: return None
    sp = bp * (1 + tgt)
    actual_sp = sp if h >= sp else c
    return (actual_sp - bp) / bp * 100 - COST


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000','sz399','bj899'))][:300]
    print('日内分时做T：%d只 × %d策略' % (len(codes), len(POLICIES)))
    # signal day sets（严格滞后2根确认）
    agg = {p: [] for p in POLICIES}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code,{}).get('snaps') or [])
                 if s.get('close') and s.get('date','') >= '2015-01-01']
        if len(snaps) < 120: continue
        done += 1
        c = [float(s.get('close') or 0) for s in snaps]
        h = [float(s.get('high') or c[k]) for k,s in enumerate(snaps)]
        l = [float(s.get('low') or c[k]) for k,s in enumerate(snaps)]
        o = [float(s.get('open') or c[k]) for k,s in enumerate(snaps)]
        tr, pk = chan3(h, l)
        bt, st = build_turn_maps(snaps)
        sell_days, buy_days = set(), set()
        for k in (pk | st):
            if any(j in st for j in range(max(0,k-1), k+2)): sell_days.add(k+2)
        for k in (tr | bt):
            if any(j in bt for j in range(max(0,k-1), k+2)): buy_days.add(k+2)
        last = -999
        for i in range(60, len(c)-1):
            if pos60(c, i) > 60: continue   # 底仓范围内做T（放宽，不只低位）
            if i - last < 5: continue        # 5日冷却，避免频繁
            amp = (h[i]-l[i])/c[i]*100 if c[i]>0 else 0
            for p in POLICIES:
                r = None
                if p == 'I0_random_sell':
                    r = anti_t(o[i],h[i],l[i],c[i], 0.012, 0.010)
                elif p == 'I1_wbo_sell' and i in sell_days:
                    r = anti_t(o[i],h[i],l[i],c[i], 0.012, 0.010)
                elif p == 'I2_wbo_buy' and i in buy_days:
                    r = pro_t(o[i],h[i],l[i],c[i], 0.012, 0.010)
                elif p == 'I3_wbo_both':
                    r = anti_t(o[i],h[i],l[i],c[i],0.012,0.010) if i in sell_days else (
                        pro_t(o[i],h[i],l[i],c[i],0.012,0.010) if i in buy_days else None)
                elif p == 'I4_highamp' and amp >= 3.0:
                    r = anti_t(o[i],h[i],l[i],c[i], 0.015, 0.012)
                if r is not None:
                    agg[p].append(r * T_RATIO)
                    last = i
        if done % 50 == 0: print('  ...%d' % done, flush=True)
    res = {}
    for p, v in agg.items():
        if not v: res[p]={'n':0}; continue
        res[p] = {'n':len(v), 'avg':round(statistics.mean(v),3),
                  'win':round(sum(1 for x in v if x>0)*100.0/len(v),1),
                  'sum':round(sum(v),1)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta':{'stocks':done,'t_ratio':T_RATIO,'cost_cycle':COST,
                       'since':'2015-01-01','caliber':'日内限价单反T/正T;信号滞后2根确认;5日冷却'},
               'strategies':res}, open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n%-16s %7s %9s %8s %9s' % ('策略','次数','单笔均%','胜率','累计%'))
    for p,s in res.items():
        print('%-16s %7d %+8.3f%% %7.1f%% %+8.1f' % (
            p,s.get('n',0),s.get('avg',0),s.get('win',0),s.get('sum',0)))
    print('\n落盘', OUT)


if __name__=='__main__':
    main()
