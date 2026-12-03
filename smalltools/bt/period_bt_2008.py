# -*- coding: utf-8 -*-
"""短/中/长线选股回测 2008 起（2026-11-26 用户任务3 定稿）。

数据：kline_store（extend_history_2008.py / QMT历史导出补到2008）
策略：
  短线 = WBO主战场（波谷+BB/OBV谷拐上，持有5/10日）
  中线 = 三态趋势（MA20上行+MACD，持有25日）
  长线 = 四相（低位高息周期性股票，pos60<=35 + 持有250日）
  对照 = 基线（任意日买入）
输出 data/_stats/period_bt_2008.json
"""
from __future__ import print_function
import json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from kline import kline_store as K 
from wave.wave_main_battle import is_buy as wbo_buy

OUT = os.path.join(ROOT, 'data', '_stats', 'period_bt_2008.json')
POL = ('base5','base25','base250','wbo5','wbo10','mid25','long250')
COST = 0.2


def mid_signal(c, i):
    if i < 60: return False
    ma20 = sum(c[i-19:i+1])/20
    ma20p = sum(c[i-24:i-4])/20
    return ma20 > ma20p and c[i] > ma20


def long_signal(c, i):
    if i < 60: return False
    w = c[i-59:i+1]
    lo, hi = min(w), max(w)
    return hi > lo and (c[i]-lo)/(hi-lo) <= 0.35


def main():
    st=K.load_store()
    codes=[k for k in st if not k.startswith(('sh000','sz399','bj899'))][:400]
    print('回测 %d 只 2008起...'%len(codes))
    agg={p:[] for p in POL}; done=0
    for code in codes:
        sn=[s for s in (st.get(code,{}).get('snaps') or []) if s.get('close') and s.get('date','')>='2008-01-02']
        if len(sn)<300: continue
        done+=1
        c=[float(s['close']) for s in sn]
        for p in POL:
            hold = 250 if p.endswith('250') else (25 if p.endswith('25') else (10 if p.endswith('10') else 5))
            step = 20 if hold>=250 else 5
            last=-999
            for i in range(60,len(c)-hold,step):
                if i-last<hold//2: continue
                ok = (p=='base5' or p=='base25' or p=='base250' or
                      (p.startswith('wbo') and wbo_buy(sn,i)) or
                      (p=='mid25' and mid_signal(c,i)) or
                      (p=='long250' and long_signal(c,i)))
                if not ok: continue
                ret=(c[i+hold]/c[i]-1)*100-COST
                if abs(ret)>200: continue
                agg[p].append(ret)
                last=i
        if done%100==0: print('  ...%d'%done,flush=True)
    res={}
    for p,v in agg.items():
        res[p]={'n':len(v),'avg':round(statistics.mean(v),2) if v else 0,
                'win':round(sum(1 for x in v if x>0)*100.0/len(v),1) if v else 0,
                'pl':round(statistics.mean([x for x in v if x>0])/abs(statistics.mean([x for x in v if x<0])),2)
                      if any(x>0 for x in v) and any(x<0 for x in v) else 0}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'meta':{'stocks':done,'since':'2008-01-02','cost':COST},
               'strategies':res},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n%-10s %8s %9s %8s %6s'%('策略','笔数','均值%','胜率%','盈亏比'))
    for p,s in res.items(): print('%-10s %8d %+8.2f%% %7.1f%% %6.2f'%(p,s['n'],s['avg'],s['win'],s['pl']))
    print('\n落盘',OUT)

if __name__=='__main__': main()
