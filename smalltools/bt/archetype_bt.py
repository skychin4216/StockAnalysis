# -*- coding: utf-8 -*-
"""分类专属引擎回测验证（2026-11-21 阶段4）—— 必须优于默认才采纳。

对比：按股票类型用专属信号引擎 vs 全用默认引擎(_swing_signal)，
在各类样本上前向5/10日收益（买后涨、卖后跌取反）、胜率、信号数。
输出：data/_stats/archetype_bt.json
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
from swing import swing_indicators as SI 
from swing import swing_signal as SS 
from signals import archetype_signal as AS 

OUT=os.path.join(ROOT,'data','_stats','archetype_bt.json')


def stat(a):
    if not a: return {'n':0,'avg':0,'win':0}
    s=sorted(a); w=[x for x in a if x>0]
    return {'n':len(a),'avg':round(statistics.mean(a),3),'win':round(len(w)*100.0/len(a),1)}


def evaluate(snaps, shape, h=5):
    """返回 (专属收益列表, 默认收益列表)。"""
    ind=SI.compute(snaps)
    c=ind['close']; n=len(c)
    own=[]; dflt=[]
    for i in range(40,n-h-1):
        r=(c[min(i+h,n-1)]/c[i]-1)*100 if c[i]>0 else 0
        # 专属引擎（逐日调用，传i）
        s_own=AS.signal(snaps,shape=shape,i=i,ind=ind)
        s_def=SS.state_at(ind,i,{})
        for s,acc in ((s_own,own),(s_def,dflt)):
            a=s.get('action')
            if a in ('HALF','CLEAR'): acc.append(-r)
            elif a in ('BUILD','PROBE'): acc.append(r)
    return own,dflt


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=120)
    a=ap.parse_args()
    store=K.load_store()
    # 合并专题库
    try:
        extra=json.load(open(os.path.join(ROOT,'data','params','archetype_klines.json'),encoding='utf-8'))
        store.update({k:{'snaps':v} for k,v in extra.items()})
    except Exception: pass
    arch=json.load(open(os.path.join(ROOT,'data','params','archetypes.json'),encoding='utf-8'))
    # 按形态分组取样本
    by_shape={}
    for r in arch.get('stocks',[]):
        by_shape.setdefault(r['shape'],[]).append(r['code'])
    print('形态分组',{k:len(v) for k,v in by_shape.items()})
    results={}
    for shape,codes in by_shape.items():
        own_all=[]; def_all=[]
        used=0
        for code in codes[:a.max_codes]:
            bare=code[2:] if code[:2].isalpha() else code
            sn=store.get(bare,{}).get('snaps') or store.get(code,{}).get('snaps') or []
            sn=[s for s in sn if s.get('close')]
            if len(sn)<100: continue
            o,d=evaluate(sn,shape,h=5)
            own_all+=o; def_all+=d; used+=1
        so=stat(own_all); sd=stat(def_all)
        results[shape]={'stocks':used,'own':so,'default':sd,
                        'delta':round(so['avg']-sd['avg'],3)}
        print('%-10s %d只 专属%+.3f(n=%d,胜%.0f%%) 默认%+.3f(n=%d,胜%.0f%%) 差%+.3f'%(
            shape,used,so['avg'],so['n'],so['win'],sd['avg'],sd['n'],sd['win'],so['avg']-sd['avg']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'分类专属引擎vs默认，前向5日，2024起；卖点收益取反','results':results},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
