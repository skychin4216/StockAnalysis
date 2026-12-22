# -*- coding: utf-8 -*-
"""市场宽度（冰点/沸点）做T偏置 —— 单一事实源（PC/APK 同口径，2026-12-22）。

数据：`data/stats/ice_boil_stats_latest.json`（smalltools/market/ice_boil_stats.py 产出；
今日全市场上涨占比 up_ratio = 上涨家数 / (上涨+下跌)）。

A/B 证据（`smalltools/bt/breadth_t_direction_ab.py`，2010-12~2026-12，841 只，日线近似）：
  · 冰点(<=20%)：正T 胜率 83.0% / 均 +0.67pp（超额 +0.14pp）；反T 76.3% / +0.40pp（超额 -0.05pp）
  · 偏冷(20~35%)：正T 78.5% / +0.58pp（超额 +0.06pp）；反T 75.9% / +0.45pp（超额 +0.00pp）
  · 中性/偏热/沸点：正T/反T 超额都≈0（沸点正T 76.1%/+0.54 vs 反T 76.4%/+0.45，不足以硬反T）
  → 结论：冰点/偏冷 → 做T方向偏高正T（先买后卖），且不恐慌低位多卖；沸点只提示不追高，不改方向。
"""
from __future__ import annotations
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LATEST = os.path.join(ROOT, "data", "stats", "ice_boil_stats_latest.json")
_CACHE = {"mtime": 0.0, "data": None}

BUCKETS = (
    ("冰点", 0.0, 0.20),
    ("偏冷", 0.20, 0.35),
    ("中性", 0.35, 0.65),
    ("偏热", 0.65, 0.80),
    ("沸点", 0.80, 1.01),
)

# 做T偏置表（与 A/B 结论一致；改这里必须同步 APK PositionAdvice.MarketBreadth）
BIAS = {
    "冰点": {"prefer": "T_BUY", "label": "正T优先", "sell_cap": 0.40,
             "note": "宽度冰点(<=20%)：正T胜率83.0%/均+0.67pp，反T76.3%/+0.40pp → 先买后卖(正T)为主，不恐慌低位多卖",
             "ev": "冰点历史：正T胜率83.0%/均+0.67%、反T胜率76.3%/均+0.40%（2010-2026 A/B）"},
    "偏冷": {"prefer": "T_BUY", "label": "正T优先", "sell_cap": 0.40,
             "note": "宽度偏冷(20~35%)：正T胜率78.5%/均+0.58pp，反T75.9%/+0.45pp → 正T略优，少追跌卖出",
             "ev": "偏冷历史：正T胜率78.5%/均+0.58%、反T胜率75.9%/均+0.45%（2010-2026 A/B）"},
    "中性": {"prefer": "", "label": "无偏置", "sell_cap": 1.0,
             "note": "宽度中性(35~65%)：正反T历史超额均≈0，方向按原缺口/趋势规则",
             "ev": "中性历史：正T胜率74.2%/均+0.47%、反T76.6%/均+0.46%（无明显方向优势）"},
    "偏热": {"prefer": "", "label": "不追高", "sell_cap": 1.0,
             "note": "宽度偏热(65~80%)：不追高，冲高可先减(反T谨慎)，但不强制方向",
             "ev": "偏热历史：正T胜率74.0%/均+0.50%、反T76.4%/均+0.45%（差≈0）"},
    "沸点": {"prefer": "", "label": "不追高", "sell_cap": 1.0,
             "note": "宽度沸点(>=80%)：过热不追高、冲高先卖(反T谨慎)，统计不足以强制反T",
             "ev": "沸点历史：正T胜率76.1%/均+0.54%、反T76.4%/均+0.45%（差≈0）"},
}


def classify(up_ratio):
    try:
        u = float(up_ratio)
    except (TypeError, ValueError):
        return ""
    for name, lo, hi in BUCKETS:
        if lo <= u < hi:
            return name
    return ""


def load_current():
    """读最新宽度统计（按 mtime 缓存）：{ok, date, regime, up_ratio, up, down, ...}。"""
    try:
        st = os.stat(LATEST)
    except OSError:
        return {"ok": False, "regime": "", "up_ratio": None}
    if _CACHE["data"] is not None and _CACHE["mtime"] == st.st_mtime:
        return _CACHE["data"]
    try:
        with open(LATEST, encoding="utf-8") as f:
            d = json.load(f)
        t = d.get("today") or {}
        ur = t.get("up_ratio")
        if ur is None:
            raise ValueError("no up_ratio")
        reg = classify(ur)
        out = {"ok": True, "date": t.get("date"), "regime": reg,
               "up_ratio": round(float(ur), 4), "up": t.get("up"),
               "down": t.get("down"), "flat": t.get("flat"),
               "limit_up": t.get("limit_up"), "limit_down": t.get("limit_down"),
               "amount_yi": t.get("amount_yi"),
               "ts": d.get("ts")}
    except Exception:  # noqa: BLE001
        out = {"ok": False, "regime": "", "up_ratio": None}
    _CACHE["mtime"] = st.st_mtime
    _CACHE["data"] = out
    return out


def bias(regime=None):
    """返回偏置 dict：{ok, regime, up_ratio, prefer, label, sell_cap, note, ev}。"""
    cur = load_current()
    if not regime:
        regime = cur.get("regime") if cur.get("ok") else ""
    b = BIAS.get(regime or "")
    if not b:
        return {"ok": False, "regime": regime or "", "up_ratio": cur.get("up_ratio"),
                "date": cur.get("date"), "prefer": "", "label": "",
                "sell_cap": 1.0, "note": "", "ev": ""}
    out = {"ok": True, "regime": regime, "up_ratio": cur.get("up_ratio"),
           "date": cur.get("date"), **b}
    return out


if __name__ == "__main__":
    cur = load_current()
    print(json.dumps(cur, ensure_ascii=False, indent=1))
    print(json.dumps(bias(cur.get("regime")), ensure_ascii=False, indent=1))
