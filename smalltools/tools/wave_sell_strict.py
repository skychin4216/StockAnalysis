# -*- coding: utf-8 -*-
"""Wave高点卖出-严格模式（2026-11-22）—— 按用户完整流程优化卖点。

问题诊断（data/_stats/wave_full_flow_bt.json + 卖点分解）：
- 宽松卖点(≥2信号)准确率仅47-52%，抓的是上涨中继回调，不是真顶
- 严格卖点(≥4信号叠加)准确率67-100%(样本少)，天量滞涨在周期股(晋控65%)有效
结论：卖点必须严格，宁可少卖(错过小回调)，不能乱卖(被洗出去)。

严格卖点条件（满足任一）：
1. ≥4个顶部信号叠加（OBV量峰/BB高位拐头/KDJ高位死叉/RSI超买拐头/天量滞涨）
2. 天量滞涨 + 处于wave高位(percent_b>70)
3. 跌破MA10且3日未收回（趋势破坏，手册§四）

接口：sell_signal(snaps, i=None, mode='strict') -> {sell:bool, score, parts}
"""
from __future__ import print_function
import sys,os
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from phase import phase4_indicators as PI 


def sell_signal(snaps, i=None, mode='strict'):
    ind=PI.compute(snaps)
    i=(len(snaps)-1) if i is None else i
    if i<60 or i>=ind['n']: return {'sell':False,'score':0,'parts':['数据不足']}
    c=ind['close']; v=ind['volume']
    sigs=[]; score=0
    # 顶部信号
    if v[i]>v[i-1]>v[i-2] and (i+1>=ind['n'] or v[i]>v[i+1]):
        sigs.append('OBV量峰'); score+=1
    pb=ind['percent_b'][i]
    if pb and ind['percent_b'][i-1] and pb>=70 and pb<ind['percent_b'][i-1]:
        sigs.append('BB高位拐头'); score+=2
    if (ind['K'][i] and ind['D'][i] and ind['K'][i-1] and ind['D'][i-1]
        and ind['K'][i]<ind['D'][i] and ind['K'][i-1]>=ind['D'][i-1] and ind['K'][i]>60):
        sigs.append('KDJ高位死叉'); score+=2
    r=ind['rsi14'][i]
    if r and r>=70 and ind['rsi14'][i-1] and r<ind['rsi14'][i-1]:
        sigs.append('RSI超买拐头'); score+=1
    stall=bool(ind['vol_ratio'][i] and ind['vol_ratio'][i]>=2 and (c[i]/c[i-1]-1)*100<1.5)
    if stall: sigs.append('天量滞涨'); score+=2
    # 趋势破坏
    ma10=ind['ma10'][i]
    ma10_prev=ind['ma10'][i-3] if i>=3 else None
    broke_ma10 = bool(ma10 and ma10_prev and c[i]<ma10 and c[i-3]>=ma10_prev)
    if broke_ma10: sigs.append('跌破MA10三日'); score+=3
    if mode=='strict':
        sell = score>=4 or (stall and pb and pb>70) or broke_ma10
    else:
        sell = score>=2
    return {'sell':bool(sell),'score':score,'parts':sigs,
            'mode':mode,'pb':round(pb,1) if pb else None}


if __name__=='__main__':
    import json
    from kline.kline_store import load_store
    st=load_store()
    for code in ['sh601225','sz000651','sh600188','sh601001']:
        sn=[s for s in (st[code]['snaps']) if s.get('close')] if code in st else []
        if sn: print(code,json.dumps(sell_signal(sn),ensure_ascii=False))
