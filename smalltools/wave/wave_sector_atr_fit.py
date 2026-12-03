# -*- coding: utf-8 -*-
"""板块参数拟合（ATR版）—— 用户要求：提高盈亏比，用ATR止盈止损重跑。

背景：§72已证明固定0.6%止盈+10%止损扣成本后为负。本脚本改用 ATR 出场：
- 止损 2×ATR（窄，控制单笔亏损）
- 达到 3×ATR 卖一半
- 剩余 2×ATR 追踪止盈
- 持有上限 25 日
目标：输出各板块的 胜率 + **盈亏比** + 期望 + 平均盈亏金额，并按盈亏比筛选。

同时输出"亏损票特征"用于下一步筛除（亏损单的共性）。
输出：data/_stats/wave_sector_atr_fit.json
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
sys.path.insert(0,HERE); ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from resonance.resonance_signals import _signal_points
from sector.sector_extra_map import EXTRA_SECTORS

OUT=os.path.join(ROOT,'data','_stats','wave_sector_atr_fit.json')
COST=0.3


def build(snaps, since='2015-01-01'):
    snaps=[s for s in snaps if s.get('date','')>=since]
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
    islow=[False]*n; disc=[0.0]*n
    for i in range(30,n):
        if ma10[i] is None or ma10[i-5] is None: continue
        if c[i]<ma10[i] and ma10[i]<ma10[i-5]:
            islow[i]=True
            avg5=sum(c[i-4:i+1])/5
            disc[i]=(1-c[i]/avg5)*100 if avg5>0 else 0
    # 2026-11-24 P0修：调用方必须用 A['snaps'][i]['date'] 取日期，
    # 不能用原始 sn[i]（原始含2008年起的数据，与裁剪后的 c[i] 错位约1600根）
    return {'snaps': snaps, 'c':c,'n':n,'open':ind['open'],'res':res,'islow':islow,
            'atr':ind['atr14'],'disc':disc,'atr_pct':ind['atr_pct']}


def exit_atr(A, entry_idx, buy_px, first_k=3.0, trail_k=2.0, sl_k=2.0, max_hold=25):
    c=A['c']; n=A['n']; atr=A['atr']
    a=atr[entry_idx] if entry_idx<len(atr) and atr[entry_idx] else buy_px*0.03
    first_px=buy_px+first_k*a; sl_px=buy_px-sl_k*a
    half=False; half_pnl=0.0; peak=buy_px
    for j in range(entry_idx+1,min(entry_idx+max_hold,n)):
        peak=max(peak,c[j])
        if not half and c[j]>=first_px:
            half_pnl=(first_px/buy_px-1)*100*0.5; half=True
            sl_px=max(sl_px,buy_px)
        if c[j]<=sl_px:
            rem=(sl_px/buy_px-1)*100*(0.5 if half else 1.0)
            return max(-50,min(50,(half_pnl+rem if half else rem))),(j-entry_idx)
        if half and c[j]<=peak-trail_k*a:
            rem=(c[j]/buy_px-1)*100*0.5
            return max(-50,min(50,half_pnl+rem)),(j-entry_idx)
    ex=min(entry_idx+max_hold,n-1)
    rem=(c[ex]/buy_px-1)*100*(0.5 if half else 1.0)
    return max(-50,min(50,(half_pnl+rem if half else rem))),(ex-entry_idx)


def run_trades(A, disc_min, res_min=2, entry='weak', params=None):
    """返回 trades 列表 [(pnl_net, days, feat)]，feat含亏损票特征。"""
    p=params or {}
    first_k=p.get('first_k',3.0); trail_k=p.get('trail_k',2.0)
    sl_k=p.get('sl_k',2.0); max_hold=p.get('max_hold',25)
    c=A['c']; n=A['n']; op=A['open']; res=A['res']; islow=A['islow']; dsc=A['disc']
    atr_pct=A['atr_pct']
    trades=[]; i=60
    while i<n-max_hold-1:
        if not islow[i] or res[i]<res_min or dsc[i]<disc_min: i+=1; continue
        entry_idx=None; buy_px=None
        if entry=='weak':
            if op[i+1]<c[i]: entry_idx=i+1; buy_px=min(op[i+1],c[i+1])
        else:
            limit=c[i]*(1-disc_min/100.0)
            for k in (i+1,i+2):
                if k<n and A and k<n and c[k] and limit:
                    if A.get('low') and A['low'][k]<=limit: entry_idx=k; buy_px=limit; break
        if entry_idx is None: i+=1; continue
        pnl,d=exit_atr(A,entry_idx,buy_px,first_k,trail_k,sl_k,max_hold)
        # 亏损票特征：入场时ATR%、折价深度、共振数
        feat={'atr_pct':round(atr_pct[i] or 0,2),'disc':round(dsc[i],2),'res':res[i]}
        trades.append((pnl-COST,d,feat))
        i=entry_idx+d+1
    return trades


def stat(trades):
    if not trades: return None
    pnls=[t[0] for t in trades]
    wins=[x for x in pnls if x>0]; loss=[abs(x) for x in pnls if x<0]
    return {'n':len(pnls),'win':round(len(wins)*100.0/len(pnls),1),
            'avg':round(statistics.mean(pnls),2),
            'avg_win':round(statistics.mean(wins),2) if wins else 0,
            'avg_loss':round(statistics.mean(loss),2) if loss else 0,
            'pl':round(statistics.mean(wins)/statistics.mean(loss),2) if wins and loss else 0,
            'days':round(statistics.mean([t[1] for t in trades]),1)}


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--min-trades',type=int,default=30); a=ap.parse_args()
    store=K.load_store()
    print('板块',len(EXTRA_SECTORS),'个，ATR出场拟合...')
    results={}; all_loss_feat=[]
    for board,codes in EXTRA_SECTORS.items():
        arrs=[]
        for code in codes:
            sn=[s for s in (store.get(code,{}).get('snaps') or []) if s.get('close')]
            if len(sn)<250: continue
            A=build(sn)
            if A: arrs.append(A)
        if len(arrs)<2: 
            print('  %-10s 数据不足 skip'%board); continue
        # 网格：折扣 × ATR参数
        best=None
        for disc in (2.0,2.5,3.0,3.5,4.0,5.0):
            for fk,tk,sk in ((2,1.5,1.5),(3,2,2),(3,1.5,2),(4,2,2)):
                tr=[]
                for A in arrs:
                    tr+=run_trades(A,disc,params={'first_k':fk,'trail_k':tk,'sl_k':sk})
                if len(tr)<a.min_trades: continue
                s=stat(tr)
                if not s: continue
                # 目标：盈亏比优先 + 期望正
                score=s['pl']*2 + s['avg'] - (100-s['win'])*0.01
                if best is None or score>best[0]:
                    best=(score,s,{'disc':disc,'first_k':fk,'trail_k':tk,'sl_k':sk},tr)
        if not best:
            print('  %-10s 无有效信号 skip'%board); continue
        _,s,params,tr=best
        key=board.replace('/','_').replace('Ⅱ','').replace(' ','')
        results[board]={'win':s['win'],'pl':s['pl'],'avg':s['avg'],'n':s['n'],
                        'avg_win':s['avg_win'],'avg_loss':s['avg_loss'],
                        'days':s['days'],'n_stocks':len(arrs),'params':params}
        # 收集亏损特征
        for t in tr:
            if t[0]<0: all_loss_feat.append(t[2])
        print('  %-10s %d只 胜%5.1f%% 盈亏比%.2f 均盈%+.2f%% 均亏%.2f%% 期望%+5.2f%% 持%.0f天 disc%.1f'%(
            board,len(arrs),s['win'],s['pl'],s['avg_win'],s['avg_loss'],s['avg'],s['days'],params['disc']))
    # 亏损票特征分析
    loss_analysis={}
    if all_loss_feat:
        loss_analysis={'n':len(all_loss_feat),
                       'avg_atr_pct':round(statistics.mean([f['atr_pct'] for f in all_loss_feat]),2),
                       'avg_disc':round(statistics.mean([f['disc'] for f in all_loss_feat]),2),
                       'avg_res':round(statistics.mean([f['res'] for f in all_loss_feat]),2)}
        print('\n亏损单特征: %d笔 均ATR%%=%.2f 均折价=%.2f%% 均共振=%.1f'%(
            loss_analysis['n'],loss_analysis['avg_atr_pct'],loss_analysis['avg_disc'],loss_analysis['avg_res']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'板块参数ATR版(盈亏比优先)','cost':COST,'sectors':results,'loss_feat':loss_analysis},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n落盘',OUT,len(results),'板块')

if __name__=='__main__': main()
