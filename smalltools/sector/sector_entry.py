# -*- coding: utf-8 -*-
"""板块行情启动识别器（2026-11-22）—— 基于24科技/26银行启动特征统计。

共同启动特征（data/_stats/sector_regime_study.json）：
  ret20 -4~6%、ret60 -9~12%、pos20≈-3.5%、pos60≈-6%、BBW分位72~74、OBV下行、RSI超卖
两类差异：
  科技型：RSI6≈34、pos60range≈24(已从低点反弹)、vol_ratio>1(放量) → 确认后追
  银行型：RSI6≈14(极度超卖)、pos60range≈3.5(就在最低点)、vol_ratio<1(缩量) → 潜伏

接口：detect(snaps, style='auto') -> {signal:'TECH_CONFIRM|BANK_VALUE|WATCH|NONE', score, parts}
"""
from __future__ import print_function
import sys, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=TOOLS; sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
from kline import kline_store as K 
from swing.swing_indicators import compute, sma, stdev


def features(snaps):
    c=[s['close'] for s in snaps]
    v=[s.get('volume') or 0 for s in snaps]
    n=len(c)
    if n<80: return None
    ret20=(c[-1]/c[-21]-1)*100
    ret60=(c[-1]/c[-61]-1)*100
    ma20=sma(c,20)[-1]; ma60=sma(c,60)[-1]
    pos20=(c[-1]/ma20-1)*100 if ma20 else 0
    pos60=(c[-1]/ma60-1)*100 if ma60 else 0
    hi60=max(c[-60:]); lo60=min(c[-60:])
    posrange=(c[-1]-lo60)/(hi60-lo60)*100 if hi60>lo60 else 50
    # BBW分位
    bbws=[]
    for j in range(20,n):
        w=c[j-20:j+1]; m=sum(w)/20; sd=stdev(w)
        if m>0: bbws.append(4*sd/m*100)
    cur=bbws[-1] if bbws else 0
    rank=sum(1 for x in bbws[-120:] if x<=cur)/max(1,len(bbws[-120:]))*100 if bbws else 50
    ind=compute(snaps)
    r6=ind['rsi'][6][-1] or 50
    obv=ind['obv']
    slope=(obv[-1]-obv[-11])/abs(obv[-11])*100 if len(obv)>10 and obv[-11] else 0
    volr=(sum(v[-5:])/5)/(sum(v[-20:])/20) if sum(v[-20:])>0 else 1
    return {'ret20':ret20,'ret60':ret60,'pos20':pos20,'pos60':pos60,
            'posrange':posrange,'bbw_rank':rank,'rsi6':r6,'obv_slope':slope,'volr':volr}


def detect(snaps, style='auto'):
    f=features(snaps)
    if not f: return {'signal':'NONE','score':0,'parts':['数据不足']}
    parts=[]; score=0
    # 共同条件
    if -15<=f['ret20']<=-2: score+=1; parts.append('超跌20日%.0f%%'%f['ret20'])
    if -25<=f['ret60']<=-5: score+=1; parts.append('超跌60日%.0f%%'%f['ret60'])
    if -8<=f['pos20']<=1: score+=1; parts.append('价在MA20下%.1f%%'%f['pos20'])
    if f['rsi6']<40: score+=1; parts.append('RSI6超卖%.0f'%f['rsi6'])
    if f['obv_slope']<0: score+=1; parts.append('OBV仍下行%.1f'%f['obv_slope'])
    # 银行型：极度超卖+就在最低点+缩量
    bank = f['rsi6']<=20 and f['posrange']<=10 and f['volr']<1.1
    # 科技型：温和超卖+已从低点反弹+放量
    tech = 20<f['rsi6']<=45 and 10<f['posrange']<=40 and f['volr']>=1.0
    if bank: score+=2; parts.append('银行型:极度超卖+最低点+缩量')
    if tech: score+=2; parts.append('科技型:超卖反弹+放量确认')
    if score>=5 and bank: sig='BANK_VALUE'
    elif score>=5 and tech: sig='TECH_CONFIRM'
    elif score>=4: sig='WATCH'
    else: sig='NONE'
    return {'signal':sig,'score':score,'parts':parts,'features':f}


if __name__=='__main__':
    import json
    store=K.load_store()
    # 验证已知行情起点
    cases=[('24科技2月','sh000688','2024-02-01'),('24科技9月','sh000688','2024-09-18'),
           ('26银行3月','sh601398','2026-03-01'),('26银行7月','sh601398','2026-07-01')]
    # 先加载专题库补银行
    try:
        ex=json.load(open(os.path.join(ROOT,'data','params','archetype_klines.json'),encoding='utf-8'))
        store.update({('sh'+k if k.startswith('6') else 'sz'+k):{'snaps':v} for k,v in ex.items()})
    except Exception: pass
    for name,code,date in cases:
        sn=[s for s in (store[code]['snaps']) if s.get('close') and s['date']<=date][-120:]
        r=detect(sn)
        print(name,date,'->',r['signal'],'分',r['score'],'|',','.join(r['parts']))
