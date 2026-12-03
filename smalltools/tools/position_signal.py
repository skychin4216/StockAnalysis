# -*- coding: utf-8 -*-
"""中长线五维信号打分 + 分级仓位（2026-11-29 §130）。

方案源 docs/持仓管理/中长线分级操盘方案_20261129.md（8条web参考+同花顺波段雷达）。
五维 T趋势/M动能/V量能/P位置/W形态，各 -2~+2，总分 S∈[-10,+10]。
硬信号（wave峰拐卖/吊灯破位/板块崩塌/硬止损-12%）优先于打分。

档位：
  A4 加仓(S>=+4 + 回撤-3/-6 或放量突破) / A3 满仓(S>=+3强趋势) /
  A2 减1/3(S 0~+2 顶背离+放量滞涨) / A1 减1/2(S -3~-1 破MA20+OBV峰拐) /
  A0 清仓(硬信号) / A5 回补(%B谷拐+OBV谷拐 或 wave is_buy B)

本模块为单一事实源，APK PositionSignal.kt 镜像同口径。
"""
from __future__ import print_function
import sys, os
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)


def _sma(x,n):
    return sum(x[-n:])/n if len(x)>=n else (sum(x)/len(x) if x else 0)


def _rsi(c,n=14):
    if len(c)<n+1: return 50
    g=sum(max(c[k]-c[k-1],0) for k in range(len(c)-n,len(c)))
    l=sum(max(c[k-1]-c[k],0) for k in range(len(c)-n,len(c)))
    return 100*g/(g+l) if g+l else 50


def _kdj_j(h,l,c,n=9):
    K=D=50.0
    for t in range(n-1,len(c)):
        hh=max(h[t-n+1:t+1]); ll=min(l[t-n+1:t+1])
        rsv=(c[t]-ll)/(hh-ll)*100 if hh>ll else 50.0
        K=(2*K+rsv)/3; D=(2*D+K)/3
    return 3*K-2*D


def _macd(c, fast=12, slow=26, sig=9):
    if len(c)<slow+sig: return 0,0,0
    def ema(vals,n):
        k=2.0/(n+1); e=vals[0]
        for v in vals[1:]: e=v*k+e*(1-k)
        return e
    ef=ema(c,fast); es=ema(c,slow); dif=ef-es
    return dif, dif, dif  # 简化：dif/dea/hist 用 dif 代理（趋势方向足够）


def _obv_turn_down(c,v,i):
    """OBV 峰拐向下：OBV[i-1]为近6日最高 且 OBV[i]<OBV[i-1]。"""
    if i<30: return False
    obv=[0.0]*(i+1)
    for t in range(1,i+1):
        obv[t]=obv[t-1]+(v[t] if c[t]>c[t-1] else (-v[t] if c[t]<c[t-1] else 0))
    win=obv[max(0,i-6):i+1]
    return obv[i-1]>=max(win) and obv[i]<obv[i-1]


def _pb(c,i,n=20):
    if i<n: return 50
    w=c[i-n+1:i+1]; hi=max(w); lo=min(w)
    return (c[i]-lo)/(hi-lo)*100 if hi>lo else 50


def _atr(h,l,c,n=14):
    if len(c)<n+1: return 0
    return sum(h[k]-l[k] for k in range(len(c)-n,len(c)))/n


def score_snapshot(snaps, i=None, peak=None):
    """返回 (S, dims, hard_flags)。i 默认末根；peak=持仓期最高价(吊灯用)。"""
    s=snaps if i is None else snaps[:i+1]
    if len(s)<60: return 0, {}, []
    c=[float(x['close']) for x in s]; h=[float(x['high']) for x in s]
    l=[float(x['low']) for x in s]; v=[float(x.get('volume') or 0) for x in s]
    i=len(s)-1
    ma5=_sma(c,5); ma10=_sma(c,10); ma20=_sma(c,20); ma60=_sma(c,60)
    ma20_prev=_sma(c[:-5],20) if len(c)>=25 else ma20
    dif,_,_=_macd(c)
    j=_kdj_j(h,l,c); rsi=_rsi(c)
    amt20=sum(v[-20:])/20; amt=v[i]/amt20 if amt20 else 1
    pb=_pb(c,i)
    hi60=max(h[max(0,i-59):i+1]); pos60=c[i]/hi60-1 if hi60 else 0
    # T 趋势
    T=2 if (ma5>ma10>ma20>ma60 and ma20>ma20_prev and dif>0) else (-2 if (ma20<ma20_prev and c[i]<ma20 and dif<0) else 0)
    # M 动能（超卖/超买不单独触发）
    M=2 if (j<20 and rsi<35 and T>=0) else (-2 if (j>100 or rsi>70) else 0)
    # V 量能（放量滞涨 or OBV峰拐 → -2；温和放量+OBV同步 → +2）
    chg=(c[i]/c[i-1]-1)*100
    V=-2 if ((amt>1.5 and chg<1) or _obv_turn_down(c,v,i)) else (2 if (1.0<=amt<=1.5 and T>=0) else 0)
    # P 位置（%B谷/峰 + pos60）
    P=2 if (pb<=35 and pos60<0) else (-2 if (pb>=65 and pos60>=0.2) else 0)
    # W 形态（wave 峰拐卖 = 硬清仓信号）
    hard=[]
    try:
        from wave.wave_main_battle import is_sell as _ws, is_buy as _wb
        if _ws(s): hard.append('WAVE_PEAK_SELL')
        elif _wb(s, scheme='B'): W=2
        else: W=0
    except Exception:
        W=0
    # 吊灯破位
    if peak and _atr(h,l,c) and c[i] < peak - 2*_atr(h,l,c): hard.append('CHANDELIER_BREAK')
    S=T+M+V+P+W
    return S, {'T':T,'M':M,'V':V,'P':P,'W':W,'rsi':round(rsi,1),'j':round(j,1),
               'amt':round(amt,2),'pb':round(pb,0),'pos60':round(pos60*100,1)}, hard


def grade(S, dims=None, hard=None, gain_pct=None, hold_days=0, period='MID'):
    """分级仓位：返回 (档位, 目标仓位比例, 动作说明)。
    2026-11-29 用户定口径：右侧突破加仓（浮盈+3%/+6%），不是越跌越买——
    暴跌期左侧加仓会越补越死，且违反 A表③「浮亏禁加仓」铁律。
    gain_pct = 当前浮盈百分数（正数）。
    """
    if hard and ('WAVE_PEAK_SELL' in hard or 'CHANDELIER_BREAK' in hard):
        return 'A0', 0.0, '硬信号清仓（%s）' % '/'.join(hard)
    if period in ('LONG','MID') and gain_pct is not None and gain_pct <= -12:
        return 'A0', 0.0, '中长线硬止损-12%'
    if S >= 4:
        if gain_pct is not None and 2.5 <= gain_pct <= 3.5:
            return 'A4', 1.3, '右侧突破加仓第1笔(浮盈+3%,加30%)'
        if gain_pct is not None and 5.5 <= gain_pct <= 6.5:
            return 'A4', 1.3, '右侧突破加仓第2笔(浮盈+6%,加30%)'
    if S >= 3 and dims and dims.get('T',0) >= 1:
        return 'A3', 1.0, '强趋势满仓持有+吊灯保护'
    if S >= 0:
        return 'A2', 0.667, '信号中性/趋弱→减1/3'
    if S >= -3:
        return 'A1', 0.5, '破MA20/OBV峰拐→减1/2'
    if dims and dims.get('V',0) < 0 and dims.get('P',0) > 0:
        return 'A5', 1.0, '谷拐修复→分两笔回补'
    return 'A1', 0.5, '弱势→减1/2'


if __name__=='__main__':
    import json
    from kline import kline_store as K 
    st=K.load_store()
    for code in ('sh600188','sh600362','sh601899','sz002579'):
        e=st.get(code,{})
        s=[x for x in (e.get('snaps') or []) if float(x.get('close') or 0)>0]
        if len(s)<60: continue
        S,d,h=score_snapshot(s)
        print(code, e.get('name') or '', 'S=',S, 'dims=',d, 'hard=',h, 'grade=',grade(S,d,h))
