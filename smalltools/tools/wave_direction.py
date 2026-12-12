# -*- coding: utf-8 -*-
"""Wave 双向波段判定（PC 单一事实源，2026-11-25）。

用户口径：wave 不只有向下，也有向上；两者都做波段。
- wave 向上：高抛时留一点做 T，不全卖。
- wave 向下：不会做 T 时，BB/OBV 拐头向下卖出、拐头向上买入。

APK 镜像 = WaveDirection.kt（同判据/同参数/同字段）。
输入 snaps 按日期升序，元素含 close / volume。
"""
from __future__ import print_function

UP = "UP"
DOWN = "DOWN"
FLAT = "FLAT"
TURN_BUY = 1      # 谷拐上
TURN_SELL = -1    # 峰拐下
TURN_NONE = 0
KEEP_RATIO_ON_UP = 0.30   # wave 向上高抛保留 3 成做 T


def _sma(v, n):
    if not v or len(v) < n:
        return None
    return float(sum(v[-n:])) / n


def direction(c, i, n=10, span=5):
    """wave 方向：UP(c>MA10 且 MA10 上行) / DOWN(c<MA10 且 MA10 下行) / FLAT。"""
    if not c or i < n + span or i >= len(c):
        return FLAT
    ma = _sma(c[i - n + 1:i + 1], n)
    mp = _sma(c[i - n + 1 - span:i + 1 - span], n)
    if ma is None or mp is None:
        return FLAT
    if c[i] > ma and ma > mp:
        return UP
    if c[i] < ma and ma < mp:
        return DOWN
    return FLAT


def turn_of(s, i, win=5, lo=None, hi=None):
    """拐点：+1 谷拐上 / -1 峰拐下 / 0。

    判据=前一根是近 win+1 根极值且当前反向；lo/hi 为位置约束：
    谷拐上必须落在低位(<=lo)、峰拐下必须落在高位(>=hi)，
    否则超卖区的反弹也会被误判成「峰拐下→卖在地板上」。
    """
    if not s or i < 2 or i >= len(s):
        return TURN_NONE
    hist = s[max(0, i - 1 - win):i]
    b, d = s[i - 1], s[i]
    if b <= min(hist) and d > b and (lo is None or d <= lo):
        return TURN_BUY
    if b >= max(hist) and d < b and (hi is None or d >= hi):
        return TURN_SELL
    return TURN_NONE


def obv_at(c, v, i):
    """截至 i 的 OBV 序列（长度 i+1）。"""
    out = [0.0] * (i + 1)
    for k in range(1, i + 1):
        if c[k] > c[k - 1]:
            out[k] = out[k - 1] + float(v[k] or 0)
        elif c[k] < c[k - 1]:
            out[k] = out[k - 1] - float(v[k] or 0)
        else:
            out[k] = out[k - 1]
    return out


def percent_b(c, i, n=20, k=2):
    if i < n - 1 or i >= len(c):
        return None
    w = [float(x) for x in c[i - n + 1:i + 1]]
    ma = sum(w) / n
    sd = (sum((x - ma) ** 2 for x in w) / n) ** 0.5
    return (c[i] - (ma - k * sd)) / (2 * k * sd) * 100.0 if sd > 1e-9 else 50.0


def _empty():
    return dict(dir=FLAT, bb_turn=TURN_NONE, obv_turn=TURN_NONE,
                action="HOLD", keep_ratio=0.0, why="数据不足")


def state(snaps, i=None):
    """综合 wave 状态。

    返回 dict: dir / bb_turn / obv_turn / action / keep_ratio / why
    action ∈ LOW_BUY | HIGH_SELL_KEEP | T_SELL | T_BUY_BACK | HOLD
    """
    if not snaps:
        return _empty()
    i = len(snaps) - 1 if i is None else int(i)
    if i >= len(snaps) or i < 30:
        return _empty()
    c = [float(x.get("close") or 0) for x in snaps[:i + 1]]
    v = [float(x.get("volume") or 0) for x in snaps[:i + 1]]
    if len(c) < 30 or c[-1] <= 0:
        return _empty()
    d = direction(c, i)
    pb_all = [percent_b(c, k) for k in range(max(19, i - 30), i + 1)]
    pb = [x for x in pb_all if x is not None]
    # BB 位置约束：谷拐上须在低位 %B<=35，峰拐下须在高位 %B>=65（防超卖区误卖）
    bb_turn = turn_of(pb, len(pb) - 1, lo=35.0, hi=65.0)
    # OBV 用相对位置：谷拐上须在 20 日均线下方（资金流出后拐点），峰拐下须在上方
    ov = obv_at(c, v, i)
    obv_raw = turn_of(ov, i)
    ov_ma = sum(ov[-20:]) / 20.0 if len(ov) >= 20 else None
    obv_turn = TURN_NONE
    if obv_raw == TURN_BUY and ov_ma is not None and ov[i] < ov_ma:
        obv_turn = TURN_BUY
    elif obv_raw == TURN_SELL and ov_ma is not None and ov[i] > ov_ma:
        obv_turn = TURN_SELL
    if d == DOWN:
        if bb_turn == TURN_BUY or obv_turn == TURN_BUY:
            return dict(dir=d, bb_turn=bb_turn, obv_turn=obv_turn, action="LOW_BUY",
                        keep_ratio=0.0,
                        why="下行波段·%s拐上→低吸" % ("BB" if bb_turn == TURN_BUY else "OBV"))
        if bb_turn == TURN_SELL or obv_turn == TURN_SELL:
            return dict(dir=d, bb_turn=bb_turn, obv_turn=obv_turn, action="T_SELL",
                        keep_ratio=0.5,
                        why="下行波段·%s拐下→不会做T先卖一半" % (
                            "BB" if bb_turn == TURN_SELL else "OBV"))
    elif d == UP:
        if bb_turn == TURN_SELL or obv_turn == TURN_SELL:
            return dict(dir=d, bb_turn=bb_turn, obv_turn=obv_turn, action="HIGH_SELL_KEEP",
                        keep_ratio=KEEP_RATIO_ON_UP,
                        why="上行波段·%s拐下→高抛留%d成做T" % (
                            "BB" if bb_turn == TURN_SELL else "OBV", int(KEEP_RATIO_ON_UP * 10)))
        if bb_turn == TURN_BUY or obv_turn == TURN_BUY:
            return dict(dir=d, bb_turn=bb_turn, obv_turn=obv_turn, action="T_BUY_BACK",
                        keep_ratio=0.0,
                        why="上行波段·%s拐上→回补" % ("BB" if bb_turn == TURN_BUY else "OBV"))
    return dict(dir=d, bb_turn=bb_turn, obv_turn=obv_turn,
                action="HOLD", keep_ratio=0.0, why="%s·无拐头确认" % d)
