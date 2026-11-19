# -*- coding: utf-8 -*-
"""趋势必要条件闸（2026-11-17）——APK smalltools/_trend_gate.py 镜像。

共振埋伏只接受「趋势不是持续下跌」的票：剑桥科技这类中枢持续下移，
即使最低位共振买、次日高位可卖，风险仍太大。不苛求站上 5 日线（对下跌趋势选股不友好）。

判定（2026-11-18 改为 MA10 必要条件，回测最优档）：
 必要条件：收盘站上 MA10(×0.995容差) 且 MA10 不下行(≥3日前×0.999)；
 破 MA10 或 MA10 下行 → 拒绝（剔除剑桥科技这类连续下跌创新低票）。
 MA20 只用于标签细化（多头/走平），不再一票否决。不用 MA5（太苛刻，用户明确反对）。

与 APK TrendGate.kt 同口径，修改必须双端同步。
"""
import math


def evaluate(snaps):
    """snaps: 升序日线 dict 列表（含 close）。返回 (pass, label, ma20_up, above_ma20)。"""
    if not snaps or len(snaps) < 25:
        return True, "趋势数据不足·放行", False, False
    c = [float(s.get("close") or 0) for s in snaps]

    def ma(end, n):
        if end - n < 0:
            return float("nan")
        seg = c[end - n:end]
        if len(seg) < n:
            return float("nan")
        return sum(seg) / n

    ma10 = ma(len(c), 10)
    prev10 = ma(len(c) - 3, 10)
    ma20 = ma(len(c), 20)
    prev = ma(len(c) - 5, 20)
    if not math.isfinite(ma20) or not math.isfinite(prev) or ma20 <= 0:
        return True, "趋势数据不足·放行", False, False
    ma20_up = ma20 > prev * 1.001
    close = c[-1]
    above = close > ma20
    # 2026-11-18 用户口径④：MA10 档回测最优，作必要条件剔除连续下跌创新低票（剑桥科技）。
    # 站上MA10 且 MA10 不下行才放行；MA5 太苛刻不用。
    ma10_ok = (math.isfinite(ma10) and math.isfinite(prev10) and
               close >= ma10 * 0.995 and ma10 >= prev10 * 0.999)
    ok = bool(ma10_ok)   # 站上不下行的MA10即放行（其余为标签细化）
    if ma20_up and above:
        label = "站上MA10·MA20多头"
    elif ma20_up:
        label = "站上MA10·MA20走平向上"
    elif not ma10_ok:
        label = "破MA10/MA10下行·下跌趋势"
    else:
        label = "站上MA10·有支撑"
    return bool(ok), label, bool(ma20_up), bool(above)


def classic_uptrend(snaps):
    """2026-11-20：经典上升趋势（多头排列）单一事实源——与 APK TrendGate.classicUptrend 同口径。

    判据：MA5>MA10>MA20>MA60 且 收盘>MA5 且 MA20 上行。数据不足(<60根)返回 False。
    """
    if not snaps or len(snaps) < 60:
        return False
    c = [float(s.get("close") or 0) for s in snaps]
    def ma(a, b):
        return sum(c[a:b]) / (b - a)
    m5, m10, m20, m60 = ma(len(c)-5, len(c)), ma(len(c)-10, len(c)), ma(len(c)-20, len(c)), ma(len(c)-60, len(c))
    prev_m20 = ma(len(c)-5-20, len(c)-5)
    return bool(m5 > m10 > m20 > m60 and c[-1] > m5 and m20 > prev_m20)
