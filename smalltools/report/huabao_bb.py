# -*- coding: utf-8 -*-
"""BB乖离率(BIAS6) = 乖离率BIAS(6) 拐头信号（2026-11-21 最终定案，算法单一事实源）。

用户鉴别：MA19.56时BB=-3(中轴0) + 参数"(6) BB MA" → BB=BIAS(6)=(收盘-MA6)/MA6×100。
"BB MA" = 乖离率线 + 其6日均线(BBMA)。不是布林带、不是布林极限% B。
统计 data/_stats/huabao_bb_bias6_bt.json（2022起400只）：
  BB超卖<-6拐头向上 5日+1.36%/20日+3.15%/胜52.2%（最强买点）
  BB下穿BBMA死叉 5日+0.17%/胜46.7%（最弱卖点）

接口：signal(snaps, n=6) -> {action:BUY|SELL|HOLD, reason, strength, bb, bbma}
"""
from __future__ import print_function
import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

def _sma(v,p):
    if len(v)<p: return [None]*len(v)
    out=[None]*(p-1); s=sum(v[:p]); out.append(s/p)
    for i in range(p,len(v)):
        s+=v[i]-v[i-p]; out.append(s/p)
    return out

def signal(snaps, n=6, over=6.0):
    """BB乖离率(BIAS6)(BIAS n)拐头 + BBMA 金叉死叉。"""
    if not snaps or len(snaps)<n+10:
        return {'action':'HOLD','reason':'数据不足','strength':0,'bb':None,'bbma':None}
    c=[float(s['close']) for s in snaps]
    ma=_sma(c,n)
    bb=[((c[i]-ma[i])/ma[i]*100 if ma[i] else None) for i in range(len(c))]
    bbma=_sma([x if x is not None else 0.0 for x in bb],n)
    t=len(c)-1
    if None in (bb[t],bb[t-1],bb[t-2],bbma[t],bbma[t-1]):
        return {'action':'HOLD','reason':'BB数据不足','strength':0,'bb':None,'bbma':None}
    turn_up=bb[t]>bb[t-1] and bb[t-1]<=bb[t-2]
    turn_dn=bb[t]<bb[t-1] and bb[t-1]>=bb[t-2]
    cross_up=bb[t-1]<=bbma[t-1] and bb[t]>bbma[t]
    cross_dn=bb[t-1]>=bbma[t-1] and bb[t]<bbma[t]
    # 最强买：超卖区拐头向上
    if turn_up and bb[t-1]<-over:
        return {'action':'BUY','reason':'BB超卖%.1f拐头向上(准备拉升)'%bb[t-1],
                'strength':2,'bb':round(bb[t],1),'bbma':round(bbma[t],1)}
    if turn_up and cross_up:
        return {'action':'BUY','reason':'BB拐头向上+上穿MA','strength':2,
                'bb':round(bb[t],1),'bbma':round(bbma[t],1)}
    if turn_up or cross_up:
        return {'action':'BUY','reason':'BB拐头向上/金叉','strength':1,
                'bb':round(bb[t],1),'bbma':round(bbma[t],1)}
    # 超买区拐头向下（统计 5日+0.37%/胜46.0%，卖信号）
    if turn_dn and bb[t-1] > over:
        return {'action':'SELL', 'reason':'BB超买%.1f拐头向下'%bb[t-1],
                'strength':2, 'bb':round(bb[t],1), 'bbma':round(bbma[t],1)}
    if turn_dn and cross_dn:
        return {'action':'SELL','reason':'BB拐头向下+下穿MA','strength':2,
                'bb':round(bb[t],1),'bbma':round(bbma[t],1)}
    if turn_dn or cross_dn:
        return {'action':'SELL','reason':'BB拐头向下/死叉','strength':1,
                'bb':round(bb[t],1),'bbma':round(bbma[t],1)}
    return {'action':'HOLD','reason':'BB无拐头','strength':0,
            'bb':round(bb[t],1),'bbma':round(bbma[t],1)}

if __name__=='__main__':
    import json,os,sys
    ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
    from kline import kline_store as K 
    st=K.load_store()
    for code in sys.argv[1:] or ['sz000823','sz000593']:
        sn=[s for s in (st.get(code,{}).get('snaps') or []) if s.get('close')]
        print(code,json.dumps(signal(sn),ensure_ascii=False))
