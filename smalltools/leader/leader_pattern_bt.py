# -*- coding: utf-8 -*-
"""妖股分型选股回测（2026-11-26 用户任务2）。

基于 yao_features.json 的发现：
- 趋势型：坑反弹>55% + MA5>MA20 + 振幅>4% → 用 WBO 波谷追
- 反包型：量比<0.8缩量 + 坑反弹15~40% + WR中高 → 缩量拐头低吸

全池回测（754只，2018起），对比：
  Y0 基线（任意日买持有5日）
  Y1 趋势型信号（坑反弹>55% + MA5>MA20 + 振幅>4%）
  Y2 反包型信号（量比<0.8 + 坑反弹15~40% + WR>40）
  Y3 趋势型 + WBO买点
  Y4 反包型 + 缩量拐头(BB/OBV谷拐上)
  Y5 两型合并
出场：持有5日收盘卖（现实口径），成本0.2%
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics
# 2026-12-03：从 yao/ 归并到 leader/，HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = TOOLS
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
ROOT = _ROOT
from kline import kline_store as K 
from wave.wave_main_battle import is_buy as wbo_buy

OUT = os.path.join(ROOT, 'data', '_stats', 'yao_pattern_bt.json')
POL = ('Y0_base','Y1_trend','Y2_rebound','Y3_trend_wbo','Y4_rebound_turn','Y5_both')
COST = 0.2


def wr10(h,l,c,i,n=10):
    if i<n: return 50
    hh=max(h[i-n+1:i+1]); ll=min(l[i-n+1:i+1])
    return (hh-c[i])/(hh-ll)*100 if hh>ll else 50


def signals(sn, i):
    """返回 (trend, rebound)。"""
    c=[float(s['close']) for s in sn]; h=[float(s.get('high') or c[k]) for k,s in enumerate(sn)]
    l=[float(s.get('low') or c[k]) for k,s in enumerate(sn)]
    v=[float(s.get('volume') or 0) for k,s in enumerate(sn)]
    if i<60: return False, False
    low20=min(l[i-20:i]); pit=(c[i]/low20-1)*100 if low20>0 else 0
    ma5=sum(c[i-5:i])/5; ma20=sum(c[i-20:i])/20
    amps=[(h[k]-l[k])/c[k-1]*100 for k in range(i-5,i) if c[k-1]>0]
    amp=statistics.median(amps) if amps else 0
    v5=sum(v[i-5:i])/5; v20=sum(v[i-20:i])/20
    vr=v5/v20 if v20>0 else 1
    wr=wr10(h,l,c,i)
    trend = pit>55 and ma5>ma20 and amp>4
    rebound = vr<0.8 and 15<=pit<=40 and wr>40
    return trend, rebound


def main():
    st=K.load_store()
    codes=[k for k in st if not k.startswith(('sh000','sz399','bj899'))][:400]
    agg={p:[] for p in POL}; done=0
    for code in codes:
        sn=[s for s in (st.get(code,{}).get('snaps') or []) if s.get('close') and s.get('date','')>='2018-01-01']
        if len(sn)<80: continue
        done+=1
        c=[float(s['close']) for s in sn]
        # 预计算每日信号
        sigs={}
        for i in range(60,len(sn)-6):
            sigs[i]=signals(sn,i)
        last=-999
        for i in range(60,len(sn)-6):
            if i-last<10: continue
            trend,rebound=sigs[i]
            wbo=wbo_buy(sn,i) if i in sigs else False
            ok={'Y0_base':True,'Y1_trend':trend,'Y2_rebound':rebound,
                'Y3_trend_wbo':trend and wbo,'Y4_rebound_turn':rebound and wbo,
                'Y5_both':(trend and wbo) or (rebound and wbo)}
            for p in POL:
                if not ok[p]: continue
                # 持有5日收盘
                if i+5>=len(c): continue
                ret=(c[i+5]/c[i]-1)*100-COST
                if abs(ret) > 100:   # 剔除复权/脏数据极端值
                    last=i; continue
                agg[p].append(ret)
                last=i
        if done%100==0: print('  ...%d'%done,flush=True)
    res={}
    for p,v in agg.items():
        res[p]={'n':len(v),'avg':round(statistics.mean(v),2) if v else 0,
                'win':round(sum(1 for x in v if x>0)*100.0/len(v),1) if v else 0,
                'max':round(max(v),1) if v else 0}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'meta':{'stocks':done,'hold':5,'cost':COST,'since':'2018-01-01'},
               'strategies':res},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n%-16s %7s %8s %8s %8s'%('策略','笔数','均值%','胜率%','最大%'))
    for p,s in res.items(): print('%-16s %7d %+7.2f%% %7.1f%% %+7.1f%%'%(p,s['n'],s['avg'],s['win'],s['max']))
    print('\n落盘',OUT)

if __name__=='__main__': main()
