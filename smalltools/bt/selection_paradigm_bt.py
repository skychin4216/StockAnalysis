# -*- coding: utf-8 -*-
"""选股范式A/B/C回测（2026-11-22）—— 原始思路 vs 新加权 vs 纯新思路。

问题：Wave加权/BB加权/四阶段接入后，原始共振+质量分思路还有必要吗？全转新思路吗？
三组：
  A 原始   = quality.score_candidate (趋势+有效+基本面) + 共振数
  B 当前   = A + BB加成 + Wave历史加权
  C 纯新   = Wave历史加权 + BB加成 + 四阶段建仓加分（不用quality）
方法：全池2008起，每个有共振买点的票算三组分数，选top1/日，看前向5/10日收益。
输出：data/_stats/selection_paradigm_bt.json
"""
from __future__ import print_function
import argparse,json,os,sys,statistics,collections
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,HERE); ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
from kline import kline_store as K 
from resonance.resonance_signals import _signal_points
from resonance import resonance_quality as Q 
from resonance import resonance_trade as RT 
from signals import bb_pick_boost as BBB 
from wave import wave_boost as WB 
from phase import phase4_indicators as PI 
from phase.phase4_detector import detect_at

OUT=os.path.join(ROOT,'data','_stats','selection_paradigm_bt.json')


def stat(a):
    if not a: return {'n':0,'avg':0,'win':0}
    s=sorted(a); k=max(1,len(s)//20)
    cl=s[k:len(s)-k] if len(s)>2*k else s
    return {'n':len(a),'avg':round(statistics.mean(s),3),
            'win':round(sum(1 for x in a if x>0)*100.0/len(a),1),
            'avg_clip':round(statistics.mean(cl),3)}


def buy_res(sig,i,win=3):
    cnt=0
    for nm,(bs,ss) in sig.items():
        lb=max([b for b in bs if b<=i],default=-99); ls=max([s for s in ss if s<=i],default=-99)
        if lb>=i-win and lb>ls: cnt+=1
    return cnt


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=300)
    a=ap.parse_args()
    store=K.load_store()
    snap=Q.load_snapshot()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=100][:a.max_codes]
    # 每日候选：三组分数
    byday=collections.defaultdict(lambda: {'A':[],'B':[],'C':[]})
    print('全池',len(codes),'只...')
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        if len(sn)<100: continue
        sig=_signal_points(sn); ind4=PI.compute(sn)
        wave_sc,wave_rs=WB.boost(code,cur_wave=False)
        bb_sc_cache={}
        for i in range(60,len(sn)-11):
            d=sn[i]['date']
            if d<'2022-01-01': continue
            br=buy_res(sig,i)
            if br<3: continue
            # 前向10日收益
            ret=(sn[min(i+10,len(sn)-1)]['close']/sn[i]['close']-1)*100
            # A 原始：质量分（简化用quality.score_candidate）
            try:
                q=Q.score_candidate(code,sn[:i+1],{'code':code},'',0,50,2,br,snap)['score']
            except Exception:
                q=0
            a_sc=q+br*0.5
            # B 当前：A + BB + Wave
            bb=BBB.boost(sn[max(0,i-120):i+1])
            b_sc=a_sc+bb['delta']+wave_sc
            # C 纯新：Wave + BB + 四阶段建仓（不用quality）
            ph=detect_at(ind4,i)
            phase_sc=3 if ph['phase']=='建仓' else (-3 if ph['phase'] in ('见顶','退潮') else 0)
            c_sc=wave_sc+bb['delta']+phase_sc+br*0.5
            byday[d]['A'].append((a_sc,ret))
            byday[d]['B'].append((b_sc,ret))
            byday[d]['C'].append((c_sc,ret))
        if (ci+1)%100==0: print(' ',ci+1,'/',len(codes))
    res={k:[] for k in ('A','B','C')}
    for d,v in byday.items():
        for k in ('A','B','C'):
            if not v[k]: continue
            best=max(v[k],key=lambda x:x[0])
            res[k].append(best[1])
    out={k:stat(v) for k,v in res.items()}
    names={'A':'原始(质量+共振)','B':'当前(+BB+Wave)','C':'纯新(Wave+BB+四阶段)'}
    print('\n=== 每日top1前向10日收益 ===')
    for k,v in out.items():
        print('%-22s n=%-5d 均%+.3f%% 胜%.1f%% 稳健%+.3f%%'%(names[k],v['n'],v['avg'],v['win'],v['avg_clip']))
    doc={'note':'选股范式A/B/C回测 2022起全池%d只; 每日各选top1'%len(codes),
         'groups':{names[k]:v for k,v in out.items()}}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump(doc,open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
