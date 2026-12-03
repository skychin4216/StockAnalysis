# -*- coding: utf-8 -*-
"""分类专属信号引擎（2026-11-21 大任务阶段3）—— 每类用不同指标体系，非只调阈值。

依据 archetypes.json 主力足迹统计 + 回测记录设计：
- HIGH_VOL(科技/创业板, 拉升4.0%/洗盘4.4%)：主力做wave → BB(20)+MACD+OBV(30) 当前体系
- LOW_VOL(银行/主板, 拉升3.0%/洗盘3.0%)：OBV是量噪音 → 量比过滤+BB(6)+MA20/60位置，OBV降权
- WEAVE(织布机, 拉升2.5%)：窄幅均值回归 → BBW挤压+RSI极端+突破确认，不做趋势
- 高股息(HIGH_DIV)：股息支撑 → 用价格相对MA250位置+BB低位+低量，不做OBV

接口：signal(snaps, archetype_info, params=None) -> {action, score, parts}
无未来函数。
"""
from __future__ import print_function
import sys, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__))
ROOT=os.path.dirname(HERE)
sys.path.insert(0,HERE)
from swing.swing_indicators import compute, sma, stdev


def _vol_ratio(v, i):
    return v[i]/(sum(v[i-5:i])/5) if i>=5 and sum(v[i-5:i])>0 else 1.0


def _bb_from(snaps, n):
    c=[s['close'] for s in snaps]
    mid=sma(c,n); out=[None]*len(c)
    for i in range(n-1,len(c)):
        w=c[i-n+1:i+1]; sd=stdev(w)
        up=mid[i]+2*sd; lo=mid[i]-2*sd
        out[i]=(c[i]-lo)/(up-lo)*100 if up>lo else 50.0
    return out, mid


def high_vol_signal(ind, i, snaps):
    """高波动科技类：BB(20)+MACD(12,26,9)+OBV(30)，分组加权（当前体系）。"""
    c=ind['close']; bb=ind['bb'][i]
    if bb is None or i<40: return {'action':'HOLD','score':0,'parts':[]}
    b1,b2,b3=(ind['bias'][x][i] for x in (6,12,24))
    w1,w2=ind['wr'][10][i],ind['wr'][6][i]
    r1,r2,r3=(ind['rsi'][x][i] for x in (6,12,24))
    macd=ind['macd'][i]; mp=ind['macd'][i-1]
    ob=ind['obv'][i]; mo=ind['maobv'][i]
    sell=0; buy=0; parts=[]
    ob_peak=i>=2 and ob>ind['obv'][i-1]>ind['obv'][i-2]
    ob_trough=i>=2 and ob<ind['obv'][i-1]<ind['obv'][i-2]
    if ob_peak: sell+=2; parts.append('OBV峰')
    pos=0
    if w1 is not None and w2 is not None and abs(w1-w2)<=5 and w1<w2: pos+=1
    if b1 is not None and b2 is not None and b3 is not None and b1<b2 and b1<b3: pos+=1
    if r1 is not None and r2 is not None and r3 is not None and r1>r2 and r1>r3: pos+=1
    sell+=min(2,pos)
    if bb>=90 and bb<ind['bb'][i-1]: sell+=1; parts.append('BB尖峰回落')
    if macd>=0 and mp is not None and macd<mp: sell+=1; parts.append('MACD峰平缓')
    if ob_trough: buy+=2; parts.append('OBV谷')
    pos=0
    if w1 is not None and w2 is not None and w1>w2: pos+=1
    if r1 is not None and r2 is not None and r3 is not None and r1<r2 and r1<r3: pos+=1
    buy+=min(2,pos)
    if bb<=10 and bb>ind['bb'][i-1]: buy+=1; parts.append('BB低位')
    if macd<=0 and mp is not None and macd>mp: buy+=1; parts.append('MACD谷平缓')
    if sell>=5: return {'action':'CLEAR','score':sell,'parts':parts}
    if sell>=4: return {'action':'HALF','score':sell,'parts':parts}
    if sell>=3: return {'action':'HOLD_T','score':sell,'parts':parts}
    if buy>=5: return {'action':'BUILD','score':buy,'parts':parts}
    if buy>=4: return {'action':'PROBE','score':buy,'parts':parts}
    if buy>=3: return {'action':'HOLD_T','score':buy,'parts':parts}
    return {'action':'HOLD','score':max(sell,buy),'parts':parts}


def low_vol_signal(ind, i, snaps):
    """低波动/银行类：OBV降权(量噪音)，改用 量比过滤+BB(6)+MA位置+RSI极端。"""
    c=[s['close'] for s in snaps]; v=[s.get('volume') or 0 for s in snaps]
    n=len(c)
    if n<70 or i<40: return {'action':'HOLD','score':0,'parts':[]}
    bb6,_=_bb_from(snaps,6)
    bb=bb6[i]
    if bb is None: return {'action':'HOLD','score':0,'parts':[]}
    ma20=sma(c,20)[i]; ma60=sma(c,60)[i]
    r6=ind['rsi'][6][i]
    volr=_vol_ratio(v,i)
    parts=[]; sell=0; buy=0
    # 银行股主力足迹：拉升温和，出货靠"温和放量滞涨"而非暴力长上影
    if volr>1.5 and 0<=(c[i]/c[i-1]-1)*100<1.5 and ma20 and c[i]>ma20:
        sell+=2; parts.append('温和放量滞涨(高位)')
    if bb>=70 and bb<bb6[i-1]: sell+=1; parts.append('BB6高位回落')
    if r6 is not None and r6>70: sell+=1; parts.append('RSI6超买')
    if ma20 and c[i]<ma20 and ma60 and ma20<ma60: sell+=1; parts.append('跌破MA20空头')
    # 买：低波动票靠"缩量回踩MA20+BB6低位+RSI超卖"，不靠OBV
    if volr<0.8 and ma20 and abs(c[i]/ma20-1)*100<2:
        buy+=2; parts.append('缩量回踩MA20')
    if bb<=30 and bb>bb6[i-1]: buy+=1; parts.append('BB6低位回升')
    if r6 is not None and r6<30: buy+=1; parts.append('RSI6超卖')
    if ma60 and c[i]>ma60 and i>=2 and c[i]>c[i-1]: buy+=1; parts.append('站上MA60回升')
    if sell>=4: return {'action':'HALF','score':sell,'parts':parts}
    if sell>=3: return {'action':'HOLD_T','score':sell,'parts':parts}
    if buy>=4: return {'action':'PROBE','score':buy,'parts':parts}
    if buy>=3: return {'action':'HOLD_T','score':buy,'parts':parts}
    return {'action':'HOLD','score':max(sell,buy),'parts':parts}


def weave_signal(ind, i, snaps):
    """织布机类：窄幅均值回归。BBW挤压+RSI极端+突破确认，不做趋势/OBV。"""
    c=[s['close'] for s in snaps]; v=[s.get('volume') or 0 for s in snaps]
    n=len(c)
    if n<70 or i<40: return {'action':'HOLD','score':0,'parts':[]}
    ma20=sma(c,20)[i]
    if ma20 is None: return {'action':'HOLD','score':0,'parts':[]}
    # BBW分位
    bbws=[]
    for j in range(20,i+1):
        w=c[j-20:j+1]; m=sum(w)/20
        sd=stdev(w)
        if m>0: bbws.append(4*sd/m*100)
    cur_bbw=bbws[-1] if bbws else 0
    rank=sum(1 for x in bbws[-100:] if x<=cur_bbw)/len(bbws[-100:])*100 if bbws else 50
    r6=ind['rsi'][6][i]
    volr=_vol_ratio(v,i)
    dev=(c[i]/ma20-1)*100
    parts=[]; sell=0; buy=0
    # 织布机卖：上沿+超买+放量（回归均值）
    if dev>=3: sell+=2; parts.append('偏离MA20上沿')
    if r6 is not None and r6>70: sell+=1; parts.append('RSI超买')
    if volr>1.5: sell+=1; parts.append('放量')
    # 织布机买：下沿+超卖+缩量
    if dev<=-3: buy+=2; parts.append('偏离MA20下沿')
    if r6 is not None and r6<30: buy+=1; parts.append('RSI超卖')
    if volr<0.8: buy+=1; parts.append('缩量')
    # 挤压后突破（变盘）
    if rank<=10:
        if volr>2 and c[i]>c[i-1]: buy+=2; parts.append('BBW挤压后向上突破')
        elif volr>2 and c[i]<c[i-1]: sell+=2; parts.append('BBW挤压后向下突破')
    if sell>=4: return {'action':'HALF','score':sell,'parts':parts}
    if sell>=3: return {'action':'HOLD_T','score':sell,'parts':parts}
    if buy>=4: return {'action':'PROBE','score':buy,'parts':parts}
    if buy>=3: return {'action':'HOLD_T','score':buy,'parts':parts}
    return {'action':'HOLD','score':max(sell,buy),'parts':parts}


def signal(snaps, shape='HIGH_VOL', div_yield=None, i=None, ind=None, params=None):
    """按类型分发到专属信号引擎。ind可预计算传入（回测加速）。"""
    if ind is None: ind=compute(snaps)
    i=(len(snaps)-1) if i is None else i
    # 2026-11-21 回测定案：只有WEAVE专属显著优于默认(+1.644/5日)，
    # HIGH_VOL/MID_VOL/LOW_VOL 专属均不如默认(见data/_stats/archetype_bt.json)，回退默认引擎。
    if shape=='WEAVE': return weave_signal(ind,i,snaps)
    from swing import swing_signal as SS 
    return SS.state_at(ind,i,params)


def auto_signal(snaps, i=None):
    """自动识别类型并选引擎（生产入口）：只有WEAVE用专属，其它用默认。"""
    from stock.stock_archetype import weave_score
    shape='WEAVE' if weave_score(snaps)>=0.3 else 'DEFAULT'
    if shape=='WEAVE':
        return signal(snaps,shape='WEAVE',i=i)
    import swing_indicators as SI, swing_signal as SS
    ind=SI.compute(snaps)
    return SS.state_at(ind,(len(snaps)-1) if i is None else i,{})


if __name__=='__main__':
    import json
    code=sys.argv[1] if len(sys.argv)>1 else 'sh601229'
    # 优先从本地专题库读（避免腾讯接口限流）
    cache={}
    for fp in ('data/params/archetype_klines.json',):
        try: cache.update(json.load(open(os.path.join(ROOT,fp),encoding='utf-8')))
        except Exception: pass
    bare=code[2:] if code[:2].isalpha() else code
    sn=cache.get(bare) or cache.get(code) or []
    if not sn:
        from kline.kline_store import load_store
        sn=[s for s in (load_store().get(code,{}).get('snaps') or []) if s.get('close')]
    print(code,'bars',len(sn))
    for shape in ('HIGH_VOL','LOW_VOL','WEAVE'):
        print(' ',shape,json.dumps(signal(sn,shape),ensure_ascii=False))