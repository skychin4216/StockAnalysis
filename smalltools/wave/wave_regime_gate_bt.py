# -*- coding: utf-8 -*-
"""大盘闸门对wave盈亏比的影响（2026-11-22）—— 验证PDF"三天不新低"能否提高盈亏比。

PDF核心：大盘不出信号，个股一律不操作；三天不新低才开始试错。
这是【时间维度】闸门，区别于之前无效的【选票维度】过滤。

闸门定义（对照PDF）：
G0 无闸门（基线）
G1 大盘3天不新低：上证近3日最低价均不低于前3日最低（即不再破新低）
G2 大盘站上MA20
G3 大盘3天不新低 + 站上MA20
G4 大盘当日跌幅<1%（不在暴跌日买）

方法：wave低吸信号 + ATR出场，按信号日的大盘状态分组统计。
输出：data/_stats/wave_regime_gate_bt.json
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
from phase import phase4_indicators as PI 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr

OUT=os.path.join(ROOT,'data','_stats','wave_regime_gate_bt.json')
COST=0.3


def index_states(store):
    """上证指数状态：{date: {no_new_low3, above_ma20, day_chg}}。"""
    sn=[s for s in (store.get('sh000001',{}).get('snaps') or []) if s.get('close')]
    if len(sn)<80:
        # 退回用大盘指数别名
        for alt in ('sh000001','sz399001','sh000300'):
            sn=[s for s in (store.get(alt,{}).get('snaps') or []) if s.get('close')]
            if len(sn)>=80: break
    c=[s['close'] for s in sn]; lo=[s.get('low') or s['close'] for s in sn]
    ma20=PI.sma(c,20)
    st={}
    for i in range(60,len(sn)):
        no_low3 = all(lo[i-k]>=min(lo[max(0,i-k-3):i-k]) for k in (1,2,3)) if i>=4 else False
        st[sn[i]['date']]={'no_new_low3':no_low3,
                           'above_ma20':bool(ma20[i] and c[i]>ma20[i]),
                           'day_chg':round((c[i]/c[i-1]-1)*100,2) if c[i-1] else 0}
    return st


def main():
    store=K.load_store()
    ist=index_states(store)
    print('大盘状态日数',len(ist))
    if len(ist)<100:
        print('❌ 大盘指数数据不足，需补 sh000001'); return
    # 收集 trades（带信号日）
    groups={'G0 无闸门':[], 'G1 三天不新低':[], 'G2 站上MA20':[],
            'G3 三天不新低+MA20':[], 'G4 非暴跌日':[]}
    for board,codes in EXTRA_SECTORS.items():
        for code in codes:
            sn=[s for s in (store.get(code,{}).get('snaps') or []) if s.get('close')]
            A=build(sn) if len(sn)>=250 else None
            if not A: continue
            c=A['c']; n=A['n']; op=A['open']
            i=60
            while i<n-25-1:
                if not A['islow'][i] or A['res'][i]<2 or A['disc'][i]<3.0: i+=1; continue
                if not (op[i+1]<c[i]): i+=1; continue
                entry=i+1; buy=min(op[i+1],c[i+1])
                pnl,d=exit_atr(A,entry,buy,3,2,2,25)
                dt=sn[i]['date']
                g=ist.get(dt) or {}
                rec={'pnl':pnl-COST,'code':code,'date':dt}
                groups['G0 无闸门'].append(rec)
                if g.get('no_new_low3'): groups['G1 三天不新低'].append(rec)
                if g.get('above_ma20'): groups['G2 站上MA20'].append(rec)
                if g.get('no_new_low3') and g.get('above_ma20'): groups['G3 三天不新低+MA20'].append(rec)
                if g.get('day_chg',0)>-1: groups['G4 非暴跌日'].append(rec)
                i=entry+d+1
    def stat(tr):
        if len(tr)<20: return None
        p=[t['pnl'] for t in tr]; w=[x for x in p if x>0]; l=[abs(x) for x in p if x<0]
        return {'n':len(p),'win':round(len(w)*100.0/len(p),1),'avg':round(statistics.mean(p),2),
                'pl':round(statistics.mean(w)/statistics.mean(l),2) if w and l else 0}
    base=stat(groups['G0 无闸门'])
    print('\n=== 大盘闸门效果（基线：胜%.1f%% 盈亏比%.2f 期望%+.2f%%）==='%(base['win'],base['pl'],base['avg']))
    rows=[]
    for name,tr in groups.items():
        s=stat(tr)
        if not s: print('  %-18s 样本不足(%d)'%(name,len(tr))); continue
        keep=s['n']*100.0/base['n']
        rows.append({'gate':name,**s,'keep':round(keep,1)})
        print('  %-18s n%-5d(留%4.0f%%) 胜%5.1f%%(%+5.1f) 盈亏比%.2f(%+5.2f) 期望%+6.2f%%'%(
            name,s['n'],keep,s['win'],s['win']-base['win'],s['pl'],s['pl']-base['pl'],s['avg']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'大盘闸门对wave盈亏比影响(PDF三天不新低)','base':base,'gates':rows},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n落盘',OUT)

if __name__=='__main__': main()
