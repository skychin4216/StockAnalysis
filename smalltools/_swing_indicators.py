# -*- coding: utf-8 -*-
"""波段极值指标计算（2026-11-21）—— 用户给的多指标组合买卖点口径。

用户描述（瑞芯微603893）：
卖点(波峰)：OBV波峰 + WR1/WR2粘合且WR1渐小于WR2 + BIAS1<BIAS2且BIAS1<BIAS3
           + BB尖波峰拐头向下 + MACD波峰平缓 + RSI1>RSI2&RSI1>RSI3且RSI1将下穿
买点(波谷)：OBV波谷拐头向上 + WR1>WR2 + BB向上准备上穿MA + MACD波谷平缓
           + RSI1<RSI2&RSI1<RSI3且RSI1将上穿
做T vs 清仓：若 OBV 仍在 MAOBV 之上 → 只做T不清仓（保留底仓）

指标口径：
BB = %B布林极限(MA20±2σ) 0~100；截图BB(6)参数含义待确认(MAD?MA6?)（手册；独立于BIAS/BOLL）
BIAS1/2/3 = (C-MA6/12/24)/MA*100
WR1/2 = WR(6)/WR(10)  值越低越超买
RSI1/2/3 = RSI(6/12/24)
OBV/MAOBV30、MACD(6,13,9,DIF-DEA)*2
"""
from __future__ import print_function

def sma(v, p):
    if not v or len(v) < p:
        return [None]*len(v)
    out=[None]*(p-1); s=sum(v[:p]); out.append(s/p)
    for i in range(p,len(v)):
        s += v[i]-v[i-p]; out.append(s/p)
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

def compute(snaps, n=20, k=2.0):
    """snaps=[{date,close,high,low,volume}] 旧→新，返回逐日指标 dict。"""
    c=[float(s['close']) for s in snaps]
    h=[float(s.get('high') or s['close']) for s in snaps]
    l=[float(s.get('low') or s['close']) for s in snaps]
    v=[float(s.get('volume') or 0) for s in snaps]
    N=len(c)
    if N<30: return {'date':[x['date'] for x in snaps],'close':c,'bb':[None]*N,'bb_by_n':{},'mid':[None]*N,'bias':{},'wr':{},'rsi':{},'obv':[0.0]*N,'maobv':[None]*N,'dif':[0.0]*N,'dea':[0.0]*N,'macd':[0.0]*N}
    # BB (%B)
    mid=sma(c,n); bb=[None]*N
    for i in range(n-1,N):
        w=c[i-n+1:i+1]; sd=stdev(w)
        up=mid[i]+k*sd; lo=mid[i]-k*sd
        bb[i]=(c[i]-lo)/(up-lo)*100 if up>lo else 50.0
    # BIAS1/2/3
    bias={}
    for p in (6,12,24):
        ma=sma(c,p)
        bias[p]=[((c[i]-ma[i])/ma[i]*100 if ma[i] else None) for i in range(N)]
    # WR1/2 (威廉%R: (H-C)/(H-L)*-100 -> 用0~100: (H-C)/(H-L)*100)
    wr={}
    for p in (10,6):
        out=[None]*N
        for i in range(p-1,N):
            hh=max(h[i-p+1:i+1]); ll=min(l[i-p+1:i+1])
            out[i]=(hh-c[i])/(hh-ll)*100 if hh>ll else 50.0
        wr[p]=out
    # RSI1/2/3
    rsi={}
    for p in (6,12,24):
        out=[None]*N
        for i in range(p,N):
            gains=[];losses=[]
            for j in range(i-p+1,i+1):
                d=c[j]-c[j-1]
                gains.append(max(d,0)); losses.append(max(-d,0))
            ag=sum(gains)/p; al=sum(losses)/p
            out[i]=100*ag/(ag+al) if ag+al>0 else 50.0
        rsi[p]=out
    # OBV/MAOBV
    obv=[0.0]*N
    for i in range(1,N):
        obv[i]=obv[i-1]+(v[i] if c[i]>c[i-1] else (-v[i] if c[i]<c[i-1] else 0))
    maobv=sma(obv,30)
    # MACD
    e6=ema(c,12); e13=ema(c,26)
    dif=[(a-b) if (a is not None and b is not None) else 0.0 for a,b in zip(e6,e13)]
    dea=[x if x is not None else 0.0 for x in ema(dif,9)]
    macd=[(dif[i]-dea[i])*2 for i in range(N)]
    # 多周期BB预计算（供参数拟合搜索bb_n=6/10/20，2026-11-21）
    bb_by_n={}
    for _n in (6,10,20):
        if _n==20:
            bb_by_n[_n]=bb
        else:
            _mid=sma(c,_n); _out=[None]*N
            for i in range(_n-1,N):
                _w=c[i-_n+1:i+1]; _sd=stdev(_w)
                _up=_mid[i]+2*_sd; _lo=_mid[i]-2*_sd
                _out[i]=(c[i]-_lo)/(_up-_lo)*100 if _up>_lo else 50.0
            bb_by_n[_n]=_out
    return {'date':[s['date'] for s in snaps],'close':c,
            'bb':bb,'bb_by_n':bb_by_n,'mid':mid,'bias':bias,'wr':wr,'rsi':rsi,
            'obv':obv,'maobv':maobv,'dif':dif,'dea':dea,'macd':macd}

def local_peak(vals,i,win=3):
    """i 是否为局部峰值/波峰（含未来win根，仅用于历史分析展示，不用于交易信号）。"""
    w=[x for x in vals[max(0,i-win):min(len(vals),i+win+1)] if x is not None]
    if not w or vals[i] is None: return False
    return vals[i]>=max(w)

def local_trough(vals,i,win=3):
    w=[x for x in vals[max(0,i-win):min(len(vals),i+win+1)] if x is not None]
    if not w or vals[i] is None: return False
    return vals[i]<=min(w)

def describe(ind, date):
    """打印某日各指标状态。"""
    dates=ind['date']
    if date not in dates: return '%s 不在数据范围'%date
    i=dates.index(date)
    def f(v,fmt='%.1f'):
        if v is None: return 'NA'
        if not fmt.startswith('%'): fmt='%'+fmt
        return fmt%v
    b1,b2,b3=ind['bias'][6][i],ind['bias'][12][i],ind['bias'][24][i]
    w1,w2=ind['wr'][6][i],ind['wr'][10][i]
    r1,r2,r3=ind['rsi'][6][i],ind['rsi'][12][i],ind['rsi'][24][i]
    ob,mo=ind['obv'][i],ind['maobv'][i]
    lines=[
      '%s close=%.2f'%(date,ind['close'][i]),
      '  BB(%%B)=%s mid=%.2f %s'%(f(ind['bb'][i]),ind['mid'][i] or 0,
         '峰' if local_peak(ind['bb'],i) else ('谷' if local_trough(ind['bb'],i) else '')),
      '  BIAS1/2/3=%s/%s/%s %s'%(f(b1),f(b2),f(b3),
         '空头排列(B1最低)' if (b1 is not None and b2 is not None and b3 is not None and b1<b2 and b1<b3) else ''),
      '  WR1/2=%s/%s %s'%(f(w1),f(w2),
         'WR1>WR2' if (w1 is not None and w2 is not None and w1>w2) else ('WR1<WR2' if (w1 is not None and w2 is not None and w1<w2) else '')),
      '  RSI1/2/3=%s/%s/%s %s'%(f(r1),f(r2),f(r3),
         '多头' if (r1 is not None and r2 is not None and r1>r2) else '空头'),
      '  OBV=%s MAOBV=%s %s'%(f(ob,'.0f'),f(mo,'.0f'),
         'OBV>MAOBV(可持/做T)' if (mo is not None and ob>mo) else 'OBV<MAOBV(清仓)'),
      '  MACD柱=%s DIF=%s DEA=%s %s'%(f(ind['macd'][i],'%.2f'),f(ind['dif'][i],'%.2f'),f(ind['dea'][i],'%.2f'),
         '峰' if local_peak(ind['macd'],i) else ('谷' if local_trough(ind['macd'],i) else '')),
    ]
    return '\n'.join(lines)

if __name__=='__main__':
    import json,urllib.request,sys
    code=sys.argv[1] if len(sys.argv)>1 else 'sh603893'
    url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,2026-08-01,2026-11-21,120,qfq'%code
    d=json.loads(urllib.request.urlopen(url,timeout=15).read().decode())
    rows=d['data'][code].get('qfqday') or d['data'][code].get('day')
    snaps=[{'date':r[0],'open':float(r[1]),'close':float(r[2]),
            'high':float(r[3]),'low':float(r[4]),'volume':float(r[5])} for r in rows]
    ind=compute(snaps)
    for date in ['2026-09-23','2026-10-19','2026-10-23','2026-11-05','2026-11-09','2026-11-12','2026-11-20']:
        print(describe(ind,date));print()
