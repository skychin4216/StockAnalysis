# -*- coding: utf-8 -*-
"""全局 request_id 贯通追踪（2026-12-30 用户口径：request 的 id 与 result 返回的 id 必须一致）。

全链路架构（PC → QMT 文件桥 → QMT 内置策略 → 成交回报）：

  意图生成     trade_gateway.Order / qmt_bridge_order.build_order  分配唯一 request_id=REQ<时间戳><随机>
      │
  前置闸       t_order_gate.check / risk_check / trade_guard / token 闸
      │        （被拦也带同一 request_id + blocked_by 原因，可查「为何没生成订单」）
  路由分流     paper(模拟盘) / qmt_live(实盘桥) / local_only(仅本地留痕) / dry_run
      │
  QMT 桥       orders.json {id: "<PFX>|REQ...", tag: "<PFX>|REQ...", request_id: "REQ..."}
      │        WBO.py 不改（D:/QMT/python/WBO.py 为加密密文）：
      │        user_order_id = _pfx + tag → passorder(..., user_order_id)
      │        fills.json SENT/DEAL 回写 id=key（含 REQ...）+ remark（含 REQ...）
      │        orders_export.json 回写 remark（含 REQ...）+ broker order_id
      ▼
  RESULT       request_id 相同、broker_order_id 绑定、账户归属与拦截原因可反查

本模块只读聚合所有落盘台账，不写任何生产委托文件。
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
import time
import uuid

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

BRIDGE = os.path.join(ROOT, "data", "qmt_bridge")
TRADE_LOG = os.path.join(ROOT, "data", "trade_orders.jsonl")
PENDING_JSON = os.path.join(BRIDGE, "short_t_exit_pending.json")
LOCAL_ONLY = os.path.join(ROOT, "data", "records", "local_only_orders.json")

RID_RE = re.compile(r"REQ\d{12}[0-9A-F]{4}")


def new(prefix="REQ"):
    """生成全局唯一不可变 request_id（短、可直接编进 QMT user_order_id/remark）。"""
    return "REQ%s%s" % (time.strftime("%y%m%d%H%M%S"), uuid.uuid4().hex[:4].upper())


def extract(obj):
    """从任意订单/回报/字符串中取 request_id（兼容旧单从 REQ 模式提取）。"""
    if obj is None:
        return ""
    if isinstance(obj, str):
        m = RID_RE.search(obj)
        return m.group(0) if m else ""
    if isinstance(obj, dict):
        rid = str(obj.get("request_id") or "")
        if RID_RE.fullmatch(rid):
            return rid
        for k in ("id", "tag", "remark", "reason", "pending_order_id", "user_order_id"):
            got = extract(obj.get(k))
            if got:
                return got
    return ""


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _jsonl(p):
    out = []
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def trace(rid, now=None):
    """按同一 request_id 聚合全链路事件，返回 route/account/state/blocked_by/result。"""
    rid = extract(rid)
    if not rid:
        return {"request_id": "", "found": False, "events": []}
    ev = []
    blocked_by, routes = [], set()

    def add(stage, src, rec, detail=""):
        ev.append({"stage": stage, "source": os.path.basename(src),
                   "ts": str(rec.get("ts") or rec.get("updated") or rec.get("time") or ""),
                   "detail": str(detail or rec.get("rejected") or rec.get("reason") or "")[:220]})

    # ① 统一交易网关（含 dry_run / paper / qmt / risk_check / trade_guard 拒单）
    for rec in _jsonl(TRADE_LOG):
        if rid not in (extract(rec.get("order")) or extract(rec.get("request_id")) or ""):
            continue
        if rec.get("rejected"):
            blocked_by.append("trade_gateway:%s" % str(rec.get("rejected"))[:120])
            add("BLOCKED", TRADE_LOG, rec, rec.get("rejected"))
        else:
            routes.add("dry_run" if rec.get("dry_run") else str(rec.get("gateway") or "gateway"))
            add("GATEWAY", TRADE_LOG, rec,
                "gateway=%s dry_run=%s result=%s" % (
                    rec.get("gateway"), rec.get("dry_run"),
                    str(rec.get("result") or "")[:120]))

    # ② 前置下单闸拦截 / token 闸未开 → short_t_exit_pending.json
    pend = _load(PENDING_JSON, {}) or {}
    for r in (pend.get("orders") or []):
        if rid not in extract(r):
            continue
        blocked_by.append("pending_gate:%s" % str(r.get("pending_reason") or "")[:120])
        routes.add("pending_gate")
        add("BLOCKED", PENDING_JSON, r, r.get("pending_reason"))

    # ③ 非 QMT 账户做T/解套/波段 → local_only 留痕
    loc = _load(LOCAL_ONLY, {}) or {}
    for r in (loc.get("records") or []):
        if rid not in extract(r):
            continue
        routes.add("local_only")
        add("LOCAL_ONLY", LOCAL_ONLY, r, r.get("bridge_reason"))

    # ④ QMT 桥 pending / fills / orders_export
    orders_doc = _load(os.path.join(BRIDGE, "orders.json"), {}) or {}
    for r in (orders_doc.get("orders") or []):
        if rid in extract(r):
            routes.add("qmt_live")
            add("PENDING", os.path.join(BRIDGE, "orders.json"), r,
                "consumed=%s qty=%s @%s" % (r.get("consumed"), r.get("qty"), r.get("price")))

    fills = _load(os.path.join(BRIDGE, "fills.json"), {}) or {}
    for r in (fills.get("fills") or []):
        if rid in extract(r):
            routes.add("qmt_live")
            add("FILL_EVENT", os.path.join(BRIDGE, "fills.json"), r,
                "status=%s qty=%s remark=%s" % (r.get("status"), r.get("qty"), r.get("remark")))

    exp = _load(os.path.join(BRIDGE, "orders_export.json"), {}) or {}
    broker_row = None
    for r in (exp.get("orders") or []):
        if rid in extract(r):
            broker_row = r
            routes.add("qmt_live")
            add("BROKER", os.path.join(BRIDGE, "orders_export.json"), r,
                "order_id=%s status=%s %s" % (r.get("order_id"), r.get("status"), r.get("status_text")))

    # ⑤ 四段生命周期（同一 rid）
    try:
        from qmt import order_lifecycle as OL
        life = OL.trace(now=now)
        life_rec = next((v for v in life.values() if rid in extract(v)), None)
    except Exception:  # noqa: BLE001
        life_rec = None
    if life_rec:
        routes.add("qmt_live")
        ev.append({"stage": "LIFECYCLE", "source": "order_lifecycle.py",
                   "ts": life_rec.get("created_at") or "",
                   "detail": "%s owner=%s broker=%s" % (
                       life_rec.get("state"), life_rec.get("owner_type"),
                       life_rec.get("submitted_order_id") or "-")})

    ev.sort(key=lambda x: x.get("ts") or "")
    if blocked_by and not routes:
        route = "blocked"
    elif routes:
        route = "/".join(sorted(routes))
    else:
        route = "unknown"
    state = "RESULT" if broker_row and _terminal(broker_row) else (
        "SUBMITTED" if broker_row else ("BLOCKED" if route == "blocked" else "PENDING"))
    result_obj = (life_rec or {}).get("result") or broker_row
    if broker_row and _terminal(broker_row) and "已撤" in str(broker_row.get("status_text") or ""):
        try:
            from qmt import qmt_order_monitor as _QM
            if _QM._is_strategy_order(broker_row):
                result_obj = dict(result_obj or {}, cancel_by="MANUAL",
                                  note="策略单被人工撤销，自动重挂已抑制，人工加价新单独立 MANUAL")
        except Exception:  # noqa: BLE001
            pass
    return {
        "request_id": rid, "found": bool(ev), "route": route, "state": state,
        "blocked_by": blocked_by,
        "cancel_by": (result_obj or {}).get("cancel_by", "") if isinstance(result_obj, dict) else "",
        "broker_order_id": str((broker_row or {}).get("order_id") or ""),
        "owner_type": (life_rec or {}).get("owner_type") or "",
        "events": ev,
        "result": result_obj,
    }


def _terminal(row):
    st = str(row.get("status") if row.get("status") is not None else "")
    txt = str(row.get("status_text") or "")
    return st in ("53", "54", "56", "57") or any(x in txt for x in ("部撤", "已撤", "已成", "废单"))


def recent(n=30):
    """从各台账收集最近 N 个 request_id 并给出摘要。"""
    rids = set()
    for rec in _jsonl(TRADE_LOG)[-n * 4:]:
        r = extract(rec.get("order")) or extract(rec)
        if r:
            rids.add(r)
    for p in (PENDING_JSON, LOCAL_ONLY, os.path.join(BRIDGE, "orders.json"),
              os.path.join(BRIDGE, "fills.json"), os.path.join(BRIDGE, "orders_export.json")):
        doc = _load(p, {}) or {}
        rows = doc.get("orders") or doc.get("fills") or doc.get("records") or []
        for rec in rows[-n * 4:]:
            r = extract(rec)
            if r:
                rids.add(r)
    return [trace(r) for r in sorted(rids, reverse=True)[:n]]


def main():
    import argparse
    ap = argparse.ArgumentParser(description="按 request_id 追踪订单全链路（含拦截/模拟/实盘）")
    ap.add_argument("request_id", nargs="?", default="")
    ap.add_argument("--recent", type=int, default=0, help="列出最近 N 个 request_id 摘要")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.recent > 0:
        rows = recent(a.recent)
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return
        for r in rows:
            print("%s %-10s %-10s broker=%-8s blocked=%d events=%d"
                  % (r["request_id"], r["route"], r["state"], r["broker_order_id"] or "-",
                     len(r["blocked_by"]), len(r["events"])))
        return
    res = trace(a.request_id) if a.request_id else {}
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return
    if not res.get("found"):
        print("未找到 request_id=%s 的链路记录" % a.request_id)
        return
    print("request_id=%s route=%s state=%s broker=%s owner=%s"
          % (res["request_id"], res["route"], res["state"],
             res["broker_order_id"] or "-", res["owner_type"] or "-"))
    for b in res["blocked_by"]:
        print("  ⛔ 拦截:", b)
    for e in res["events"]:
        print("  [%s] %-16s %s" % (e["ts"] or "-", e["stage"], e["detail"]))


if __name__ == "__main__":
    main()
