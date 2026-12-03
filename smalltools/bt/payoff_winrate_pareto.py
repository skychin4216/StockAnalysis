# -*- coding: utf-8 -*-
"""盈亏比×胜率 帕累托前沿实验（2026-11-22）—— 回答"盈亏比4-5+胜率80%是否可能"。

用户问题：同样的钱买两只，赢500亏100(盈亏比5:1)，正确率80%以上，可能吗？

数学：期望 = 胜率×止盈 - (1-胜率)×止损
- 盈亏比5:1(止盈5%止损1%) 胜率80% → 期望 = 0.8*5 - 0.2*1 = +3.8%/笔（极好）
- 但小止损1%常被正常波动打掉→降低胜率；大止盈5%需要大行情→降低命中率
本实验测：不同止盈/止损组合的真实胜率+盈亏比+期望，找帕累托前沿。

用《多指标共振买卖点体系》的维度分组共振作为买点：
- 趋势组：BOLL中轨向上+价站上中轨 / MACD零轴上
- 摆动组(同族取max)：WR1>85超卖 / RSI6 40-65 / SKDJ金叉
- 乖离组：BIAS_QL < ATR自适应阈值
- 一票否决：跌破中轨+M中轨向下 / MACD水下死叉 / RSI6>80
输出：data/_stats/payoff_winrate_pareto.json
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

OUT=os.path.join(ROOT,'data','_stats','payoff_winrate_pareto.json')


def build(snaps):
    """按手册建共振打分数组（趋势/波动/摆动/乖离/量能）。"""
    ind=PI.compute(snaps)
    c=ind['close']; n=len(c)
    if n<150: return None
    mid=ind['boll_mid']; up=ind['boll_up']; lo=ind['boll_lo']; bw=ind['bbw']
    dif=ind['dif']; dea=ind['dea']; atr=ind['atr14']; atr_pct=ind['atr_pct']
    wr=ind['wr14']; rsi=ind['rsi14']; Kd=ind['K']; Dd=ind['D']
    SK=ind['SK']; SD=ind['SD']; vr=ind['vol_ratio']
    # 带宽120日分位
    bwp=[None]*n
    for i in range(120,n):
        seg=[x for x in bw[i-119:i+1] if x is not None]
        if len(seg)<60 or bw[i] is None: continue
        mn=min(seg); mx=max(seg)
        bwp[i]=(bw[i]-mn)/(mx-mn)*100 if mx>mn else 50
    # BIAS_QL = (C-MID)/MID*100 ; 阈值 = 4*(ATR/C*100)
    biasql=[((c[i]-mid[i])/mid[i]*100 if mid[i] else None) for i in range(n)]
    score=[0]*n; veto=[False]*n; buy=[False]*n
    for i in range(130,n):
        if mid[i] is None or mid[i-1] is None: continue
        s=0
        # 趋势组30
        if mid[i]>mid[i-1] and c[i]>mid[i]: s+=15
        if dif[i]>0 and dea[i]>0: s+=15
        # 波动组12
        if bwp[i] is not None and bwp[i]<25: s+=6
        if atr[i] and atr[i-5] and atr[i]<1.2*atr[i-5]: s+=6
        # 摆动组26 同族取max
        sw=0
        if wr[i] and wr[i]>85: sw=max(sw,26)
        if rsi[i] and 40<=rsi[i]<=65: sw=max(sw,26)
        if SK[i] and SD[i] and SK[i-1] and SD[i-1] and SK[i]>SD[i] and SK[i-1]<=SD[i-1]: sw=max(sw,26)
        if Kd[i] and Dd[i] and Kd[i-1] and Dd[i-1] and Kd[i]>Dd[i] and Kd[i-1]<=Dd[i-1]: sw=max(sw,26)
        s+=sw
        # 乖离组18
        lim=4*(atr_pct[i] if atr_pct[i] else 3)
        if biasql[i] is not None and biasql[i]<lim: s+=18
        # 量能组14
        if vr[i] and vr[i]>1: s+=14
        score[i]=s
        # 一票否决
        v=False
        if c[i]<mid[i] and mid[i]<mid[i-1]: v=True
        if dif[i]<0 and dea[i]<0 and dif[i]<dea[i] and dif[i-1]>=dea[i-1]: v=True
        if rsi[i] and rsi[i]>80: v=True
        veto[i]=v
        # 买点：模板A(下轨回踩低吸) 或 D(超跌试错)
        A = lo[i] and lo[i-1] and c[i]>=lo[i] and c[i-1]<lo[i-1] and mid[i]>mid[i-1] and dif[i]>0 and dea[i]>0
        D = (wr[i]>80 if wr[i] else False) and biasql[i] is not None and biasql[i]<-lim*0.7
        B = bwp[i] is not None and bwp[i]<30 and up[i] and c[i]>up[i] and vr[i] and vr[i]>1
        C = dif[i]>0 and dea[i]>0 and dif[i-1]<=dea[i-1] and mid[i]>mid[i-1]
        buy[i]= (A or D or B or C) and s>=55 and not v
    return {'c':c,'n':n,'atr':atr,'atr_pct':atr_pct,'buy':buy}


def run(A,tp,sl,hold,atr_mode=False):
    """tp/sl: 百分比 或 ATR倍数(atr_mode=True)。返回 trades。"""
    c=A['c']; n=A['n']; atr=A['atr']; buy=A['buy']
    trades=[]; i=0
    while i<n-hold-1:
        if not buy[i]: i+=1; continue
        entry=c[i]
        if entry<=0: i+=1; continue
        a=atr[i] if atr[i] else entry*0.03
        tp_px=entry*(1+tp/100) if not atr_mode else entry+tp*a
        sl_px=entry*(1-sl/100) if not atr_mode else entry-sl*a
        exit_px=None; days=None
        for j in range(i+1,min(i+hold,n)):
            if c[j]<=sl_px: exit_px=sl_px; days=j-i; break
            if c[j]>=tp_px: exit_px=tp_px; days=j-i; break
        if exit_px is None:
            j=min(i+hold,n-1); exit_px=c[j]; days=j-i
        pnl=(exit_px/entry-1)*100
        trades.append({'pnl':pnl,'win':pnl>0,'days':days})
        i+=days+1
    return trades


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=200); a=ap.parse_args()
    store=K.load_store()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=300][:a.max_codes]
    print('构建共振数组 %d 只...'%len(codes))
    arrs=[]
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        A=build(sn)
        if A: arrs.append(A)
        if (ci+1)%100==0: print(' ',ci+1)
    print('有效',len(arrs),'只')
    rows=[]
    # 百分比组合：盈亏比 = tp/sl
    for tp,sl,hold in itertools.product([2,3,4,5,6,8,10],[0.5,1,1.5,2,3],[5,10,20]):
        if tp/sl<1: continue
        allt=[]
        for A in arrs: allt+=run(A,tp,sl,hold)
        if len(allt)<200: continue
        wr=sum(1 for t in allt if t['win'])*100.0/len(allt)
        avg=statistics.mean([t['pnl'] for t in allt])
        wins=[t['pnl'] for t in allt if t['win']]; loss=[abs(t['pnl']) for t in allt if not t['win']]
        pl=statistics.mean(wins)/statistics.mean(loss) if wins and loss else 0
        rows.append({'type':'pct','tp':tp,'sl':sl,'hold':hold,'ratio':round(tp/sl,2),
                     'n':len(allt),'win':round(wr,1),'avg':round(avg,2),'pl':round(pl,2)})
    # ATR组合
    for tpk,slk,hold in itertools.product([2,3,4,5,6],[0.5,1,1.5,2],[5,10,20]):
        if tpk/slk<1: continue
        allt=[]
        for A in arrs: allt+=run(A,tpk,slk,hold,atr_mode=True)
        if len(allt)<200: continue
        wr=sum(1 for t in allt if t['win'])*100.0/len(allt)
        avg=statistics.mean([t['pnl'] for t in allt])
        wins=[t['pnl'] for t in allt if t['win']]; loss=[abs(t['pnl']) for t in allt if not t['win']]
        pl=statistics.mean(wins)/statistics.mean(loss) if wins and loss else 0
        rows.append({'type':'atr','tp':tpk,'sl':slk,'hold':hold,'ratio':round(tpk/slk,2),
                     'n':len(allt),'win':round(wr,1),'avg':round(avg,2),'pl':round(pl,2)})
    print('\n=== 高胜率(>=80%)组合 ===')
    hi=[r for r in rows if r['win']>=80]
    for r in sorted(hi,key=lambda x:-x['avg'])[:15]:
        print('  胜%.1f%% 盈亏比%.2f 期望%+.2f%% n%-5d %s tp%.1f sl%.1f hold%d'%(
            r['win'],r['pl'],r['avg'],r['n'],r['type'],r['tp'],r['sl'],r['hold']))
    print('\n=== 盈亏比>=4 且 胜率>=80 ===')
    key=[r for r in rows if r['pl']>=4 and r['win']>=80]
    if key:
        for r in sorted(key,key=lambda x:-x['avg'])[:10]:
            print('  胜%.1f%% 盈亏比%.2f 期望%+.2f%% n%-5d %s tp%.1f sl%.1f hold%d'%(
                r['win'],r['pl'],r['avg'],r['n'],r['type'],r['tp'],r['sl'],r['hold']))
    else:
        print('  ❌ 无组合同时满足（数学矛盾：高盈亏比需大止盈，会降低胜率）')
        print('  最接近：', [(r['win'],r['pl'],r['avg']) for r in sorted(rows,key=lambda x:-(x['pl']+x['win']/20))[:3]])
    print('\n=== 期望值Top10 ===')
    for r in sorted(rows,key=lambda x:-x['avg'])[:10]:
        print('  期望%+.2f%% 胜%.1f%% 盈亏比%.2f n%-5d %s tp%.1f sl%.1f hold%d'%(
            r['avg'],r['win'],r['pl'],r['n'],r['type'],r['tp'],r['sl'],r['hold']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'盈亏比×胜率帕累托(手册维度共振买点)','rows':rows},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT,len(rows),'组')

if __name__=='__main__': main()
