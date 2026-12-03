# -*- coding: utf-8 -*-
"""盘前做T挂单计划（2026-11-27 回测定稿，正期望组合）。

依据 data/_stats/wbo_t_opt.json（196只×2018起×216组合扫描）：
  最优 dcoef=1.5 ATR, WR阈值=10/90, 双向, 振幅>=3%
  → 249笔 单笔+0.149% 胜47.4% 盈亏比1.44
  次优 dcoef=1.0, 只正T(WR>90), 振幅>=3% → 盈亏比1.67

口径（严格无未来函数、真实可执行）：
  用截至 t-1 的日线算 WR10/%B/OBV/ATR14/振幅中位数
  反T: WR<10 且 %B>70 且 OBV峰拐下 → 挂 sp=open+1.5*ATR 卖T仓，尾盘收盘买回
  正T: WR>90 且 %B<30 且 OBV谷拐上 → 挂 bp=open-1.5*ATR 买T仓，尾盘平仓
  振幅<3% 不做（空间不够覆盖成本）
  T仓=底仓1/3，底仓永留（留一手）

接口：plan(snaps, open_price=None) -> dict
"""
from __future__ import print_function
import os
import sys
import statistics

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

DCOEF = 1.5
WR_LO, WR_HI = 10.0, 90.0
AMP_MIN = 3.0
PB_HI, PB_LO = 70.0, 30.0
T_RATIO = 1.0/3


def plan(snaps, open_price=None):
    """返回当日做T挂单计划。snaps 为截至昨日(或含今日开盘前)的日线。"""
    empty = {'action': 'HOLD', 'reason': '', 'confidence': 0}
    if not snaps or len(snaps) < 30:
        return dict(empty, reason='日线不足')
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or c[k]) for k, s in enumerate(snaps)]
    l = [float(s.get('low') or c[k]) for k, s in enumerate(snaps)]
    v = [float(s.get('volume') or 0) for k, s in enumerate(snaps)]
    n = len(c)
    t = n - 1
    # WR10
    hh = max(h[t-9:t+1]); ll = min(l[t-9:t+1])
    wr = (hh - c[t]) / (hh - ll) * 100 if hh > ll else 50.0
    # %B (20,2)
    w = c[t-19:t+1]; m = sum(w)/20.0
    sd = (sum((x-m)**2 for x in w)/20.0)**0.5
    pb = (c[t]-(m-2*sd))/(4*sd)*100 if sd > 1e-9 else 50.0
    # 振幅中位数
    amps = [(h[k]-l[k])/c[k-1]*100 for k in range(t-19, t+1) if c[k-1] > 0]
    amp = statistics.median(amps) if amps else 0.0
    # OBV 拐头
    obv = [0.0]*n
    for k in range(1, n):
        obv[k] = obv[k-1] + (v[k] if c[k] > c[k-1] else (-v[k] if c[k] < c[k-1] else 0.0))
    obv_up = obv[t] > obv[t-1] and obv[t-1] <= min(obv[t-6:t])
    obv_dn = obv[t] < obv[t-1] and obv[t-1] >= max(obv[t-6:t])
    # ATR14
    atr = sum(max(h[k]-l[k], abs(h[k]-c[k-1]), abs(l[k]-c[k-1]))
              for k in range(t-13, t+1)) / 14.0
    op = float(open_price or c[t])
    if op <= 0 or atr <= 0:
        return dict(empty, reason='价格/ATR无效')
    d = min(max(DCOEF*atr/op*100, 0.4), 5.0)
    base = {'wr': round(wr,1), 'pb': round(pb,1), 'amp': round(amp,2),
            'atr': round(atr,3), 'd_pct': round(d,2), 't_ratio': T_RATIO}
    if amp < AMP_MIN:
        return dict(empty, reason='振幅%.1f%%<%.0f%% 空间不足' % (amp, AMP_MIN), **base)
    # 强信号：WR<10 或 >90
    if wr < WR_LO and pb > PB_HI and obv_dn:
        sp = op*(1+d/100)
        return dict(base, action='RTS', reason='盘前强反T: WR%.0f+%B%.0f+OBV峰拐+%.1fATR' % (wr,pb,DCOEF),
                    confidence=80, sell_px=round(sp,2), buy_px=round(sp*(1-0.8*d/100),2))
    if wr > WR_HI and pb < PB_LO and obv_up:
        bp = op*(1-d/100)
        return dict(base, action='BUY', reason='盘前强正T: WR%.0f+%B%.0f+OBV谷拐+%.1fATR' % (wr,pb,DCOEF),
                    confidence=80, buy_px=round(bp,2), sell_px=round(bp*(1+0.8*d/100),2))
    return dict(empty, reason='WR%.0f/%%B%.0f未达强信号(需WR<10或>90)' % (wr,pb), **base)


if __name__ == '__main__':
    from kline import kline_store as K 
    st = K.load_store()
    for code in ('sh600188','sh600900','sh601088','sz000001'):
        sn = [s for s in (st.get(code,{}).get('snaps') or []) if s.get('close')][-120:]
        print(code, plan(sn))
