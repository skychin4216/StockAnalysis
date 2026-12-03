# -*- coding: utf-8 -*-
"""个股推送诊断（2026-10-09）：量比 + K线形态(长下影/锤子) + 承接强度，供推送逐只附带。
今日蜡烛用实时价(腾讯 qt.gtimg open/high/low/price)，量比=实时量/ kline_store 20日均值。
用法：from smalltools._stock_diag import diagnose; diagnose("sz002281")
"""
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from kline.kline_store import load_store
from tencent_q import tencent_q


def _snaps(code):
    st = load_store()
    v = st.get(code)
    if isinstance(v, dict) and isinstance(v.get("snaps"), list):
        return v["snaps"]
    if isinstance(v, list):
        return v
    return []


def _today_bar(code):
    d = tencent_q([code]).get(code)
    if not d:
        return None
    return {"open": d["open"], "high": d["high"], "low": d["low"], "close": d["price"]}


def vol_ratio(code):
    s = _snaps(code)
    if not s:
        return None
    vols = [x["volume"] for x in s[-21:-1] if x.get("volume")]
    avg = sum(vols) / len(vols) if vols else 0
    d = tencent_q([code]).get(code)
    cur = d["volume"] if (d and d.get("volume")) else 0
    return cur / avg if avg > 0 else 0.0


def candle_diag(code):
    bar = _today_bar(code)
    if not bar:
        s = _snaps(code)
        if not s:
            return ("", "")
        r = s[-1]
        bar = {"open": r["open"], "high": r["high"], "low": r["low"], "close": r["close"]}
    body = bar["close"] - bar["open"]
    rng = bar["high"] - bar["low"]
    if rng <= 0:
        return ("", "")
    lower = bar["close"] - bar["low"] if body >= 0 else bar["open"] - bar["low"]
    upper = bar["high"] - bar["close"] if body >= 0 else bar["high"] - bar["open"]
    lower_ratio = lower / rng
    upper_ratio = upper / rng
    abs_body = abs(body)
    is_hammer = (abs_body <= rng * 0.35) and (lower >= abs_body * 2) and (lower_ratio > 0.5) and (upper_ratio < 0.3)
    long_lower = (lower_ratio > 0.5) and (lower >= abs_body)
    if is_hammer:
        return ("HAMMER", "锤子线(下影%.2f/实体%.2f)" % (lower, abs_body))
    if long_lower:
        return ("LONG_LOWER", "长下影(下影%.2f/实体%.2f)" % (lower, abs_body))
    return ("", "")


def accumulation_strength(code):
    vr = vol_ratio(code)
    lbl, det = candle_diag(code)
    r = _today_bar(code)
    body = (r["close"] - r["open"]) if r else 0
    rng = (r["high"] - r["low"]) if r else 0
    solid_yang = body > 0 and rng > 0 and body >= rng * 0.5
    if vr is not None and vr >= 1.5 and solid_yang:
        lvl = "STRONG_ACCUM"
    elif vr is not None and vr >= 1.2 and lbl in ("HAMMER", "LONG_LOWER"):
        lvl = "MILD_SUPPORT"
    elif vr is not None and vr < 1.0:
        lvl = "WEAK"
    else:
        lvl = "NEUTRAL"
    if vr is None:
        info = "量比基准不足 %s" % det
    else:
        info = "量比%.2f %s" % (vr, det)
    return (lvl, info)


def diagnose(code):
    lvl, info = accumulation_strength(code)
    return "[%s] %s" % (lvl, info)


if __name__ == "__main__":
    import sys
    for c in sys.argv[1:]:
        print(c, diagnose(c))
