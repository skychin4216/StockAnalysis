# -*- coding: utf-8 -*-
"""共振选股 + 持仓做T 组合回测（2026-11-20 用户「大回测看效果」）。

数据源：kline_store 全历史日K（QMT 外部 API 未开，见手册§8）。无未来函数。
流程：
  1. 每日扫候选：龙头/热门池 + 买共振>=3 + 质量分排序（与生产 _resonance_executor 同口径简化版）；
  2. 每日最多选1只、持仓最多3只、持有最长10日；
  3. 持仓期间按 T-1 预测区间(predict_range)做T：次日 low<=pred_low 低吸、high>=pred_high 高抛，
     一轮做T收益 = (pred_high-pred_low)/close，只有双边界都触达才计（保守）；
  4. 对比：纯持有收益 vs 叠加做T收益；统计胜率/均收益/盈亏比。
输出：data/_stats/select_t_combo_bt.json
"""
from __future__ import print_function
import argparse,json,os,sys,statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
if ROOT not in sys.path: sys.path.insert(0,ROOT)
from kline import kline_store as K 
from resonance import resonance_signals as S 
from resonance import resonance_quality as Q 
from resonance import resonance_pool as P 
from t.t_range import predict_range

OUT=os.path.join(ROOT,'data','_stats','select_t_combo_bt.json')
START='2022-01-01'; MIN_BARS=80; MAX_HOLD=10; MAX_POS=3

def buy_res(sig,i,win=3):
    cnt=0
    for nm,(bs,ss) in sig.items():
        lb=max([b for b in bs if b<=i],default=-99); ls=max([s for s in ss if s<=i],default=-99)
        if lb>=i-win and lb>ls: cnt+=1
    return cnt

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=300)
    ap.add_argument('--start',default=START)
    a=ap.parse_args()
    store=K.load_store()
    # 候选池：与生产同源（龙头/热门/概念）
    pool=set(c for c,_ in P.pool_codes(store))
    codes=[c for c in pool if len(store.get(c,{}).get('snaps') or [])>=MIN_BARS+12][:a.max_codes]
    print('候选池',len(codes),'只，',a.start,'起...')
    snap=Q.load_snapshot()
    # 预计算每票信号
    data={}
    for ci,code in enumerate(codes):
        full=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        if len(full)<MIN_BARS+12: continue
        sig=S._signal_points(full)
        br={}
        for i in range(MIN_BARS,len(full)):
            b=buy_res(sig,i)
            if b>=3: br[i]=b
        if br: data[code]=(full,br)
        if (ci+1)%100==0: print(' 预处理',ci+1,'/',len(codes))
    # 按日期模拟
    all_dates=sorted(set(s['date'] for full,_ in data.values() for s in full))
    all_dates=[d for d in all_dates if d>=a.start]
    positions={}   # code -> {entry_i, entry_px, hold_days, t_gain}
    hold_ret=[]; combo_ret=[]; t_count=0
    for di,date in enumerate(all_dates):
        # 持仓管理：到期/止盈止损平仓
        for code in list(positions):
            pos=positions[code]
            full=data[code][0]
            idx=next((k for k,s in enumerate(full) if s['date']==date),None)
            if idx is None or idx<=pos['entry_i']: continue
            held=idx-pos['entry_i']
            cur=full[idx]['close']
            r=(cur/pos['entry_px']-1)*100
            if r<=-5 or r>=8 or held>=MAX_HOLD or di==len(all_dates)-1:
                hold_ret.append(r)
                combo_ret.append(r+pos['t_gain'])
                if pos['t_gain']>0: t_count+=1
                del positions[code]
                continue
            # 盘中做T（用T-1预测区间，无未来函数）
            if idx>=21:
                pr=predict_range(full[:idx], lookback=20)
                if pr.get('enough') and pr.get('pred_low') and pr.get('pred_high'):
                    lo,hi=pr['pred_low'],pr['pred_high']
                    day=full[idx]
                    if day['low']<=lo and day['high']>=hi and cur>0:
                        gain=(hi-lo)/cur*100*0.5   # 半个振幅算一轮T(保守)
                        pos['t_gain']+=gain
        # 新开仓：每天最多1只，持仓不超MAX_POS
        if len(positions)<MAX_POS:
            cands=[]
            for code,(full,br) in data.items():
                if code in positions: continue
                idx=next((k for k,s in enumerate(full) if s['date']==date),None)
                if idx is None or idx not in br or idx+1>=len(full): continue
                # 次日开盘买入（避免当日收盘价未来）
                entry=full[idx+1]['open']
                if entry<=0: continue
                trend='向下' if full[idx]['close']<sum(s['close'] for s in full[idx-9:idx+1])/10 else '向上'
                sc=Q.score_candidate(code,full[:idx+1],{'code':code},trend,0,50,2,br[idx],snap)['score']
                cands.append((sc,code,idx,entry))
            if cands:
                cands.sort(reverse=True)
                sc,code,idx,entry=cands[0]
                positions[code]={'entry_i':idx+1,'entry_px':entry,'t_gain':0.0}
    def stat(r):
        if not r: return {'n':0}
        s=sorted(r); w=[x for x in s if x>0]; l=[x for x in s if x<0]
        return {'n':len(s),'win_rate':round(len(w)*100.0/len(s),2),
                'avg_ret':round(statistics.mean(s),3),'median':round(statistics.median(s),3),
                'pl_ratio':round((statistics.mean(w))/abs(statistics.mean(l)),2) if w and l else None}
    out={'note':'共振选股+持仓做T组合回测; 每日选1只/最多持3只/最长10日; T按T-1预测区间双边界触达计(保守半幅); kline_store; '+a.start+'起',
         'pool':len(codes),'days':len(all_dates),
         'pure_hold':stat(hold_ret),'with_T':stat(combo_ret),
         'T触发笔数':t_count,
         'T增益均值':round(statistics.mean([c-h for c,h in zip(combo_ret,hold_ret)]),3) if combo_ret else 0}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    with open(OUT,'w',encoding='utf-8') as f: json.dump(out,f,ensure_ascii=False,indent=2)
    print('纯持有:',out['pure_hold'])
    print('叠加做T:',out['with_T'])
    print('T增益均值:',out['T增益均值'],'个百分点; T触发',t_count,'笔')
    print('落盘',OUT)

if __name__=='__main__': main()
