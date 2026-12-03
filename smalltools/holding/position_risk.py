# -*- coding: utf-8 -*-
"""持仓动态风控：不等 -12% 才止损，持续盯 BB/OBV/WR/KDJ/量能及时减仓与做T（2026-11-29 §135）。

手册源 docs/持仓管理/日内做T策略_BB_OBV_WR_KDJ.md：
  BB定边界与波峰波谷 / OBV验资金真假 / WR判极端位置 / KDJ确认转折节奏。
  卖出四条件：BB峰拐 + OBV峰拐(顶背离) + WR≤20拐头 + J>80死叉 → 高抛/减仓。
  买入四条件：BB谷拐 + OBV谷拐(底背离) + WR≥80拐头 + J<20金叉 → 低吸T仓。
  动态过滤：BB开口扩张(带宽/中轨>8%)或WR钝化(连续3根贴0/100) → 停做T。

输出 risk_action(code, snaps, cost, qty) -> dict(level, action, ratio, why, signals)
-12% 仍是最后防线 R0，但 R1/R2 会提前减仓。

本模块为单一事实源，APK PositionRisk.kt 镜像（用户定规：APK必同步PC）。
"""
from __future__ import print_function
import sys, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=TOOLS
TOOLS=os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()


def _peaks(snaps):
    """BB/OBV 谷拐买点集 / 峰拐卖点集（复用 wave 单一事实源）。"""
    try:
        from wave.wave_system_bt import build_turn_maps
        return build_turn_maps(snaps)
    except Exception:
        return set(), set()


def _wr_series(snaps, p=10):
    from resonance.resonance_signals import _wr
    h=[float(s['high']) for s in snaps]; l=[float(s['low']) for s in snaps]
    c=[float(s['close']) for s in snaps]
    return _wr(h,l,c,p)


def _kdj_j(snaps, n=9):
    from resonance.resonance_signals import _skdj
    h=[float(s['high']) for s in snaps]; l=[float(s['low']) for s in snaps]
    c=[float(s['close']) for s in snaps]
    k,d=_skdj(h,l,c,n)
    if not k or k[-1] is None: return 50.0
    return 3*k[-1]-2*(d[-1] or 50.0)


def _rsi(snaps, p=14):
    c=[float(s['close']) for s in snaps]
    if len(c)<p+1: return 50.0
    g=sum(max(c[k]-c[k-1],0) for k in range(len(c)-p,len(c)))
    l=sum(max(c[k-1]-c[k],0) for k in range(len(c)-p,len(c)))
    return 100*g/(g+l) if g+l else 50.0


def _amt_ratio(snaps):
    v=[float(s.get('volume') or 0) for s in snaps]
    base=sum(v[-21:-1])/20 if len(v)>=21 else 0
    return v[-1]/base if base else 1.0


def _bb_width(snaps, n=20, k=2.0):
    c=[float(s['close']) for s in snaps]
    if len(c)<n: return 0.0, 0.0
    w=c[-n:]; m=sum(w)/n
    sd=(sum((x-m)**2 for x in w)/n)**0.5
    width=(4*k*sd)/m*100 if m else 0
    return width, sd/m*100 if m else 0


def _turn_pct(snaps):
    """换手率代理：成交量分位（本地无流通股本）。"""
    v=[float(s.get('volume') or 0) for s in snaps]
    if len(v)<20: return 50.0
    cur=v[-1]; w=v[-20:]
    return 100*sum(1 for x in w if x<=cur)/len(w)


def risk_action(snaps, cost=None, qty=None, i=None):
    """返回动态风控结论。ratio=目标仓位比例（相对当前持仓）。"""
    if not snaps or len(snaps)<60:
        return {'level':'NA','action':'数据不足','ratio':None,'why':[],'signals':{}}
    s=snaps[:i+1] if i is not None else snaps
    c=[float(x['close']) for x in s]
    price=c[-1]
    pnl=(price/cost-1)*100 if cost and cost>0 else None
    buy_t,sell_t=_peaks(s)
    wr=_wr_series(s)
    j=_kdj_j(s); rv=_rsi(s)
    amt=_amt_ratio(s)
    bw,bpct=_bb_width(s)
    turn=_turn_pct(s)
    ma20=sum(c[-20:])/20; ma60=sum(c[-60:])/60
    # 峰拐/谷拐是否在近2日出现
    n=len(s)
    peak_hit=any(k in sell_t for k in range(max(0,n-3),n))
    trough_hit=any(k in buy_t for k in range(max(0,n-3),n))
    wr_v=wr[-1] if wr and wr[-1] is not None else 50
    wr_prev=wr[-2] if len(wr)>=2 and wr[-2] is not None else 50
    # 动态过滤：停做T
    wr_blunt=all((wr[k] is not None and (wr[k]<=1 or wr[k]>=99)) for k in range(max(0,n-3),n))
    bb_expand = bw>8
    no_t = wr_blunt or bb_expand or price<ma60
    sig={'bb':round(bw,2),'obv_peak':peak_hit,'obv_trough':trough_hit,
         'wr':round(wr_v,1),'j':round(j,1),'rsi':round(rv,1),
         'amt':round(amt,2),'turn_pct':round(turn,1),'ma20':round(ma20,2),'ma60':round(ma60,2),
         'no_t':bool(no_t)}
    why=[]

    # R0 最后防线：-12%（用户：不能等跌到这才动，但保留）
    if pnl is not None and pnl<=-12:
        return {'level':'R0','action':'硬止损清仓','ratio':0.0,
                'why':['浮亏%.1f%%≥12%%最后防线（应由R1/R2提前减仓）'%pnl],'signals':sig}

    # R1 波峰共振减仓（手册卖出四条件，满足3条即减）
    sell_cnt=sum([peak_hit, wr_v<=20 and wr_v>=wr_prev-5, j>80, amt>1.5])
    chg=(c[-1]/c[-2]-1)*100 if n>1 else 0
    if sell_cnt>=3 or (amt>1.5 and chg<1):
        ratio=0.5 if sell_cnt>=3 else 0.667
        why.append('波峰共振%d/4(BB峰拐=%s/OBV峰拐=%s/WR≤20=%s/J>80=%s)'%(
            sell_cnt,peak_hit,peak_hit,wr_v<=20,j>80))
        why.append('放量滞涨(量比%.2f/涨幅%.2f%%)'%(amt,chg))
        return {'level':'R1','action':'波峰共振减仓','ratio':ratio,'why':why,'signals':sig}

    # R2 趋势破坏提前减仓（破MA20+OBV峰拐，或破MA60）
    if price<ma20 and peak_hit:
        return {'level':'R2','action':'破MA20+OBV峰拐减仓','ratio':0.5,
                'why':['收盘%.2f<MA20%.2f 且 OBV峰拐向下'%(price,ma20)],'signals':sig}
    if price<ma60 and pnl is not None and pnl<=-6:
        return {'level':'R2','action':'破MA60浮亏减仓','ratio':0.5,
                'why':['破MA60且浮亏%.1f%%（不等-12%%）'%pnl],'signals':sig}

    # R3 做T信号（买入四条件）
    buy_cnt=sum([trough_hit, wr_v>=80, j<20, rv<35])
    if trough_hit and buy_cnt>=3 and not no_t:
        return {'level':'R3','action':'正T低吸(≤底仓30%)','ratio':None,
                'why':['波谷共振%d/4(BB/OBV谷拐+WR≥80+J<20+RSI低)'%buy_cnt],'signals':sig}

    # R4 正常持有/停做
    if no_t:
        why.append('停做T：BB开口%.1f%%>8%%或WR钝化或破MA60'%bw)
    return {'level':'R4','action':'持有'+( '（停做T）' if no_t else '（可做T）'),
            'ratio':None,'why':why,'signals':sig}


if __name__=='__main__':
    import json, kline_store as K
    st=K.load_store()
    for code in ('sh600188','sh600362','sh601899','sz002579'):
        e=st.get(code,{})
        s=[x for x in (e.get('snaps') or []) if float(x.get('close') or 0)>0]
        if len(s)<60: continue
        r=risk_action(s, cost=s[-20]['close'])
        print(code,e.get('name') or '',r['level'],r['action'],r['ratio'],';'.join(r['why'])[:120])
