# -*- coding: utf-8 -*-
"""主力四阶段识别器（2026-11-22）—— 按《主力四阶段研判手册》多维度共振判定。

阶段：建仓/主升/见顶/退潮。五维度打分(量价/技术指标/筹码资金/情绪生态/板块联动)，
跨维度≥3才确认。本模块用可量化的四维度(量价/技术/均线/资金)，筹码+情绪需外部数据。

动作映射：建仓→建仓/试探、主升→持有/加仓、见顶→减仓/清仓、退潮→空仓。
无未来函数：当日收盘后判定。
"""
from __future__ import print_function
import sys,os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
from phase import phase4_indicators as PI 


def detect_at(ind, i):
    """判 i 日所处阶段。返回 {phase, score, parts, action}。"""
    if i<60 or i>=ind['n']: return {'phase':'未知','score':0,'parts':['数据不足'],'action':'观望'}
    c=ind['close']; v=ind['volume']
    dims={'量价':0,'技术':0,'均线':0,'资金':0}
    parts=[]
    # ── 量价维度 ──
    vr=ind['vol_ratio'][i]
    if vr and vr>=1.5:
        dims['量价']+=1; parts.append('量比%.1f≥1.5'%vr)
    # 红肥绿瘦（近10日阳线量>阴线量）
    up_vol=sum(v[j] for j in range(i-9,i+1) if c[j]>c[j-1])
    dn_vol=sum(v[j] for j in range(i-9,i+1) if c[j]<c[j-1])
    if up_vol>dn_vol*1.3: dims['量价']+=1; parts.append('红肥绿瘦')
    # 天量滞涨（见顶）
    heavy_stall = (vr and vr>=2.0 and (c[i]/c[i-1]-1)*100<1)
    if heavy_stall: dims['量价']-=2; parts.append('天量滞涨')
    # ── 技术维度 ──
    dif=ind['dif'][i]; dea=ind['dea'][i]
    macd=ind['macd'][i]; macd_prev=ind['macd'][i-1]
    r14=ind['rsi14'][i]
    j=ind['J'][i]; k=ind['K'][i]; d=ind['D'][i]
    sk=ind['SK'][i]; sd=ind['SD'][i]
    pb=ind['percent_b'][i]
    # 金叉（零轴上更强）
    if macd is not None and macd_prev is not None and macd>0 and macd_prev<=0 and dif>0: dims['技术']+=2; parts.append('MACD零轴上金叉')
    elif macd is not None and macd_prev is not None and macd>0 and macd_prev<=0: dims['技术']+=1; parts.append('MACD金叉')
    # KDJ低位金叉
    if k and d and ind['K'][i-1] is not None and ind['D'][i-1] is not None and k>d and ind['K'][i-1]<=ind['D'][i-1] and k<50:
        dims['技术']+=1; parts.append('KDJ低位金叉')
    # SKDJ金叉
    if sk and sd and ind['SK'][i-1] is not None and ind['SD'][i-1] is not None and sk>sd and ind['SK'][i-1]<=ind['SD'][i-1]:
        dims['技术']+=1; parts.append('SKDJ金叉')
    # RSI区间
    if r14 and 50<=r14<=80: dims['技术']+=1; parts.append('RSI14强势区%.0f'%r14)
    if r14 and r14>=80 and macd is not None and macd_prev is not None and macd<macd_prev: dims['技术']-=1; parts.append('RSI超买拐头')
    # 顶背离（价新高MACD不新高）
    if i>=20 and c[i]>=max(c[i-20:i]) and macd<max(x for x in ind['macd'][i-20:i] if x is not None):
        dims['技术']-=2; parts.append('MACD顶背离')
    # BOLL开口
    if ind['bbw'][i] and ind['bbw'][i-5] and ind['bbw'][i]>ind['bbw'][i-5]*1.1:
        dims['技术']+=1; parts.append('BOLL开口放大')
    # ── 均线维度 ──
    cross,cnt=PI.one_yang_cross_ma(ind,i)
    if cross: dims['均线']+=2; parts.append('一阳穿%d线'%cnt)
    if PI.bull_alignment(ind,i): dims['均线']+=2; parts.append('多头排列')
    if PI.hug_ma5(ind,i): dims['均线']+=1; parts.append('贴5日线')
    m60=ind['ma60'][i]
    if m60 and ind['ma60'][i-3] and c[i]<m60 and c[i-3]>=ind['ma60'][i-3]:
        dims['均线']-=2; parts.append('跌破60日线')
    # ── 资金维度 (OBV/VWAP近似) ──
    obv=ind.get('obv')
    vwap=ind['vwap20'][i]
    if vwap and c[i]>vwap: dims['资金']+=1; parts.append('站上VWAP')
    elif vwap and c[i]<vwap and i>0 and c[i-1]>=ind['vwap20'][i-1]:
        dims['资金']-=1; parts.append('跌破VWAP')
    # 总维度数（>0的维度）
    pos=sum(1 for x in dims.values() if x>0)
    neg=sum(1 for x in dims.values() if x<0)
    total=pos-neg
    # 阶段判定（跨维度≥3确认）
    if total>=3 and dims['均线']>0:
        phase='主升'; action='持有/加仓'
    elif total>=2 and dims['技术']>=0 and dims['均线']>=0:
        phase='建仓'; action='建仓/试探'
    elif neg>=2 or (dims['技术']<0 and dims['均线']<0):
        phase = '见顶' if (ind['ma60'][i] and c[i]>ind['ma60'][i]) else '退潮'
        action='减仓/清仓' if phase=='见顶' else '空仓'
    else:
        phase='震荡'; action='观望'
    return {'phase':phase,'score':total,'dims':dims,'parts':parts,'action':action}


def detect(snaps, i=None):
    ind=PI.compute(snaps)
    return detect_at(ind,(len(snaps)-1) if i is None else i)


if __name__=='__main__':
    import json
    from kline.kline_store import load_store
    st=load_store()
    for code in ['sh603986','sz300308','sh603083','sz002281']:
        sn=[s for s in (st[code]['snaps']) if s.get('close')]
        if not sn: continue
        r=detect(sn)
        print(code,r['phase'],'分',r['score'],'|',','.join(r['parts'][:6]))
