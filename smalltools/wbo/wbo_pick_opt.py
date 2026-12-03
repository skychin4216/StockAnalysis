# -*- coding: utf-8 -*-
"""今晚选股回测优化（2026-11-27）：找能提升盈亏比的组合。

基线：WBO主战场买点（缠论3根底分型 + BB/OBV谷拐上）
优化维度：
  1) 强信号：WR<10(超卖区) 或 WR>20 常规
  2) 牛熊锚定闸：央国企锚滞涨回落/持续弱时不开仓（bull_bear_anchor.py）
  3) 振幅空间：>=2% / >=3%
  4) 趋势过滤：MA20>MA60（顺大势） / 不管
  5) 持有期：5 / 10 / 25 日
  6) 大盘环境：上证在MA20上/下
出场：持有N日收盘卖，成本0.2%
输出 data/_stats/wbo_pick_opt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics
HERE=TOOLS; TOOLS=os.path.dirname(HERE)
sys.path.insert(0,HERE); sys.path.insert(0,TOOLS)
ROOT=os.path.dirname(TOOLS)
from kline import kline_store as K 
from wave.wave_main_battle import is_buy as wbo_buy

OUT=os.path.join(ROOT,'data','_stats','wbo_pick_opt.json')
COST=0.2
POL=('P0_wbo_base','P1_strong_wr','P2_amp3','P3_ma2060','P4_bull_gate',
     'P5_strong_amp','P6_all_filters','P7_index_ma20')


def series(c,h,l,v):
    n=len(c); WR=[50.0]*n; AMP=[0.0]*n; MAOK=[False]*n
    for t in range(n):
        if t>=10:
            hh=max(h[t-9:t+1]); ll=min(l[t-9:t+1])
            WR[t]=(hh-c[t])/(hh-ll)*100 if hh>ll else 50
        if t>=20:
            amps=[(h[k]-l[k])/c[k-1]*100 for k in range(t-19,t+1) if c[k-1]>0]
            AMP[t]=statistics.median(amps) if amps else 0
        if t>=60:
            MAOK[t]=sum(c[t-19:t+1])/20 > sum(c[t-59:t+1])/60
    return WR,AMP,MAOK


def main():
    st=K.load_store()
    codes=[k for k in st if not k.startswith(('sh000','sz399','bj899'))][:250]
    # 大盘MA20
    idx=[s for s in (st.get('sh000001',{}).get('snaps') or []) if s.get('close')]
    idates={}; iup={}
    if idx:
        ic=[float(s['close']) for s in idx]
        for t in range(20,len(ic)):
            d=idx[t]['date']; idates[d]=t; iup[d]=ic[t]>sum(ic[t-19:t+1])/20
    print('回测 %d 只 2018起 × %d 策略 × 3持有期...'%(len(codes),len(POL)))
    agg={(p,hd):[] for p in POL for hd in (5,10,25)}
    done=0
    for code in codes:
        sn=[s for s in (st.get(code,{}).get('snaps') or [])
            if s.get('close') and s.get('date','')>='2018-01-01']
        if len(sn)<120: continue
        done+=1
        c=[float(s['close']) for s in sn]; h=[float(s.get('high') or c[k]) for k,s in enumerate(sn)]
        l=[float(s.get('low') or c[k]) for k,s in enumerate(sn)]
        v=[float(s.get('volume') or 0) for k,s in enumerate(sn)]
        dates=[s['date'] for s in sn]
        WR,AMP,MAOK=series(c,h,l,v)
        # 预计算 WBO 买点（每20日采一个，避免O(n^2)）
        buypts={}
        for t in range(60,len(c)-26,5):
            buypts[t]=wbo_buy(sn,t)
        for t in sorted(buypts):
            if not buypts[t]: continue
            wr,amp,maok=WR[t],AMP[t],MAOK[t]
            iu=iup.get(dates[t], True)
            for p in POL:
                ok=(p=='P0_wbo_base' or
                    (p=='P1_strong_wr' and wr>80) or
                    (p=='P2_amp3' and amp>=3) or
                    (p=='P3_ma2060' and maok) or
                    (p=='P4_bull_gate' and iu) or
                    (p=='P5_strong_amp' and wr>80 and amp>=3) or
                    (p=='P6_all_filters' and wr>80 and amp>=3 and maok and iu) or
                    (p=='P7_index_ma20' and iu and maok))
                if not ok: continue
                for hd in (5,10,25):
                    if t+hd>=len(c): continue
                    r=(c[t+hd]/c[t]-1)*100-COST
                    if abs(r)>100: continue
                    agg[(p,hd)].append(r)
        if done%50==0: print('  ...%d'%done,flush=True)
    res={}
    for (p,hd),a in agg.items():
        if not a: res['%s_h%d'%(p,hd)]={'n':0}; continue
        pos=[x for x in a if x>0]; neg=[x for x in a if x<0]
        res['%s_h%d'%(p,hd)]={'n':len(a),'avg':round(statistics.mean(a),2),
             'win':round(len(pos)*100.0/len(a),1),
             'pl':round(statistics.mean(pos)/abs(statistics.mean(neg)),2) if pos and neg else 0}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    ranked=sorted(res.items(),key=lambda x:-x[1].get('pl',0) if x[1].get('n',0)>=100 else 0)
    json.dump({'meta':{'stocks':done,'since':'2018-01-01','cost':COST},
               'strategies':res,'top_by_pl':[k for k,v in ranked[:10]]},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n%-24s %8s %9s %8s %7s'%('策略','笔数','均值%','胜率%','盈亏比'))
    for k,s in res.items():
        if s.get('n',0)>=50:
            print('%-24s %8d %+8.2f%% %7.1f%% %7.2f'%(k,s['n'],s['avg'],s['win'],s['pl']))
    print('\n落盘',OUT)

if __name__=='__main__': main()
