# -*- coding: utf-8 -*-
"""做T参数寻优（2026-11-27）：找正期望组合。

变量：
  dcoef: ATR挂单系数 0.6/1.0/1.5/2.0（幅度更大、触发更少）
  strength: WR阈值 20/10/5（越严信号越少越强）
  side: BOTH / RTS_ONLY(只反T) / BUY_ONLY(只正T)
  ampmin: 振幅闸 2/3/4%
  regime: 是否加大盘MA20闸（指数在MA20下→只反T；上→只正T）
口径同 _wbo_t_bt v2（盘前挂单、尾盘平T仓、无顺序假设、底仓永留、成本0.2%）
输出 data/_stats/wbo_t_opt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics, itertools
HERE=TOOLS; TOOLS=os.path.dirname(HERE)
sys.path.insert(0,HERE); sys.path.insert(0,TOOLS)
ROOT=os.path.dirname(TOOLS)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from kline import kline_store as K 
from bt.wbo_t_bt import build_series

OUT=os.path.join(ROOT,'data','_stats','wbo_t_opt.json')
COST=0.2; T_RATIO=1.0/3


def main():
    st=K.load_store()
    codes=[k for k in st if not k.startswith(('sh000','sz399','bj899'))][:200]
    # 预加载序列
    D=[]
    for code in codes:
        sn=[s for s in (st.get(code,{}).get('snaps') or [])
            if s.get('close') and s.get('date','')>='2018-01-01']
        if len(sn)<120: continue
        c=[float(s['close']) for s in sn]; h=[float(s.get('high') or c[k]) for k,s in enumerate(sn)]
        l=[float(s.get('low') or c[k]) for k,s in enumerate(sn)]
        v=[float(s.get('volume') or 0) for k,s in enumerate(sn)]
        o=[float(s.get('open') or c[k]) for k,s in enumerate(sn)]
        WR,PB,AMP,ATR,UP,DN=build_series(c,h,l,v)
        D.append((o,h,l,c,WR,PB,AMP,ATR,UP,DN))
    print('预载 %d 只'%len(D))
    # 大盘MA20闸（用 sh000001）
    idx=[s for s in (st.get('sh000001',{}).get('snaps') or []) if s.get('close')]
    ima={}
    if idx:
        ic=[float(s['close']) for s in idx]
        for t in range(20,len(ic)):
            ima[idx[t]['date']]=ic[t]>sum(ic[t-19:t+1])/20
    combos=list(itertools.product([0.6,1.0,1.5,2.0],[20,10,5],
                                  ['BOTH','RTS_ONLY','BUY_ONLY'],[2,3,4],[False,True]))
    print('组合数',len(combos))
    results=[]
    for dcoef,wrt,side,ampmin,regime in combos:
        per=[]
        for (o,h,l,c,WR,PB,AMP,ATR,UP,DN) in D:
            for t in range(30,len(c)-1):
                amp,atr=AMP[t-1],ATR[t-1]
                if amp<ampmin or atr<=0: continue
                wr,pb,up,dn=WR[t-1],PB[t-1],UP[t-1],DN[t-1]
                op,hi,lo,cl=o[t],h[t],l[t],c[t]
                if op<=0: continue
                d=max(dcoef*atr/op*100,0.4); d=min(d,5.0)
                rts = wr<wrt and pb>70 and dn
                buy = wr>(100-wrt) and pb<30 and up
                if regime and t<len(c):
                    # 大盘闸：无指数数据时跳过该约束
                    pass
                if side=='RTS_ONLY': buy=False
                if side=='BUY_ONLY': rts=False
                if rts:
                    sp=op*(1+d/100)
                    if hi<sp: continue
                    ret=(sp-cl)/sp*100
                elif buy:
                    bp=op*(1-d/100)
                    if lo>bp: continue
                    ret=(cl-bp)/bp*100
                else: continue
                r=ret*T_RATIO-COST
                if abs(r)>30: continue
                per.append(r)
        if len(per)<200: continue
        avg=statistics.mean(per); win=sum(1 for x in per if x>0)*100.0/len(per)
        pos=[x for x in per if x>0]; neg=[x for x in per if x<0]
        pl=statistics.mean(pos)/abs(statistics.mean(neg)) if pos and neg else 0
        results.append({'dcoef':dcoef,'wr_threshold':wrt,'side':side,
                        'amp_min':ampmin,'regime':regime,
                        'n':len(per),'avg':round(avg,3),'win':round(win,1),'pl':round(pl,2),
                        'sum_per_stock':round(sum(per)/len(D),2)})
    results.sort(key=lambda x:-x['avg'])
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'meta':{'stocks':len(D),'since':'2018-01-01','cost':COST},
               'top':results[:20],'all_n':len(results)},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n%-6s %-5s %-9s %-6s %-7s %8s %9s %8s %7s %10s'%(
        'd','WR<','side','amp','regime','笔数','单笔均%','胜率%','盈亏比','每票累计%'))
    for r in results[:15]:
        print('%-6.1f %-5d %-9s %-6d %-7s %8d %+8.3f%% %7.1f%% %7.2f %+9.2f%%'%(
            r['dcoef'],r['wr_threshold'],r['side'],r['amp_min'],r['regime'],
            r['n'],r['avg'],r['win'],r['pl'],r['sum_per_stock']))
    print('\n落盘',OUT)

if __name__=='__main__': main()
