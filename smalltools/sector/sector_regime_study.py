# -*- coding: utf-8 -*-
"""板块级行情启动特征研究（2026-11-22）—— 24科技 vs 26银行高股息。

用户问题：除了wave类型，24年科技板块、26年银行等高股息板块有没有特征/规律可抓？
研究对象：板块指数(科创50/创业板/上证50) 和 代表个股(工行/招行/中芯/北方华创)。
方法：定义"主升段"(月度涨幅>=15% 或 20日涨幅>=15%)，回溯启动前的技术特征：
  - 前期跌幅(超跌)、相对MA20/60/250位置、BBW带宽分位(Squeeze)
  - RSI/WR极端、OBV背离、MACD底部、量能变化
  - 波浪位置(C浪末端)
对比两类板块(科技高波动 vs 银行低波动)的启动特征差异。
输出：data/_stats/sector_regime_study.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json,os,sys,statistics

HERE=TOOLS
sys.path.insert(0,HERE); ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
from kline import kline_store as K 
from swing.swing_indicators import compute, sma, stdev

OUT=os.path.join(ROOT,'data','_stats','sector_regime_study.json')

# 已知主升段起点（从月度数据人工标注，用于验证特征）
EPISODES=[
    ('24科技002', 'sh000688', '2024-02-01', '2024-03-15'),
    ('24科技009', 'sh000688', '2024-09-18', '2024-10-30'),
    ('25科技008', 'sh000688', '2025-08-01', '2025-09-30'),
    ('26银行007', 'sh601398', '2026-07-01', '2026-08-15'),
    ('26银行003', 'sh601398', '2026-03-01', '2026-03-31'),
]


def features_at(snaps, i):
    """启动日 i 之前的技术特征（无未来函数）。"""
    c=[s['close'] for s in snaps[:i+1]]
    v=[s.get('volume') or 0 for s in snaps[:i+1]]
    n=len(c)
    if n<60: return {}
    # 前期跌幅：过去20/60日
    ret20=(c[-1]/c[-21]-1)*100 if n>20 else 0
    ret60=(c[-1]/c[-61]-1)*100 if n>60 else 0
    # 相对均线位置
    ma20=sma(c,20)[-1]; ma60=sma(c,60)[-1]
    pos20=(c[-1]/ma20-1)*100 if ma20 else 0
    pos60=(c[-1]/ma60-1)*100 if ma60 else 0
    # BBW分位
    bbws=[]
    for j in range(20,n):
        w=c[j-20:j+1]; m=sum(w)/20; sd=stdev(w)
        if m>0: bbws.append(4*sd/m*100)
    cur=bbws[-1] if bbws else 0
    rank=sum(1 for x in bbws[-120:] if x<=cur)/max(1,len(bbws[-120:]))*100 if bbws else 50
    # RSI6
    ind=compute(snaps[:i+1])
    r6=ind['rsi'][6][-1]
    # OBV斜率（近10日）
    obv=ind['obv']
    obv_slope=(obv[-1]-obv[-11])/abs(obv[-11])*100 if len(obv)>10 and obv[-11] else 0
    # 量能：近5日均量/近20日均量
    volr=(sum(v[-5:])/5)/(sum(v[-20:])/20) if sum(v[-20:])>0 else 1
    # 距60日高低点位置
    hi60=max(c[-60:]); lo60=min(c[-60:])
    posrange=(c[-1]-lo60)/(hi60-lo60)*100 if hi60>lo60 else 50
    return {'ret20':round(ret20,1),'ret60':round(ret60,1),
            'pos20':round(pos20,1),'pos60':round(pos60,1),'bbw_rank':round(rank,0),
            'rsi6':round(r6,1) if r6 else None,'obv_slope10':round(obv_slope,2),
            'vol_ratio':round(volr,2),'pos60range':round(posrange,0)}


def main():
    store=K.load_store()
    out=[]
    for name,code,start,end in EPISODES:
        sn=[s for s in (store[code]['snaps']) if s.get('close')]
        idxs=[i for i,s in enumerate(sn) if s['date']>=start]
        if not idxs: print(name,'无数据'); continue
        i=idxs[0]
        f=features_at(sn,i)
        # 行情期间涨幅
        after=[s for s in sn if start<=s['date']<=end]
        gain=(after[-1]['close']/after[0]['close']-1)*100 if len(after)>2 else 0
        f.update({'episode':name,'code':code,'start':start,'gain':round(gain,1)})
        out.append(f)
        print('\n=== %s %s 启动前特征 ==='%(name,start))
        for k,v in f.items():
            if k not in ('episode','code','start'): print('  %s: %s'%(k,v))
    # 平均特征：科技 vs 银行
    tech=[f for f in out if '科技' in f['episode']]
    bank=[f for f in out if '银行' in f['episode']]
    print('\n=== 科技 vs 银行 启动特征对比（均值）===')
    keys=['ret20','ret60','pos20','pos60','bbw_rank','rsi6','obv_slope10','vol_ratio','pos60range']
    summary={}
    for k in keys:
        tv=statistics.mean([f[k] for f in tech if k in f and f[k] is not None]) if tech else None
        bv=statistics.mean([f[k] for f in bank if k in f and f[k] is not None]) if bank else None
        summary[k]={'tech':round(tv,2) if tv is not None else None,'bank':round(bv,2) if bv is not None else None}
        print('  %-12s 科技 %s | 银行 %s'%(k,summary[k]['tech'],summary[k]['bank']))
    json.dump({'episodes':out,'summary':summary},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
