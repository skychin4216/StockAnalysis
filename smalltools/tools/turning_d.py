# -*- coding: utf-8 -*-
"""转折+次日确认买点（D型）—— 2026-11-24 用户确认接入生产。

回测（修正日期错位后）：n=1718 胜54.5% 期望+3.18% 中位+1.77% 盈亏比1.63
对比六维确认：n=22780 胜46.5% 期望+1.34% 盈亏比1.53

逻辑：左侧变右侧的拐点买入，不等 OBV/MACD 滞后确认：
  1. 昨日创近5日新低（还在左侧）
  2. 今日收阳（左侧变右侧）
  3. 超卖（BB<25 或 RSI6<25 或 BIAS6<-6）
  4. 次日仍上涨（确认，排除假反弹）
  5. 今日走弱入场（open < 昨日收盘）
"""
from __future__ import print_function
import sys, os

import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

from phase import phase4_indicators as PI 


def turning_d_signal(snaps, i, ind=None, min_drop=0.0):
    """判断第 i 根是否为 D 型买点。

    snaps: 按日期升序的完整日线
    i: 转折日索引（需要 i+1 数据确认，所以实盘只能在次日收盘后识别）
    ind: 可选预计算指标（PI.compute 结果）
    返回 (ok: bool, reason: str)
    """
    n = len(snaps)
    if i < 8 or i + 1 >= n:
        return False, ''
    if ind is None:
        ind = PI.compute(snaps)
    c = ind['close']
    lo = [s.get('low') or s['close'] for s in snaps]
    op = ind['open']

    # ① 昨日创近5日新低（左侧）
    prev_low = lo[i - 1] <= min(lo[max(0, i - 7):i])
    if not prev_low:
        return False, '昨日非新低'
    # ② 今日收阳（左侧转右侧）
    if not (c[i] > c[i - 1]):
        return False, '今日未收阳'
    # ③ 超卖
    bb = (ind.get('percent_b') or [None] * n)[i]
    rsi6 = None
    try:
        rsi6 = ind.get('rsi6')
        if rsi6 is None and 'rsi' in ind:
            rsi6 = ind['rsi']
    except Exception:
        pass
    bias6 = None
    ma6 = PI.sma(c, 6)
    if ma6 and ma6[i] and ma6[i] > 0:
        bias6 = (c[i] / ma6[i] - 1) * 100
    oversold = ((bb is not None and bb < 25) or
                (rsi6 is not None and rsi6[i] is not None and rsi6[i] < 25) or
                (bias6 is not None and bias6 < -6))
    if not oversold:
        return False, '未超卖'
    # ④ 次日继续涨（确认）
    if not (c[i + 1] > c[i]):
        return False, '次日未续涨'
    # ⑤ 近5日跌幅（可选门槛）
    if min_drop > 0 and i >= 5:
        drop = (c[i] / c[i - 5] - 1) * 100
        if drop > -min_drop:
            return False, '跌幅不足%.1f%%' % min_drop
    return True, '转折+次日确认(BB%s/BIAS%s)' % (
        '%.1f' % bb if bb is not None else '-',
        '%.1f' % bias6 if bias6 is not None else '-')


def can_buy_weak(snaps, i):
    """入场方式：次日走弱市价（open < 转折日收盘）。"""
    if i + 1 >= len(snaps):
        return False
    op = snaps[i + 1].get('open') or snaps[i + 1]['close']
    return op < snaps[i]['close']


if __name__ == '__main__':
    from kline.kline_store import load_store
    st = load_store()
    sn = [s for s in (st.get('sz000988', {}).get('snaps') or []) if s.get('close')]
    print('D型买点模块加载 OK，华工科技 %d 根' % len(sn))
