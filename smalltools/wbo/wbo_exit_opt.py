# -*- coding: utf-8 -*-
"""选股出场优化（2026-11-27）：找最大盈亏比。

买入：WBO主战场 + 强WR(>80) + 振幅>=3%（上一轮最优 P5）
出场变量：
  - 固定持有 5/10/25/40/60 日
  - 硬止损 -5%/-7%/-10%
  - 移动止盈：从最高点回撤 3%/5%/8% 出场
  - 目标止盈 +8%/+15%/+25% 到位即走
  - 组合：止损-7% + 目标+15% + 最长60日
逐日路径用收盘价判定（可实现的日线单），成本0.2%
输出 data/_stats/wbo_exit_opt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics
HERE=TOOLS; TOOLS=os.path.dirname(HERE)
sys.path.insert(0,HERE); sys.path.insert(0,TOOLS)
ROOT=os.path.dirname(TOOLS)
from kline import kline_store as K 
from wave.wave_main_battle import is_buy as wbo_buy

OUT=os.path.join(ROOT,'data','_stats','wbo_exit_opt.json')
COST=0.2
EXITS=[]
for hd in (5,10,25,40,60):
    EXITS.append(('hold%d'%hd, dict(maxhold=hd)))
for sl in (5,7,10):
    EXITS.append(('sl%d'%sl, dict(maxhold=60, stop=-sl)))
for tp in (8,15,25):
    EXITS.append(('tp%d'%tp, dict(maxhold=60, target=tp)))
for tr in (3,5,8):
    EXITS.append(('trail%d'%tr, dict(maxhold=60, trail=tr)))
EXITS.append(('combo', dict(maxhold=60, stop=-7, target=15, trail=5)))
EXITS.append(('combo2', dict(maxhold=60, stop=-10, target=25, trail=8)))


def simulate(c, i, cfg):
    entry=c[i]; peak=entry; maxhold=cfg['maxhold']
    for k in range(1,maxhold+1):
        if i+k>=len(c): break
        px=c[i+k]
        if px>peak: peak=px
        ret=(px/entry-1)*100
        if cfg.get('stop') and ret<=cfg['stop']:
            return ret-COST
        if cfg.get('target') and ret>=cfg['target']:
            return ret-COST
        if cfg.get('trail') and peak>entry and (px/peak-1)*100<=-cfg['trail'] and ret>0:
            return ret-COST
    end=i+maxhold if i+maxhold<len(c) else len(c)-1
    return (c[end]/entry-1)*100-COST


def main():
    st=K.load_store()
    codes=[k for k in st if not k.startswith(('sh000','sz399','bj899'))][:250]
    print('出场优化 %d 只 × %d 出场规则...'%(len(codes),len(EXITS)))
    agg={name:[] for name,_ in EXITS}
    done=0
    for code in codes:
        sn=[s for s in (st.get(code,{}).get('snaps') or [])
            if s.get('close') and s.get('date','')>='2018-01-01']
        if len(sn)<120: continue
        done+=1
        c=[float(s['close']) for s in sn]; h=[float(s.get('high') or c[k]) for k,s in enumerate(sn)]
        l=[float(s.get('low') or c[k]) for k,s in enumerate(sn)]
        import statistics as _s
        WR=[50.0]*len(c); AMP=[0.0]*len(c)
        for t in range(20,len(c)):
            hh=max(h[t-9:t+1]); ll=min(l[t-9:t+1])
            WR[t]=(hh-c[t])/(hh-ll)*100 if hh>ll else 50
            AMP[t]=_s.median([(h[k]-l[k])/c[k-1]*100 for k in range(t-19,t+1) if c[k-1]>0])
        for t in range(60,len(c)-61,5):
            if WR[t]<=80 or AMP[t]<3: continue
            if not wbo_buy(sn,t): continue
            for name,cfg in EXITS:
                r=simulate(c,t,cfg)
                if abs(r)>100: continue
                agg[name].append(r)
        if done%50==0: print('  ...%d'%done,flush=True)
    res={}
    for name,a in agg.items():
        if not a: res[name]={'n':0}; continue
        pos=[x for x in a if x>0]; neg=[x for x in a if x<0]
        res[name]={'n':len(a),'avg':round(statistics.mean(a),2),
                   'win':round(len(pos)*100.0/len(a),1),
                   'pl':round(statistics.mean(pos)/abs(statistics.mean(neg)),2) if pos and neg else 0,
                   'avg_win':round(statistics.mean(pos),2) if pos else 0,
                   'avg_loss':round(statistics.mean(neg),2) if neg else 0}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    ranked=sorted(res.items(),key=lambda x:-x[1].get('pl',0))
    json.dump({'meta':{'stocks':done,'since':'2018-01-01','cost':COST,
                       'entry':'WBO + WR>80 + amp>=3'},
               'exits':res,'ranking':[k for k,v in ranked]},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n%-12s %8s %9s %8s %8s %9s %9s'%('出场','笔数','均值%','胜率%','盈亏比','均盈%','均亏%'))
    for name,s in res.items():
        if s.get('n',0)>=50:
            print('%-12s %8d %+8.2f%% %7.1f%% %8.2f %+8.2f%% %+8.2f%%'%(
                name,s['n'],s['avg'],s['win'],s['pl'],s['avg_win'],s['avg_loss']))
    print('\n落盘',OUT)

if __name__=='__main__': main()
