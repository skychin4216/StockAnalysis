# -*- coding: utf-8 -*-
"""暴跌熔断清仓 + ABC浪识别回测（2026-11-20 用户需求）。

用户痛点：7月暴跌现在是「减仓0.5+不加仓」导致大亏，应该在暴跌启动时**立刻清仓**，
等买点信号（站上MA5+共振）再买入。本脚本验证三套规则在2026年7月（科创50-29.7%）的效果：

R1 现状：全程持有（仓位0.5，无熔断）
R2 大阴线熔断：科创50/创业板 单日<=-3% 或 3日累计<=-6% → 次日清仓；恢复=站上MA5+买共振>=3
R3 严格熔断：单日<=-2.5% → 清仓；恢复=站上MA20+连2日阳线

模拟：每天一个"满仓组合"(等权买全池共振>=3的票)，按各规则的仓位系数(0/0.3/0.5/1.0)计算组合日收益。
输出：data/_stats/crash_circuit_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse,json,os,sys,statistics
HERE=TOOLS
TOOLS=os.path.dirname(HERE)
sys.path.insert(0,HERE); ROOT=os.path.dirname(TOOLS); sys.path.insert(0,TOOLS); sys.path.insert(0,ROOT)
from kline import kline_store as K 
from resonance import resonance_signals as S 

OUT=os.path.join(ROOT,'data','_stats','crash_circuit_bt.json')
START='2026-06-15'; END='2026-08-10'

def buy_res(sig,i,win=3):
    cnt=0
    for nm,(bs,ss) in sig.items():
        lb=max([b for b in bs if b<=i],default=-99); ls=max([s for s in ss if s<=i],default=-99)
        if lb>=i-win and lb>ls: cnt+=1
    return cnt

def max_dd(nav):
    peak=nav[0]; dd=0
    for v in nav:
        peak=max(peak,v); dd=min(dd,(v/peak-1)*100)
    return dd

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=200)
    a=ap.parse_args()
    store=K.load_store()
    # 指数日收益 + 熔断状态
    idx={}
    for code in ['sh000688','sz399006','sh000001']:
        snaps=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        idx[code]={s['date']:s for s in snaps}
    dates=sorted(set(idx['sh000688']) & set(idx['sz399006']))
    dates=[d for d in dates if START<=d<=END]
    kc=[idx['sh000688'][d]['close'] for d in dates]
    cy=[idx['sz399006'][d]['close'] for d in dates]
    # 每天全池共振票的等权收益（代理组合）
    codes=[c for c in store if len(store[c].get('snaps') or [])>=80][:a.max_codes]
    day_ret={d:[] for d in dates}
    for ci,code in enumerate(codes):
        full=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        if len(full)<85: continue
        sig=S._signal_points(full); n=len(full)
        for i in range(70,n-1):
            d=full[i]['date']
            if d not in day_ret: continue
            if buy_res(sig,i)<3: continue
            r=(full[i+1]['close']/full[i]['close']-1)*100
            day_ret[d].append(r)
        if (ci+1)%100==0: print('  ',ci+1,'/',len(codes))
    # 组合日收益 = 当日共振票平均（无共振=0）
    pret=[statistics.mean(day_ret[d]) if day_ret[d] else 0.0 for d in dates]
    # 三规则
    results={}
    for rule in ['R1_现状持有','R2_大阴线熔断清仓','R3_严格熔断清仓']:
        pos=1.0 if rule.startswith('R1') else 0.0
        halted=False; nav=1.0; navs=[]
        for i,d in enumerate(dates):
            if rule.startswith('R2') or rule.startswith('R3'):
                chg_kc=(kc[i]/kc[i-1]-1)*100 if i>0 else 0
                chg_cy=(cy[i]/cy[i-1]-1)*100 if i>0 else 0
                d3k=(kc[i]/kc[i-3]-1)*100 if i>=3 else 0
                d3c=(cy[i]/cy[i-3]-1)*100 if i>=3 else 0
                if rule.startswith('R2'):
                    crash = chg_kc<=-3 or chg_cy<=-3 or d3k<=-6 or d3c<=-6
                    # 恢复：科创50站上MA5 且 有共振买点信号
                    ma5=sum(kc[max(0,i-4):i+1])/len(kc[max(0,i-4):i+1])
                    recover = kc[i]>ma5 and len(day_ret[d])>0
                else:
                    crash = chg_kc<=-2.5 or chg_cy<=-2.5
                    ma20=sum(kc[max(0,i-19):i+1])/len(kc[max(0,i-19):i+1])
                    recover = kc[i]>ma20 and i>0 and kc[i]>kc[i-1] and kc[i-1]>kc[i-2]
                if crash:
                    pos=0.0; halted=True
                elif halted and recover:
                    pos=0.5; halted=False
            nav*= (1+pret[i]/100*pos)
            navs.append(nav)
        results[rule]={'nav':round(nav,4),'ret_pct':round((nav-1)*100,2),'max_dd':round(max_dd(navs),2)}
        print(rule,'收益 %+.1f%% 最大回撤 %.1f%%'%(results[rule]['ret_pct'],results[rule]['max_dd']))
    doc={'note':'暴跌熔断清仓回测2026/6/15-8/10; 组合=全池共振>=3等权; R2大阴线(-3%/3日-6%)清仓+站上MA5恢复; R3更严',
         'dates':[dates[0],dates[-1]],'results':results}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    with open(OUT,'w',encoding='utf-8') as f: json.dump(doc,f,ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
