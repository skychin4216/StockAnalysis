# -*- coding: utf-8 -*-
"""市场分档补充信号（2026-11-29 §126 用户任务3）。

实测结论（keep_nodes_bt.py，全池）：
- KDJ：仅熊市 J<20 正向（重叠76%，+0.37pp均值/+0.8pp胜率）→ 熊市档挂回，其余删
- 已涨票(近20日>10%)延续：
    牛市(强势)：所有信号负 → 不加仓、不额外加分
    震荡(中线)：缩量量比<0.8(+0.10)、六维波峰卖点(+0.57,样本小)
    熊市(跌透)：缩量量比<0.8(+1.28/胜率+9pp)
- 详情页共振≥3：四档全正向（已在 _wbo_short 独立接入）

接口：regime_boost(snaps, hi, i, market_snaps, regime=None) -> (bonus, note)
  snaps=个股日K, hi=买点下标, market_snaps=指数日K(上证), regime=强制档(调试用)
"""
from __future__ import print_function
import os, sys
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)


def kdj_j(h, l, c, n=9):
    K=D=50.0
    for t in range(n-1,len(c)):
        hh=max(h[t-n+1:t+1]); ll=min(l[t-n+1:t+1])
        rsv=(c[t]-ll)/(hh-ll)*100 if hh>ll else 50.0
        K=(2*K+rsv)/3; D=(2*D+K)/3
    return 3*K-2*D


def regime_of(market_snaps):
    """跌透=熊市 / 中线=震荡 / 强势=牛市。"""
    try:
        from market.market_env import state3
        return state3(market_snaps).get('label','中线')
    except Exception:
        return '中线'


def vol_ratio(snaps, i):
    """当日量 / 前5日均量（简化量比）。"""
    if i<5: return 1.0
    v=[float(x.get('volume') or 0) for x in snaps[:i+1]]
    base=sum(v[i-5:i])/5
    return v[i]/base if base else 1.0


def chg20(snaps,i):
    if i<20: return 0.0
    c=[float(x['close']) for x in snaps[:i+1]]
    if c[i-20]<=0: return 0.0  # 防脏数据 close='0' 除零
    return (c[i]/c[i-20]-1)*100


def peak6(snaps,i):
    """六维波峰卖点（简化：OBV峰拐下 + 近20日高位）。"""
    try:
        from wave.wave_system_bt import build_turn_maps
        _,sell=build_turn_maps(snaps[:i+1])
        return any(k in sell for k in range(max(0,i-2),i+1))
    except Exception:
        return False


def regime_boost(snaps, i, market_snaps, regime=None):
    """返回 (bonus, note, regime_label)。全部为加分不删票。"""
    rg = regime or regime_of(market_snaps)
    bonus, notes = 0, []
    c=[float(x['close']) for x in snaps[:i+1]]
    h=[float(x['high']) for x in snaps[:i+1]]
    l=[float(x['low']) for x in snaps[:i+1]]
    vr=vol_ratio(snaps,i)
    up=chg20(snaps,i)>10
    if rg=='跌透':  # 熊市
        j=kdj_j(h,l,c)
        if j<20:
            bonus+=5; notes.append('熊市KDJ超卖(J%.0f)'%j)
        if up and vr<0.8:
            bonus+=6; notes.append('已涨缩量惜售(vr%.2f)'%vr)
    elif rg=='中线':  # 震荡
        if up and vr<0.8:
            bonus+=2; notes.append('已涨缩量(vr%.2f)'%vr)
        if up and peak6(snaps,i):
            bonus+=3; notes.append('六维波峰提示(减仓信号)')
    else:  # 强势/牛市：已涨票不加仓
        pass
    return bonus, (' '.join(notes) if notes else ''), rg
