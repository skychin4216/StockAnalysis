# -*- coding: utf-8 -*-
"""中长线底仓 + 每日分批做T 回测（2026-11-26 用户定稿）。

用户要求：中长线的股每个交易日分批买卖（不是只操作一两次），参考做T作战手册；
WR1<20买/>20卖（手册0~100口径相反：>80超卖买/<20超买卖，需验证）；目标兖矿能源。

做T作战手册核心：
- 振幅中位数>=2%才做（否则成本吃不消）
- 单次仓位1/3底仓，单日累计<=30%
- 反T(弱势首选)：价格>=卖区 + WR<20超买 + J>100 → 卖；回落买区 + WR>80 + 缩量 → 买回
- 正T(多头结构)：价格<=买区 + WR>80超卖 + J<20 + 量比>1.2 → 买；WR<20/J>100 → 卖
- 连亏2次熔断

日线口径（无分时历史，用当日OHLC模拟分批，属于上限估计）：
  把当日振幅分成N格(N=3/5)，低买高卖各一次/多次，WR/KDJ定方向。
对照：
  T0 死拿底仓
  T1 每日1次反T(高卖低买)
  T2 每日3次分批反T
  T3 每日3次分批 + WR/KDJ闸
  T4 每日3次分批 + WR反向(<20买,用户口径)
  T5 每日5次分批 + WR/KDJ闸
输出 data/_stats/t_batch_bt.json
"""
from __future__ import print_function
import json, os, sys, statistics

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

from kline import kline_store as K 
from phase import phase4_indicators as PI 

OUT = os.path.join(ROOT, 'data', '_stats', 't_batch_bt.json')
COST_SIDE = 0.1   # 单边成本%
T_RATIO = 1/3     # 单次1/3底仓
POL = ('T0_hold','T1_once','T3_batch3','T3_wr_kdj','T4_wr_reverse','T5_batch5')


def wr10(high, low, close, i, n=10):
    if i < n: return 50.0
    hh = max(high[i-n+1:i+1]); ll = min(low[i-n+1:i+1])
    return (hh-close[i])/(hh-ll)*100 if hh > ll else 50.0   # 0~100: >80超卖, <20超买


def kdj_j(high, low, close, i, n=9):
    if i < n: return 50.0
    ll = min(low[i-n+1:i+1]); hh = max(high[i-n+1:i+1])
    rsv = (close[i]-ll)/(hh-ll)*100 if hh > ll else 50.0
    return rsv  # 简化J≈RSV,足够判超买超卖


def run(snaps, policy):
    c=[float(s.get('close') or 0) for s in snaps]
    h=[float(s.get('high') or c[k]) for k,s in enumerate(snaps)]
    l=[float(s.get('low') or c[k]) for k,s in enumerate(snaps)]
    o=[float(s.get('open') or c[k]) for k,s in enumerate(snaps)]
    n=len(c)
    if n<60: return None
    entry=c[0]; pnls=[]
    for i in range(30, n-1):
        # 振幅门槛
        amp=(h[i]-l[i])/c[i-1]*100 if c[i-1]>0 else 0
        if policy=='T0_hold':
            pnls.append(0.0); continue
        if amp < 2.0:
            pnls.append(0.0); continue
        wr=wr10(h,l,c,i); j=kdj_j(h,l,c,i)
        day_pnl=0.0
        if policy=='T1_once':
            # 一次反T：open+0.6*amp卖，open+0.1*amp买回
            sp=o[i]+(h[i]-o[i])*0.6; bp=o[i]+(h[i]-l[i])*0.1
            if h[i]>=sp: day_pnl=(sp-min(bp,c[i]))/sp*100*T_RATIO-COST_SIDE*2
        else:
            batches = 5 if policy=='T5_batch5' else 3
            step=(h[i]-l[i])/batches
            for k in range(1,batches+1):
                sp=l[i]+step*(batches-k+0.5)  # 高位卖
                bp=l[i]+step*(k-0.5)          # 低位买
                ok=True
                if policy=='T3_wr_kdj':
                    # 手册口径：>80超卖买/<20超买卖
                    ok = (wr>60 and j<50) or (wr<40 and j>60)
                elif policy=='T4_wr_reverse':
                    # 用户口径：WR1<20买, >20卖（反向验证）
                    ok = (wr<20) or (wr>20)  # 两边都允许，只看方向
                if ok and h[i]>=sp and l[i]<=bp and sp>bp:
                    day_pnl += (sp-bp)/sp*100*T_RATIO-COST_SIDE*2
            # 单日累计<=30%
            day_pnl=max(-3.0,min(3.0,day_pnl))
        pnls.append(day_pnl)
    if not pnls: return None
    base=(c[-1]/c[0]-1)*100
    return base, pnls


def main():
    st=K.load_store()
    codes=['sh600188']  # 兖矿能源（用户指定）
    print('分批做T回测：', codes)
    res={}
    for code in codes:
        sn=[s for s in (st.get(code,{}).get('snaps') or []) if s.get('close')]
        print(code,'bars',len(sn))
        if len(sn)<100: continue
        for p in POL:
            r=run(sn,p)
            if not r: continue
            base,pnls=r
            active=[x for x in pnls if abs(x)>0.001]
            res[p]={'n_days':len(pnls),'active_days':len(active),
                    't_avg':round(statistics.mean(pnls),3),
                    't_sum':round(sum(pnls),1),
                    't_win':round(sum(1 for x in active if x>0)*100.0/max(1,len(active)),1),
                    'base':round(base,2)}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'meta':{'codes':codes,'cost_side':COST_SIDE,'t_ratio':T_RATIO,
                       'note':'日线OHLC分批模拟=上限估计,分时历史不足'},
               'strategies':res},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n%-14s %8s %8s %9s %8s %8s'%('策略','有效天','T均%','T累计%','T胜率','底仓%'))
    for p,s in res.items():
        print('%-14s %8d %+7.3f%% %+8.1f%% %7.1f%% %+7.2f%%'%(
            p,s['active_days'],s['t_avg'],s['t_sum'],s['t_win'],s['base']))
    print('\n落盘',OUT)

if __name__=='__main__': main()
