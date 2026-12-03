# -*- coding: utf-8 -*-
"""Wave特性历史统计（2026-11-22 任务5）—— 找"同一主力反复操作"的票。

用户洞察：同样的股票、同样的主力去拉升，操作手法差不多。
统计每只票历史上：
- wave事件频率（下跌趋势+折价≥1.5%+共振≥3 = wave_allow特征）
- wave事件后续收益（5/10/20日）
- 手法一致性（wave事件的形态相似度：折价深度/下跌斜率/反弹幅度）
输出：data/_stats/wave_history_stats.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse,json,os,sys,statistics

HERE=TOOLS
TOOLS=os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT=_bs_path.ensure_path()
from kline import kline_store as K 
from resonance.resonance_signals import _sma, _signal_points

OUT=os.path.join(ROOT,'data','_stats','wave_history_stats.json')


def wave_events(snaps):
    """检测wave_allow事件：下跌趋势(MA10下行)+折价+共振买点。"""
    c=[s['close'] for s in snaps]
    n=len(c)
    if n<60: return []
    sig=_signal_points(snaps)
    ma10=_sma(c,10)
    events=[]
    for i in range(30,n-21):
        if ma10[i] is None or ma10[i-5] is None: continue
        # 下跌趋势：收盘<MA10 且 MA10下行
        down = c[i]<ma10[i] and ma10[i]<ma10[i-5]
        if not down: continue
        # 折价：收盘<=近5日均价*0.985
        avg5=sum(c[i-4:i+1])/5
        disc=(1-c[i]/avg5)*100 if avg5>0 else 0
        if disc<1.5: continue
        # 共振买点
        cnt=0
        for nm,(bs,ss) in sig.items():
            lb=max([b for b in bs if b<=i],default=-99)
            ls=max([s for s in ss if s<=i],default=-99)
            if lb>=i-3 and lb>ls: cnt+=1
        if cnt<3: continue
        # 手法特征：折价深度/下跌斜率/后续反弹
        ret5=max(-20,min(20,(c[i+5]/c[i]-1)*100)) if c[i]>0 else 0
        ret20=max(-30,min(30,(c[i+20]/c[i]-1)*100)) if c[i]>0 else 0
        slope=(ma10[i]/ma10[i-5]-1)*100
        events.append({'i':i,'date':snaps[i]['date'],'disc':round(disc,2),
                       'slope':round(slope,2),'ret5':round(ret5,2),'ret20':round(ret20,2),
                       'resonance':cnt})
    return events


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=400)
    a=ap.parse_args()
    store=K.load_store()
    codes=list(store.keys())[:a.max_codes]
    out=[]
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        ev=wave_events(sn)
        if len(ev)<3: continue
        rets5=[e['ret5'] for e in ev]; rets20=[e['ret20'] for e in ev]
        wins=sum(1 for r in rets5 if r>0)
        # 手法一致性：折价深度的标准差越小=手法越稳定
        discs=[e['disc'] for e in ev]
        consist=round(statistics.mean(discs)/(statistics.pstdev(discs)+0.5),2) if len(discs)>2 else 0
        out.append({'code':code,'n_wave':len(ev),
                    'avg5':round(statistics.mean(rets5),2),
                    'avg20':round(statistics.mean(rets20),2),
                    'win5':round(wins*100.0/len(ev),1),
                    'consistency':consist,
                    'n_effective':sum(1 for r in rets5 if r>1),
                    'avg_disc':round(statistics.mean(discs),2),
                    'last':ev[-1]['date']})
        if (ci+1)%100==0: print(' ',ci+1,'/',len(codes))
    # 排序：按 wave次数×胜率×一致性 综合
    for r in out:
        eff_ratio=r['n_effective']/max(1,r['n_wave'])
        r['eff_ratio']=round(eff_ratio,3)
        r['score']=round(eff_ratio*100+r['win5']*0.2+r['consistency']*2+r['avg5']*0.3,2)
    out.sort(key=lambda x:-x['score'])
    print('\n=== Wave特性最强的30只 ===')
    for r in out[:30]:
        print('%-12s wave%3d次 胜%.0f%% 5日%+.2f%% 20日%+.2f%% 一致%.1f 分%.1f'%(
            r['code'],r['n_wave'],r['win5'],r['avg5'],r['avg20'],r['consistency'],r['score']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'Wave特性历史统计；下跌+折价+共振买点；2008起全池%d只'%len(codes),
               'top':out},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT,'共',len(out),'只有wave')

if __name__=='__main__': main()
