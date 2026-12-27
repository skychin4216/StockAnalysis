# -*- coding: utf-8 -*-
"""做T方向闸门（2026-11-27 用户定稿，参考三份手册 + 持仓管理/日内做T策略_BB_OBV_WR_KDJ.md）。

用户口径：
  做T 先定位【股票走势】以及【大盘走势】
    大盘跌 + 个股趋势向上 → 先卖再买（反T）
    大盘向上 + 个股趋势向上 → 先买后卖（正T）
  详细到分时数据，参考 BB/OBV/WR/KDJ 四维共振。

手册依据：
  - docs/持仓管理/做T作战手册.md：第一层大盘硬门槛(20日跌幅<-8%全账户停做)、
    板块5日<-3%排除、个股 MA20 vs MA60 定结构、区间化(振幅中位数+非对称分配)
  - docs/持仓管理/波段高低点识别手册.md：波峰/波谷形态
  - docs/持仓管理/wave完整交易流程.md：WBO 主战场
  - docs/持仓管理/日内做T策略_BB_OBV_WR_KDJ.md：BB定边界/OBV验资金/WR判极端/KDJ确认转折；
    WR 0~100 口径 >80超卖偏多、<20超买偏空（与KDJ相反）；
    30分钟/日线定能不能做、5分钟找波峰波谷、1分钟扣扳机；
    中轨向下或WR钝化 → 当日停做；9:30-10:00只观察、14:45后不开新仓

接口 direction(snaps, index_snaps=None, minute_bars=None) -> dict
  allow: bool          是否允许今日做T
  prefer: 'RTS'/'BUY'/None   先卖后买 / 先买后卖
  reason / wr / pb / obv_up / obv_dn / trend / index_trend / session_ok
"""
from __future__ import print_function
import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import statistics
from t import t_common as TC

WR_OVERSOLD = TC.WR_OVERSOLD       # WR>80 超卖(偏多)，0~100口径
WR_OVERBOUGHT = TC.WR_OVERBOUGHT   # WR<20 超买(偏空)


def _wr(h, l, c, t, n=10):
    if t < n: return 50.0
    hh=max(h[t-n+1:t+1]); ll=min(l[t-n+1:t+1])
    return (hh-c[t])/(hh-ll)*100 if hh>ll else 50.0


def _pb(c, t, n=20):
    if t < n: return 50.0
    w=c[t-n+1:t+1]; m=sum(w)/n
    sd=(sum((x-m)**2 for x in w)/n)**0.5
    return (c[t]-(m-2*sd))/(4*sd)*100 if sd>1e-9 else 50.0


def direction(snaps, index_snaps=None, minute_bars=None, now_hhmm=None, breadth_regime=None):
    empty={'allow':False,'prefer':None,'reason':'','wr':50,'pb':50,
           'obv_up':False,'obv_dn':False,'trend':'FLAT','index_trend':'FLAT',
           'session_ok':True}
    if not snaps or len(snaps)<60: return dict(empty,reason='日线不足')
    c=[float(s.get('close') or 0) for s in snaps]
    h=[float(s.get('high') or c[k]) for k,s in enumerate(snaps)]
    l=[float(s.get('low') or c[k]) for k,s in enumerate(snaps)]
    v=[float(s.get('volume') or 0) for k,s in enumerate(snaps)]
    t=len(c)-1
    # ── 手册第一层：大盘硬门槛 ──
    idx_trend='FLAT'; idx_dev=0.0
    if index_snaps and len(index_snaps)>=21:
        ic=[float(s['close']) for s in index_snaps]
        idx_dev=(ic[-1]/ic[-21]-1)*100          # 20日涨跌幅
        _tr = TC.IDX_20D_TREND_PCT
        idx_trend='DOWN' if idx_dev<-_tr else ('UP' if idx_dev>_tr else 'FLAT')
        if idx_dev<TC.IDX_20D_STOP_PCT:
            return dict(empty,reason='大盘20日跌幅%.1f%%<%.0f%% → 全账户停做T'%(
                idx_dev,TC.IDX_20D_STOP_PCT),index_trend=idx_trend)
    # 无指数快照时用个股自身近20日方向近似（离线可用）
    else:
        idx_dev=(c[-1]/c[-21]-1)*100 if len(c)>=21 else 0
        _tr = TC.IDX_20D_TREND_PCT
        idx_trend='DOWN' if idx_dev<-_tr else ('UP' if idx_dev>_tr else 'FLAT')
    # ── 个股趋势结构：MA20 vs MA60 ──
    ma20=sum(c[t-19:t+1])/20
    ma60=sum(c[t-59:t+1])/60
    stock_up = c[t]>ma20 and ma20>ma60
    stock_down = c[t]<ma20 and ma20<ma60
    trend='UP' if stock_up else ('DOWN' if stock_down else 'FLAT')
    # 手册：中轨向下/单边市 → 停做（近似：MA20 明显下行且价在下方）
    if ma20 < sum(c[t-24:t-4])/20 and c[t]<ma20 and idx_trend=='DOWN':
        return dict(empty,reason='中轨向下+大盘跌 → 单边市停做T',trend=trend,index_trend=idx_trend)
    # ── 四维指标（BB/OBV/WR；KDJ 用 J RSV 近似）──
    wr=_wr(h,l,c,t); pb=_pb(c,t)
    obv=[0.0]*len(c)
    for k in range(1,len(c)):
        obv[k]=obv[k-1]+(v[k] if c[k]>c[k-1] else (-v[k] if c[k]<c[k-1] else 0.0))
    obv_up=obv[t]>obv[t-1] and obv[t-1]<=min(obv[t-6:t])
    obv_dn=obv[t]<obv[t-1] and obv[t-1]>=max(obv[t-6:t])
    hh=max(h[t-8:t+1]); ll=min(l[t-8:t+1])
    j=(c[t]-ll)/(hh-ll)*100 if hh>ll else 50
    # WR 钝化屏蔽：近3日 WR 连续贴 0/100
    wrs=[_wr(h,l,c,k) for k in range(t-2,t+1)]
    wr_dull=all(x>=98 or x<=2 for x in wrs)
    # ── 时间窗（手册：9:30-10:00只观察、14:45后不开新仓）──
    import time
    hhmm=now_hhmm or int(time.strftime('%H%M'))
    _sess_from = TC.DIRECTION_SESSION_FROM_HM
    _sess_to = TC.REVERSE_T_CUTOFF_HM
    session_ok = _sess_from<=hhmm<=_sess_to
    if not session_ok:
        return dict(empty,reason='非做T时段(%04d)：%02d:%02d-%02d:%02d才下单'%(
            hhmm,_sess_from//100,_sess_from%100,_sess_to//100,_sess_to%100),
                    wr=round(wr,1),pb=round(pb,1),obv_up=obv_up,obv_dn=obv_dn,
                    trend=trend,index_trend=idx_trend,session_ok=False)
    # ── 方向判定（用户定稿）──
    prefer=None; reasons=[]
    if idx_trend=='DOWN' and (stock_up or trend=='FLAT'):
        # 大盘跌 + 个股趋势向上 → 先卖再买（反T，高抛后回落接回）
        prefer='RTS'; reasons.append('大盘跌%.1f%%+个股%s → 反T(先卖后买)'%(idx_dev,trend))
    elif idx_trend=='UP' and stock_up:
        # 大盘向上 + 个股趋势向上 → 先买后卖（正T）
        prefer='BUY'; reasons.append('大盘涨%.1f%%+个股向上 → 正T(先买后卖)'%idx_dev)
    elif idx_trend=='DOWN' and stock_down:
        return dict(empty,reason='大盘跌+个股也弱 → 停做(不接飞刀)',wr=round(wr,1),
                    pb=round(pb,1),trend=trend,index_trend=idx_trend)
    else:
        prefer='BUY' if (wr>WR_OVERSOLD and pb<35 and obv_up) else (
               'RTS' if (wr<WR_OVERBOUGHT and pb>65 and obv_dn) else None)
        reasons.append('震荡市按四维共振定方向(WR%.0f/%%B%.0f)'%(wr,pb))
    # 2026-12-22：市场宽度（冰点/沸点）方向偏置（A/B：冰点/偏冷日正T超额为正、反T为负；
    # 只在大盘未跌（非用户明确「大盘跌+个股升→反T」规则）时把方向拉到正T）
    _br = None
    try:
        from market import breadth_regime as _BR
        _br = _BR.bias(breadth_regime) if breadth_regime else _BR.bias()
        if _br.get("ok") and _br.get("prefer") == "T_BUY" and prefer == "RTS" \
                and idx_trend != "DOWN" and trend != "DOWN":
            prefer = "BUY"
            reasons.append("宽度%s→正T优先(A/B)：%s" % (_br.get("regime"), _br.get("ev")))
    except Exception:  # noqa: BLE001
        _br = None
    # 四维共振确认（手册：四者共振才开枪）
    if prefer=='BUY':
        ok = (pb<50 or obv_up) and not (wr<WR_OVERBOUGHT)
        if wr_dull: ok = ok and obv_up   # WR钝化时只信OBV
        if j>90: ok=False; reasons.append('J>90超买不宜低吸')
    else:
        ok = (pb>50 or obv_dn) and not (wr>WR_OVERSOLD)
        if wr_dull: ok = ok and obv_dn
        if j<10: ok=False; reasons.append('J<10超卖不宜高抛')
    if not ok:
        return dict(empty,reason='四维未共振: '+'; '.join(reasons),wr=round(wr,1),
                    pb=round(pb,1),obv_up=obv_up,obv_dn=obv_dn,trend=trend,
                    index_trend=idx_trend,session_ok=True,
                    breadth=(_br if _br and _br.get("ok") else None))
    return {'allow':True,'prefer':prefer,'reason':'; '.join(reasons),
            'wr':round(wr,1),'pb':round(pb,1),'obv_up':obv_up,'obv_dn':obv_dn,
            'j':round(j,1),'trend':trend,'index_trend':idx_trend,'session_ok':True,
            'breadth':(_br if _br and _br.get('ok') else None)}


if __name__=='__main__':
    import sys,os,json
    sys.path.insert(0,TOOLS)
    from kline import kline_store as K 
    st=K.load_store()
    idx=(st.get('sh000001',{}).get('snaps') or [])
    for code in ('sh600188','sh600905','sz000001'):
        sn=[s for s in (st.get(code,{}).get('snaps') or []) if s.get('close')][-120:]
        print(code,direction(sn,idx,now_hhmm=1030))
