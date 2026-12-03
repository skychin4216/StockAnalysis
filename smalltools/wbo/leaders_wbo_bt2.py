# -*- coding: utf-8 -*-
"""龙头WBO回测 v2：现实口径（收盘卖 vs 最高价理论上限）2026-11-26。

v1 用 D+1~D+5 最高价 → 95~100%胜率是理论上限（假设卖在最高点），不能当策略结论。
v2 对照三种出场：
  close5: 持有5日收盘卖（可实现）
  tp5: 5日内触及+5%止盈即卖（限价单可实现，未触及则收盘卖）
  high5: 5日内最高价（理论上限，仅参考）
成本单边0.1%（双边0.2%）。
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics
HERE = TOOLS; TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE); sys.path.insert(0, TOOLS)
ROOT = os.path.dirname(TOOLS)
from kline import kline_store as K 
from wave.wave_main_battle import is_buy as wbo_buy
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy

OUT = os.path.join(ROOT, 'data', '_stats', 'leaders_wbo_bt2.json')
LEADERS = {'sh600127':'金健米业','sz002821':'凯莱英','sz002900':'哈三联',
           'sz002242':'九阳股份','sh600103':'青山纸业','sz300024':'机器人',
           'sz002579':'中京电子','sz000593':'德龙汇能'}
POL = ('L0_limitup','L1_wbo','L3_wbo_6d','L5_rebound_wbo')
COST = 0.2


def limitup(c,i): return i>=1 and c[i-1]>0 and (c[i]/c[i-1]-1)*100>=9.5

def main():
    st=K.load_store(); agg={p:{e:[] for e in ('close5','tp5','high5')} for p in POL}
    for code,name in LEADERS.items():
        sn=[s for s in (st.get(code,{}).get('snaps') or []) if s.get('close')]
        if len(sn)<80: continue
        c=[float(s['close']) for s in sn]; hi=[float(s.get('high') or c[k]) for k,s in enumerate(sn)]
        lo=[float(s.get('low') or c[k]) for k,s in enumerate(sn)]
        ind=P6_compute(sn); c6={i:bool(P6_buy(sn,i,ind=ind).get('ok')) for i in range(len(sn))} if ind else {}
        for i in range(30,len(c)-6):
            if not limitup(c,i): continue
            wbo=any(wbo_buy(sn,k) for k in range(max(0,i-2),i+1))
            six=any(c6.get(k,False) for k in range(max(0,i-2),i+1))
            rebound=sum(1 for k in range(i-5,i) if c[k]<c[k-1])>=2 and c[i]>sum(c[i-4:i+1])/5
            ok={'L0_limitup':True,'L1_wbo':wbo,'L3_wbo_6d':wbo and six,'L5_rebound_wbo':rebound and wbo}
            entry=c[i]
            for p in POL:
                if not ok[p]: continue
                close5=c[i+5]; high5=max(hi[i+1:i+6]); tp=entry*1.05
                hit=next((k for k in range(1,6) if hi[i+k]>=tp),None)
                tp5=tp if hit else close5
                for e,px in [('close5',close5),('tp5',tp5),('high5',high5)]:
                    agg[p][e].append((px/entry-1)*100-COST)
    res={}
    for p in POL:
        res[p]={}
        for e in ('close5','tp5','high5'):
            v=agg[p][e]
            res[p][e]={'n':len(v),'avg':round(statistics.mean(v),2) if v else 0,
                       'win':round(sum(1 for x in v if x>0)*100.0/len(v),1) if v else 0}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'meta':{'cost_cycle':COST,'caliber':'涨停收盘买,close5=持有5日收盘/tp5=+5%止盈/high5=理论上限'},
               'strategies':res},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('%-16s %-8s %6s %8s %8s'%('策略','出场','笔数','均值%','胜率%'))
    for p in POL:
        for e in ('close5','tp5','high5'):
            s=res[p][e]; print('%-16s %-8s %6d %+7.2f%% %7.1f%%'%(p,e,s['n'],s['avg'],s['win']))
    print('\n落盘',OUT)

if __name__=='__main__': main()
