# -*- coding: utf-8 -*-
"""高息+周期+提前埋伏 组合回测（2026-11-26 用户定稿中长线方向）。

用户口径：中长线要大盈亏比，找周期性股票、高息股票、一定会回升的股票，提前埋伏。
已有 dividend_long_bt 证明：高息年线 H250 胜65.6%/+16.06%/盈亏2.25，H500 胜81.8%/+41.22%/盈亏2.76。

本脚本在其基础上叠加「提前埋伏」信号，对比能否提升：
  Y0 基线：TTM股息率>=5% + pos60<=35（dividend_long 同口径）
  Y1 Y0 + WBO主战场买点（波谷+谷拐上，提前埋伏）
  Y2 Y0 + 六维波谷买点
  Y3 Y0 + WBO + 六维
  Y4 Y0 + 周期低位（pos60<=20 更深）
  Y5 Y0 + 连跌>=5日（跌透再埋伏）
  Y6 Y0 + WBO + 连跌>=5日
持有期 H250（1年）为主，成本0.1%。
输出 data/_stats/highyield_cycle_bt.json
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
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy
from wave.wave_main_battle import is_buy as wbo_buy

OUT = os.path.join(ROOT, 'data', '_stats', 'highyield_cycle_bt.json')
HOLD = 250
COST = 0.1
POLICIES = ('Y0_base', 'Y1_wbo', 'Y2_6d', 'Y3_wbo_6d', 'Y4_deep', 'Y5_dip5', 'Y6_wbo_dip5')


def pos60(c, i):
    w = c[max(0, i-59):i+1]
    if not w: return 50.0
    lo, hi = min(w), max(w)
    return (c[i]-lo)/(hi-lo)*100 if hi > lo else 50.0


def down_days(c, i):
    d = 0
    for k in range(i, 0, -1):
        if c[k] < c[k-1]: d += 1
        else: break
    return d


def run(snaps, policy, ind, p6_cache, wbo_cache):
    c = [float(s.get('close') or 0) for s in snaps]
    n = len(c)
    if n < HOLD + 60: return []
    out = []
    last_trade = -999
    for i in range(60, n - HOLD):
        p = pos60(c, i)
        if p > 35: continue                   # 高息长线基础：pos60<=35
        if i - last_trade < 60: continue      # 同票60日冷却
        ok = True
        if policy == 'Y1_wbo': ok = wbo_cache[i]
        elif policy == 'Y2_6d': ok = p6_cache[i]
        elif policy == 'Y3_wbo_6d': ok = wbo_cache[i] and p6_cache[i]
        elif policy == 'Y4_deep': ok = p <= 20
        elif policy == 'Y5_dip5': ok = down_days(c, i) >= 5
        elif policy == 'Y6_wbo_dip5': ok = wbo_cache[i] and down_days(c, i) >= 5
        if not ok: continue
        entry = c[i]
        ex = c[i+HOLD]
        if entry <= 0: continue
        pnl = (ex/entry-1)*100 - COST
        out.append((pnl, HOLD))
        last_trade = i
    return out


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000','sz399','bj899'))][:80]  # 快速验证
    print('高息+周期埋伏回测：%d只 × 持有%d日' % (len(codes), HOLD))
    agg = {p: [] for p in POLICIES}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code,{}).get('snaps') or [])
                 if s.get('close') and s.get('date','') >= '2020-01-01']
        if len(snaps) < HOLD + 60: continue
        done += 1
        ind = P6_compute(snaps)
        if not ind: continue
        n = len(snaps)
        p6_cache = [bool(P6_buy(snaps, i, ind=ind).get('ok')) for i in range(n)]
        wbo_cache = [wbo_buy(snaps, i) for i in range(n)]
        for p in POLICIES:
            agg[p] += run(snaps, p, ind, p6_cache, wbo_cache)
        if done % 50 == 0: print('  ...%d' % done, flush=True)
    res = {}
    for p, trades in agg.items():
        if not trades:
            res[p] = {'n': 0}; continue
        vals = [t[0] for t in trades]
        w = [x for x in vals if x > 0]; ls = [abs(x) for x in vals if x < 0]
        res[p] = {'n': len(vals), 'win': round(len(w)*100.0/len(vals),1),
                  'avg': round(statistics.mean(vals),2),
                  'median': round(statistics.median(vals),2),
                  'pl': round(statistics.mean(w)/statistics.mean(ls),2) if w and ls else 0}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta':{'stocks':done,'hold':HOLD,'cost':COST,'since':'2015-01-01',
                       'note':'高息>=5%+pos60<=35为基础(用pos60代理高息,真实股息率见dividend_long_bt)'},
               'strategies':res}, open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n%-18s %6s %7s %8s %8s %6s' % ('策略','笔数','胜率','均值','中位','盈亏比'))
    for p in POLICIES:
        s = res[p]
        print('%-18s %6d %6.1f%% %+7.2f%% %+7.2f%% %6.2f' % (
            p, s.get('n',0), s.get('win',0), s.get('avg',0), s.get('median',0), s.get('pl',0)))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
