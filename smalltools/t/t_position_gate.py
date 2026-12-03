# -*- coding: utf-8 -*-
"""做T 低吸「位置拐点闸」（2026-12-01，PC 单一事实源；APK Kotlin 镜像同式）。

## 解决什么问题
`_t_decision.decide()` 原方向由「开盘缺口档 × 大盘状态 × 时段」定，共振闸只数近 3 日
买卖信号个数，**不校验当前价位位置读数**：J 从低位金叉后连涨到 107、%b 贴上轨，
只要金叉事件还在 3 日窗口内，仍可能被算成「买共振」→ 在反弹高位出 T_BUY（买晚/买高）。

本模块纯函数计算当前 K 线在 BB / OBV / WR / SKDJ / RSI 上的**位置读数**，并给出：
  - `overbought`：高位超买，禁止低吸 T_BUY（波峰口径）；
  - `valley`：波谷低吸合意区（文档「波谷四共振」位置阈值），供加分/标注。

## 阈值（与 docs/持仓管理/日内做T策略_BB_OBV_WR_KDJ.md、多指标共振体系对齐，保守）
  超买否决：%b>0.85 或 J>100 或 RSI6>80
  波谷确认：%b≤0.30 且 J<20 且 RSI6<35 且 WR10>70；OBV 近 5 日不再新低为加分项

## 开关（decide 内 `POSITION_GATE`）
  report（默认）：只把读数写进 decision["position"]，不拦截；
  on：T_BUY 命中 overbought → 降级 HOLD；
  off：完全跳过。

⚠ 按工程口径「先回测、有提升才落生产」：本闸默认 report，A/B 回测见
  smalltools/t/t_position_gate_bt.py，验证有效后再切 on。
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from resonance.resonance_engine_bt import boll, wr_series, rsi_wilder, skdj  # noqa: E402

# 阈值集中一处，双端镜像时同步
PCTB_OVERBOUGHT = 0.85
PCTB_VALLEY = 0.30
J_OVERBOUGHT = 100.0
J_VALLEY = 20.0
RSI6_OVERBOUGHT = 80.0
RSI6_VALLEY = 35.0
WR_VALLEY = 70.0


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def evaluate(snaps):
    """→ readings dict；数据不足返回 None。

    readings 含：rsi6/rsi14/kdjK/kdjD/j/wr10/percentB/bollMid/bollUp/bollLo/
    obvUp5/obvNoNewLow/overbought/valley。
    """
    ss = [s for s in (snaps or []) if _f(s.get("close")) and _f(s["close"]) > 0]
    if len(ss) < 30:
        return None
    hi = [_f(s["high"]) for s in ss]
    lo = [_f(s["low"]) for s in ss]
    cl = [_f(s["close"]) for s in ss]
    vo = [float(s.get("volume") or 0) for s in ss]
    N = len(cl)

    mid, up, lob = boll(cl, 20, 2.0)
    wr10 = wr_series(hi, lo, cl, 10)
    rsi6 = rsi_wilder(cl, 6)
    rsi14 = rsi_wilder(cl, 14)
    K, D = skdj(hi, lo, cl, 9)

    obv = [0.0] * N
    for t in range(1, N):
        if cl[t] > cl[t - 1]:
            obv[t] = obv[t - 1] + vo[t]
        elif cl[t] < cl[t - 1]:
            obv[t] = obv[t - 1] - vo[t]
        else:
            obv[t] = obv[t - 1]

    t = N - 1
    pb = None
    if up[t] is not None and lob[t] is not None and up[t] > lob[t]:
        pb = (cl[t] - lob[t]) / (up[t] - lob[t])
    j = None
    if K[t] is not None and D[t] is not None:
        j = 3 * K[t] - 2 * D[t]

    obv_up5 = t >= 5 and obv[t] > obv[t - 5]
    obv_no_new_low = None
    if t >= 9:
        obv_no_new_low = min(obv[t - 4:t + 1]) >= min(obv[t - 9:t - 4])

    r = {
        "rsi6": round(rsi6[t], 1) if rsi6[t] is not None else None,
        "rsi14": round(rsi14[t], 1) if rsi14[t] is not None else None,
        "kdjK": round(K[t], 1) if K[t] is not None else None,
        "kdjD": round(D[t], 1) if D[t] is not None else None,
        "j": round(j, 1) if j is not None else None,
        "wr10": round(wr10[t], 1) if wr10[t] is not None else None,
        "percentB": round(pb, 2) if pb is not None else None,
        "bollMid": round(mid[t], 3) if mid[t] is not None else None,
        "bollUp": round(up[t], 3) if up[t] is not None else None,
        "bollLo": round(lob[t], 3) if lob[t] is not None else None,
        "obvUp5": obv_up5,
        "obvNoNewLow": obv_no_new_low,
    }

    overbought = (
        (pb is not None and pb > PCTB_OVERBOUGHT)
        or (j is not None and j > J_OVERBOUGHT)
        or (r["rsi6"] is not None and r["rsi6"] > RSI6_OVERBOUGHT)
    )
    valley = (
        (pb is not None and pb <= PCTB_VALLEY)
        and (j is not None and j < J_VALLEY)
        and (r["rsi6"] is not None and r["rsi6"] < RSI6_VALLEY)
        and (r["wr10"] is not None and r["wr10"] > WR_VALLEY)
    )
    r["overbought"] = bool(overbought)
    r["valley"] = bool(valley)
    return r


def block_buy(readings):
    """T_BUY 是否被位置闸否决（高位超买）。readings=None 时不误杀。"""
    return bool(readings and readings.get("overbought"))
