# -*- coding: utf-8 -*-
"""人工单 + 策略单统一在途敞口账本（2026-12-30，RTS 6 15(2) / SEC 15c3-5 口径）。

归属分离、敞口聚合：
  · owner_type = STRATEGY | MANUAL（qmt_order_monitor._is_strategy_order 单一事实源）；
  · 自动撤改只作用于 STRATEGY，用户单最高优先级且不交叉；
  · 但两类订单的在途量必须计入**同一限额池**：已报(New/Pending)、部成剩余、
    撤单在途(PendingCancel) 不提前释放，改单在途按旧单剩余+新单全量保守上界。
只读，不被任何策略写回。
"""
from __future__ import annotations

import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

BRIDGE = os.path.join(ROOT, "data", "qmt_bridge")
# 与 qmt_order_monitor 单一事实源对齐：48..52,55 在途（含待撤/部成），53/54/56/57 终态。
# 旧版把 55(部成) 误列终态 → 漏算在途量，已修。
ACTIVE_STATUS = ("48", "49", "50", "51", "52", "55", "未报", "待报", "已报", "已报待撤",
                 "部成待撤", "部成", "pending", "submitted", "PendingCancel")
TERMINAL_STATUS = ("53", "54", "56", "57", "部撤", "已撤", "已成", "废单",
                   "DEAL", "CANCELLED", "FAILED", "REJECTED", "BLOCKED")


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _c6(raw):
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]
    return digits if len(digits) == 6 else ""


def _owner(order):
    try:
        from qmt import qmt_order_monitor as QM
        return "STRATEGY" if QM._is_strategy_order(order) else "MANUAL"
    except Exception:  # noqa: BLE001
        return "MANUAL"


def _remaining(r):
    """在途剩余（含撤单在途 PendingCancel 保守不释放）。"""
    raw_st = r.get("status")
    st = str(raw_st if raw_st is not None else "")
    st_txt = str(r.get("status_text") or "")
    if st in TERMINAL_STATUS or any(x in st_txt for x in TERMINAL_STATUS):
        return 0
    qty, traded = int(r.get("qty") or 0), int(r.get("traded") or 0)
    return max(0, qty - traded)


def snapshot(codes=None):
    """返回 {c6: {hold, active_buy, active_sell, inflight_qty, by_owner, by_state}}。

    2026-12-30：敞口单一事实源改为 qmt.order_lifecycle.trace()，
    PENDING / INFLIGHT / SUBMITTED / UNCERTAIN 四段全部计入同一限额池，
    且本地桥单与券商直报单按 pending_order_id ↔ submitted_order_id 去重。
    """
    from qmt import order_lifecycle as OL
    want = {_c6(c) for c in (codes or []) if _c6(c)}
    out = {}

    def _slot(c6):
        return out.setdefault(c6, {"hold": 0, "active_buy": 0, "active_sell": 0,
                                   "inflight_qty": 0,
                                   "by_owner": {"STRATEGY": 0, "MANUAL": 0},
                                   "by_state": {k: 0 for k in OL.STATES}})

    for lid, rec in (OL.trace(codes) or {}).items():
        c6 = rec.get("code")
        if not c6:
            continue
        rem = max(0, int(rec.get("qty") or 0) - int(rec.get("traded") or 0))
        if rem <= 0 or rec.get("state") == OL.RESULT:
            continue
        side = rec.get("side") or "buy"
        owner = rec.get("owner_type") or "MANUAL"
        s = _slot(c6)
        s["active_buy" if side == "buy" else "active_sell"] += rem
        s["inflight_qty"] += rem
        s["by_owner"][owner] += rem
        s["by_state"][rec["state"]] += rem
    # 持仓实盘快照（统一事实源 data/holdings.json + _qmt_live_positions.json）
    try:
        from qmt import qmt_live as QL
        for p in (QL.load() or []):
            c6 = _c6(p.get("code"))
            if c6 and (not want or c6 in want):
                _slot(c6)["hold"] = int(p.get("qty") or 0)
    except Exception:  # noqa: BLE001
        pass
    return out


def summary(codes=None):
    snap = snapshot(codes)
    return {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "positions": snap,
            "total_inflight": sum(v["inflight_qty"] for v in snap.values()),
            "by_owner": {"STRATEGY": sum(v["by_owner"]["STRATEGY"] for v in snap.values()),
                         "MANUAL": sum(v["by_owner"]["MANUAL"] for v in snap.values())}}


if __name__ == "__main__":
    print(json.dumps(summary(), ensure_ascii=False, indent=2))
