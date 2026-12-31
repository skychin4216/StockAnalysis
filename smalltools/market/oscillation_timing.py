# -*- coding: utf-8 -*-
"""震荡行情早盘/尾盘量价+情绪择时（2026-12-29 用户口径）。

用户规则：
  1) 震荡行情尾盘：
     · 放量拉升：有仓位→停止卖出；无仓位→跟随打点底仓；
     · 缩量拉升：适当减一些仓位（可能是诱多），并综合涨跌家数（情绪）。
  2) 早盘快速拉升一般是主力试盘、难持续，尽量 10:00 之后再参与
     （除非竞价确定是龙头）。

全部为动态口径（滚动均线/分位/实时量比/宽度），不写死指数点位或成交额。
用法：python smalltools/market/oscillation_timing.py
"""
from __future__ import annotations
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, os.path.join(TOOLS, "bt")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from market import breadth_regime as BR  # noqa: E402
from market import etf_volume_regime_stats as VS  # noqa: E402

extract_key = VS.extract_key

STORE = os.path.join(ROOT, "data", "kline_store.json")
OUT = os.path.join(ROOT, "data", "stats_archive", "oscillation_timing_state.json")
SH, TARGET = "sh000001", "sh588170"


def _ma(v, n=None):
    if n is None:
        return sum(v) / len(v) if v else 0.0
    return sum(v[-n:]) / min(n, len(v)) if v else 0.0


_OSC_CACHE = {"mtime": None, "ts": 0.0, "val": None}


def is_oscillation(code=SH):
    """动态震荡判定：上证 MA20 附近横盘 + MA20 斜率平缓 + 非明确下跌趋势。

    kline_store.json 373MB，按 mtime + 60s 缓存，避免 5s 轮询逐单重复读全库。
    """
    try:
        mt = os.path.getmtime(STORE)
    except OSError:
        mt = 0
    if (_OSC_CACHE["val"] is not None and _OSC_CACHE["mtime"] == mt
            and time.time() - _OSC_CACHE["ts"] < 60):
        return _OSC_CACHE["val"]
    with open(STORE, "rb") as f:
        raw = f.read()
    snaps = (extract_key(raw, code) or {}).get("snaps") or []
    cl = [float(r.get("close") or 0) for r in snaps if float(r.get("close") or 0) > 0]
    if len(cl) < 60:
        out = {"ok": False, "oscillation": False, "why": "日线不足"}
    else:
        cur, ma20 = cl[-1], _ma(cl, 20)
        ma20_5 = _ma(cl[-25:-5])
        slope = (ma20 / ma20_5 - 1) * 100 if ma20_5 > 0 else 0.0
        dist = (cur / ma20 - 1) * 100 if ma20 > 0 else 0.0
        chg20 = (cur / cl[-21] - 1) * 100
        hi, lo = max(cl[-20:]), min(cl[-20:])
        amp20 = (hi / lo - 1) * 100 if lo > 0 else 0.0
        down_trend = cur < ma20 * 0.985 and slope < -0.3
        osc = (not down_trend) and abs(dist) <= 2.5 and abs(slope) <= 0.8 and abs(chg20) <= 8.0
        out = {"ok": True, "oscillation": bool(osc), "close": cur, "ma20": round(ma20, 3),
               "dist_ma20_pct": round(dist, 2), "ma20_slope5_pct": round(slope, 2),
               "chg20_pct": round(chg20, 2), "amp20_pct": round(amp20, 2),
               "down_trend": down_trend}
    _OSC_CACHE.update(mtime=mt, ts=time.time(), val=out)
    return out


def breadth_sentiment():
    """情绪：涨跌家数宽度（冰点/偏冷/中性/偏热/沸点）。"""
    b = BR.load_current() or {}
    return {"ok": bool(b.get("ok")), "date": b.get("date"), "regime": b.get("regime") or "",
            "up_ratio": b.get("up_ratio"), "up": b.get("up"), "down": b.get("down"),
            "vol_kind": b.get("vol_kind") or ""}


def tail_action(cur=0.0, ref_px=0.0, tail_vr=None, vr20=None, sent=None, osc=None,
                has_position=True):
    """尾盘拉升动作（仅震荡行情）。

    tail_vr = 尾盘每分钟均量 / 盘中每分钟均量；无分钟数据时回退用 vr20 判定。
    返回 {action, label, detail, reduce_pct}。
    """
    osc = osc or is_oscillation()
    sent = sent or breadth_sentiment()
    if not osc.get("oscillation"):
        return {"action": "none", "label": "非震荡行情", "detail": "按趋势/冰点规则处理",
                "reduce_pct": 0.0}
    rally = (ref_px > 0 and cur > ref_px * 1.003) or (cur > 0 and cur > ref_px > 0)
    if not rally:
        return {"action": "none", "label": "尾盘未拉升", "detail": "保持默认撤单/等待",
                "reduce_pct": 0.0}
    # 放量判定：尾盘量比优先，否则用当日 vr20
    vr = tail_vr if tail_vr is not None else vr20
    vol_kind = "放量" if (vr or 0) >= 1.2 else ("缩量" if (vr or 0) < 0.9 else "平量")
    ur = float(sent.get("up_ratio") or 0.5)
    mood = ("偏冷/诱多" if ur <= 0.35 else "偏热/共振" if ur >= 0.65 else "中性")
    if vol_kind == "放量":
        if has_position:
            return {"action": "stop_sell", "label": "放量拉升·停止卖出",
                    "detail": "尾盘%s(vr=%.2f)、情绪%s(上涨%.0f%%)→有仓位停止卖出，不追卖"
                              % (vol_kind, vr or 0, mood, ur * 100), "reduce_pct": 0.0}
        if ur >= 0.35:
            return {"action": "follow_base", "label": "放量拉升·跟随打底仓",
                    "detail": "尾盘%s(vr=%.2f)、情绪%s→无仓位可跟随打点底仓（分批、不追高）"
                              % (vol_kind, vr or 0, mood), "reduce_pct": 0.0}
        return {"action": "wait", "label": "放量但情绪偏冷·不打底仓",
                "detail": "上涨占比仅%.0f%%，放量可能为少数权重拉抬，暂不跟随" % (ur * 100),
                "reduce_pct": 0.0}
    # 缩量/平量拉升 → 适当减仓（诱多），情绪越冷减得越多
    pct = 0.15 if ur <= 0.35 else (0.10 if vol_kind == "缩量" else 0.05)
    return {"action": "reduce_some", "label": "%s拉升·适当减仓" % vol_kind,
            "detail": "尾盘%s(vr=%.2f)、情绪%s(上涨%.0f%%)→可能的诱多，适当减机动仓 %.0f%%"
                      % (vol_kind, vr or 0, mood, ur * 100, pct * 100),
            "reduce_pct": pct}


def early_action(now_hms="09:45", is_leader=False, chg_pct=0.0):
    """早盘 10:00 前规则：快速拉升=主力试盘、难持续，10点后参与（除非确定龙头）。"""
    hms = str(now_hms).replace(":", "")
    if "0930" <= hms < "1000":
        if is_leader:
            return {"action": "allow", "label": "竞价龙头豁免",
                    "detail": "10点前但确定龙头，允许参与"}
        return {"action": "wait", "label": "早盘10点前不参与",
                "detail": "快速拉升多为试盘难持续(当前%+.2f%%)，等10:00后确认" % chg_pct}
    return {"action": "allow", "label": "10点后正常参与", "detail": "按常规时段规则"}


def main():
    osc = is_oscillation()
    sent = breadth_sentiment()
    with open(VS.OUT, encoding="utf-8") as f:
        vol = (json.load(f) or {}).get("current", {}).get(TARGET) or {}
    state = {"as_of": vol.get("date"), "oscillation": osc, "breadth": sent,
             "volume_regime": vol,
             "tail_demo": tail_action(cur=0.703, ref_px=0.697, vr20=vol.get("vr20"),
                                      sent=sent, osc=osc, has_position=True),
             "early_demo": early_action("09:45", False, 1.2)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    print("震荡判定:", osc)
    print("情绪宽度:", sent)
    print("尾盘示例:", state["tail_demo"])
    print("早盘示例:", state["early_demo"])
    print("saved:", OUT)


if __name__ == "__main__":
    main()
