# -*- coding: utf-8 -*-
"""BB乖离率(BIAS6) = 乖离率BIAS(6) 规律验证（2026-11-21 最终定案）。

用户鉴别证据：MA19.56时BB=-3(中轴0,非布林极限的50) + 参数"(6) BB MA"
→ BB = BIAS(6) = (收盘-MA6)/MA6×100，华宝显示"BB MA"=乖离率线+其均线。

验证用户规律：BB(BIAS6)拐头向下=要跌(卖)，拐头向上=准备拉升(买)；
结合 BB 的均线(BBMA6)：BB上穿BBMA=买，下穿=卖；极端超买超卖。
输出：data/_stats/huabao_bb_bias6_bt.json
"""
from __future__ import print_function
import argparse,json,os,sys,statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
from kline import kline_store as K 
from resonance.resonance_signals import _sma
OUT=os.path.join(ROOT,'data','_stats','huabao_bb_bias6_bt.json')

def stat(r):
    if not r: return {'n':0}
    s=sorted(r); w=[x for x in r if x>0]; l=[x for x in r if x<0]
    return {'n':len(s),'win':round(len(w)*100.0/len(s),1),'avg':round(statistics.mean(s),3),
            'median':round(statistics.median(s),3),
            'pl':round(statistics.mean(w)/abs(statistics.mean(l)),2) if w and l else None}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=400)
    a=ap.parse_args(); store=K.load_store()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=90][:a.max_codes]
    G={k:{h:[] for h in (5,10,20)} for k in [
      'BB拐头向上(BIAS6)','BB拐头向下(BIAS6)',
      'BB上穿BBMA(金叉)','BB下穿BBMA(死叉)',
      'BB超卖<-6拐头向上','BB超买>6拐头向下',
      'BB拐头向上+上穿BBMA','BB拐头向下+下穿BBMA']}
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]; n=len(sn)
        if n<90: continue
        c=[s['close'] for s in sn]
        ma6=_sma(c,6)
        bias=[((c[i]-ma6[i])/ma6[i]*100 if ma6[i] else None) for i in range(n)]
        bbma=_sma([x if x is not None else 0.0 for x in bias],6)
        def ret(i,h): j=min(i+h,n-1); return (c[j]/c[i]-1)*100
        for i in range(35,n-21):
            if sn[i]['date']<'2022-01-01': continue
            if None in (bias[i],bias[i-1],bias[i-2],bbma[i],bbma[i-1]): continue
            turn_up=bias[i]>bias[i-1] and bias[i-1]<=bias[i-2]
            turn_dn=bias[i]<bias[i-1] and bias[i-1]>=bias[i-2]
            cross_up=bias[i-1]<=bbma[i-1] and bias[i]>bbma[i]
            cross_dn=bias[i-1]>=bbma[i-1] and bias[i]<bbma[i]
            flags=[]
            if turn_up: flags.append('BB拐头向上(BIAS6)')
            if turn_dn: flags.append('BB拐头向下(BIAS6)')
            if cross_up: flags.append('BB上穿BBMA(金叉)')
            if cross_dn: flags.append('BB下穿BBMA(死叉)')
            if turn_up and bias[i-1]<-6: flags.append('BB超卖<-6拐头向上')
            if turn_dn and bias[i-1]>6: flags.append('BB超买>6拐头向下')
            if turn_up and cross_up: flags.append('BB拐头向上+上穿BBMA')
            if turn_dn and cross_dn: flags.append('BB拐头向下+下穿BBMA')
            for f in flags:
                for h in (5,10,20): G[f][h].append(ret(i,h))
        if (ci+1)%100==0: print(' ',ci+1,'/',len(codes))
    out={k:{str(h):stat(v) for h,v in d.items()} for k,d in G.items()}
    doc={'note':'BB乖离率(BIAS6)=BIAS(6)乖离率; 用户鉴别MA19.56时BB=-3(中轴0)+参数(6); 拐头/金叉死叉验证 2022起全池%d只'%len(codes),'groups':out}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    with open(OUT,'w',encoding='utf-8') as f: json.dump(doc,f,ensure_ascii=False,indent=2)
    print('\n=== BB乖离率(BIAS6)(BIAS6)规律（5/10/20日 均收益% 胜率%）===')
    for k,g in out.items():
        print('%-24s n=%-6d 5d %+6.2f/%4.1f 10d %+6.2f 20d %+6.2f'%(
            k,g['5']['n'],g['5']['avg'],g['5']['win'],g['10']['avg'],g['20']['avg']))
    print('落盘',OUT)

if __name__=='__main__': main()
