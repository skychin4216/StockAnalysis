# -*- coding: utf-8 -*-
"""ATR自适应止盈/止损 + 交易成本（2026-11-22）—— 解决"0.6%止盈太浅吃不到大波段"。

用户洞察：每波涨幅不止0.6%，涨停有10%；应让止盈随波动率(ATR)自适应放大。
方案对比：
1. 固定百分比(现状 0.6%)
2. ATR倍数止盈(tp=k*ATR) + ATR止损(sl=m*ATR)
3. 分批止盈：到 2*ATR 卖一半，剩余用 trailing(最高价回撤 m*ATR)
4. 全部扣交易成本(默认0.3%双边：佣金+印花税+滑点)

评估：胜率、盈亏比、期望、平均持有天数、成本前后对比。
输出：data/_stats/atr_adaptive_tp.json
"""
from __future__ import print_function
import argparse,json,os,sys,statistics,itertools
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,HERE); ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from resonance.resonance_signals import _signal_points

OUT=os.path.join(ROOT,'data','_stats','atr_adaptive_tp.json')
COST=0.3   # 双边成本%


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
    low=[False]*n; disc=[0.0]*n
    for i in range(30,n):
        if ma10[i] is None or ma10[i-5] is None: continue
        if not (c[i]<ma10[i] and ma10[i]<ma10[i-5]): continue
        avg5=sum(c[i-4:i+1])/5
        low[i]=True; disc[i]=(1-c[i]/avg5)*100 if avg5>0 else 0
    return {'c':c,'n':n,'res':res,'low':low,'disc':disc,
            'atr':ind['atr14'],'atr_pct':ind['atr_pct']}


def run_fixed(A, disc, tgt, stop, hold):
    """固定百分比止盈止损。"""
    c=A['c']; n=A['n']; trades=[]
    i=60
    while i<n-hold-1:
        if not A['low'][i] or A['disc'][i]<disc or A['res'][i]<2: i+=1; continue
        buy=c[i]*(1-disc/100.0)
        if buy<=0: i+=1; continue
        ex=None; pnl=None
        for j in range(i+1,min(i+hold,n)):
            cur=(c[j]/buy-1)*100
            if cur<=-stop: ex=j; pnl=-stop; break
            if cur>=tgt: ex=j; pnl=tgt; break
        if ex is None:
            ex=min(i+hold,n-1); pnl=max(-30,min(30,(c[ex]/buy-1)*100))
        trades.append((pnl,ex-i)); i=ex+1
    return trades


def run_atr(A, disc, tp_k, sl_k, hold):
    """ATR倍数止盈止损。"""
    c=A['c']; n=A['n']; atr=A['atr']; trades=[]
    i=60
    while i<n-hold-1:
        if not A['low'][i] or A['disc'][i]<disc or A['res'][i]<2: i+=1; continue
        buy=c[i]*(1-disc/100.0)
        a=atr[i] if atr[i] else buy*0.03
        if buy<=0: i+=1; continue
        tp_px=buy+tp_k*a; sl_px=buy-sl_k*a
        ex=None; pnl=None
        for j in range(i+1,min(i+hold,n)):
            if c[j]<=sl_px: ex=j; pnl=(sl_px/buy-1)*100; break
            if c[j]>=tp_px: ex=j; pnl=(tp_px/buy-1)*100; break
        if ex is None:
            ex=min(i+hold,n-1); pnl=max(-30,min(30,(c[ex]/buy-1)*100))
        trades.append((pnl,ex-i)); i=ex+1
    return trades


def run_trailing(A, disc, first_k, trail_k, sl_k, hold):
    """分批止盈：到 first_k*ATR 卖一半，剩余用最高价回撤 trail_k*ATR 追踪；初始止损 sl_k*ATR。"""
    c=A['c']; n=A['n']; atr=A['atr']; trades=[]
    i=60
    while i<n-hold-1:
        if not A['low'][i] or A['disc'][i]<disc or A['res'][i]<2: i+=1; continue
        buy=c[i]*(1-disc/100.0)
        a=atr[i] if atr[i] else buy*0.03
        if buy<=0: i+=1; continue
        first_px=buy+first_k*a; sl_px=buy-sl_k*a
        sold_half=False; half_pnl=0.0; peak=buy; ex=None; pnl=None
        for j in range(i+1,min(i+hold,n)):
            peak=max(peak,c[j])
            if not sold_half and c[j]>=first_px:
                half_pnl=(first_px/buy-1)*100*0.5; sold_half=True
                # 卖一半后，止损上移到成本价(保本)
                sl_px=max(sl_px,buy)
            if c[j]<=sl_px:
                rem=(sl_px/buy-1)*100*0.5 if sold_half else (sl_px/buy-1)*100
                ex=j; pnl=half_pnl+rem if sold_half else rem
                break
            if sold_half and c[j]<=peak-trail_k*a:
                rem=(c[j]/buy-1)*100*0.5
                ex=j; pnl=half_pnl+rem; break
        if ex is None:
            ex=min(i+hold,n-1); rem=(c[ex]/buy-1)*100*(0.5 if sold_half else 1.0)
            pnl=half_pnl+rem if sold_half else rem
        trades.append((pnl,ex-i)); i=ex+1
    return trades


def stat(trades, cost=0.0):
    if not trades: return None
    pnls=[t[0]-cost for t in trades]
    wins=[x for x in pnls if x>0]; loss=[abs(x) for x in pnls if x<0]
    return {'n':len(pnls),'win':round(len(wins)*100.0/len(pnls),1),
            'avg':round(statistics.mean(pnls),2),
            'pl':round(statistics.mean(wins)/statistics.mean(loss),2) if wins and loss else 0,
            'days':round(statistics.mean([t[1] for t in trades]),1)}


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
    rows=[]
    DISC=5.0  # 统一用中波动折扣做对比基准
    # ① 固定0.6%（现状）
    t=[]
    for A in arrs: t+=run_fixed(A,DISC,0.6,10,10)
    rows.append(('固定0.6%止盈/10%止损',t))
    # ② 固定2%（用户说"每波2%不错"）
    t=[]
    for A in arrs: t+=run_fixed(A,DISC,2.0,10,15)
    rows.append(('固定2%止盈/10%止损',t))
    # ③ ATR倍数
    for tp_k,sl_k,hold in [(2,1,15),(3,1.5,20),(4,2,20),(5,2.5,20),(6,3,20)]:
        t=[]
        for A in arrs: t+=run_atr(A,DISC,tp_k,sl_k,hold)
        rows.append(('ATR tp%dx/sl%dx/h%d'%(tp_k,sl_k,hold),t))
    # ④ 分批+追踪
    for fk,tk,sk,hold in [(2,1.5,1.5,20),(2,2,1.5,20),(3,1.5,1.5,25),(3,2,2,25),(2,2.5,1.5,20)]:
        t=[]
        for A in arrs: t+=run_trailing(A,DISC,fk,tk,sk,hold)
        rows.append(('分批2段 fk%dtk%dk%dh%d'%(fk,tk,sk,hold),t))
    print('=== 各方案（无成本 / 扣%.1f%%成本）==='%COST)
    out=[]
    for name,t in rows:
        s0=stat(t,0); s1=stat(t,COST)
        if not s0: continue
        out.append({'name':name,'raw':s0,'net':s1})
        print('%-26s 无成本 胜%5.1f%% 盈亏比%5.2f 期望%+6.2f%% | 净 胜%5.1f%% 期望%+6.2f%% 持%.0f天'%(
            name,s0['win'],s0['pl'],s0['avg'],s1['win'],s1['avg'],s0['days']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'ATR自适应止盈+成本','cost_pct':COST,'rows':out},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n落盘',OUT)

if __name__=='__main__': main()
