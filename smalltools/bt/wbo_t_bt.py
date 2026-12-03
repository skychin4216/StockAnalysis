# -*- coding: utf-8 -*-
"""高息底仓 + WR/BB/OBV/ATR 综合做T 回测 v2（2026-11-27）。

v1 有假象：用当日 high/low 同时判断「高抛+低吸」两腿成交，等于偷看
「先冲高后回落」的顺序（日线 OHLC 无法知道谁先出现）→ 100%胜率。

v2 严格口径（真实可执行、无顺序假设）：
  t-1 收盘算 WR10 / %B / OBV / ATR14 / 振幅中位数（全部历史数据）
  反T: 预计冲高回落 → 当日挂 sp=open+0.6*ATR 卖T仓，触发则【尾盘收盘价买回】
       若未触发则不卖（收益0）。预测错(收盘更高)即亏损。
  正T: 预计探底回升 → 当日挂 bp=open-0.6*ATR 买T仓，触发则【尾盘收盘价平仓】
       未触发则不买。
  T仓=底仓1/3，底仓永留；双边成本0.2%。
  这样 alpha 完全来自「WR+BB+OBV 能否预测当日的冲高回落/探底回升」。

对照：T1纯WR / T2 WR+%B / T3 WR+%B+OBV / T4综合+ATR / T5综合+强振幅 / T6随机信号(安慰剂)
输出 data/_stats/wbo_t_bt.json
"""
from __future__ import print_function
import json, statistics, random
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from kline import kline_store as K 

OUT = _os.path.join(_ROOT, 'data', '_stats', 'wbo_t_bt.json')
COST = 0.2
T_RATIO = 1.0/3
POL = ('T0_hold','T1_wr','T2_wr_bb','T3_wr_bb_obv','T4_full_atr','T5_full_amp','T6_random')


def indicators_at(c, h, l, v, t):
    """截至 t 日(含)的指标。为效率，OBV/ATR 由调用方增量传入。"""
    raise NotImplementedError


def build_series(c, h, l, v):
    """一次性预计算全序列指标（每个位置只用截至该位置的历史数据）。"""
    n = len(c)
    WR=[50.0]*n; PB=[50.0]*n; AMP=[0.0]*n; ATR=[0.0]*n
    UP=[False]*n; DN=[False]*n
    obv=[0.0]*n
    for k in range(1,n):
        obv[k]=obv[k-1]+(v[k] if c[k]>c[k-1] else (-v[k] if c[k]<c[k-1] else 0.0))
    for t in range(n):
        if t >= 10:
            hh=max(h[t-9:t+1]); ll=min(l[t-9:t+1])
            WR[t]=(hh-c[t])/(hh-ll)*100 if hh>ll else 50.0
        if t >= 19:
            w=c[t-19:t+1]; m=sum(w)/20.0
            sd=(sum((x-m)**2 for x in w)/20.0)**0.5
            PB[t]=(c[t]-(m-2*sd))/(4*sd)*100 if sd>1e-9 else 50.0
            amps=[(h[k]-l[k])/c[k-1]*100 for k in range(t-19,t+1) if c[k-1]>0]
            AMP[t]=statistics.median(amps) if amps else 0.0
        if t >= 14:
            trs=[max(h[k]-l[k],abs(h[k]-c[k-1]),abs(l[k]-c[k-1])) for k in range(t-13,t+1)]
            ATR[t]=sum(trs)/len(trs)
        if t >= 7:
            UP[t] = obv[t]>obv[t-1] and obv[t-1]<=min(obv[t-6:t])
            DN[t] = obv[t]<obv[t-1] and obv[t-1]>=max(obv[t-6:t])
    return WR,PB,AMP,ATR,UP,DN


def signal(wr,pb,up,dn,amp,pol,rng):
    if rng is not None:
        return 'RTS' if rng.random()<0.5 else 'BUY'
    if pol=='T1_wr':
        return 'RTS' if wr<20 else ('BUY' if wr>80 else None)
    if pol=='T2_wr_bb':
        if wr<20 and pb>70: return 'RTS'
        if wr>80 and pb<30: return 'BUY'
        return None
    if pol=='T3_wr_bb_obv':
        if wr<20 and pb>70 and dn: return 'RTS'
        if wr>80 and pb<30 and up: return 'BUY'
        return None
    if amp < 2.0: return None
    if wr<20 and pb>70 and dn: return 'RTS'
    if wr>80 and pb<30 and up: return 'BUY'
    return None


def main():
    st=K.load_store()
    codes=[k for k in st if not k.startswith(('sh000','sz399','bj899'))][:300]
    print('回测 %d 只 2018起 WR+BB+OBV+ATR 综合做T (尾盘平T仓,无顺序假设)...'%len(codes))
    per={p:[] for p in POL}      # 单笔收益
    bystock={p:[] for p in POL}  # 每票累计
    base_all=[]
    done=0
    for code in codes:
        sn=[s for s in (st.get(code,{}).get('snaps') or [])
            if s.get('close') and s.get('date','')>='2018-01-01']
        if len(sn)<120: continue
        done+=1
        c=[float(s['close']) for s in sn]
        h=[float(s.get('high') or c[k]) for k,s in enumerate(sn)]
        l=[float(s.get('low') or c[k]) for k,s in enumerate(sn)]
        v=[float(s.get('volume') or 0) for k,s in enumerate(sn)]
        o=[float(s.get('open') or c[k]) for k,s in enumerate(sn)]
        base_all.append((c[-1]/c[0]-1)*100)
        WR,PB,AMP,ATR,UP,DN=build_series(c,h,l,v)
        sums={p:0.0 for p in POL}
        rng=random.Random(abs(hash(code))%100000)
        for t in range(30,len(sn)-1):
            # t-1 收盘指标 → t 日挂单
            wr,pb,amp,atr,up,dn = WR[t-1],PB[t-1],AMP[t-1],ATR[t-1],UP[t-1],DN[t-1]
            if amp<0.01 or atr<=0: continue
            op,hi,lo,cl=o[t],h[t],l[t],c[t]
            if op<=0: continue
            d=max(0.6*atr/op*100,0.4); d=min(d,3.0)
            for p in POL:
                if p=='T0_hold': continue
                sd=signal(wr,pb,up,dn,amp,p,rng if p=='T6_random' else None)
                if p=='T5_full_amp' and amp<3.0: continue
                if not sd: continue
                if sd=='RTS':
                    sp=op*(1+d/100)
                    if hi<sp: continue          # 没冲高，不卖
                    ret=(sp-cl)/sp*100         # 尾盘收盘价买回
                else:
                    bp=op*(1-d/100)
                    if lo>bp: continue          # 没探底，不买
                    ret=(cl-bp)/bp*100         # 尾盘平T仓
                r=ret*T_RATIO-COST
                if abs(r)>30: continue          # 剔除复权脏点
                per[p].append(r); sums[p]+=r
        for p in POL:
            if p!='T0_hold': bystock[p].append(sums[p])
        if done%50==0: print('  ...%d'%done,flush=True)
    res={}
    b=statistics.mean(base_all) if base_all else 0
    for p in POL:
        a=per[p]
        res[p]={'n_trades':len(a),
                'per_trade_avg':round(statistics.mean(a),3) if a else 0,
                'per_trade_win':round(sum(1 for x in a if x>0)*100.0/len(a),1) if a else 0,
                'per_trade_pl':round(statistics.mean([x for x in a if x>0])/abs(statistics.mean([x for x in a if x<0])),2)
                                 if any(x>0 for x in a) and any(x<0 for x in a) else 0,
                't_sum_per_stock':round(statistics.mean(bystock[p]),2) if bystock[p] else 0,
                'total_avg':round(b+statistics.mean(bystock[p]),2) if bystock[p] else b}
    _os.makedirs(_os.path.dirname(OUT),exist_ok=True)
    json.dump({'meta':{'stocks':done,'since':'2018-01-01','cost':COST,'t_ratio':T_RATIO,
                       'caliber':'盘前历史指标挂单,触发后尾盘收盘平T仓(无high/low顺序假设),底仓永留'},
               'base_avg':round(b,2),'strategies':res},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n%-16s %9s %10s %9s %7s %11s'%('策略','笔数','单笔均%','单笔胜%','盈亏比','每票累计%'))
    for p,s in res.items():
        print('%-16s %9d %+9.3f%% %8.1f%% %7.2f %+10.2f%%'%(
            p,s['n_trades'],s['per_trade_avg'],s['per_trade_win'],s['per_trade_pl'],s['t_sum_per_stock']))
    print('\n底仓死拿 %+.2f%%'%b)
    print('落盘',OUT)

if __name__=='__main__': main()
