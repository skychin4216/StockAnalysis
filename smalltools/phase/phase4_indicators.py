# -*- coding: utf-8 -*-
"""主力四阶段专用指标（2026-11-22）—— 按《主力四阶段研判手册》统一口径。

指标口径（手册§一）：VWAP20 / BOLL(20,2) / BIAS6(辅12/24) / KDJ(9,3,3) / RSI14 /
MACD(12,26,9) / ATR14 / WR14。
关键形态：一阳穿多线(均线粘合突破)、多头排列、贴5日线、天量滞涨、顶背离、破60日线。
"""
from __future__ import print_function


def sma(v,p):
    if not v or len(v)<p: return [None]*len(v)
    out=[None]*(p-1); s=sum(v[:p]); out.append(s/p)
    for i in range(p,len(v)):
        s+=v[i]-v[i-p]; out.append(s/p)
    return out


def ema(v,p):
    if not v: return []
    k=2.0/(p+1); out=[]; e=None
    for x in v:
        e=x if e is None else x*k+e*(1-k)
        out.append(e)
    return out


def stdev(w):
    if not w: return 0.0
    m=sum(w)/len(w)
    return (sum((x-m)**2 for x in w)/len(w))**0.5


def compute(snaps):
    """snaps=[{date,open,close,high,low,volume,amount(optional)}] 旧→新。"""
    c=[float(s['close']) for s in snaps]
    o=[float(s.get('open') or s['close']) for s in snaps]
    h=[float(s.get('high') or s['close']) for s in snaps]
    l=[float(s.get('low') or s['close']) for s in snaps]
    v=[float(s.get('volume') or 0) for s in snaps]
    n=len(c)
    ind={'close':c,'open':o,'high':h,'low':l,'volume':v,'date':[s['date'] for s in snaps],'n':n}
    if n<70: return ind
    # 均线
    for p in (5,10,20,60): ind['ma%d'%p]=sma(c,p)
    # BOLL(20,2)
    mid=sma(c,20); up=[None]*n; lo=[None]*n; bw=[None]*n
    for i in range(19,n):
        w=c[i-19:i+1]; sd=stdev(w)
        up[i]=mid[i]+2*sd; lo[i]=mid[i]-2*sd
        bw[i]=(up[i]-lo[i])/mid[i]*100 if mid[i] else None
    ind['boll_mid']=mid; ind['boll_up']=up; ind['boll_lo']=lo; ind['bbw']=bw
    # %B
    pb=[None]*n
    for i in range(19,n):
        w=up[i]-lo[i]
        pb[i]=(c[i]-lo[i])/w*100 if w>0 and w else 50.0
    ind['percent_b']=pb
    # BIAS6/12/24
    for p in (6,12,24):
        ma=sma(c,p)
        ind['bias%d'%p]=[((c[i]-ma[i])/ma[i]*100 if ma[i] else None) for i in range(n)]
    # KDJ(9,3,3)
    rsv=[None]*n
    for i in range(8,n):
        hh=max(h[i-8:i+1]); ll=min(l[i-8:i+1])
        rsv[i]=(c[i]-ll)/(hh-ll)*100 if hh>ll else 50.0
    K=[None]*n; D=[None]*n; J=[None]*n; pk=50.0; pd=50.0
    for i in range(n):
        if rsv[i] is None: continue
        pk=(2*pk+rsv[i])/3; pd=(2*pd+pk)/3
        K[i]=pk; D[i]=pd; J[i]=3*pk-2*pd
    ind['K']=K; ind['D']=D; ind['J']=J
    # SKDJ(慢速KDJ, 9,3) = SMA(RSV,3) 再 SMA
    sk=[None]*n; sd_=[None]*n; psk=50.0; psd=50.0
    for i in range(n):
        if rsv[i] is None: continue
        psk=(2*psk+rsv[i])/3; psd=(2*psd+psk)/3
        sk[i]=psk; sd_[i]=psd
    ind['SK']=sk; ind['SD']=sd_
    # RSI14（手册口径）
    r14=[None]*n
    for i in range(14,n):
        g=[];ls=[]
        for j in range(i-13,i+1):
            d=c[j]-c[j-1]; g.append(max(d,0)); ls.append(max(-d,0))
        ag=sum(g)/14; al=sum(ls)/14
        r14[i]=100*ag/(ag+al) if ag+al>0 else 50.0
    ind['rsi14']=r14
    # MACD(12,26,9)
    e12=ema(c,12); e26=ema(c,26)
    dif=[(a-b) if a is not None and b is not None else 0.0 for a,b in zip(e12,e26)]
    dea=[x if x is not None else 0.0 for x in ema(dif,9)]
    macd=[(dif[i]-dea[i])*2 for i in range(n)]
    ind['dif']=dif; ind['dea']=dea; ind['macd']=macd
    # WR14（越大越超卖）
    wr=[None]*n
    for i in range(13,n):
        hh=max(h[i-13:i+1]); ll=min(l[i-13:i+1])
        wr[i]=(hh-c[i])/(hh-ll)*100 if hh>ll else 50.0
    ind['wr14']=wr
    # ATR14
    trs=[None]*n
    for i in range(1,n):
        tr=max(h[i]-l[i],abs(h[i]-c[i-1]),abs(l[i]-c[i-1]))
        trs[i]=tr
    atr=[None]*n
    if n>=14:
        a=sum(trs[1:14])/13; atr[13]=a
        for i in range(14,n):
            a=(a*13+trs[i])/14; atr[i]=a
    ind['atr14']=atr; ind['atr_pct']=[(atr[i]/c[i]*100 if atr[i] and c[i] else None) for i in range(n)]
    # VWAP20（用close*volume近似amount）
    vwap=[None]*n
    for i in range(19,n):
        num=sum(c[j]*v[j] for j in range(i-19,i+1)); den=sum(v[i-19:i+1])
        vwap[i]=num/den if den>0 else None
    ind['vwap20']=vwap
    # 量比（5日）
    vr=[None]*n
    for i in range(5,n):
        base=sum(v[i-5:i])/5
        vr[i]=v[i]/base if base>0 else 1.0
    ind['vol_ratio']=vr
    return ind


def one_yang_cross_ma(ind, i):
    """一阳穿多线：当日中阳/涨停 + 开盘在多条均线下方 + 收盘上方（粘合后突破）。"""
    if i<60: return False, 0
    c=ind['close']; o=ind['open']
    chg=(c[i]/c[i-1]-1)*100 if c[i-1]>0 else 0
    if chg<3: return False, 0  # 中阳以上
    mas=[ind['ma5'][i],ind['ma10'][i],ind['ma20'][i],ind['ma60'][i]]
    valid=[m for m in mas if m]
    if not valid: return False,0
    # 粘合度：前5日均线最大最小差 < 3%
    prev=[ind['ma5'][i-1],ind['ma10'][i-1],ind['ma20'][i-1]]
    prev=[x for x in prev if x]
    if len(prev)<3: return False,0
    spread=(max(prev)-min(prev))/c[i-1]*100
    if spread>5: return False,0  # 均线粘合
    crossed=sum(1 for m in valid if o[i]<=m<=c[i])
    return (crossed>=2), crossed


def bull_alignment(ind,i):
    """多头排列：MA5>MA10>MA20>MA60 且向上。"""
    if i<60: return False
    m5,m10,m20,m60=ind['ma5'][i],ind['ma10'][i],ind['ma20'][i],ind['ma60'][i]
    if None in (m5,m10,m20,m60): return False
    if not (m5>m10>m20>m60): return False
    return m5>ind['ma5'][i-3] and m10>ind['ma10'][i-3]


def hug_ma5(ind,i,tol=1.5):
    """加速段贴5日线：收盘距MA5不超过tol%，且未破MA10/MA20。"""
    m5=ind['ma5'][i]; m10=ind['ma10'][i]; m20=ind['ma20'][i]
    if None in (m5,m10,m20): return False
    c=ind['close'][i]
    return abs(c/m5-1)*100<=tol and c>m10 and c>m20
