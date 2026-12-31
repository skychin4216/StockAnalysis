# -*- coding: utf-8 -*-
"""人工撤销策略单后的接管抑制（2026-12-30 用户口径：人可撤改机器单，机器不得抢回）。

场景：策略挂卖 0.695 → 用户手工撤掉，再以 0.705 重新卖出（MANUAL 归属）。
代码处理契约：
  1. 人工撤单可以撤掉任何 STRATEGY 单（WBO 按 order_id/remark 撤，不受归属限制）；
  2. 策略单被人工撤销后写 RESULT=已撤（CANCELLED_BY_MANUAL），通知在途敞口释放
     （PendingCancel 期间保守不释放）；
  3. 同一票同方向 10 分钟内**抑制自动重挂/改价**，避免机器与人工加价单打架；
  4. 用户加价重卖的新单为 MANUAL（新 request_id），不参与自动撤改，但计入统一限额池；
  5. 人工撤销事件写入 data/records/manual_takeover_suppress.json 供审计与 request_id.trace。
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

PATH = os.path.join(ROOT, "data", "records", "manual_takeover_suppress.json")
DEFAULT_TTL = 600           # 10 分钟自动重挂抑制
TERMINAL_CANCEL = ("53", "54", "部撤", "已撤", "CANCELLED")


def _c6(raw):
    d = "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]
    return d if len(d) == 6 else ""


def _load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save(doc):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)


def record(code, side, price, request_id="", reason="用户撤销策略单并接管（人工可加价重卖）",
           ttl=DEFAULT_TTL, now=None):
    """记录一次人工接管，返回是否新增（同票同价同向当日去重）。"""
    now = now or time.time()
    c6 = _c6(code)
    if not c6:
        return False
    doc = _load()
    rows = [r for r in (doc.get("records") or [])
            if now - float(r.get("ts_epoch") or 0) < float(r.get("ttl") or DEFAULT_TTL)]
    key = (c6, str(side or "").lower(), round(float(price or 0), 3))
    if any((_c6(r.get("code")), str(r.get("side") or "").lower(),
            round(float(r.get("price") or 0), 3)) == key for r in rows):
        return False
    rows.append({"code": c6, "side": str(side or "").lower(), "price": round(float(price or 0), 3),
                 "request_id": str(request_id or ""), "reason": reason,
                 "ts_epoch": now, "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
                 "ttl": int(ttl)})
    doc["records"] = rows[-200:]
    doc["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _save(doc)
    return True


def active(code, side=None, now=None):
    """返回当前仍生效的抑制记录列表。"""
    now = now or time.time()
    c6 = _c6(code)
    out = []
    for r in (_load().get("records") or []):
        if _c6(r.get("code")) != c6:
            continue
        if side and str(r.get("side") or "").lower() != str(side).lower():
            continue
        if now - float(r.get("ts_epoch") or 0) < float(r.get("ttl") or DEFAULT_TTL):
            out.append(r)
    return out


def detect_from_exports(orders_export=None, fills_doc=None, now=None):
    """从 orders_export.json / fills.json 检测「策略单被人工撤销」，返回新增抑制事件。"""
    from qmt import qmt_order_monitor as QM
    from qmt import request_id as RID
    now = now or time.time()
    new = []
    rows = []
    if isinstance(orders_export, dict):
        rows += list(orders_export.get("orders") or [])
    else:
        try:
            with open(os.path.join(ROOT, "data", "qmt_bridge", "orders_export.json"), encoding="utf-8") as f:
                rows += list((json.load(f) or {}).get("orders") or [])
        except Exception:  # noqa: BLE001
            pass
    if isinstance(fills_doc, dict):
        rows += [r for r in (fills_doc.get("fills") or []) if str(r.get("status") or "") in TERMINAL_CANCEL]
    for r in rows:
        if not isinstance(r, dict):
            continue
        st = str(r.get("status") if r.get("status") is not None else "")
        st_txt = str(r.get("status_text") or "")
        if st not in ("53", "54") and st_txt not in ("部撤", "已撤") and str(r.get("status") or "") != "CANCELLED":
            continue
        if not QM._is_strategy_order(r):
            continue
        c6 = _c6(r.get("code"))
        if not c6:
            continue
        rid = RID.extract(r)
        if record(c6, r.get("side"), r.get("price"), request_id=rid):
            new.append({"event": "manual_takeover", "code": c6, "side": r.get("side"),
                        "price": r.get("price"), "request_id": rid,
                        "reason": "策略单被人工撤销→抑制自动重挂%d秒" % DEFAULT_TTL})
    return new


if __name__ == "__main__":
    print(json.dumps(detect_from_exports(), ensure_ascii=False, indent=1))
