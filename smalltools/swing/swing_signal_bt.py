# -*- coding: utf-8 -*-
"""波段组合信号回测（2026-11-21）—— 验证用户瑞芯微总结的买卖点组合条件。

全池2022起，用 _swing_signal.signal_at 逐日判 BUY/SELL_TRADE/SELL_CLEAR，
统计信号后 1/3/5/10 日收益、胜率；分段对比 SELL_TRADE vs SELL_CLEAR 是否真的不同。
输出：data/_stats/swing_signal_bt.json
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
from swing.swing_indicators import compute
from swing.swing_signal import signal_at

OUT=os.path.join(ROOT,'data','_stats','swing_signal_bt.json')

def stat(r):
    if not r: return {'n':0}
    s=sorted(r); w=[x for x in r if x>0]; l=[x for x in r if x<0]
    return {'n':len(s),'win':round(len(w)*100.0/len(s),1),
            'avg':round(statistics.mean(s),3),'median':round(statistics.median(s),3)}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=300)
    a=ap.parse_args(); store=K.load_store()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=100][:a.max_codes]
    G={k:{h:[] for h in (1,3,5,10)} for k in ['BUILD','PROBE','HALF','CLEAR','HOLD_T']}
    print('全池',len(codes),'只 2022起...')
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        if len(sn)<100: continue
        ind=compute(sn); c=ind['close']
        for i in range(40,len(sn)-11):
            if sn[i]['date']<'2022-01-01': continue
            s=signal_at(ind,i)
            if s['action']=='HOLD': continue
            for h in (1,3,5,10):
                j=min(i+h,len(c)-1)
                r=(c[j]/c[i]-1)*100
                # HALF/CLEAR收益取反（卖后下跌=正收益）
                G[s['action']][h].append(-r if s['action'] in ('HALF','CLEAR') else r)
        if (ci+1)%100==0: print(' ',ci+1,'/',len(codes))
    out={k:{str(h):stat(v) for h,v in d.items()} for k,d in G.items()}
    doc={'note':'波段组合信号回测(用户瑞芯微口径); HALF/CLEAR收益取反(卖后跌=正); 2022起全池%d只'%len(codes),'groups':out}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    with open(OUT,'w',encoding='utf-8') as f: json.dump(doc,f,ensure_ascii=False,indent=2)
    print('\n=== 波段信号（HALF/CLEAR收益取反，越高越好）===')
    for k,g in out.items():
        print('%-12s 1d n=%-6d %+6.2f | 3d %+6.2f | 5d %+6.2f/%4.1f | 10d %+6.2f'%(
            k,g['1'].get('n',0),g['1'].get('avg',0),g['3'].get('avg',0),
            g['5'].get('avg',0),g['5'].get('win',0),g['10'].get('avg',0)))
    print('落盘',OUT)

if __name__=='__main__': main()
