# -*- coding: utf-8 -*-
"""QMT 1m 分时统一读取入口（2026-12-28 用户定稿）。

优先级：data/minute_history/YYYYMMDD.json（QMT 归档当日 1m 全根）
      → data/qmt_bridge/minute_export.json（QMT 实时导出，300s 新鲜度）
      → 空（绝不拿腾讯 5m 冒充 1m，避免口径混淆）。

代码键兼容 QMT `600000.SH`、`sh600000`、`600000` 三种格式。
"""
from __future__ import print_function
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
_ENV_ROOT = (os.environ.get("STOCKANALYSIS_ROOT") or "").strip()
if _ENV_ROOT and os.path.isdir(os.path.join(_ENV_ROOT, "data")):
    _ROOT = _ENV_ROOT

HIST_DIR = os.path.join(_ROOT, "data", "minute_history")
EXPORT = os.path.join(_ROOT, "data", "qmt_bridge", "minute_export.json")
MAX_AGE_SEC = 300


def _qmt_key(code):
    """任意代码格式 → QMT `600000.SH`。"""
    c = str(code or "").strip().upper()
    bare = "".join(ch for ch in c if ch.isdigit())[-6:]
    if not bare:
        return ""
    if bare.startswith(("6", "5", "9")):
        mkt = "SH"
    elif bare.startswith(("4", "8")):
        mkt = "BJ"
    else:
        mkt = "SZ"
    return bare + "." + mkt


def _pick(bars_map, code):
    """从 {code: bars} 里按 QMT 键 / 前缀键 / 裸码取值。"""
    if not isinstance(bars_map, dict):
        return []
    qk = _qmt_key(code)
    bare = "".join(ch for ch in str(code or "") if ch.isdigit())[-6:]
    for k in (code, str(code or "").upper(), qk, "sh" + bare, "sz" + bare, bare):
        if k in bars_map:
            return bars_map[k] or []
    if qk and qk in bars_map:
        return bars_map[qk] or []
    return []


def load_day_bars(code, day=None, min_bars=1, max_age_sec=MAX_AGE_SEC):
    """返回 {"bars": [...], "src": "minute_history"|"minute_export"|""}。

    day 默认今天 YYYYMMDD；可指定历史交易日。归档满足 min_bars 即优先用；
    否则回落实时 minute_export.json（且需新鲜）。
    """
    day = str(day or time.strftime("%Y%m%d"))
    p = os.path.join(HIST_DIR, day + ".json")
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            bars = _pick(d.get("bars") or {}, code)
            if len(bars) >= int(min_bars):
                return {"bars": bars, "src": "minute_history", "day": day}
        except Exception:  # noqa: BLE001
            pass
    if os.path.isfile(EXPORT):
        try:
            with open(EXPORT, encoding="utf-8") as f:
                d = json.load(f)
            if time.time() - float(d.get("ts") or 0) <= max_age_sec:
                bars = _pick(d.get("bars") or {}, code)
                if len(bars) >= int(min_bars):
                    return {"bars": bars, "src": "minute_export", "day": day}
        except Exception:  # noqa: BLE001
            pass
    return {"bars": [], "src": "", "day": day}


def load_bars(code, day=None, min_bars=1, max_age_sec=MAX_AGE_SEC):
    """便捷接口：只返回 bars 列表（与 intraday_t_signal.load_minute 同形）。"""
    return load_day_bars(code, day=day, min_bars=min_bars,
                         max_age_sec=max_age_sec)["bars"]
