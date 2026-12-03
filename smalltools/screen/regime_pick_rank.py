# -*- coding: utf-8 -*-
"""大盘下跌期的候选优先序（2026-11-27 用户定稿，通用规则）。

用户口径：QMT 模拟账户最大资金5万、6层仓=3万、最多持股3只；
弱市（大盘下跌趋势）优先选【得分高 + 市值较小 + 单价低】的票。
「通用，不只是针对模拟盘」→ 本模块作用于生成订单前的候选排序，
所有账户/PC/APK 共用；不改变任何风控闸门，只调整优先级。

大盘下跌趋势判定（只用历史，无未来函数）：
  上证 sh000001 近20日 MA5 < MA20 且 近5日收益<0 → DOWN
  否则 FLAT/UP（不启用弱市偏好，维持原排序）

弱市打分（越大越优先）：
  score = 2.0*norm(得分) + 1.5*norm(1/市值) + 1.0*norm(1/单价)
  全用分位归一化，避免量纲；市值/单价缺失时用中位值兜底。
"""
from __future__ import print_function
import json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
STORE=os.path.join(ROOT,'data','kline_store.json')


def market_regime():
    """返回 'DOWN' / 'FLAT' / 'UP'。"""
    try:
        st=json.load(open(STORE,encoding='utf-8'))
        sn=[s for s in (st.get('sh000001',{}).get('snaps') or []) if s.get('close')]
        if len(sn)<25: return 'FLAT'
        c=[float(s['close']) for s in sn]
        ma5=sum(c[-5:])/5; ma20=sum(c[-20:])/20
        r5=(c[-1]/c[-6]-1)*100 if len(c)>=6 else 0
        if ma5<ma20 and r5<0: return 'DOWN'
        if ma5>ma20 and r5>0: return 'UP'
        return 'FLAT'
    except Exception:
        return 'FLAT'


def _rank_norm(vals, reverse=False):
    """分位归一化到 0..1；reverse=True 时值越小得分越高。"""
    if not vals: return []
    s=sorted(vals)
    out=[]
    for v in vals:
        idx=sum(1 for x in s if x<v)/max(1,len(s)-1)
        out.append(1.0-idx if reverse else idx)
    return out


def rank(cands, price_map=None):
    """cands: [{secid,name,ratio,...}]。返回排序后的新列表（不改原对象）。
    非 DOWN 时原样返回（保持现有规则）。"""
    reg=market_regime()
    if reg!='DOWN' or not cands:
        return list(cands), reg, ''
    # 市值
    cap={}
    try:
        from signals import fund_guard as fg 
        cap=fg.load_market_cap_map([c.get('secid') for c in cands]) or {}
    except Exception:
        pass
    def cap_of(c):
        k=str(c.get('secid') or '')
        for kk in (k,k[2:] if len(k)>6 else k):
            if cap.get(kk): return float(cap[kk])
        return 0.0
    pm=price_map or {}
    caps=[cap_of(c) or 0 for c in cands]
    caps_ok=[x for x in caps if x>0]
    cap_med=statistics.median(caps_ok) if caps_ok else 100.0
    caps=[x if x>0 else cap_med for x in caps]
    prices=[float(pm.get(c.get('secid')) or c.get('price') or 0) for c in cands]
    p_ok=[x for x in prices if x>0]
    p_med=statistics.median(p_ok) if p_ok else 10.0
    prices=[x if x>0 else p_med for x in prices]
    ratios=[float(c.get('ratio') or 0) for c in cands]
    nr=_rank_norm(ratios)
    nc=_rank_norm(caps,reverse=True)   # 市值越小分越高
    np_=_rank_norm(prices,reverse=True)  # 单价越低分越高
    scored=[(2.0*nr[i]+1.5*nc[i]+1.0*np_[i],i) for i in range(len(cands))]
    scored.sort(key=lambda x:-x[0])
    out=[cands[i] for _,i in scored]
    note='弱市偏好(得分↑市值↓单价↓): '+', '.join(
        '%s %.2f'%(str(cands[i].get('name') or cands[i].get('secid'))[:6],s)
        for s,i in scored[:3])
    return out, reg, note


if __name__=='__main__':
    print('大盘状态',market_regime())
    demo=[{'secid':'sh600026','name':'中远海能','ratio':0.55},
          {'secid':'sz000001','name':'平安银行','ratio':0.6}]
    r,reg,note=rank(demo,{'sh600026':16.47,'sz000001':12.0})
    print(reg,note)
