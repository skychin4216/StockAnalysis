# -*- coding: utf-8 -*-
"""板块大行情生命周期信号研究（2026-11-22 任务5）—— 何时建仓/减仓/清仓。

用户板块：锂电池/光通信/CPO/光模块/有色/茅台/化工等"一波大涨"的票。
问题：判断是否可以建仓，何时减仓，何时清仓。
方法：对每只代表票，找"60日涨幅>=30%"的大行情段，按阶段(启动/主升/见顶/退潮)
      统计各指标状态，找规律。
输出：data/_stats/sector_rally_lifecycle.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json,os,sys,statistics

HERE=TOOLS
sys.path.insert(0,HERE); ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
from kline import kline_store as K 
from swing.swing_indicators import compute, sma

OUT=os.path.join(ROOT,'data','_stats','sector_rally_lifecycle.json')

# 一波大涨的代表票
RALLY_STOCKS={
 '锂电池':['sz300014','sz300750','sz002460'],
 '光通信/CPO':['sz300308','sz002281','sh603083'],
 '有色':['sh601899','sh603993','sz000630'],
 '白酒':['sh600519','sz000858','sh600809'],
 '化工':['sh600309','sz002648','sh600426'],
 '半导体':['sh688981','sz002371','sh603986'],
}


def find_rallies(snaps, min_gain=30):
    """找60日涨幅>=min_gain的行情段（峰谷配对）。"""
    c=[s['close'] for s in snaps]
    n=len(c)
    rallies=[]
    i=0
    while i<n-60:
        # 找局部低点
        if c[i]<=min(c[max(0,i-5):i+6]):
            # 向后找60日内高点
            end=min(i+90,n-1)
            j=i+1
            while j<end and c[j]>c[j-1]: j+=1
            gain=(c[j-1]/c[i]-1)*100 if c[i]>0 else 0
            if gain>=min_gain:
                rallies.append({'start':i,'peak':j-1,'gain':round(gain,1)})
                i=j
                continue
        i+=1
    return rallies


def state_at(ind, i):
    """指标状态快照。"""
    c=ind['close']
    bb=ind['bb'][i]
    return {'bb':round(bb,0) if bb is not None else None,
            'rsi6':round(ind['rsi'][6][i],0) if ind['rsi'][6][i] else None,
            'macd':round(ind['macd'][i],2),
            'obv_above':ind['maobv'][i] is not None and ind['obv'][i]>ind['maobv'][i]}


def main():
    store=K.load_store()
    out={}
    for sector,codes in RALLY_STOCKS.items():
        all_states={'启动':[], '主升':[], '见顶':[], '退潮':[]}
        n_rally=0
        for code in codes:
            sn=[s for s in (store.get(code,{}).get('snaps') or []) if s.get('close')]
            if len(sn)<200: continue
            rallies=find_rallies(sn)
            ind=compute(sn)
            for r in rallies:
                n_rally+=1
                s,p=r['start'],r['peak']
                span=p-s
                if span<10: continue
                # 阶段：启动(s~s+20%)、主升(20~60%)、见顶(60~90%)、退潮(峰后10日)
                for name,lo,hi in [('启动',s,s+int(span*0.2)),
                                   ('主升',s+int(span*0.2),s+int(span*0.6)),
                                   ('见顶',s+int(span*0.6),p+1),
                                   ('退潮',p,min(p+10,len(sn)-1))]:
                    mid=(lo+hi)//2
                    if mid<len(sn): all_states[name].append(state_at(ind,mid))
        summary={}
        for name,states in all_states.items():
            if not states: continue
            summary[name]={
                'n':len(states),
                'bb':round(statistics.mean([s['bb'] for s in states if s['bb'] is not None]),0),
                'rsi6':round(statistics.mean([s['rsi6'] for s in states if s['rsi6'] is not None]),0),
                'macd':round(statistics.mean([s['macd'] for s in states]),2),
                'obv_above_pct':round(sum(1 for s in states if s['obv_above'])*100.0/len(states),0)}
        out[sector]={'rallies':n_rally,'stages':summary}
        print('\n===',sector,'大行情%d段 ==='%n_rally)
        for name,v in summary.items():
            print('  %s: BB%.0f RSI%.0f MACD%+.2f OBV在上方%.0f%%'%(name,v['bb'],v['rsi6'],v['macd'],v['obv_above_pct']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'板块大行情生命周期(60日>=30%)各阶段指标状态','sectors':out},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
