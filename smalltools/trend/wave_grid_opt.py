# -*- coding: utf-8 -*-
"""Wave闭环参数网格搜索（2026-11-22 v2 向量化）—— 目标：最大化闭环胜率。

v2 优化：所有指标/信号一次性预计算成数组，网格搜索纯数组运算（快100倍）。
搜索：低吸折扣×共振阈值×持有周期×卖点模式×止盈×止损。
输出：data/_stats/wave_grid_opt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse,json,os,sys,statistics,itertools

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

OUT=os.path.join(ROOT,'data','_stats','wave_grid_opt.json')


def build_arrays(snaps):
    """一次性算好所有需要的数组。"""
    ind=PI.compute(snaps)
    c=ind['close']; v=ind['volume']; n=len(c)
    if n<120: return None
    ma10=PI.sma(c,10)
    sig=_signal_points(snaps)
    # 共振买点数数组
    res=[0]*n
    for i in range(n):
        cnt=0
        for nm,(bs,ss) in sig.items():
            lb=max([b for b in bs if b<=i],default=-99)
            ls=max([s for s in ss if s<=i],default=-99)
            if lb>=i-3 and lb>ls: cnt+=1
        res[i]=cnt
    # wave低点标记 + 折价幅度
    low=[False]*n; disc=[0.0]*n
    for i in range(30,n):
        if ma10[i] is None or ma10[i-5] is None: continue
        if not (c[i]<ma10[i] and ma10[i]<ma10[i-5]): continue
        avg5=sum(c[i-4:i+1])/5
        d=(1-c[i]/avg5)*100 if avg5>0 else 0
        low[i]=True; disc[i]=d
    # 严格卖点数组（用ind算，不重复compute）
    strict=[False]*n
    pb=ind['percent_b']; Kd=ind['K']; Dd=ind['D']; rsi=ind['rsi14']; vr=ind['vol_ratio']
    for i in range(60,n):
        score=0; stall=False
        if v[i]>v[i-1]>v[i-2] and (i+1>=n or v[i]>v[i+1]): score+=1
        if pb[i] and pb[i-1] and pb[i]>=70 and pb[i]<pb[i-1]: score+=2
        if Kd[i] and Dd[i] and Kd[i-1] and Dd[i-1] and Kd[i]<Dd[i] and Kd[i-1]>=Dd[i-1] and Kd[i]>60: score+=2
        if rsi[i] and rsi[i]>=70 and rsi[i-1] and rsi[i]<rsi[i-1]: score+=1
        if vr[i] and vr[i]>=2 and (c[i]/c[i-1]-1)*100<1.5: stall=True; score+=2
        if score>=4 or (stall and pb[i] and pb[i]>70): strict[i]=True
    return {'c':c,'n':n,'res':res,'low':low,'disc':disc,'strict':strict}


def run_one(A,disc_th,res_th,hold,sell_mode,target,stop):
    c=A['c']; n=A['n']; res=A['res']; low=A['low']; dsc=A['disc']; strict=A['strict']
    trades=[]; i=60
    while i<n-hold-1:
        if not low[i] or dsc[i]<disc_th: i+=1; continue
        if res[i]<res_th: i+=1; continue
        buy=c[i]*(1-disc_th/100.0)
        if buy<=0: i+=1; continue
        sell_i=None; pnl=None
        hi=min(i+hold,n-1)
        for j in range(i+1,hi+1):
            cur=(c[j]/buy-1)*100
            if cur<=-stop: sell_i=j; pnl=-stop; break
            if sell_mode=='target' and cur>=target: sell_i=j; pnl=cur; break
            if sell_mode=='strict' and strict[j]: sell_i=j; pnl=cur; break
        if sell_i is None:
            sell_i=hi; pnl=max(-20,min(20,(c[sell_i]/buy-1)*100))
        trades.append(pnl); i=sell_i+1
    if not trades: return (0,0,0)
    return (len(trades), round(sum(1 for x in trades if x>0)*100.0/len(trades),1), round(statistics.mean(trades),2))


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=300)
    ap.add_argument('--min-n',type=int,default=50); ap.add_argument('--skip',type=int,default=0); a=ap.parse_args()
    store=K.load_store()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=250][a.skip:a.skip+a.max_codes]
    print('构建数组 %d 只...'%len(codes))
    arrs=[]
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        A=build_arrays(sn)
        if A: arrs.append(A)
        if (ci+1)%100==0: print(' ',ci+1,'/',len(codes))
    print('有效',len(arrs),'只，开始网格...')
    grid=list(itertools.product([2.5,2.8,3.0,3.2,3.5,4.0,4.5],[2,3],[5,10],
                                ['target'],[0.8,1.0,1.2,1.5,2.0],[5,8,10]))
    results=[]
    for gi,(disc,res,hold,sell,target,stop) in enumerate(grid):
        tot=0; wins=0.0; pnls=[]
        for A in arrs:
            n,wr,avg=run_one(A,disc,res,hold,sell,target,stop)
            if n>0: tot+=n; wins+=wr*n/100.0; pnls.append(avg)
        if tot<a.min_n: continue
        results.append({'disc':disc,'res':res,'hold':hold,'sell':sell,'target':target,'stop':stop,
                        'n':tot,'win':round(wins/tot*100,1),'avg':round(statistics.mean(pnls),2)})
        if (gi+1)%200==0: print('  %d/%d 最优%.1f%%'%(gi+1,len(grid),max(r['win'] for r in results)))
    results.sort(key=lambda x:(-x['win'],-x['avg']))
    print('\n=== 胜率Top20 ===')
    for r in results[:20]:
        print('  胜%.1f%% 均%+.2f%% n%-6d disc%.1f res%d hold%d %s tgt%.1f stop%d'%(
            r['win'],r['avg'],r['n'],r['disc'],r['res'],r['hold'],r['sell'],r['target'],r['stop']))
    print('\n=== 收益Top10 ===')
    for r in sorted(results,key=lambda x:-x['avg'])[:10]:
        print('  均%+.2f%% 胜%.1f%% n%-6d disc%.1f res%d hold%d %s tgt%.1f stop%d'%(
            r['avg'],r['win'],r['n'],r['disc'],r['res'],r['hold'],r['sell'],r['target'],r['stop']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'wave闭环网格v2','top':results[:300]},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT,len(results),'组')

if __name__=='__main__': main()
