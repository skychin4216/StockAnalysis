# -*- coding: utf-8 -*-
"""涨停日共振选票 + 次日低吸挂单回测（2026-11-20 用户问「会不会挂树上」）。

场景：某日涨停(主板>=9.8% / 创业科创>=19.8%) 且 之前超跌(20日位置<=35% 或 近5日跌<=-8%)
      且 当日买共振>=5 → 次日挂低吸单(涨停日最低价附近)，触及则成交，持有N日。
对照：同样条件但非涨停日(任意涨幅) 作 baseline。
退出：持有 1/3/5 日收盘卖；另算「挂单未触及=踏空」比例。
口径：T+1 挂单、winsorize5/95、2022起、全池。

用法：python -u smalltools/first_limit.limit_up_resonance_bt.py [--max-codes 700]
输出：data/_stats/limit_up_resonance_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse, json, os, sys
HERE=TOOLS
TOOLS=os.path.dirname(HERE)
if HERE not in sys.path: sys.path.insert(0,HERE)
if TOOLS not in sys.path: sys.path.insert(0,TOOLS)
ROOT=os.path.dirname(TOOLS)
from kline import kline_store as K 
from resonance import resonance_signals as S 

OUT=os.path.join(ROOT,'data','_stats','limit_up_resonance_bt.json')
START='2022-01-01'; MIN_BARS=70

def is_limit_up(code,s0,s1):
    if not s0 or s0['close']<=0: return False
    chg=(s1['close']/s0['close']-1)*100
    lim=19.8 if code.startswith(('sz30','sh68')) else 9.8
    return chg>=lim

def oversold(snaps,i):
    c=[s['close'] for s in snaps[:i+1]]
    if len(c)<25: return False
    w=c[-20:]; hi,lo=max(w),min(w)
    pos=(c[-1]-lo)/(hi-lo)*100 if hi>lo else 50
    d5=(c[-1]/c[-6]-1)*100 if len(c)>=6 else 0
    return pos<=35 or d5<=-8

def buy_resonance(sig,i,win=3):
    cnt=0
    for nm,(bs,ss) in sig.items():
        last_b=max([b for b in bs if b<=i],default=-99)
        last_s=max([s for s in ss if s<=i],default=-99)
        if last_b>=i-win and last_b>last_s: cnt+=1
    return cnt

def stats(rets):
    if not rets: return {'n':0}
    r=sorted(rets); w=[x for x in r if x>0]; l=[x for x in r if x<0]
    lo,hi=r[int(len(r)*.05)],r[min(len(r)-1,int(len(r)*.95))]
    cl=[max(lo,min(hi,x)) for x in r]
    return {'n':len(r),'win_rate':round(len(w)*100.0/len(r),2),
            'avg_ret':round(sum(r)/len(r),3),'median_ret':round(r[len(r)//2],3),
            'pl_ratio':round((sum(w)/len(w))/(abs(sum(l)/len(l))),2) if w and l else None,
            'avg_ret_clipped':round(sum(cl)/len(cl),3)}

def run(codes,store,need_limitup):
    res={'hit':[],'miss':[],'hold':{1:[],3:[],5:[]}}
    for code in codes:
        full=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        if len(full)<MIN_BARS+10: continue
        sig=S._signal_points(full)
        n=len(full)
        i=MIN_BARS
        while i<n-6:
            d=full[i]['date']
            if d<START: i+=1; continue
            lu=is_limit_up(code,full[i-1],full[i])
            if need_limitup and not lu:
                i+=1; continue
            if not need_limitup and lu:
                i+=1; continue
            if not oversold(full,i): i+=1; continue
            br=buy_resonance(sig,i)
            if br<5: i+=1; continue
            # T+1 挂单：涨停日最低价*1.01（低吸；不追涨停价）
            entry=round(full[i]['low']*1.01,3)
            nxt=i+1
            if nxt>=n: break
            if full[nxt]['low']>entry:
                res['miss'].append(1); i=max(nxt+1,i+2); continue
            res['hit'].append(1)
            for h in (1,3,5):
                j=min(nxt+h-1,n-1)
                ret=(full[j]['close']-entry)/entry*100
                res['hold'][h].append(ret)
            i=max(nxt+6,i+2)
    return res

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=700)
    a=ap.parse_args()
    store=K.load_store()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=MIN_BARS+10][:a.max_codes]
    print('全池',len(codes),'只，2022起...')
    out={}
    for tag,lu in [('涨停日',True),('非涨停对照',False)]:
        r=run(codes,store,lu)
        hits=sum(r['hit']); miss=sum(r['miss'])
        out[tag]={'信号数':hits+miss,'成交数':hits,'踏空数':miss,
                  '成交率%':round(hits*100.0/(hits+miss),2) if hits+miss else 0,
                  '持有收益':{str(h):stats(v) for h,v in r['hold'].items()}}
        print(tag,'信号',hits+miss,'成交',hits,'踏空',miss,
              '成交率',out[tag]['成交率%'],
              '| T+1均',out[tag]['持有收益']['1'].get('avg_ret'),
              '胜',out[tag]['持有收益']['1'].get('win_rate'),
              '| T+3均',out[tag]['持有收益']['3'].get('avg_ret'),
              '| T+5均',out[tag]['持有收益']['5'].get('avg_ret'))
    doc={'note':'超跌+涨停+买共振>=5+次日低吸挂单(涨停日最低*1.01)回测; 2022起全池; 对照非涨停',
         'groups':out}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    with open(OUT,'w',encoding='utf-8') as f: json.dump(doc,f,ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
