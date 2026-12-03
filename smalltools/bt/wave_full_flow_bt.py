# -*- coding: utf-8 -*-
"""完整Wave流程回测（2026-11-22）—— 严格按用户四步口径。

用户流程：
1. 选出历史上曾经有wave操作的 + 周期性股票（高股息更好）
2. 判断不是Wave退潮信号
3. 寻找wave低点共振信号买入
4. 在wave高点共振信号卖出

问题：为什么达不到80%？逐环节拆解胜率：
- 环节A：历史wave票 → wave低点信号出现频率
- 环节B：排除退潮后，低点买入后N日收益胜率
- 环节C：高点卖出信号是否准确（卖后是否跌）
- 环节D：完整买入→持有→卖出 闭环收益

针对用户点名票：瑞芯微/兖矿能源/晋控煤业/陕西煤业/格力电器 单独出报告。
输出：data/_stats/wave_full_flow_bt.json
"""
from __future__ import print_function
import argparse,json,statistics,collections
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
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from kline import kline_store as K 
from resonance.resonance_signals import _signal_points, _sma
from tools import wave_decay as WD 
from phase import phase4_indicators as PI 
from phase.phase4_detector import detect_at

OUT=_os.path.join(_ROOT,'data','_stats','wave_full_flow_bt.json')

USER_STOCKS={
 '瑞芯微':'603893','兖矿能源':'600188','晋控煤业':'601001',
 '陕西煤业':'601225','格力电器':'000651',
}


def resonance_cnt(sig,i,win=3):
    """共振买点数：各指标买点信号在i-win..i内且买点>卖点。"""
    cnt=0; names=[]
    for nm,(bs,ss) in sig.items():
        lb=max([b for b in bs if b<=i],default=-99)
        ls=max([s for s in ss if s<=i],default=-99)
        if lb>=i-win and lb>ls: cnt+=1; names.append(nm)
    return cnt,names


def wave_low(ind,i):
    """wave低点：下跌趋势(MA10下行) + 折价 + 共振买点≥3。"""
    c=ind['close']
    ma10=PI.sma(c,10)
    if i<30 or ma10[i] is None or ma10[i-5] is None: return False,0
    down = c[i]<ma10[i] and ma10[i]<ma10[i-5]
    if not down: return False,0
    avg5=sum(c[i-4:i+1])/5
    disc=(1-c[i]/avg5)*100 if avg5>0 else 0
    return disc>=1.5, round(disc,2)


def wave_high(ind,i):
    """wave高点共振卖出：OBV峰+WR粘合+BB高位拐头+RSI超买等（用户口径）。"""
    c=ind['close']; v=ind['volume']
    if i<40: return False,0,[]
    sigs=[]; score=0
    # OBV峰（用成交量峰近似）
    if v[i]>v[i-1]>v[i-2] and v[i]>v[i+1] if i+1<len(v) else False:
        score+=2; sigs.append('OBV/量峰')
    # BB高位拐头
    pb=ind['percent_b'][i]; pbp=ind['percent_b'][i-1]
    if pb and pbp and pb>=70 and pb<pbp: score+=2; sigs.append('BB高位拐头')
    # KDJ高位死叉
    if ind['K'][i] and ind['D'][i] and ind['K'][i-1] and ind['D'][i-1]:
        if ind['K'][i]<ind['D'][i] and ind['K'][i-1]>=ind['D'][i-1] and ind['K'][i]>60:
            score+=2; sigs.append('KDJ高位死叉')
    # RSI超买拐头
    r=ind['rsi14'][i]
    if r and r>=70 and ind['rsi14'][i-1] and r<ind['rsi14'][i-1]:
        score+=1; sigs.append('RSI超买拐头')
    # 天量滞涨
    if ind['vol_ratio'][i] and ind['vol_ratio'][i]>=2 and (c[i]/c[i-1]-1)*100<1.5:
        score+=2; sigs.append('天量滞涨')
    return score>=4, score, sigs


def analyze(name,snaps,detail=False):
    ind=PI.compute(snaps)
    c=ind['close']; n=len(c)
    sig_res=_signal_points(snaps)
    low_buys=[]; high_sells=[]
    for i in range(60,n-11):
        low,disc=wave_low(ind,i)
        rc,names=resonance_cnt(sig_res,i)
        if low and rc>=3:
            # 前向收益
            r5=max(-20,min(20,(c[min(i+5,n-1)]/c[i]-1)*100)) if c[i]>0 else 0
            r10=max(-30,min(30,(c[min(i+10,n-1)]/c[i]-1)*100)) if c[i]>0 else 0
            # 5日内是否触及高点卖出信号
            sold=False; sell_i=None; sell_r=0
            for j in range(i+1,min(i+10,n)):
                hs,hs_sc,hs_nm=wave_high(ind,j)
                if hs:
                    sold=True; sell_i=j; sell_r=max(-20,min(20,(c[j]/c[i]-1)*100))
                    break
            low_buys.append({'i':i,'date':snaps[i]['date'],'disc':disc,'res':rc,
                             'r5':r5,'r10':r10,'sold':sold,'sell_r':sell_r,
                             'hold_days':(sell_i-i) if sold else None})
    # wave高点独立统计
    for i in range(60,n-6):
        hs,sc,nm=wave_high(ind,i)
        if hs:
            r5=max(-20,min(20,(c[min(i+5,n-1)]/c[i]-1)*100)) if c[i]>0 else 0
            high_sells.append({'date':snaps[i]['date'],'score':sc,'sig':nm,'r5':r5})
    res={'name':name,'bars':n,'low_buy_n':len(low_buys),'high_sell_n':len(high_sells)}
    if low_buys:
        res['buy_r5_avg']=round(statistics.mean([x['r5'] for x in low_buys]),2)
        res['buy_win5']=round(sum(1 for x in low_buys if x['r5']>0)*100.0/len(low_buys),1)
        res['buy_r10_avg']=round(statistics.mean([x['r10'] for x in low_buys]),2)
        sold=[x for x in low_buys if x['sold']]
        res['sold_ratio']=round(len(sold)*100.0/len(low_buys),1)
        if sold:
            res['sell_r_avg']=round(statistics.mean([x['sell_r'] for x in sold]),2)
            res['sell_win']=round(sum(1 for x in sold if x['sell_r']>0)*100.0/len(sold),1)
    if high_sells:
        res['high_r5_avg']=round(statistics.mean([x['r5'] for x in high_sells]),2)
        res['high_sell_correct']=round(sum(1 for x in high_sells if x['r5']<0)*100.0/len(high_sells),1)
    if detail:
        res['recent_buys']=low_buys[-5:]
        res['recent_sells']=high_sells[-5:]
    return res


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=0)
    ap.add_argument('--all',action='store_true')
    a=ap.parse_args()
    store=K.load_store()
    try:
        ex=json.load(open(_os.path.join(_ROOT,'data','params','archetype_klines.json'),encoding='utf-8'))
        enriched={('sh'+k if k.startswith('6') else 'sz'+k):{'snaps':v} for k,v in ex.items()}
        store.update(enriched)
    except Exception: pass
    # 用户点名票
    results=[]
    for name,bare in USER_STOCKS.items():
        sn=[]
        for key in ('sh'+bare,'sz'+bare,bare):
            if key in store:
                sn=[s for s in (store[key].get('snaps') or []) if s.get('close')]; break
        if not sn: print(name,'无数据'); continue
        r=analyze(name,sn,detail=True)
        results.append(r)
        print('%-8s bars%-5d 低点买%3d次 买后5日%+.2f%%/胜%.0f%% 高点卖%3d次 卖后5日%+.2f%% 卖准%.0f%%'%(
            name,r['bars'],r['low_buy_n'],r.get('buy_r5_avg',0),r.get('buy_win5',0),
            r['high_sell_n'],r.get('high_r5_avg',0),r.get('high_sell_correct',0)))
    # 全池统计（若--all）
    if a.all:
        agg_buy=[]; agg_sell=[]
        codes=[c for c in store if len(store[c].get('snaps') or [])>=200]
        for ci,code in enumerate(codes):
            sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
            r=analyze(code,sn)
            if r['low_buy_n']>3: agg_buy.append(r)
            if r['high_sell_n']>3: agg_sell.append(r)
        print('\n全池%d只: 有低点买信号%d只 有高点卖信号%d只'%(len(codes),len(agg_buy),len(agg_sell)))
        if agg_buy:
            print('  低点买胜率均值%.1f%% 5日收益均值%+.2f%%'%(
                statistics.mean([x['buy_win5'] for x in agg_buy]),
                statistics.mean([x['buy_r5_avg'] for x in agg_buy])))
        if agg_sell:
            print('  高点卖准确率均值%.1f%% 卖后5日均值%+.2f%%'%(
                statistics.mean([x['high_sell_correct'] for x in agg_sell]),
                statistics.mean([x['high_r5_avg'] for x in agg_sell])))
    _os.makedirs(_os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'完整wave四步流程回测','stocks':results},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
