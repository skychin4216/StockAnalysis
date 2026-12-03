# -*- coding: utf-8 -*-
"""四阶段识别器回测（2026-11-22）—— 验证按阶段操作的收益。

规则（手册§七）：建仓→建仓、主升→持有、见顶→减仓、退潮→空仓。
回测：逐日判阶段，统计各阶段后5/10日收益；并对比"阶段策略"(主升持有/见顶退潮空仓)
      vs "一直持有" 的收益差。
输出：data/_stats/phase4_bt.json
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
from phase import phase4_indicators as PI 
from phase.phase4_detector import detect_at

OUT=os.path.join(ROOT,'data','_stats','phase4_bt.json')


def stat(a):
    if not a: return {'n':0,'avg':0,'win':0}
    return {'n':len(a),'avg':round(statistics.mean(a),3),
            'win':round(sum(1 for x in a if x>0)*100.0/len(a),1)}


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=200)
    a=ap.parse_args()
    store=K.load_store()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=200][:a.max_codes]
    G={p:{h:[] for h in (5,10)} for p in ('建仓','主升','见顶','退潮','震荡')}
    strat=[]; hold=[]
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        if len(sn)<200: continue
        ind=PI.compute(sn); c=ind['close']; n=len(c)
        for i in range(60,n-11):
            r=detect_at(ind,i); ph=r['phase']
            for h in (5,10):
                ret=(c[min(i+h,n-1)]/c[i]-1)*100
                G[ph][h].append(ret)
            # 阶段策略：主升/建仓持有，见顶/退潮空仓（收益0）
            active = ph in ('主升','建仓')
            strat.append((c[i+10]/c[i]-1)*100 if active else 0.0)
            hold.append((c[i+10]/c[i]-1)*100)
        if (ci+1)%100==0: print(' ',ci+1,'/',len(codes))
    out={p:{str(h):stat(v) for h,v in d.items()} for p,d in G.items()}
    print('\n=== 各阶段后5/10日收益 ===')
    for p,g in out.items():
        print('%-6s 5d n=%-6d %+6.2f%%胜%.0f%% | 10d %+6.2f%%'%(p,g['5']['n'],g['5']['avg'],g['5']['win'],g['10']['avg']))
    print('\n=== 阶段策略 vs 一直持有(10日) ===')
    print('阶段策略 %+.3f%% | 一直持有 %+.3f%% | 差 %+.3f%%'%(
        statistics.mean(strat),statistics.mean(hold),statistics.mean(strat)-statistics.mean(hold)))
    doc={'note':'四阶段识别器回测; 阶段策略=主升/建仓持有、见顶/退潮空仓; 2008起%d只'%len(codes),
         'phases':out,'strategy':{'phase':round(statistics.mean(strat),3),
                                  'hold':round(statistics.mean(hold),3)}}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump(doc,open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
