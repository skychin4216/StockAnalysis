# -*- coding: utf-8 -*-
"""Wave端到端回测（2026-11-22）—— 入场+ATR出场+成本+成交率 全链路。

用户要求：验证实盘真实期望。不做"假设一定成交"的乐观假设。
全链路：
1. 信号：下跌趋势 + 共振≥2 + 缩量折价
2. 入场：**次日走弱市价**（次日开盘<信号日收盘才买，否则踏空不计）
3. 出场：ATR自适应（3×ATR卖半 + 2×ATR追踪 + 2×ATR止损 + 25日上限）
4. 成本：0.3%双边
5. 统计：成交率、净期望、胜率、盈亏比、年化周转

对比：入场方式(次日走弱 vs 死挂低价) × 出场方式(ATR分批 vs 固定2%)
输出：data/_stats/wave_e2e_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse,json,os,sys,statistics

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

OUT=os.path.join(ROOT,'data','_stats','wave_e2e_bt.json')
COST=0.3


def build(snaps):
    ind=PI.compute(snaps); c=ind['close']; n=len(c)
    if n<250: return None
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
    islow=[False]*n
    for i in range(30,n):
        if ma10[i] is None or ma10[i-5] is None: continue
        if c[i]<ma10[i] and ma10[i]<ma10[i-5]: islow[i]=True
    return {'c':c,'n':n,'open':ind['open'],'low':ind['low'],'res':res,'islow':islow,
            'atr':ind['atr14'],'vol':ind['volume']}


def exit_atr(A, entry_idx, buy_px, first_k=3.0, trail_k=2.0, sl_k=2.0, max_hold=25):
    """ATR分批止盈+追踪。返回 (pnl%, days)。"""
    c=A['c']; n=A['n']; atr=A['atr']
    a=atr[entry_idx] if entry_idx<len(atr) and atr[entry_idx] else buy_px*0.03
    first_px=buy_px+first_k*a; sl_px=buy_px-sl_k*a
    half=False; half_pnl=0.0; peak=buy_px
    for j in range(entry_idx+1,min(entry_idx+max_hold,n)):
        peak=max(peak,c[j])
        if not half and c[j]>=first_px:
            half_pnl=(first_px/buy_px-1)*100*0.5; half=True
            sl_px=max(sl_px,buy_px)  # 保本
        if c[j]<=sl_px:
            rem=(sl_px/buy_px-1)*100*(0.5 if half else 1.0)
            return (half_pnl+rem if half else rem),(j-entry_idx)
        if half and c[j]<=peak-trail_k*a:
            rem=(c[j]/buy_px-1)*100*0.5
            return half_pnl+rem,(j-entry_idx)
    ex=min(entry_idx+max_hold,n-1)
    rem=(c[ex]/buy_px-1)*100*(0.5 if half else 1.0)
    return (half_pnl+rem if half else rem),(ex-entry_idx)


def exit_fixed(A, entry_idx, buy_px, tgt=2.0, stop=10.0, max_hold=15):
    c=A['c']; n=A['n']
    for j in range(entry_idx+1,min(entry_idx+max_hold,n)):
        cur=(c[j]/buy_px-1)*100
        if cur<=-stop: return -stop,(j-entry_idx)
        if cur>=tgt: return tgt,(j-entry_idx)
    ex=min(entry_idx+max_hold,n-1)
    return max(-30,min(30,(c[ex]/buy_px-1)*100)),(ex-entry_idx)


def run(A, entry_mode, exit_mode, disc=3.0):
    c=A['c']; n=A['n']; op=A['open']; low=A['low']; res=A['res']; islow=A['islow']
    signals=0; filled=0; trades=[]; days_all=[]
    i=60
    while i<n-30:
        if not islow[i] or res[i]<2: i+=1; continue
        # 折价过滤
        avg5=sum(c[i-4:i+1])/5
        if avg5<=0 or (1-c[i]/avg5)*100<disc: i+=1; continue
        signals+=1
        entry_idx=None; buy_px=None
        if entry_mode=='weak':   # 次日走弱市价
            if op[i+1]<c[i]: entry_idx=i+1; buy_px=min(op[i+1],c[i+1])
        else:                     # 死挂低价
            limit=c[i]*(1-disc/100.0)
            for k in (i+1,i+2):
                if k<n and low[k]<=limit: entry_idx=k; buy_px=limit; break
        if entry_idx is None: i+=1; continue
        filled+=1
        if exit_mode=='atr': pnl,d=exit_atr(A,entry_idx,buy_px)
        else: pnl,d=exit_fixed(A,entry_idx,buy_px)
        trades.append(pnl-COST); days_all.append(d)
        i=entry_idx+d+1
    return signals,filled,trades,days_all


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=150); a=ap.parse_args()
    store=K.load_store()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=300][:a.max_codes]
    print('构建 %d 只...'%len(codes))
    arrs=[]
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        # 2015后（防复权异常）
        sn=[s for s in sn if s.get('date','')>='2015-01-01']
        A=build(sn)
        if A: arrs.append(A)
        if (ci+1)%50==0: print(' ',ci+1)
    print('有效',len(arrs),'只（2015后）\n')
    print('=== 端到端对比（成本0.3%已扣）===')
    rows=[]
    for em,el in [('weak','次日走弱市价'),('limit','死挂低价3%')]:
        for xm,xl in [('atr','ATR分批'),('fixed','固定2%止盈')]:
            sig=f=0; tr=[]; dd=[]
            for A in arrs:
                s,fn,t,d=run(A,em,xm)
                sig+=s; f+=fn; tr+=t; dd+=d
            if not tr: continue
            wins=[x for x in tr if x>0]; loss=[abs(x) for x in tr if x<0]
            row={'entry':el,'exit':xl,'signals':sig,'filled':f,
                 'fill_rate':round(f*100.0/sig,1) if sig else 0,'n':len(tr),
                 'win':round(len(wins)*100.0/len(tr),1),'net':round(statistics.mean(tr),2),
                 'pl':round(statistics.mean(wins)/statistics.mean(loss),2) if wins and loss else 0,
                 'days':round(statistics.mean(dd),1)}
            rows.append(row)
            print('  %-12s + %-10s 成交率%5.1f%% n%-5d 胜%5.1f%% 净期望%+6.2f%% 盈亏比%.2f 持%.0f天'%(
                el,xl,row['fill_rate'],row['n'],row['win'],row['net'],row['pl'],row['days']))
    if rows:
        best=max(rows,key=lambda x:x['net'])
        print('\n★ 最优组合: %s + %s → 净期望%+.2f%% 胜%.1f%% 盈亏比%.2f 成交率%.1f%% 持%.0f天'%(
            best['entry'],best['exit'],best['net'],best['win'],best['pl'],best['fill_rate'],best['days']))
        # 年化估算：假设每次持days天，一年约240交易日
        turns=240.0/best['days'] if best['days']>0 else 0
        print('  年化估算: 周转%.0f次 × %.2f%% = %.0f%%/年(不复利)'%(turns,best['net'],turns*best['net']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'Wave端到端(入场+ATR出场+成本+成交率)','cost':COST,'rows':rows},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
