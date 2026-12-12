# -*- coding: utf-8 -*-
"""Wave退潮检测（2026-11-22）—— 判断一只历史wave票是否"波峰消失、进入稳定期"。

用户观察：兖矿能源最近没有以前的波峰了，暂时进入稳定期 → 不该继续按wave做。
定义：wave活跃 = 主力反复吸筹/拉升/洗盘；wave退潮 = 波动收敛、主力不再操作、进入横盘。

五维度判据（对比"近期"vs"历史"）：
1. 振幅收敛：近20日振幅 / 历史振幅中位数 < 0.6
2. ATR收敛：近14日ATR / 历史ATR中位数 < 0.7
3. 形态频率下降：近60日wave事件频率 < 历史的50%
4. 均线粘合：MA5/10/20 间距 < 2%（窄幅横盘=稳定期）
5. 成交量萎缩：近20日均量 / 历史均量 < 0.7

输出：{state: ACTIVE|DECAY|STABLE, score, parts}
- ACTIVE：波峰活跃，继续按wave做
- DECAY：退潮中（振幅/量能收缩），减少wave操作
- STABLE：已进稳定期（均线粘合+低波动），停止wave，等下一次启动
"""
from __future__ import print_function
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from phase.phase4_indicators import compute, sma, stdev


def detect(snaps, lookback=250):
    """snaps 旧→新，判断当前wave活跃度。"""
    if len(snaps)<120: return {'state':'UNKNOWN','score':0,'parts':['数据不足']}
    c=[s['close'] for s in snaps]; h=[s['high'] for s in snaps]
    l=[s['low'] for s in snaps]; v=[s.get('volume') or 0 for s in snaps]
    n=len(c)
    hist=snaps[max(0,n-lookback):n-20]  # 历史（排除近20日）
    recent=snaps[n-20:]
    if len(hist)<60: return {'state':'UNKNOWN','score':0,'parts':['历史不足']}
    hc=[s['close'] for s in hist]; hh=[s['high'] for s in hist]; hl=[s['low'] for s in hist]
    hv=[s.get('volume') or 0 for s in hist]
    parts=[]; decay=0
    # 1 振幅收敛
    def amp(seq_h,seq_l,seq_c):
        a=[(max(seq_h[i-19:i+1])-min(seq_l[i-19:i+1]))/seq_c[i]*100
           for i in range(19,len(seq_c)) if seq_c[i]>0]
        return sorted(a)[len(a)//2] if a else 0
    a_hist=amp(hh,hl,hc)
    a_rec=amp([s['high'] for s in recent],[s['low'] for s in recent],[s['close'] for s in recent])
    ratio=a_rec/a_hist if a_hist>0 else 1
    if ratio<0.6: decay+=1; parts.append('振幅收敛%.0f%%(%.1f→%.1f)'%(ratio*100,a_hist,a_rec))
    # 2 ATR收敛
    ind=compute(snaps)
    at=ind['atr_pct']
    ah=[x for x in at[max(0,n-lookback):n-20] if x]
    ar=[x for x in at[n-14:] if x]
    if ah and ar:
        rr=(sum(ar)/len(ar))/(sum(ah)/len(ah))
        if rr<0.7: decay+=1; parts.append('ATR收敛%.0f%%'%(rr*100))
    # 3 wave形态频率下降：近60日大波动次数 vs 历史同长度
    def swing_count(seq_c,seq_h,seq_l):
        cnt=0
        for i in range(20,len(seq_c)-2):
            up=(seq_h[i]-min(seq_l[i-20:i]))/seq_c[i]*100
            dn=(max(seq_h[i:i+3])-seq_c[i])/seq_c[i]*100
            if up>=8 or dn>=8: cnt+=1
        return cnt
    sc_hist=swing_count(hc,hh,hl)/max(1,len(hist))
    sc_rec=swing_count([s['close'] for s in snaps[max(0,n-60):]],
                       [s['high'] for s in snaps[max(0,n-60):]],
                       [s['low'] for s in snaps[max(0,n-60):]])/min(60,len(snaps))
    if sc_hist>0:
        remain=sc_rec/sc_hist
        if remain<0.3: decay+=2; parts.append('波峰消失(仅剩%.0f%%)'%(remain*100))
        elif remain<0.7: decay+=1; parts.append('波峰频率降%.0f%%'%(remain*100))
    # 4 均线粘合
    ma5=sma(c,5)[n-1]; ma10=sma(c,10)[n-1]; ma20=sma(c,20)[n-1]
    if None not in (ma5,ma10,ma20):
        spread=(max(ma5,ma10,ma20)-min(ma5,ma10,ma20))/c[n-1]*100
        if spread<2: decay+=1; parts.append('均线粘合%.1f%%'%spread)
    # 5 量能萎缩
    vr=(sum(v[n-20:])/20)/(sum(hv[-20:])/20) if sum(hv[-20:])>0 else 1
    if vr<0.7: decay+=1; parts.append('量能萎缩%.0f%%'%(vr*100))
    if decay>=4: state='STABLE'
    elif decay>=2: state='DECAY'
    else: state='ACTIVE'
    return {'state':state,'score':decay,'parts':parts,
            'amp_ratio':round(ratio,2),'vol_ratio':round(vr,2)}


if __name__=='__main__':
    import json
    # 兖矿能源 sh600188（专题库或kline_store）
    from kline.kline_store import load_store
    st=load_store()
    try:
        ex=json.load(open(_os.path.join(_ROOT,'data','params','archetype_klines.json'),encoding='utf-8'))
        st.update({('sh'+k if k.startswith('6') else 'sz'+k):{'snaps':v} for k,v in ex.items()})
    except Exception: pass
    for code in ['sh600188','sh603893','sz300014','sz002602']:
        sn=[s for s in (st.get(code,{}).get('snaps') or []) if s.get('close')]
        if sn: print(code,json.dumps(detect(sn),ensure_ascii=False))
        else: print(code,'无数据')
