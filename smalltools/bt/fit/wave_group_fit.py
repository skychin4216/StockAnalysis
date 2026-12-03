# -*- coding: utf-8 -*-
"""Wave分组参数拟合（2026-11-22）—— 每个走势组/板块组拟合专属最佳参数。

用户洞察：不同主力的低吸折扣/止盈不同，应分组拟合而非全局一套。
流程：按走势类型分组 → 每组网格搜索(折扣×止盈×止损×持有×共振) → 保存最优 → 报胜率
输出：data/params/wave_profiles/{style,sector}/*.json
"""
from __future__ import print_function
import argparse,json,statistics,itertools,collections
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from resonance.resonance_signals import _signal_points
from wave import wave_group_profile as GP 


def build(snaps, since='2015-01-01'):
    # 2015后开始（2008-2014前复权跳变严重，会污染统计）
    if since:
        snaps=[s for s in snaps if s.get('date','')>=since]
    ind=PI.compute(snaps); c=ind['close']; n=len(c)
    if n<200: return None
    ma10=PI.sma(c,10); v=ind['volume']
    sig=_signal_points(snaps)
    res=[0]*n
    for i in range(n):
        cnt=0
        for nm,(bs,ss) in sig.items():
            lb=max([b for b in bs if b<=i],default=-99)
            ls=max([s for s in ss if s<=i],default=-99)
            if lb>=i-3 and lb>ls: cnt+=1
        res[i]=cnt
    low=[False]*n; disc=[0.0]*n
    for i in range(30,n):
        if ma10[i] is None or ma10[i-5] is None: continue
        if not (c[i]<ma10[i] and ma10[i]<ma10[i-5]): continue
        avg5=sum(c[i-4:i+1])/5
        low[i]=True; disc[i]=(1-c[i]/avg5)*100 if avg5>0 else 0
    return {'c':c,'n':n,'res':res,'low':low,'disc':disc}


def grid(arrs):
    """对一组票网格搜索最优（最大化胜率，n>=阈值）。"""
    best=None
    for disc,tgt,stop,hold,rmin in itertools.product(
            [2.0,2.5,3.0,3.5,4.0,4.5,5.0,6.0],[0.6,0.8,1.0,1.2,1.5,2.0,3.0],
            [5,8,10],[5,10,15],[2,3]):
        trades=[]
        for A in arrs:
            c=A['c']; n=A['n']
            i=60
            while i<n-hold-1:
                if not A['low'][i] or A['disc'][i]<disc or A['res'][i]<rmin: i+=1; continue
                buy=c[i]*(1-disc/100.0)
                if buy<=0: i+=1; continue
                sell_i=None; pnl=None
                for j in range(i+1,min(i+hold,n)):
                    cur=(c[j]/buy-1)*100
                    if cur<=-stop: sell_i=j; pnl=-stop; break
                    if cur>=tgt: sell_i=j; pnl=cur; break
                if sell_i is None:
                    sell_i=min(i+hold,n-1); pnl=max(-20,min(20,(c[sell_i]/buy-1)*100))
                trades.append(max(-20,min(20,pnl))); i=sell_i+1
        if len(trades)<60: continue
        wr=sum(1 for x in trades if x>0)*100.0/len(trades)
        avg=statistics.mean(trades)
        if best is None or (wr,avg)>best[:2]:
            best=(wr,avg,{'wave_disc_pct':disc,'wave_take_profit_pct':tgt,'wave_stop_pct':stop,
                          'wave_hold_max':hold,'wave_res_min':rmin},len(trades))
    return best


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=300); a=ap.parse_args()
    store=K.load_store(); codes=[c for c in store if len(store[c].get('snaps') or [])>=250][:a.max_codes]
    print('分组+构数组 %d 只...'%len(codes))
    by_style=collections.defaultdict(list)
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        A=build(sn)
        if not A: continue
        st=GP.classify_style(sn)
        by_style[st].append(A)
        if (ci+1)%100==0: print(' ',ci+1)
    print('\n=== 各走势组拟合 ===')
    for st,arrs in by_style.items():
        if len(arrs)<5: continue
        r=grid(arrs)
        if not r: continue
        wr,avg,params,n=r
        prof={'name':'走势-'+st,'style':st,'n':len(arrs),'win':round(wr,1),'avg':round(avg,2),
              'signals':n,'params':params,'updated':'2026-11-22'}
        GP.save_group('style',st,prof)
        print('  %-10s %d只 胜%.1f%% 期望%+.2f%% | disc%.1f tgt%.1f stop%d hold%d res%d'%(
            st,len(arrs),wr,avg,params['wave_disc_pct'],params['wave_take_profit_pct'],
            params['wave_stop_pct'],params['wave_hold_max'],params['wave_res_min']))
    # 全局对照
    allarrs=[A for arrs in by_style.values() for A in arrs]
    r=grid(allarrs)
    if r:
        wr,avg,params,n=r
        print('\n  全局对照: 胜%.1f%% 期望%+.2f%% | %s'%(wr,avg,params))
    print('\n落盘 data/params/wave_profiles/')


if __name__=='__main__': main()
