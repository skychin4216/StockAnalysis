# -*- coding: utf-8 -*-
"""Wave低吸挂单成交率回测（2026-11-22）—— 回测到实盘的最后一公里。

问题：回测假设"挂低价一定成交"，但实际挂单可能踏空。
本实验用**当日最低价**判断：挂单价 = 前收*(1-disc%)，只有当次日最低价 <= 挂单价才成交。
- 成交率 = 成交次数/信号次数
- 成交后的收益（vs 假设一定成交的收益）
- 踏空的机会成本（没成交但后来涨了）

另含**交易成本**：佣金0.025%*2 + 印花税0.05%(卖) + 滑点0.1% ≈ 0.3%双边。
输出：data/_stats/wave_fill_rate_bt.json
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
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT=_bs_path.ensure_path()
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from resonance.resonance_signals import _signal_points

OUT=os.path.join(ROOT,'data','_stats','wave_fill_rate_bt.json')
COST=0.3


def build(snaps):
    ind=PI.compute(snaps); c=ind['close']; n=len(c)
    if n<200: return None
    ma10=PI.sma(c,10); low=ind['low']; high=ind['high']
    sig=_signal_points(snaps)
    res=[0]*n
    for i in range(n):
        cnt=0
        for nm,(bs,ss) in sig.items():
            lb=max([b for b in bs if b<=i],default=-99)
            ls=max([s for s in ss if s<=i],default=-99)
            if lb>=i-3 and lb>ls: cnt+=1
        res[i]=cnt
    islow=[False]*n; disc=[0.0]*n
    for i in range(30,n):
        if ma10[i] is None or ma10[i-5] is None: continue
        if not (c[i]<ma10[i] and ma10[i]<ma10[i-5]): continue
        avg5=sum(c[i-4:i+1])/5
        islow[i]=True; disc[i]=(1-c[i]/avg5)*100 if avg5>0 else 0
    return {'c':c,'n':n,'low':low,'high':high,'res':res,'islow':islow,'disc':disc}


def run(A, disc, tgt, stop, hold):
    """信号日i：挂单价=收盘*(1-disc%)，次日(或当日)最低价触及才成交。"""
    c=A['c']; n=A['n']; low=A['low']; res=A['res']; islow=A['islow']; dsc=A['disc']
    signals=0; filled=0; trades=[]; missed_gain=[]
    i=60
    while i<n-hold-2:
        if not islow[i] or dsc[i]<disc or res[i]<2: i+=1; continue
        signals+=1
        limit_px=c[i]*(1-disc/100.0)
        # 检查 i+1 日最低价是否触及挂单价
        fill_day=None
        for k in (i+1,i+2):  # 挂单有效2日
            if k<n and low[k]<=limit_px:
                fill_day=k; break
        if fill_day is None:
            # 踏空：看后续10日涨幅（机会成本）
            j=min(i+10,n-1)
            missed_gain.append((c[j]/c[i]-1)*100)
            i+=1; continue
        filled+=1
        buy=limit_px
        ex=None; pnl=None
        for j in range(fill_day+1,min(fill_day+hold,n)):
            cur=(c[j]/buy-1)*100
            if cur<=-stop: ex=j; pnl=-stop; break
            if cur>=tgt: ex=j; pnl=tgt; break
        if ex is None:
            ex=min(fill_day+hold,n-1); pnl=max(-30,min(30,(c[ex]/buy-1)*100))
        trades.append(pnl); i=ex+1
    return {'signals':signals,'filled':filled,'trades':trades,'missed':missed_gain}


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=150); a=ap.parse_args()
    store=K.load_store()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=250][:a.max_codes]
    print('构建 %d 只...'%len(codes))
    arrs=[]
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        A=build(sn)
        if A: arrs.append(A)
        if (ci+1)%50==0: print(' ',ci+1)
    print('有效',len(arrs),'只\n')
    print('=== 折扣 vs 成交率 vs 净收益（固定2%止盈/10%止损/持15日）===')
    rows=[]
    for disc in [1.5,2.0,2.5,3.0,4.0,5.0,6.0]:
        sig=filled=0; trades=[]; missed=[]
        for A in arrs:
            r=run(A,disc,2.0,10,15)
            sig+=r['signals']; filled+=r['filled']; trades+=r['trades']; missed+=r['missed']
        if not trades: continue
        net=[x-COST for x in trades]
        fr=filled*100.0/sig if sig else 0
        row={'disc':disc,'signals':sig,'filled':filled,'fill_rate':round(fr,1),
             'n':len(net),'win':round(sum(1 for x in net if x>0)*100.0/len(net),1),
             'gross':round(statistics.mean(trades),2),'net':round(statistics.mean(net),2),
             'missed_gain':round(statistics.mean(missed),2) if missed else 0}
        rows.append(row)
        print('  折扣%.1f%% 信号%5d 成交%5d 成交率%5.1f%% | 毛期望%+5.2f%% 净期望%+5.2f%% 胜%.1f%% | 踏空后10日%+.2f%%'%(
            disc,sig,filled,fr,row['gross'],row['net'],row['win'],row['missed_gain']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'低吸挂单成交率(最低价触及才算成交)+0.3%成本','rows':rows},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n落盘',OUT)

if __name__=='__main__': main()
