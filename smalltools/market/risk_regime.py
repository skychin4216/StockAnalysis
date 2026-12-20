# -*- coding: utf-8 -*-
"""大盘风险闸（2026-12-20 用户口径：指数 > 板块 > 个股）。

规则：大盘下跌趋势，或震荡且可能下跌 → 中线/长线/ETF 直接卖出清仓，只保留短线选股。
判定（sh000001 state3 + 科创50 trend3 + 四大指数 UP 数）：
  · state3(sh000001).label == "跌透" → 风险
  · state3.label == "中线" 且 chg5 <= RISK_OFF_CHG5（默认 -0.5%）→ 震荡转弱
  · 科创50 trend3.label == "下" 且大盘非"强势" → 风险
  · 四大指数 UP 数 <= 1 且大盘非"强势" → 风险
开关：环境变量 RISK_OFF_MODE=off 关闭；RISK_OFF_CHG5 可调阈值。
PC/APK 同口径（APK `AutoPickScheduler` / `HoldingsManagementNodes` 镜像）。
"""
from __future__ import annotations

import os


def _f(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _snaps_until(store, code, asof=None):
    arr = ((store or {}).get(code) or {}).get("snaps") or []
    if asof:
        arr = [s for s in arr if str(s.get("date") or "") <= str(asof)]
    return [s for s in arr if _f(s.get("close")) > 0]


def _four_up(store, asof=None):
    four = (("sh000001", "上证"), ("sh000688", "科创50"),
            ("sz399006", "创业板"), ("sz399001", "深证成指"))
    up = got = 0
    detail = {}
    for code, label in four:
        snaps = _snaps_until(store, code, asof)
        if len(snaps) < 25:
            continue
        cl = [_f(s.get("close")) for s in snaps]
        i = len(cl) - 1
        ma20 = sum(cl[i - 19:i + 1]) / 20.0
        ma20_prev = sum(cl[i - 24:i - 4]) / 20.0
        st = "UP" if (cl[i] > ma20 and ma20 > ma20_prev) else (
            "DOWN" if (cl[i] < ma20 and ma20 <= ma20_prev) else "MID")
        detail[label] = st
        got += 1
        if st == "UP":
            up += 1
    return (up if got >= 2 else None), detail


def risk_off(store, asof=None):
    """返回 (bool, reason, detail)。数据不足 fail-open（不误清仓）。"""
    if str(os.environ.get("RISK_OFF_MODE", "on")).strip().lower() in ("off", "0", "false", "no"):
        return False, "RISK_OFF_MODE=off", {}
    try:
        from market import market_env as ME
        st = ME.state3(_snaps_until(store, "sh000001", asof))
        kc = ME.trend3(_snaps_until(store, "sh000688", asof))
        up, idx_detail = _four_up(store, asof)
        chg5_thr = float(os.environ.get("RISK_OFF_CHG5", "-0.5"))
        label = st.get("label") or "中线"
        chg5 = _f(st.get("chg5"))
        kc_label = kc.get("label") or "平"
        reason = ""
        if label == "跌透":
            reason = "大盘跌透（5日%.2f%%）" % chg5
        elif label == "中线" and chg5 <= chg5_thr:
            reason = "大盘震荡且5日转弱（%.2f%%）" % chg5
        elif kc_label == "下" and label != "强势":
            reason = "科创50趋势向下+大盘%s" % label
        elif up is not None and up <= 1 and label != "强势":
            reason = "四大指数仅%d/4向上+大盘%s" % (up, label)
        detail = {"state3": st, "kc_trend3": kc, "four_up": up, "four_detail": idx_detail}
        return bool(reason), reason, detail
    except Exception as e:  # noqa: BLE001
        return False, "risk_off 异常: %s" % type(e).__name__, {}


def risk_off_for_period(store, asof, period):
    """中线/长线/基金在风险态返回 True；短线永远 False（只保留短线选股）。"""
    if str(period or "").lower() not in ("mid", "long", "fund"):
        return False
    ok, _reason, _detail = risk_off(store, asof)
    return ok


def holding_risk_clear(h, risk=True):
    """持仓是否属于风险态应清仓的类别：中线/长线/ETF（短线不在此列）。"""
    if not risk:
        return False
    try:
        from util.stock_filter import is_etf as _is_etf
    except Exception:  # noqa: BLE001
        def _is_etf(c):
            return str(c or "")[-6:][:2] in ("51", "56", "58", "15", "16", "18")
    h = h or {}
    if _is_etf(h.get("code")):
        return True
    p = str(h.get("period") or h.get("_period") or "").strip()
    note = str(h.get("note") or "")
    if p in ("中线", "长线") or "中线" in note or "长线" in note:
        return True
    return False
