# -*- coding: utf-8 -*-
"""低波动股票OBV特征研究（2026-11-21）—— 上海银行 vs 瑞芯微。

问题：上海银行OBV与日K走势和瑞芯微总结的"波峰波谷"规律不匹配。
原因假设：低波动票(ATR~1%)的OBV绝对变化小，MAOBV30平滑后几乎无波峰波谷。
研究：对比两票的 OBV 相对 MAOBV 偏离度、波峰波谷检测敏感度、
      不同MAOBV周期/确认窗口下的信号密度，找出低波动票需要的参数。
"""
from __future__ import print_function
# --- 目录重构引导块（自动注入，勿删）---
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
# --- 引导块结束 ---

import json,urllib.request,sys,statistics
from swing.swing_indicators import sma


def load(code):
    url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,2024-01-01,2026-11-21,700,qfq'%code
    d=json.loads(urllib.request.urlopen(url,timeout=15).read().decode())
    rows=d['data'][code].get('qfqday') or d['data'][code].get('day')
    return [{'date':r[0],'open':float(r[1]),'close':float(r[2]),
             'high':float(r[3]),'low':float(r[4]),'volume':float(r[5])} for r in rows]


def obv_series(snaps):
    c=[s['close'] for s in snaps]; v=[s['volume'] for s in snaps]
    ob=[0.0]*len(c)
    for i in range(1,len(c)):
        ob[i]=ob[i-1]+(v[i] if c[i]>c[i-1] else (-v[i] if c[i]<c[i-1] else 0))
    return ob


def analyze(code):
    snaps=load(code)
    c=[s['close'] for s in snaps]; ob=obv_series(snaps); n=len(c)
    # ATR%
    trs=[]
    for i in range(1,n):
        tr=max(snaps[i]['high']-snaps[i]['low'],abs(snaps[i]['high']-c[i-1]),abs(snaps[i]['low']-c[i-1]))
        trs.append(tr/c[i-1]*100)
    atr=sum(trs[-14:])/14
    print('\n==== %s ATR%%=%.2f bars=%d ===='%(code,atr,n))
    # OBV 相对 MAOBV 的偏离度（标准化：偏离/|MAOBV|）
    for ma_n in (10,15,30,60):
        mo=sma(ob,ma_n)
        devs=[]
        for i in range(ma_n,n):
            if mo[i]: devs.append(abs(ob[i]-mo[i])/abs(mo[i])*100)
        # 峰谷检测：OBV局部极值 + 连续2根反向
        peaks=0; troughs=0
        for i in range(2,n-2):
            if ob[i]>ob[i-1]>ob[i-2] and ob[i]>ob[i+1]>ob[i+2]: peaks+=1
            if ob[i]<ob[i-1]<ob[i-2] and ob[i]<ob[i+1]<ob[i+2]: troughs+=1
        print('  MAOBV%-2d: 平均偏离%.2f%% 峰%d谷%d (每百根峰%.1f)'%(
            ma_n,statistics.mean(devs[-100:]) if devs else 0,peaks,troughs,peaks*100.0/n))
    # 近20日 OBV vs MAOBV30 明细
    mo30=sma(ob,30)
    print('  近10日 OBV/MAOBV30差别:',[round((ob[i]-mo30[i])/abs(mo30[i])*100,1) for i in range(n-10,n)])
    return {'code':code,'atr':atr}


if __name__=='__main__':
    for c in (sys.argv[1:] or ['sh601229','sh603893']):
        analyze(c)
