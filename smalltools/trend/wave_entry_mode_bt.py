# -*- coding: utf-8 -*-
"""Wave买入方式对比（2026-11-22）—— 解决低吸"逆向选择"。

问题：死挂低价→成交率低+只成交烂票；需对比其他入场方式。
三种方式（均含0.3%成本，均要求买得到即计入）：
A 死挂低价(disc%)：次日/三日最低价触及才买（现状，已知逆向选择）
B 当日跌破即市价：信号日次日开盘若低于信号日收盘(即走弱)就市价买入 → 捕捉企稳
C 右侧确认：次日收盘 > 次日开盘(阳线) 且 收盘创3日新高 → 追突破
D 均线回归：次日最低触及MA10附近(不深跌)就买

评估：成交率、净期望、胜率、盈亏比（固定2%止盈/10%止损/15日；和ATR止盈两套）
输出：data/_stats/wave_entry_mode_bt.json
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

OUT=os.path.join(ROOT,'data','_stats','wave_entry_mode_bt.json')
COST=0.3


def build(snaps):
    ind=PI.compute(snaps); c=ind['close']; n=len(c)
    if n<200: return None
    ma10=PI.sma(c,10)
    sig=_signal_points(snaps)
    res=[0]*n
    for i in range(n):
        cnt=0
        for nm,(bs,ss) in sig.items():
            lb=max([b for b in bs if b<=i],default=-99)
            ls=max([s for s in ss if s<=i],default=-99)
            if lb>=i-3 and lb>ls: cnt+=1
        res[i]=cnt
    islow=[False]*n
    for i in range(30,n):
        if ma10[i] is None or ma10[i-5] is None: continue
        if c[i]<ma10[i] and ma10[i]<ma10[i-5]: islow[i]=True
    return {'c':c,'n':n,'low':ind['low'],'high':ind['high'],'open':ind['open'],
            'ma10':ma10,'res':res,'islow':islow}


def exit_pnl(A, buy_idx, buy_px, tgt, stop, hold):
    c=A['c']; n=A['n']
    for j in range(buy_idx+1,min(buy_idx+hold,n)):
        cur=(c[j]/buy_px-1)*100
        if cur<=-stop: return -stop,(j-buy_idx)
        if cur>=tgt: return tgt,(j-buy_idx)
    ex=min(buy_idx+hold,n-1)
    return max(-30,min(30,(c[ex]/buy_px-1)*100)),(ex-buy_idx)


def run(A, mode, disc, tgt, stop, hold):
    c=A['c']; n=A['n']; low=A['low']; high=A['high']; op=A['open']; ma10=A['ma10']
    res=A['res']; islow=A['islow']
    sig_n=0; fill_n=0; trades=[]
    i=60
    while i<n-hold-2:
        if not islow[i] or res[i]<2: i+=1; continue
        sig_n+=1
        fill_idx=None; buy_px=None
        if mode=='A':   # 死挂低价
            limit_px=c[i]*(1-disc/100.0)
            for k in (i+1,i+2):
                if k<n and low[k]<=limit_px: fill_idx=k; buy_px=limit_px; break
        elif mode=='B':  # 次日走弱即市价
            if op[i+1]<c[i]: fill_idx=i+1; buy_px=min(op[i+1],c[i+1])
        elif mode=='C':  # 右侧阳线+3日新高
            if c[i+1]>op[i+1] and c[i+1]>max(c[i-2:i+1]): fill_idx=i+1; buy_px=c[i+1]
        elif mode=='D':  # 触及MA10附近即买
            if ma10[i] and low[i+1]<=ma10[i]*1.01: 
                fill_idx=i+1; buy_px=min(ma10[i]*1.01,c[i+1])
        if fill_idx is None: i+=1; continue
        fill_n+=1
        pnl,days=exit_pnl(A,fill_idx,buy_px,tgt,stop,hold)
        trades.append(pnl-COST)
        i=fill_idx+days+1
    return sig_n,fill_n,trades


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
    print('=== 入场方式对比（净期望已扣0.3%）===')
    rows=[]
    for mode,label in [('A','死挂低价3%'),('B','次日走弱市价'),('C','右侧阳线新高'),('D','触及MA10买')]:
        for tgt,stop,hold in [(2.0,10,15),(4.0,10,20)]:
            sig=f=0; tr=[]
            for A in arrs:
                s,fn,t=run(A,mode,3.0,tgt,stop,hold)
                sig+=s; f+=fn; tr+=t
            if not tr: continue
            wins=[x for x in tr if x>0]; loss=[abs(x) for x in tr if x<0]
            row={'mode':label,'tgt':tgt,'hold':hold,'signals':sig,'filled':f,
                 'fill_rate':round(f*100.0/sig,1) if sig else 0,'n':len(tr),
                 'win':round(len(wins)*100.0/len(tr),1),'net':round(statistics.mean(tr),2),
                 'pl':round(statistics.mean(wins)/statistics.mean(loss),2) if wins and loss else 0}
            rows.append(row)
            print('  %-12s 止盈%.0f%% 成交率%5.1f%% n%-5d 胜%5.1f%% 净期望%+6.2f%% 盈亏比%.2f'%(
                label,tgt,row['fill_rate'],row['n'],row['win'],row['net'],row['pl']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'入场方式对比(含0.3%成本)','rows':rows},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n落盘',OUT)

if __name__=='__main__': main()
