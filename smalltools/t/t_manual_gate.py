# -*- coding: utf-8 -*-
"""做T作战手册口径闸（2026-11-21）—— 依据《做T作战手册》§四~§五。

PC无分时数据，用日线近似：分时均价→VWAP20，5分钟KDJ/WR→日线快参数。
正T(先买后卖)：6条件全满足；反T(先卖后买)：高抛≥4项(1/2必选)。

接口：gate(snaps, rt=None) -> {mode:'FAN_T|ZHENG_T|WAIT', action:'SELL_FIRST|BUY_FIRST|HOLD',
                                score:int, parts:[...], vwap:float}
"""
from __future__ import print_function
import sys, os

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

from swing.swing_indicators import sma


def _kdj_j(snaps, n=5, m1=3, m2=3):
    """KDJ-J 快参数(5,3,3)。"""
    h=[float(s.get('high') or s['close']) for s in snaps]
    l=[float(s.get('low') or s['close']) for s in snaps]
    c=[float(s['close']) for s in snaps]
    rs=[None]*len(c)
    for i in range(n-1,len(c)):
        hh=max(h[i-n+1:i+1]); ll=min(l[i-n+1:i+1])
        rs[i]=(c[i]-ll)/(hh-ll)*100 if hh>ll else 50.0
    k=[None]*len(c); d=[None]*len(c); j=[None]*len(c)
    pk=50.0; pd=50.0
    for i in range(len(c)):
        if rs[i] is None: continue
        pk=((m1-1)*pk+rs[i])/m1
        pd=((m2-1)*pd+pk)/m2
        k[i]=pk; d[i]=pd; j[i]=3*pk-2*pd
    return j,k,d


def _wr(snaps, n=10):
    h=[float(s.get('high') or s['close']) for s in snaps]
    l=[float(s.get('low') or s['close']) for s in snaps]
    c=[float(s['close']) for s in snaps]
    out=[None]*len(c)
    for i in range(n-1,len(c)):
        hh=max(h[i-n+1:i+1]); ll=min(l[i-n+1:i+1])
        out[i]=(hh-c[i])/(hh-ll)*100 if hh>ll else 50.0
    return out


def _rsi(c, n=6):
    out=[None]*len(c)
    for i in range(n,len(c)):
        g=[];ls=[]
        for j in range(i-n+1,i+1):
            d=c[j]-c[j-1]; g.append(max(d,0)); ls.append(max(-d,0))
        ag=sum(g)/n; al=sum(ls)/n
        out[i]=100*ag/(ag+al) if ag+al>0 else 50.0
    return out


def _vwap20(snaps):
    """VWAP20 近似：20日 额/量（无amount时 close*volume）。"""
    w=snaps[-20:]
    if not w: return None
    num=sum(float(s.get('close'))*float(s.get('volume') or 0) for s in w)
    den=sum(float(s.get('volume') or 0) for s in w)
    return num/den if den>0 else None


def gate(snaps, rt=None):
    if not snaps or len(snaps)<65:
        return {'mode':'WAIT','action':'HOLD','score':0,'parts':['数据不足'],'vwap':None}
    c=[float(s['close']) for s in snaps]
    vol=[float(s.get('volume') or 0) for s in snaps]
    i=len(c)-1
    price=float(rt.get('price')) if rt and rt.get('price') else c[i]
    ma20=sma(c,20)[i]; ma60=sma(c,60)[i]
    vwap=_vwap20(snaps)
    jarr,_,_=_kdj_j(snaps)
    w10=_wr(snaps,10)
    r6=_rsi(c,6)
    j=jarr[i]; w=w10[i]; r=r6[i]
    bias6=((price-sma(c,6)[i])/sma(c,6)[i]*100) if sma(c,6)[i] else 0.0
    volr=(vol[i]/(sum(vol[i-5:i])/5)) if i>=5 and sum(vol[i-5:i])>0 else 1.0
    # BOLL上轨（20,2）
    mid=sma(c,20)[i]; sd=(sum((x-mid)**2 for x in c[i-19:i+1])/20)**0.5 if i>=19 else 0
    boll_up=mid+2*sd; boll_lo=mid-2*sd

    parts=[]; fan=0; zheng=0
    # ---- 反T高抛（手册§5.1，≥4项，1/2必选）----
    hit1 = price>=boll_up or (rt and rt.get('high') and rt['high']>=boll_up)
    hit2 = vwap and (price/vwap-1)*100>=2.5
    if hit1: fan+=1; parts.append('触BOLL上轨')
    if hit2: fan+=1; parts.append('偏离VWAP≥2.5%')
    if j is not None and j>90: fan+=1; parts.append('J>90')
    if w is not None and w<20: fan+=1; parts.append('WR<20超买')
    if r is not None and r>70: fan+=1; parts.append('RSI6>70')
    if j is not None and j>90 and jarr[i-1] is not None and j<jarr[i-1]: fan+=1; parts.append('J拐头')
    if volr>1.2: fan+=1; parts.append('放量')
    fan_ok = fan>=4 and hit1 and hit2  # 1/2必选

    # ---- 正T买入（手册§5.2，6条件全满足）----
    z1 = ma20 is not None and ma60 is not None and ma20>ma60
    z2 = price<=mid and price>=boll_lo
    z3 = (j is not None and j<20) and (w is not None and w>80)
    z4 = (i>=2 and c[i-1]<=c[i-2] and c[i]>=c[i-1]) and volr>1.2
    z5 = bias6<=-3
    z6 = True  # 板块/大盘门槛由上层usecase提供，这里不重复
    if z1: zheng+=1; parts.append('MA20>MA60')
    if z2: zheng+=1; parts.append('触BOLL中/下轨')
    if z3: zheng+=1; parts.append('J<20且WR>80双超卖')
    if z4: zheng+=1; parts.append('价止跌+量比>1.2')
    if z5: zheng+=1; parts.append('BIAS6≤-3')
    zheng_ok = z1 and z2 and z3 and z4 and z5 and ma20 and (price>=ma20*0.97)  # 未破MA20关键位

    if fan_ok:
        return {'mode':'FAN_T','action':'SELL_FIRST','score':fan,'parts':parts,'vwap':vwap,
                'reason':'反T高抛(≥4项且触上轨+偏离VWAP)'}
    if zheng_ok:
        return {'mode':'ZHENG_T','action':'BUY_FIRST','score':zheng,'parts':parts,'vwap':vwap,
                'reason':'正T买入(6条件全满足)'}
    return {'mode':'WAIT','action':'HOLD','score':max(fan,zheng),'parts':parts,'vwap':vwap,
            'reason':'未达做T门槛(反T%d/正T%d)'%(fan,zheng)}


if __name__=='__main__':
    import json,urllib.request
    code=sys.argv[1] if len(sys.argv)>1 else 'sh603893'
    url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,2026-08-01,2026-11-21,120,qfq'%code
    d=json.loads(urllib.request.urlopen(url,timeout=15).read().decode())
    rows=d['data'][code].get('qfqday') or d['data'][code].get('day')
    snaps=[{'date':r[0],'open':float(r[1]),'close':float(r[2]),
            'high':float(r[3]),'low':float(r[4]),'volume':float(r[5])} for r in rows]
    print(code,json.dumps(gate(snaps),ensure_ascii=False))
