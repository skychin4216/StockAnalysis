# -*- coding: utf-8 -*-
"""持仓管理「系统默认 + 用户覆盖」单一事实源（2026-12-29）。

exe「持仓管理」保存的用户参数写 data/records/holding_plan_user.json，
系统默认统计写 data/records/holding_plan_defaults.json；本模块按 mtime 缓存
合并，后台守护每次读都自动看到最新保存值，无需重启。
"""
from __future__ import annotations
import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
DEFAULTS = os.path.join(ROOT, "data", "records", "holding_plan_defaults.json")
USERS = os.path.join(ROOT, "data", "records", "holding_plan_user.json")
_CACHE = {"mtime": None, "doc": None}


def _load(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def effective_plan(code, max_age_sec=60.0):
    """返回合并后的 plan dict；用户覆盖优先，缺失回落系统默认。"""
    c6 = str(code or "")[-6:]
    if not c6:
        return {}
    try:
        mt = (os.path.getmtime(DEFAULTS) if os.path.isfile(DEFAULTS) else 0,
              os.path.getmtime(USERS) if os.path.isfile(USERS) else 0)
    except OSError:
        mt = (0, 0)
    if _CACHE["doc"] is not None and _CACHE["mtime"] == mt and time.time() - _CACHE.get("ts", 0) < max_age_sec:
        doc = _CACHE["doc"]
    else:
        d = _load(DEFAULTS)
        u = _load(USERS)
        doc = {}
        for k in set(list(d) + list(u)):
            base = (d.get(k) or {}).get("plan") or {}
            patch = (u.get(k) or {}).get("plan") or (u.get(k) or {})
            if isinstance(patch, dict):
                base = dict(base, **{kk: vv for kk, vv in patch.items() if not kk.startswith("_")})
            doc[k] = base
        _CACHE.update(mtime=mt, doc=doc, ts=time.time())
    return dict(doc.get(c6) or {})


def effective_lot(code):
    """单笔做T股数：用户覆盖 > 588170 动态量能档 > 各票系统默认。

    2026-12-29 用户确认（仅针对 588170）：
      · 磨底/低量（vr20<1.0 或 60日分位<50%）→ 20000 股（4.4% 持仓，减小主升浪踏空）；
      · 放量启动（vr20>=1.0 且 60日分位>=50%）→ 40000 股（8.8% 持仓）；
      · 其他股票一律用各自 holding_plan_defaults/user 的 t_qty，不套用 588170 数值。
    用户在「持仓管理」显式保存的 t_qty 永远优先。
    """
    hp = effective_plan(code)
    c6 = str(code or "")[-6:]
    user_qty = 0
    try:
        u = _load(USERS).get(c6) or {}
        user_qty = int(u.get("t_qty") or 0)
    except Exception:  # noqa: BLE001
        pass
    if user_qty > 0:
        return user_qty, "用户设置"
    if c6 == "588170":
        try:
            from t import t_order_gate as G
            r = G.regime_of("sh588170") or {}
            vr = float(r.get("vr20") or 0)
            p60 = float(r.get("pct60") or 0)
            if vr >= 1.0 and p60 >= 50:
                return 40000, "放量启动(vr20=%.2f,60日分位%.0f%%)" % (vr, p60)
            return 20000, "磨底/低量(vr20=%.2f,60日分位%.0f%%)" % (vr, p60)
        except Exception:  # noqa: BLE001
            return 20000, "磨底默认"
    return int(hp.get("t_qty") or 0), "系统默认"

