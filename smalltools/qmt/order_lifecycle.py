# -*- coding: utf-8 -*-
"""订单生命周期状态机（2026-12-30，参考 Android Camera API2 CaptureRequest 模型）。

Camera2 把一次拍摄拆成不可混淆的四段，本模块把一次 PC→QMT 报单映射为同样四段：

  PENDING     pending_order_id   本地已构造意图并分配幂等 id，准备投递到桥（未消费）
  INFLIGHT    inflight_order_id  已投递到桥 / QMT 已消费，但尚未拿到券商 order_id 返回
  SUBMITTED   submitted_order_id 券商已返回 order_id 且处于活跃状态（已报/部成/待撤）
  RESULT      result             终态明细（已成/已撤/部撤/废单 + 成交量价与耗时）

核心纪律（与 RTS 6 Art.12/15、SEC 15c3-5、手册 §304 一致）：
  · 一个本地意图只对应一个不可变 pending_order_id；重复调用不产生第二笔报单（幂等）；
  · INFLIGHT 是「不确定态」：绝不重复提交、绝不提前释放额度，超时标 uncertain 交人工；
  · SUBMITTED 才绑定券商 order_id，撤单/改单发起者须与原单 owner_type 一致；
  · owner_type = STRATEGY | MANUAL（qmt_order_monitor._is_strategy_order 单一事实源）；
  · 人工单与策略单归属分离，但四段全部计入同一在途敞口池（inflight_exposure.snapshot）。

只读投影，不写任何生产委托文件。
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
LOCAL_PATH = os.path.join(BRIDGE, "orders.json")
BROKER_PATH = os.path.join(BRIDGE, "orders_export.json")
FILLS_PATH = os.path.join(BRIDGE, "fills.json")

PENDING = "PENDING"
INFLIGHT = "INFLIGHT"
SUBMITTED = "SUBMITTED"
RESULT = "RESULT"
UNCERTAIN = "UNCERTAIN"          # Camera2 CaptureFailure 对应：超时未返回，禁自动重试
STATES = (PENDING, INFLIGHT, SUBMITTED, RESULT, UNCERTAIN)

# QMT 状态码与 qmt_order_monitor 单一事实源对齐
ACTIVE_STATUS = ("48", "49", "50", "51", "52", "55")
TERMINAL_STATUS = ("53", "54", "56", "57")
BRIDGE_FRESH_SEC = 300           # orders_export.json 超过此秒数视为陈旧
PENDING_TTL_SEC = 300            # 本地已写桥但 QMT 5 分钟未消费 → 卡单
INFLIGHT_TTL_SEC = 180           # 已消费但 3 分钟无券商 order_id → 不确定态
FILL_TERMINAL = ("DEAL", "CANCELLED", "FAILED", "BLOCKED", "REJECTED", "EXPIRED", "INVALID")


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


def _remark_for(local_id):
    try:
        from live import qmt_bridge_order as QBO
        return QBO.remark_for_order(local_id) or ""
    except Exception:  # noqa: BLE001
        return ""


def _ts_epoch(s):
    """兼容 'YYYY-MM-DD HH:MM:SS'、'HHMMSS' 与 epoch。"""
    if s is None or s == "":
        return 0.0
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip()
    try:
        return float(s)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%H%M%S"):
        try:
            t = time.strptime(s, fmt)
            if fmt == "%H%M%S":
                now = time.localtime()
                return time.mktime((now.tm_year, now.tm_mon, now.tm_mday,
                                    t.tm_hour, t.tm_min, t.tm_sec, 0, 0, -1))
            return time.mktime(t)
        except ValueError:
            continue
    return 0.0


def _is_terminal(broker):
    st = str(broker.get("status") if broker.get("status") is not None else "")
    txt = str(broker.get("status_text") or "")
    qty, traded = int(broker.get("qty") or 0), int(broker.get("traded") or 0)
    return (st in TERMINAL_STATUS or any(x in txt for x in ("部撤", "已撤", "已成", "废单"))
            or (qty > 0 and traded >= qty))


def _match_broker(local, broker_rows, used):
    """local_id → 券商行：先 remark 精确，再 (code6, side, price, qty)。"""
    lid = str(local.get("id") or "")
    rm = _remark_for(lid)
    c6 = _c6(local.get("qmt_code") or local.get("code"))
    side = str(local.get("side") or "").lower()
    px = float(local.get("price") or 0)
    qty = int(local.get("qty") or 0)
    for i, b in enumerate(broker_rows):
        if i in used:
            continue
        brm = str(b.get("remark") or "")
        if rm and brm and brm == rm:
            used.add(i)
            return b
    cands = [i for i, b in enumerate(broker_rows) if i not in used
             and _c6(b.get("code")) == c6 and str(b.get("side") or "").lower() == side
             and abs(float(b.get("price") or 0) - px) < 1e-6
             and int(b.get("qty") or 0) == qty]
    # 同价同量多笔（如 0.705×20000 出现 3 次）无法可靠绑定 → 宁可标 UNCERTAIN，不猜 order_id
    if len(cands) == 1:
        used.add(cands[0])
        return broker_rows[cands[0]]
    return None


def trace(codes=None, now=None):
    """返回 {pending_order_id: lifecycle_record}，按四段完整投影。"""
    now = now or time.time()
    try:
        from qmt import request_id as _RID
    except Exception:  # noqa: BLE001
        _RID = None
    want = {_c6(c) for c in (codes or []) if _c6(c)}
    local_doc = _load(LOCAL_PATH, {}) or {}
    broker_doc = _load(BROKER_PATH, {}) or {}
    fills_doc = _load(FILLS_PATH, {}) or {}
    broker_rows = [r for r in (broker_doc.get("orders") or []) if isinstance(r, dict)]
    broker_fresh = bool(broker_rows) and (now - float(broker_doc.get("ts") or 0) <= BRIDGE_FRESH_SEC)
    fill_rows = [r for r in (fills_doc.get("fills") or []) if isinstance(r, dict)]
    fill_by_rm = {}
    for f in fill_rows:
        for k in (f.get("remark"), f.get("id")):
            if k:
                fill_by_rm.setdefault(str(k), []).append(f)

    used = set()
    out = {}
    for loc in (local_doc.get("orders") or []):
        if not isinstance(loc, dict):
            continue
        lid = str(loc.get("id") or "")
        if not lid:
            continue
        c6 = _c6(loc.get("qmt_code") or loc.get("code"))
        if want and c6 not in want:
            continue
        rm = _remark_for(lid)
        broker = _match_broker(loc, broker_rows, used) if broker_fresh else None
        ts = _ts_epoch(loc.get("ts")) or now
        owner = _owner(dict(loc, remark=rm or str(loc.get("tag") or "")))
        rid = _RID.extract(dict(loc, remark=rm or str(loc.get("tag") or ""))) if _RID else ""
        rec = {
            "state": PENDING, "owner_type": owner,
            "request_id": rid,
            "pending_order_id": lid,       # 不可变幂等键（准备提交）
            "inflight_order_id": "",        # 已投递/已消费但未返回
            "submitted_order_id": "",       # 券商返回 order_id
            "result": None,
            "code": c6, "side": str(loc.get("side") or "").lower(),
            "qty": int(loc.get("qty") or 0), "price": float(loc.get("price") or 0),
            "traded": 0, "remark": rm, "tag": str(loc.get("tag") or ""),
            "consumed": bool(loc.get("consumed")),
            "created_at": str(loc.get("ts") or ""),
            "age_sec": int(max(0, now - ts)),
            "stale_export": not broker_fresh,
            "transitions": ["PENDING@%s" % str(loc.get("ts") or "")[:19]],
        }
        if broker is None:
            # 是否有桥接回执（SENT/DEAL/CANCELLED）但还没进 orders_export
            f_hits = fill_by_rm.get(rm or lid) or []
            if loc.get("consumed") or f_hits:
                age = now - ts
                rec["state"] = INFLIGHT if age <= INFLIGHT_TTL_SEC else UNCERTAIN
                rec["inflight_order_id"] = lid
                rec["transitions"].append("%s@尚未收到券商 order_id" % rec["state"])
            elif rec["age_sec"] > PENDING_TTL_SEC:
                rec["state"] = UNCERTAIN
                rec["transitions"].append("UNCERTAIN@桥未消费超时%d秒" % rec["age_sec"])
        elif not broker_fresh:
            # 导出已陈旧：券商单状态不可信，按 UNCERTAIN 保守占额，禁止据此自动重提/撤单
            rec["state"] = UNCERTAIN
            rec["inflight_order_id"] = lid
            rec["transitions"].append("UNCERTAIN@券商导出陈旧")
        else:
            bid = str(broker.get("order_id") or "")
            rec["inflight_order_id"] = lid
            rec["transitions"].append("INFLIGHT@券商返回前")
            rec["submitted_order_id"] = bid
            rec["traded"] = int(broker.get("traded") or 0)
            rec["status"] = broker.get("status")
            rec["status_text"] = broker.get("status_text") or ""
            # 券商单标记可能带策略前缀，优先本地归属（不可变）
            if _is_terminal(broker):
                rec["state"] = RESULT
                rec["inflight_order_id"] = ""
                f_hits = fill_by_rm.get(rm or lid) or []
                rec["result"] = {
                    "broker_order_id": bid,
                    "status": broker.get("status"), "status_text": rec["status_text"],
                    "qty": int(broker.get("qty") or 0), "traded": rec["traded"],
                    "price": float(broker.get("price") or 0),
                    "time": str(broker.get("time") or ""),
                    "fills": [{"status": str(f.get("status") or ""),
                               "qty": int(f.get("qty") or 0),
                               "price": float(f.get("price") or 0)} for f in f_hits],
                }
                rec["transitions"].append("RESULT@%s" % rec["result"]["time"])
            else:
                rec["state"] = SUBMITTED
                rec["transitions"].append("SUBMITTED@broker=%s %s" % (bid, rec["status_text"]))
        out[lid] = rec
    # 券商直报单（用户在 QMT/exe 直接提交，无本地桥 id）也纳入同一投影
    for i, b in enumerate(broker_rows):
        if i in used:
            continue
        c6 = _c6(b.get("code"))
        if want and c6 not in want:
            continue
        bid = str(b.get("order_id") or "")
        if not bid:
            continue
        lid = "BROKER|%s" % bid
        owner = _owner(b)
        terminal = _is_terminal(b)
        if not broker_fresh:
            # 陈旧导出里的券商直报单不可再视为活跃可撤/已成，保守转 UNCERTAIN
            terminal = False
        rec = {
            "state": (UNCERTAIN if not broker_fresh else (RESULT if terminal else SUBMITTED)),
            "owner_type": owner,
            "request_id": _RID.extract(b) if _RID else "",
            "stale_export": not broker_fresh,
            "pending_order_id": lid, "inflight_order_id": "",
            "submitted_order_id": bid, "result": None,
            "code": c6, "side": str(b.get("side") or "").lower(),
            "qty": int(b.get("qty") or 0), "price": float(b.get("price") or 0),
            "traded": int(b.get("traded") or 0), "remark": str(b.get("remark") or ""),
            "tag": "", "consumed": True,
            "created_at": str(b.get("time") or ""), "age_sec": 0,
            "status": b.get("status"), "status_text": b.get("status_text") or "",
            "transitions": ["SUBMITTED@broker=%s" % bid],
        }
        if terminal:
            rec["result"] = {"broker_order_id": bid, "status": b.get("status"),
                             "status_text": rec["status_text"],
                             "qty": rec["qty"], "traded": rec["traded"],
                             "price": rec["price"], "time": str(b.get("time") or ""),
                             "fills": []}
            rec["transitions"].append("RESULT@%s" % rec["result"]["time"])
        out[lid] = rec
    return out


def exposure_by_state(codes=None, now=None):
    """按四段汇总占用量（供限额池统一扣减）。"""
    tr = trace(codes, now=now)
    out = {}
    for r in tr.values():
        if r["state"] == RESULT:
            continue
        s = out.setdefault(r["code"], {k: 0 for k in STATES})
        s[r["state"]] += max(0, r["qty"] - r["traded"])
    return out


def summary(codes=None):
    tr = trace(codes)
    by_state = {k: sum(1 for r in tr.values() if r["state"] == k) for k in STATES}
    return {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "total": len(tr),
            "stale_export": any(r.get("stale_export") for r in tr.values()),
            "by_state": by_state, "by_owner": {
                "STRATEGY": sum(1 for r in tr.values() if r["owner_type"] == "STRATEGY"),
                "MANUAL": sum(1 for r in tr.values() if r["owner_type"] == "MANUAL")},
            "records": tr}


def main():
    import argparse
    ap = argparse.ArgumentParser(description="订单四段生命周期（PENDING/INFLIGHT/SUBMITTED/RESULT）")
    ap.add_argument("--code", default="", help="只查某只票（6位）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = summary([a.code] if a.code else None)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return
    print("订单生命周期 %s 共%d笔 by_state=%s by_owner=%s"
          % (res["ts"], res["total"], res["by_state"], res["by_owner"]))
    for lid, r in res["records"].items():
        print("  %-8s %-8s %s %-4s %d@%.3f  pend=%s infl=%s subm=%s %s"
              % (r["state"], r["owner_type"], r["code"], r["side"], r["qty"], r["price"],
                 r["pending_order_id"][:26], (r["inflight_order_id"] or "-")[:14],
                 r["submitted_order_id"] or "-", r["status_text"] or ""))


if __name__ == "__main__":
    main()
