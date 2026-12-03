# -*- coding: utf-8 -*-
"""排序策略 A/B/C 回测（2026-11-20 用户「数据说话，哪个优先正确」）。

同一历史时点的共振买点候选，三种排序各选 top1，对比前向收益：
  A 纯质量分   = score
  B 质量+wave  = score + 12 if wave  (当前实现)
  C wave优先档 = wave无条件在前，档内score  (上一版)
wave 判定 = 下跌趋势(收<MA10且MA10下行) + 买共振>=3 + 末根<=近5日均价*0.985
质量分用 _resonance_quality.score_candidate（与生产同口径）。
按日聚合：每天多只候选时各策略选自己top1，算该策略当日组合的前向5/10日平均收益。
退出：T+1 开盘买(用 plan_entry)，持有5/10日收盘；winsorize5/95；2022起全池。
输出：data/_stats/sort_policy_bt.json
"""
from __future__ import print_function
import argparse,json,os,sys,datetime
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
if ROOT not in sys.path: sys.path.insert(0,ROOT)
from kline import kline_store as K 
from resonance import resonance_signals as S 
from resonance import resonance_quality as Q 
from resonance import resonance_trade as RT 

OUT=os.path.join(ROOT,'data','_stats','sort_policy_bt.json')
START='2022-01-01'; MIN_BARS=70; BONUS=12.0

def is_down(c,i):
    if len(c)<11: return False
    ma10=sum(c[-10:])/10.0; pma10=sum(c[-15:-5])/10.0
    return c[-1]<ma10 and ma10<pma10

def buy_res(sig,i,win=3):
    cnt=0
    for nm,(bs,ss) in sig.items():
        lb=max([b for b in bs if b<=i],default=-99)
        ls=max([s for s in ss if s<=i],default=-99)
        if lb>=i-win and lb>ls: cnt+=1
    return cnt

def stats(rets):
    if not rets: return {'n':0}
    r=sorted(rets); w=[x for x in r if x>0]; l=[x for x in r if x<0]
    lo,hi=r[int(len(r)*.05)],r[min(len(r)-1,int(len(r)*.95))]
    cl=[max(lo,min(hi,x)) for x in r]
    return {'n':len(r),'win_rate':round(len(w)*100.0/len(r),2),
            'avg_ret':round(sum(r)/len(r),3),'median':round(r[len(r)//2],3),
            'pl_ratio':round((sum(w)/len(w))/(abs(sum(l)/len(l))),2) if w and l else None,
            'avg_clipped':round(sum(cl)/len(cl),3)}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=500)
    ap.add_argument('--bonus',type=float,default=12.0)
    a=ap.parse_args()
    store=K.load_store()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=MIN_BARS+15][:a.max_codes]
    global BONUS
    BONUS=a.bonus
    print('预计算',len(codes),'只... bonus=',BONUS)
    snap=Q.load_snapshot()
    byday={}  # date -> list of (score,wave,br,ret5,ret10)
    for ci,code in enumerate(codes):
        full=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        if len(full)<MIN_BARS+15: continue
        sig=S._signal_points(full); n=len(full); i=MIN_BARS
        while i<n-11:
            d=full[i]['date']
            if d<START: i+=1; continue
            br=buy_res(sig,i)
            if br<3: i+=1; continue
            ok,entry,_=RT.plan_entry(full,i,code)
            if not ok or entry<=0: i+=1; continue
            c=[s['close'] for s in full[:i+1]]
            wave=is_down(c,i) and br>=3 and c[-1]<=sum(c[-5:])/5.0*0.985
            sc=Q.score_candidate(code,full[:i+1],{'code':code},'向下' if is_down(c,i) else '向上',
                                 0,50,2,br,snap)['score']
            ret5=(full[min(i+5,n-1)]['close']-entry)/entry*100
            ret10=(full[min(i+10,n-1)]['close']-entry)/entry*100
            byday.setdefault(d,[]).append((float(sc),bool(wave),br,ret5,ret10))
            i=max(i+6,i+2)
        if (ci+1)%100==0: print('  ',ci+1,'/',len(codes))
    res={k:{'5d':[],'10d':[]} for k in ('A_质量','B_质量加wave','C_wave优先')}
    for d,rows in byday.items():
        if len(rows)<2: continue
        a1=sorted(rows,key=lambda x:-x[0])[0]                       # A
        b1=sorted(rows,key=lambda x:-(x[0]+(BONUS if x[1] else 0)))[0]  # B
        c1=sorted(rows,key=lambda x:(-int(x[1]),-x[0]))[0]          # C
        for k,pick in [('A_质量',a1),('B_质量加wave',b1),('C_wave优先',c1)]:
            res[k]['5d'].append(pick[3]); res[k]['10d'].append(pick[4])
    out={k:{p:stats(v) for p,v in d.items()} for k,d in res.items()}
    doc={'note':'排序策略ABC: 每日共振候选各选top1,对比前向5/10日; wave=下跌+折价+共振>=3; bonus=12; 2022起',
         'bonus':BONUS,'groups':out,
         'days':len([1 for r in byday.values() if len(r)>=2])}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    with open(OUT,'w',encoding='utf-8') as f: json.dump(doc,f,ensure_ascii=False,indent=2)
    for k in out:
        print('%-14s 5d n=%-5d 均=%+.3f%% 胜=%.1f%% 稳健=%+.3f%% | 10d 均=%+.3f%%' % (
            k,out[k]['5d'].get('n',0),out[k]['5d'].get('avg_ret',0),out[k]['5d'].get('win_rate',0),
            out[k]['5d'].get('avg_clipped',0),out[k]['10d'].get('avg_ret',0)))
    print('落盘',OUT)

if __name__=='__main__': main()
