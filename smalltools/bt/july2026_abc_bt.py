# -*- coding: utf-8 -*-
"""2026年7月暴跌 ABC 浪闸门回测（2026-11-20 用户问「有没有ABC买点/还是挂树上」）。

背景：科创50 6/30高2207→8/3低1552(-29.7%)，创业板4372→3302(-24.5%)。
问题：我们的四相闸门(_phase_core.gate_of + 科创50趋势)在暴跌期间是否让我们空仓躲过？
      若在A/B/C浪买入，前向收益如何？是挂在树上还是盈利？

方法：
  · 逐交易日算 科创50趋势三档(_market_env.trend3)：多头/震荡/空头
  · 闸门 gate_of(regime, kc_label, mode='stock') 判断是否放行开仓
  · 对全池共振候选(买共振>=3)，分别统计：
      (a) 闸门放行日买入 的前向5/10/20日收益
      (b) 闸门拦截日若强行买入 的前向收益（反事实，看闸门是否避损）
  · 波段划分：A浪 6/30-7/17、B浪 7/18-7/23反弹、C浪 7/24-8/3
输出：data/_stats/july2026_abc_bt.json
"""
from __future__ import print_function
import argparse,json,os,sys,statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,HERE); ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
from kline import kline_store as K 
from resonance import resonance_signals as S 
from market import market_env as M 
from phase import phase_core as P 

OUT=os.path.join(ROOT,'data','_stats','july2026_abc_bt.json')
# 波段（按实测转折点）
WAVES=[('A浪', '2026-06-30','2026-07-17'),
       ('B浪','2026-07-18','2026-07-23'),
       ('C浪','2026-07-24','2026-08-03')]

def buy_res(sig,i,win=3):
    cnt=0
    for nm,(bs,ss) in sig.items():
        lb=max([b for b in bs if b<=i],default=-99); ls=max([s for s in ss if s<=i],default=-99)
        if lb>=i-win and lb>ls: cnt+=1
    return cnt

def stat(r):
    if not r: return {'n':0}
    s=sorted(r); w=[x for x in r if x>0]; l=[x for x in r if x<0]
    return {'n':len(s),'win_rate':round(len(w)*100.0/len(s),2),
            'avg':round(statistics.mean(s),3),'median':round(statistics.median(s),3),
            'pl':round(statistics.mean(w)/abs(statistics.mean(l)),2) if w and l else None}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=300)
    a=ap.parse_args()
    store=K.load_store()
    kc=[s for s in (store.get('sh000688',{}).get('snaps') or []) if s.get('close')]
    # 逐日科创50趋势 + 闸门
    kc_by_date={}
    for i,s in enumerate(kc):
        if '2026-06-01'<=s['date']<='2026-08-10' and i>=60:
            tr=M.trend3(kc[:i+1])
            lab=tr.get('label') if isinstance(tr,dict) else str(tr)   # 上/平/下
            regime={'上':'bullish','平':'oscillation','下':'bearish'}.get(lab,'oscillation')
            allow=P.gate_of(regime, lab, mode='stock')   # 返回 (bool, weight, label, note)
            ok=bool(allow[0]) if isinstance(allow,tuple) else bool(allow)
            kc_by_date[s['date']]={'label':lab,'regime':regime,'allow':ok,'gate':allow}
    print('科创50趋势/闸门样本',len(kc_by_date))
    for d in sorted(kc_by_date): print('  ',d,kc_by_date[d])
    # 全池候选前向收益
    codes=[c for c in store if len(store[c].get('snaps') or [])>=80][:a.max_codes]
    # 按波段的放行/拦截分组
    groups={}
    for wave,s0,s1 in WAVES:
        for gate in ['放行','拦截']: groups[(wave,gate)]={h:[] for h in (5,10,20)}
    for ci,code in enumerate(codes):
        full=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        if len(full)<85: continue
        sig=S._signal_points(full); n=len(full)
        for i in range(70,n-21):
            d=full[i]['date']
            wave=next((w for w,s0,s1 in WAVES if s0<=d<=s1),None)
            if not wave or d not in kc_by_date: continue
            if buy_res(sig,i)<3: continue
            gate='放行' if kc_by_date[d]['allow'] else '拦截'
            entry=full[i]['close']
            for h in (5,10,20):
                r=(full[min(i+h,n-1)]['close']/entry-1)*100
                groups[(wave,gate)][h].append(r)
        if (ci+1)%100==0: print('  ',ci+1,'/',len(codes))
    out={}
    for (wave,gate),d in groups.items():
        out[wave+'_'+gate]={str(h):stat(v) for h,v in d.items()}
    doc={'note':'2026年7月暴跌ABC浪闸门回测; 放行=四相闸门允许开仓, 拦截=若强行买入的反事实; 买共振>=3; 2026-06-30~08-03',
         'kc_trend':kc_by_date,'groups':out}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    with open(OUT,'w',encoding='utf-8') as f: json.dump(doc,f,ensure_ascii=False,indent=2)
    print('\n=== 结果 ===')
    for k in sorted(out):
        g=out[k]
        print('%-16s 5d n=%-4d均%+6.2f%%胜%.0f%% | 10d均%+6.2f%% | 20d均%+6.2f%%'%(
            k,g['5'].get('n',0),g['5'].get('avg',0),g['5'].get('win_rate',0),
            g['10'].get('avg',0),g['20'].get('avg',0)))
    print('落盘',OUT)

if __name__=='__main__': main()
