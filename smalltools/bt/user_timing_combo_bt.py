# -*- coding: utf-8 -*-
"""用户规律综合择时验证（2026-11-21）：清仓信号 vs 买入信号的 effectiveness。

基于验证结果：
- 清仓信号(走弱)：触上轨后跌破中轨(D3, 10日-0.11%/胜45.4%) + OBV<MAOBV + MACD死叉
- 买入信号(转强)：MACD柱负转正(5日+0.58%/20日+1.71%) + 站上中轨 + OBV>MAOBV
对比：单信号 vs 组合信号的前向收益，验证"多指标共振是否更强"。
输出：data/_stats/user_timing_combo_bt.json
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
from resonance.resonance_signals import _ema,_sma
OUT=os.path.join(ROOT,'data','_stats','user_timing_combo_bt.json')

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
      'BUY_MACD转正','BUY_MACD转正+站中轨','BUY_MACD转正+站中轨+OBV多头',
      'SELL_破中轨','SELL_破中轨+OBV空头','SELL_破中轨+OBV空头+MACD死叉',
      'SELL_触上轨后破中轨(D3)','SELL_D3+OBV空头']}
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]; n=len(sn)
        if n<90: continue
        c=[s['close'] for s in sn]; h=[s['high'] for s in sn]; v=[s.get('volume') or 0 for s in sn]
        mid=_sma(c,20); sd=[None]*n
        for i in range(19,n):
            w=c[i-19:i+1]; m=sum(w)/20.0; sd[i]=(sum((x-m)**2 for x in w)/20.0)**0.5
        up=[(mid[i]+2*sd[i]) if sd[i] is not None else None for i in range(n)]
        obv=[0.0]*n
        for t in range(1,n): obv[t]=obv[t-1]+(v[t] if c[t]>c[t-1] else (-v[t] if c[t]<c[t-1] else 0))
        mo=_sma(obv,30)
        dif=[x-y if (x is not None and y is not None) else None for x,y in zip(_ema(c,6),_ema(c,13))]
        dea=_ema([x if x is not None else 0.0 for x in dif],9)
        bar=[(dif[i]-dea[i])*2 if (dif[i] is not None and dea[i] is not None) else None for i in range(n)]
        def ret(i,k): j=min(i+k,n-1); return (c[j]/c[i]-1)*100
        for i in range(35,n-21):
            if sn[i]['date']<'2022-01-01': continue
            if None in (mid[i],up[i],bar[i],bar[i-1],mo[i]): continue
            macd_up = bar[i-1]<0 and bar[i]>0
            macd_dn = bar[i-1]>0 and bar[i]<0
            above = c[i]>mid[i]
            cross_dn = c[i-1]>=mid[i-1] and c[i]<mid[i]
            obv_up = obv[i]>mo[i]
            touched = any(h[j]>=up[j] for j in range(i-5,i) if up[j])
            d3 = touched and c[i]<mid[i]
            flags=[]
            if macd_up: flags.append('BUY_MACD转正')
            if macd_up and above: flags.append('BUY_MACD转正+站中轨')
            if macd_up and above and obv_up: flags.append('BUY_MACD转正+站中轨+OBV多头')
            if cross_dn: flags.append('SELL_破中轨')
            if cross_dn and not obv_up: flags.append('SELL_破中轨+OBV空头')
            if cross_dn and not obv_up and macd_dn: flags.append('SELL_破中轨+OBV空头+MACD死叉')
            if d3: flags.append('SELL_触上轨后破中轨(D3)')
            if d3 and not obv_up: flags.append('SELL_D3+OBV空头')
            for f in flags:
                for hh in (5,10,20): G[f][hh].append(ret(i,hh))
        if (ci+1)%100==0: print(' ',ci+1,'/',len(codes))
    out={k:{str(hh):stat(v) for hh,v in d.items()} for k,d in G.items()}
    doc={'note':'用户规律综合择时: 买=MACD转正+站中轨+OBV多头; 卖=破中轨+OBV空头+MACD死叉; 前向收益2022起全池',
         'groups':out}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    with open(OUT,'w',encoding='utf-8') as f: json.dump(doc,f,ensure_ascii=False,indent=2)
    print('\n=== 买入信号 ===')
    for k,g in out.items():
        if k.startswith('BUY'): print('%-32s n=%-6d 5d %+6.2f/%4.1f 10d %+6.2f 20d %+6.2f'%(k,g['5']['n'],g['5']['avg'],g['5']['win'],g['10']['avg'],g['20']['avg']))
    print('=== 卖出信号（收益越低=越该卖）===')
    for k,g in out.items():
        if k.startswith('SELL'): print('%-32s n=%-6d 5d %+6.2f/%4.1f 10d %+6.2f 20d %+6.2f'%(k,g['5']['n'],g['5']['avg'],g['5']['win'],g['10']['avg'],g['20']['avg']))
    print('落盘',OUT)

if __name__=='__main__': main()
