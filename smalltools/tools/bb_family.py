# -*- coding: utf-8 -*-
"""BB 家族三信号（2026-11-21）—— 依据《BB指标全解手册》，通用指标，非券商特有。

三信号：
1) %B 布林极限（Percent B）：(C-LOWER)/(UPPER-LOWER)，0~1 刻度（*100 得 0~100）
   - 中轨穿越(0.5)、背离、沿轨行走(Walking the Band)；除零保护：带宽<eps 输出 0.5
2) BBW 带宽（BandWidth）：(UPPER-LOWER)/MID*100，波动率代理
   - Squeeze(挤压)：BBW 处 250日 10% 分位以下；Bulge(膨胀)：快速放大
   - 突破确认：Squeeze 后 BBW 上穿 20 日均值
3) BBIBOLL 多空布林线：中轨=BBI=(MA3+MA6+MA12+MA24)/4，上下轨=BBI±n*σ
   - 站上 BBI 偏多、跌破偏空；轨距收敛后发散+站上BBI = 变盘启动
   - %B 用 BBIBOLL 轨道算 = "多空版%B"

另：BB背离（价格与%B走势相悖，顶背离/底背离，最小间隔5根）。
注：BIAS(6)乖离率是独立指标（用户软件里显示的"BB"），与本模块的 %B 不同，见 _bb_bias.py。

接口（全部无未来函数，当日收盘后算）：
  percent_b(snaps, n=20, k=2.0) -> list[float|None]  0~1
  bbw(snaps, n=20, k=2.0) -> list[float|None]        百分数
  bbiboll(snaps, n=6, k=2.0) -> dict{mid,upper,lower,width,...}
  squeeze_state(snaps, n=20, k=2.0, window=250, q=0.10) -> dict
  bias_percent_b(snaps, n=6, k=2.0) -> list[float|None]  多空版%B
  divergence(snaps, n=20, k=2.0, gap=5) -> dict{top,bottom}
  signal(snaps) -> dict 综合信号（三信号+背离+变盘）
"""
from __future__ import print_function
import math
import os as _os, sys as _sys
import os, sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

EPS = 1e-9


def _sma(v, p):
    if not v or len(v) < p:
        return [None] * len(v)
    out = [None] * (p - 1)
    s = sum(v[:p])
    out.append(s / p)
    for i in range(p, len(v)):
        s += v[i] - v[i - p]
        out.append(s / p)
    return out


def _std(w):
    if not w:
        return 0.0
    m = sum(w) / len(w)
    return (sum((x - m) ** 2 for x in w) / len(w)) ** 0.5


def _boll_bands(closes, n=20, k=2.0):
    mid = _sma(closes, n); up = [None]*len(closes); lo = [None]*len(closes)
    for i in range(n-1, len(closes)):
        w = closes[i-n+1:i+1]; m = mid[i]
        sd = _std(w)
        up[i] = m + k*sd; lo[i] = m - k*sd
    return mid, up, lo


def percent_b(snaps, n=20, k=2.0):
    """%B = (C-LOWER)/(UPPER-LOWER)，0~1 刻度；带宽<eps输出0.5（除零保护）。"""
    c = [float(s['close']) for s in snaps]
    mid, up, lo = _boll_bands(c, n, k)
    out = [None]*len(c)
    for i in range(len(c)):
        if up[i] is None or lo[i] is None or mid[i] is None:
            continue
        w = up[i]-lo[i]
        out[i] = 0.5 if w < EPS else (c[i]-lo[i])/w
    return out


def bbw(snaps, n=20, k=2.0):
    """BBW=(UPPER-LOWER)/MID*100，波动率代理。"""
    c = [float(s['close']) for s in snaps]
    mid, up, lo = _boll_bands(c, n, k)
    out = [None]*len(c)
    for i in range(len(c)):
        if up[i] is None or lo[i] is None or mid[i] in (None, 0.0):
            continue
        out[i] = (up[i]-lo[i])/mid[i]*100
    return out


def bbi_line(closes):
    """BBI多空线=(MA3+MA6+MA12+MA24)/4。"""
    ma = {p: _sma(closes, p) for p in (3, 6, 12, 24)}
    n = len(closes)
    out = [None]*n
    for i in range(n):
        vals = [ma[p][i] for p in (3, 6, 12, 24)]
        if all(v is not None for v in vals):
            out[i] = sum(vals)/4
    return out


def bbiboll(snaps, n=6, k=2.0):
    """BBIBOLL多空布林线：中轨=BBI，上下轨=BBI±k*σ(取最近n根BBI标准差)。"""
    c = [float(s['close']) for s in snaps]
    bbi = bbi_line(c)
    up = [None]*len(c); lo = [None]*len(c); width = [None]*len(c)
    for i in range(len(c)):
        if bbi[i] is None or i < n-1:
            continue
        w = [x for x in bbi[i-n+1:i+1] if x is not None]
        if len(w) < n:
            continue
        sd = _std(w)
        up[i] = bbi[i] + k*sd; lo[i] = bbi[i] - k*sd
        width[i] = up[i]-lo[i]
    return {'bbi': bbi, 'upper': up, 'lower': lo, 'width': width}


def squeeze_state(snaps, n=20, k=2.0, window=250, q=0.10):
    """BBW Squeeze/Bulge 状态 + 突破确认（手册§三）。"""
    w = bbw(snaps, n, k)
    valid = [x for x in w if x is not None]
    if len(valid) < 30:
        return {'state': 'unknown', 'pct': None, 'reason': '样本不足'}
    cur = w[-1]
    recent = [x for x in w[-window:] if x is not None]
    recent_sorted = sorted(recent)
    rank = sum(1 for x in recent_sorted if x <= cur) / len(recent_sorted)
    ma20 = sum(x for x in w[-20:] if x is not None) / min(20, len([x for x in w[-20:] if x is not None]))
    prev = w[-2] if len(w) > 1 and w[-2] is not None else cur
    squeeze = rank <= q
    bulge = cur > ma20 * 1.3 and cur > prev
    breakout = squeeze and cur > ma20  # 手册：挤压后带宽上穿20日均值=突破确认
    if breakout:
        state = 'breakout'
    elif bulge:
        state = 'bulge'
    elif squeeze:
        state = 'squeeze'
    else:
        state = 'normal'
    return {'state': state, 'pct': round(rank*100, 1), 'bbw': round(cur, 2),
            'ma20': round(ma20, 2), 'reason': '%s(分位%.0f%%)' % (state, rank*100)}


def bias_percent_b(snaps, n=6, k=2.0):
    """多空版%B：用 BBIBOLL 的上下轨算 %B。"""
    c = [float(s['close']) for s in snaps]
    bb = bbiboll(snaps, n, k)
    out = [None]*len(c)
    for i in range(len(c)):
        up, lo = bb['upper'][i], bb['lower'][i]
        if up is None or lo is None:
            continue
        w = up-lo
        out[i] = 0.5 if w < EPS else (c[i]-lo)/w
    return out


def divergence(snaps, n=20, k=2.0, gap=5):
    """BB背离：价格与创新高/新低但%B未同步（手册§六，最小间隔5根）。"""
    c = [float(s['close']) for s in snaps]
    pb = percent_b(snaps, n, k)
    if len(c) < n+gap+1:
        return {'top': False, 'bottom': False, 'reason': '样本不足'}
    def local_extrema(vals, is_high):
        pts=[]
        for i in range(gap, len(vals)-gap):
            w=vals[i-gap:i+gap+1]
            w=[x for x in w if x is not None]
            if not w: continue
            if is_high and vals[i] is not None and vals[i]>=max(w): pts.append(i)
            if not is_high and vals[i] is not None and vals[i]<=min(w): pts.append(i)
        # 去密集点
        out=[]
        for p in pts:
            if not out or p-out[-1]>=gap: out.append(p)
        return out
    price_hi=local_extrema(c,True); pb_hi=local_extrema(pb,True)
    price_lo=local_extrema(c,False); pb_lo=local_extrema(pb,False)
    top=False; bottom=False
    if price_hi and pb_hi:
        ph,pp=price_hi[-1],pb_hi[-1]
        prev_ph=[x for x in price_hi if x<ph-gap]
        prev_pp=[x for x in pb_hi if x<pp-gap]
        if prev_ph and prev_pp and c[ph]>c[prev_ph[-1]] and pb[pp]<pb[prev_pp[-1]]:
            top=True
    if price_lo and pb_lo:
        pl,pp=price_lo[-1],pb_lo[-1]
        prev_pl=[x for x in price_lo if x<pl-gap]
        prev_pp=[x for x in pb_lo if x<pp-gap]
        if prev_pl and prev_pp and c[pl]<c[prev_pl[-1]] and pb[pp]>pb[prev_pp[-1]]:
            bottom=True
    return {'top': top, 'bottom': bottom,
            'reason': ('顶背离' if top else '')+('底背离' if bottom else '') or '无背离'}


def divergence_series(snaps, n=20, k=2.0, gap=5):
    """逐日背离序列 list[dict{top,bottom}]，供回测按日判定（divergence()只给末尾快照）。"""
    c = [float(s['close']) for s in snaps]
    pb = percent_b(snaps, n, k)
    m = len(c)
    out = [{'top': False, 'bottom': False} for _ in range(m)]
    if m < n + gap + 1:
        return out
    def local_extrema(vals, is_high):
        """一次算全部极值点（O(n*gap)），不去重密集点，配对时按 gap 筛。"""
        pts = []
        for i in range(gap, m - gap):
            w = [x for x in vals[i-gap:i+gap+1] if x is not None]
            if not w or vals[i] is None:
                continue
            if is_high and vals[i] >= max(w):
                pts.append(i)
            elif not is_high and vals[i] <= min(w):
                pts.append(i)
        return pts
    c_hi = local_extrema(c, True)
    pb_hi = local_extrema(pb, True)
    c_lo = local_extrema(c, False)
    pb_lo = local_extrema(pb, False)
    # 无未来函数：极值点 i 在 i+gap 才确认可用；逐日 d 只用 (i+gap<=d) 的极值点
    for d in range(n + gap*2, m):
        # 顶背离：两个已确认价格峰，后峰价更高但对应%B峰更低
        ch = [x for x in c_hi if x + gap <= d]
        ph = [x for x in pb_hi if x + gap <= d]
        if len(ch) >= 2 and len(ph) >= 2:
            t2 = ch[-1]; t1 = ch[-2]
            pb2 = next((x for x in reversed(ph) if abs(x - t2) <= gap), None)
            pb1 = next((x for x in reversed(ph) if x < t2 - gap), None)
            if (pb2 is not None and pb1 is not None and c[t2] > c[t1]
                    and pb[pb2] is not None and pb[pb1] is not None and pb[pb2] < pb[pb1]):
                out[d]['top'] = True
        # 底背离
        cl = [x for x in c_lo if x + gap <= d]
        pl = [x for x in pb_lo if x + gap <= d]
        if len(cl) >= 2 and len(pl) >= 2:
            t2 = cl[-1]; t1 = cl[-2]
            pb2 = next((x for x in reversed(pl) if abs(x - t2) <= gap), None)
            pb1 = next((x for x in reversed(pl) if x < t2 - gap), None)
            if (pb2 is not None and pb1 is not None and c[t2] < c[t1]
                    and pb[pb2] is not None and pb[pb1] is not None and pb[pb2] > pb[pb1]):
                out[d]['bottom'] = True
    return out


def signal(snaps):
    """综合信号：%B位置 + BBW变盘 + BBIBOLL多空 + 背离。"""
    if not snaps or len(snaps) < 30:
        return {'action':'HOLD','reason':'数据不足'}
    c=[float(s['close']) for s in snaps]
    pb=percent_b(snaps); sq=squeeze_state(snaps); bb=bbiboll(snaps); div=divergence(snaps)
    t=len(c)-1
    cur_pb=pb[t] if t<len(pb) else None
    bbi=bb['bbi'][t]
    above_bbi = bbi is not None and c[-1]>bbi
    actions=[]; reasons=[]
    # BBIBOLL 变盘（手册§四：收敛后向上发散+站上BBI=启动）
    if sq['state']=='breakout' and above_bbi:
        actions.append('BUY'); reasons.append('BBIBOLL收敛后发散+站上BBI(变盘启动)')
    elif sq['state']=='breakout' and not above_bbi:
        actions.append('SELL'); reasons.append('BBIBOLL收敛后发散但跌破BBI(向下变盘)')
    elif sq['state']=='squeeze':
        reasons.append('BBW挤压(变盘临近,等方向)')
    # BBI 多空分水岭
    if above_bbi:
        reasons.append('站上BBI偏多')
    else:
        reasons.append('跌破BBI偏空')
    # %B 位置
    if cur_pb is not None:
        if cur_pb>1: reasons.append('%%B超买沿轨(%.2f)'%cur_pb)
        elif cur_pb<0: reasons.append('%%B超卖破下轨(%.2f)'%cur_pb)
        elif cur_pb>=0.8: reasons.append('%%B强势区(%.2f)'%cur_pb)
        elif cur_pb<=0.2: reasons.append('%%B弱势区(%.2f)'%cur_pb)
    # 背离
    if div['top']: actions.append('SELL'); reasons.append('BB顶背离')
    if div['bottom']: actions.append('BUY'); reasons.append('BB底背离')
    action = 'BUY' if 'BUY' in actions else ('SELL' if 'SELL' in actions else 'HOLD')
    return {'action':action,'reason':'；'.join(reasons),
            'pb':round(cur_pb,3) if cur_pb is not None else None,
            'bbw':sq,'bbi':round(bbi,2) if bbi is not None else None,
            'divergence':div}


if __name__=='__main__':
    import json, sys
    from kline import kline_store as K 
    st=K.load_store()
    for code in sys.argv[1:] or ['sz000823','sz000593']:
        sn=[s for s in (st.get(code,{}).get('snaps') or []) if s.get('close')][-260:]
        print(code,json.dumps(signal(sn),ensure_ascii=False))
