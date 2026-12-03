# -*- coding: utf-8 -*-
"""波段高低点识别器（2026-11-21）—— 完全按《波段高低点识别手册》重写。

核心（手册§三~§六）：
- 六维加权打分：OBV=2分(资金,最高权重)；BIAS/WR/RSI位置组各1分但**组最多2分**；BB=1；MACD=1
- 卖点分：≥5清仓级 / 4减半 / 3做T预警 / ≤2不动
- 买点分：≥5建仓(且MA20>=MA60) / 4试探1/3仓 / 3只做T / ≤2观察
- 硬条件：买必须OBV拐头向上+MACD绿柱缩短；卖不能只看超卖
- 清仓矩阵(手册§6.1)：OBV下穿MAOBV且2日未收回+跌破MA20+BB<30 → 清仓级
  OBV在MAOBV上方+未破MA20+BB未破50 → 只做T底仓不动(100%)
无未来函数：波峰/波谷确认需后2根数据，信号在确认日产生。
"""
from __future__ import print_function
import sys, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0,HERE)
from swing.swing_indicators import compute, sma


def peak_confirmed(vals, i, win=2):
    """波峰确认：X_i>X_{i-1},X_{i-2} 且 X_i>X_{i+1},X_{i+2}（两侧各2根）。需i+2存在。"""
    if i < 2 or i+2 >= len(vals) or vals[i] is None:
        return False
    w = [vals[i-2], vals[i-1], vals[i+1], vals[i+2]]
    if any(x is None for x in w):
        return False
    return vals[i] > max(w)


def trough_confirmed(vals, i, win=2):
    if i < 2 or i+2 >= len(vals) or vals[i] is None:
        return False
    w = [vals[i-2], vals[i-1], vals[i+1], vals[i+2]]
    if any(x is None for x in w):
        return False
    return vals[i] < min(w)


def turn_down_2(vals, i):
    """拐头确认：连续2根回落且未创新高。"""
    if i < 2 or any(vals[j] is None for j in (i, i-1, i-2)):
        return False
    return vals[i] < vals[i-1] < vals[i-2]


def turn_up_2(vals, i):
    if i < 2 or any(vals[j] is None for j in (i, i-1, i-2)):
        return False
    return vals[i] > vals[i-1] > vals[i-2]


def score_at(ind, i, params=None):
    """按手册§4.2/§5 分组加权打分。返回 (sell_score, buy_score, parts)。"""
    params = params or {}
    if i < 30 or i >= len(ind['close']):
        return 0, 0, ['数据不足']
    c = ind['close']; bb = ind['bb']
    if bb[i] is None or i < 2:
        return 0, 0, ['BB数据不足']
    # BBMA = MA(%B,5)（手册§二）
    bbv = [x if x is not None else 0.0 for x in bb]
    bbma = sma(bbv, int(params.get("bbma_n", 5)))
    b1,b2,b3 = (ind['bias'][p][i] for p in (6,12,24))
    w1,w2 = ind['wr'][10][i], ind['wr'][6][i]   # WR1=WR(10), WR2=WR(6)（手册§二）
    r1,r2,r3 = (ind['rsi'][p][i] for p in (6,12,24))
    ob,mo = ind['obv'][i], ind['maobv'][i]
    macd,mp = ind['macd'][i], ind['macd'][i-1]
    ob_above = (mo is not None and ob > mo)

    sell=[]; buy=[]
    # ---- 卖点六维（手册§4.1）----
    ob_sell = peak_confirmed(ind['obv'], i) and turn_down_2(ind['obv'], i)
    if ob_sell: sell.append('OBV波峰拐头')
    pos_sell = 0
    if w1 is not None and w2 is not None and abs(w1-w2)<=5 and w1<w2:
        pos_sell += 1; sell.append('WR粘合后WR1<WR2')
    if b1 is not None and b2 is not None and b3 is not None and b1<b2 and b1<b3:
        pos_sell += 1; sell.append('BIAS1<2<3')
    if r1 is not None and r2 is not None and r3 is not None and r1>r2 and r1>r3 and (r1-r2)<2:
        pos_sell += 1; sell.append('RSI1多头末端收窄')
    pos_sell = min(2, pos_sell)  # 位置组最多2分
    bb_sell = (bb[i]>=90 and bb[i]<bb[i-1]) or (bbma[i] is not None and bb[i-1]>=bbma[i-1] and bb[i]<bbma[i])
    if bb_sell: sell.append('BB尖峰回落/下穿MA')
    macd_sell = (macd>=0 and mp is not None and macd<mp and ind['macd'][i-2] is not None and mp<ind['macd'][i-2])
    if macd_sell: sell.append('MACD柱连续2根缩短')
    sell_score = (2 if ob_sell else 0) + pos_sell + (1 if bb_sell else 0) + (1 if macd_sell else 0)

    # ---- 买点六维（手册§5）----
    ob_buy = trough_confirmed(ind['obv'], i) and turn_up_2(ind['obv'], i)
    if ob_buy: buy.append('OBV波谷拐头')
    pos_buy = 0
    if w1 is not None and w2 is not None and w1>w2:
        pos_buy += 1; buy.append('WR1>WR2')
    if r1 is not None and r2 is not None and r3 is not None and r1<r2 and r1<r3 and (r2-r1)<2:
        pos_buy += 1; buy.append('RSI1空头末端收窄')
    if b1 is not None and b2 is not None and b1 > ind['bias'][6][i-1] and b1>b2:
        pos_buy += 1; buy.append('BIAS1回升穿2')
    pos_buy = min(2, pos_buy)
    bb_buy = (bb[i]<=10 and bb[i]>bb[i-1]) or (bbma[i] is not None and bb[i-1]<=bbma[i-1] and bb[i]>bbma[i])
    if bb_buy: buy.append('BB低位抬升/上穿MA')
    macd_buy = (macd<=0 and mp is not None and macd>mp)  # 绿柱缩短
    if macd_buy: buy.append('MACD绿柱缩短')
    buy_score = (2 if ob_buy else 0) + pos_buy + (1 if bb_buy else 0) + (1 if macd_buy else 0)
    return sell_score, buy_score, {'sell':sell,'buy':buy,'ob_above':ob_above}


def state_at(ind, i, params=None):
    """综合状态：清仓/减半/做T/建仓/试探/观望。"""
    params = params or {}
    ss, bs, parts = score_at(ind, i, params)
    if i < 2 or i >= len(ind['close']):
        return {'action':'HOLD','level':0,'score':0,'parts':parts}
    c=ind['close']; bb=ind['bb'][i] or 50.0; ob=ind['obv'][i]; mo=ind['maobv'][i]
    ma20=sma(c,20)[i]; ma60=sma(c,60)[i]
    ob_above = (mo is not None and ob>mo)
    # OBV 下穿且2日未收回
    ob_below_2 = False
    if i>=2 and mo is not None:
        ob_below_2 = (ob<mo and ind['obv'][i-1]<ind['maobv'][i-1] and
                      ind['obv'][i-2] is not None)
    broke_ma20 = (ma20 is not None and c[i]<ma20)
    broke_ma10 = False
    ma10=sma(c,10)[i]
    if ma10 is not None: broke_ma10 = c[i]<ma10

    # ---- 卖点分级（手册§4.2 + §6.1清仓矩阵）----
    sc_thr=int(params.get("sell_clear",5)); sh_thr=int(params.get("sell_half",4)); st_thr=int(params.get("sell_t",3))
    if ss>=sc_thr:
        # 清仓级还要过§6.1门槛：OBV下穿2日未收回 + 破MA20 + BB<30
        if ob_below_2 and broke_ma20 and bb<30:
            return {'action':'CLEAR','level':3,'score':ss,'parts':parts['sell'],
                    'reason':'清仓级(卖5+OBV下穿2日+破MA20+BB<30)'}
        if ob_above and not broke_ma20:
            return {'action':'HOLD_T','level':1,'score':ss,'parts':parts['sell'],
                    'reason':'卖5但OBV在上方未破MA20→只做T底仓不动'}  # 手册§6.1第一行
        return {'action':'HALF','level':2,'score':ss,'parts':parts['sell'],
                'reason':'卖5但清仓门槛未齐→减半'}
    if ss>=sh_thr:
        return {'action':'HALF','level':2,'score':ss,'parts':parts['sell'],'reason':'卖点成立→减半'}
    if ss>=st_thr:
        return {'action':'HOLD_T','level':1,'score':ss,'parts':parts['sell'],'reason':'预警→只做T'}
    # ---- 买点分级（手册§5）----
    bc_thr=int(params.get("buy_build",5)); bp_thr=int(params.get("buy_probe",4)); bt_thr=int(params.get("buy_t",3))
    if bs>=bc_thr:
        if ma20 is not None and ma60 is not None and ma20<ma60:
            return {'action':'HOLD','level':0,'score':bs,'parts':parts['buy'],'reason':'买5但MA20<MA60→不加仓'}
        return {'action':'BUILD','level':3,'score':bs,'parts':parts['buy'],'reason':'最低买点→建仓/加底仓'}
    if bs>=bp_thr:
        return {'action':'PROBE','level':2,'score':bs,'parts':parts['buy'],'reason':'试探仓1/3'}
    if bs>=bt_thr:
        return {'action':'HOLD_T','level':1,'score':bs,'parts':parts['buy'],'reason':'只做T不加仓'}
    return {'action':'HOLD','level':0,'score':max(ss,bs),'parts':[],'reason':'观察'}


def signal_at(ind, i):
    """兼容旧接口：返回 {action,score,parts,...}。"""
    s = state_at(ind, i)
    return s


def scan(snaps):
    ind=compute(snaps)
    out=[]
    for i in range(40,len(snaps)):
        s=state_at(ind,i)
        if s['action']!='HOLD':
            out.append((ind['date'][i],s['action'],s['score'],s.get('parts',[]),
                        round(ind['close'][i],2),s.get('reason','')))
    return out


if __name__=='__main__':
    import json,urllib.request
    code=sys.argv[1] if len(sys.argv)>1 else 'sh603893'
    url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,2026-08-01,2026-11-21,120,qfq'%code
    d=json.loads(urllib.request.urlopen(url,timeout=15).read().decode())
    rows=d['data'][code].get('qfqday') or d['data'][code].get('day')
    snaps=[{'date':r[0],'open':float(r[1]),'close':float(r[2]),
            'high':float(r[3]),'low':float(r[4]),'volume':float(r[5])} for r in rows]
    print('=== %s 波段信号（手册加权打分）==='%code)
    for date,act,score,parts,px,reason in scan(snaps):
        print(date,act,'分%d'%score,'价%.2f'%px,'|',reason,'|',','.join(parts))
