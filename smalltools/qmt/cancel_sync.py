# -*- coding: utf-8 -*-
"""撤单前同步与跨进程锁（2026-12-30：防止「用户已撤单、机器又发撤单」竞态）。

机制：
  · 跨进程文件锁（原子 O_EXCL + 30s 陈旧回收）包住「复查最新委托状态 → 投递撤单」；
  · 复查 orders_export.json（fresh<=60s）：若目标单已终态（已撤/部撤/已成/废单）或已成量>=总量，
    直接跳过自动撤单，返回 `already_terminal`；
  · 若用户先撤单，机器随后读到终态 → 不投递、不写 CANCEL_FAILED、记录人工接管事件；
  · 若机器先撤单，用户随后手工加价重卖 → 新单独立 MANUAL + request_id，不参与自动撤改。
"""
from __future__ import annotations

import contextlib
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
EXPORT = os.path.join(BRIDGE, "orders_export.json")
LOCK = os.path.join(ROOT, "data", "records", ".cancel_sync.lock")
STALE_SEC = 30
FRESH_SEC = 60
TERMINAL = ("53", "54", "56", "57", "部撤", "已撤", "已成", "废单")


@contextlib.contextmanager
def cancel_lock():
    """跨进程撤单临界区锁；拿不到则yield False（宁可跳过本轮，不并发撤同一单）。"""
    os.makedirs(os.path.dirname(LOCK), exist_ok=True)
    try:
        if os.path.isfile(LOCK) and time.time() - os.path.getmtime(LOCK) > STALE_SEC:
            os.remove(LOCK)
    except OSError:
        pass
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, ("%d|%.2f" % (os.getpid(), time.time())).encode())
        os.close(fd)
    except OSError:
        yield False
        return
    try:
        yield True
    finally:
        try:
            os.remove(LOCK)
        except OSError:
            pass


def _c6(raw):
    d = "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]
    return d if len(d) == 6 else ""


def precheck(remark="", order_id="", code=""):
    """复查最新券商委托；返回 (allow, why, row)。"""
    try:
        doc = json.load(open(EXPORT, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return False, "券商委托导出不可读，fail-closed 跳过撤单", None
    if time.time() - float(doc.get("ts") or 0) > FRESH_SEC:
        return False, "券商委托导出已陈旧>%ds，fail-closed 跳过撤单" % FRESH_SEC, None
    rows = doc.get("orders") or []
    for r in rows:
        if not isinstance(r, dict):
            continue
        hit = (str(order_id or "") and str(r.get("order_id") or "") == str(order_id)) \
            or (str(remark or "") and str(r.get("remark") or "") == str(remark))
        if not hit:
            continue
        st = str(r.get("status") if r.get("status") is not None else "")
        txt = str(r.get("status_text") or "")
        qty, traded = int(r.get("qty") or 0), int(r.get("traded") or 0)
        if st in TERMINAL or any(x in txt for x in TERMINAL) or (qty > 0 and traded >= qty):
            return False, ("目标单 %s 已终态(%s %s / 已成%d)，人工或券商已了结 → 跳过自动撤单"
                           % (r.get("order_id"), st, txt, traded)), r
        return True, "", r
    return False, "最新券商委托中未找到目标单（可能已撤或已报未同步），跳过自动撤单", None


def guarded_cancel(order, st_row, reason, cfg, now_ts):
    """在跨进程锁内复查 + 调 qmt_order_monitor._do_cancel，返回 res。"""
    from qmt import qmt_order_monitor as QM
    remark = str(order.get("remark") or "")
    if not remark and order.get("id"):
        remark = QM._remark_for(order.get("id")) or ""
    oid = str(order.get("order_id") or "")
    with cancel_lock() as got:
        if not got:
            return {"ok": False, "skipped": True, "why": "撤单同步锁被其它进程占用，本轮跳过"}
        allow, why, _row = precheck(remark=remark, order_id=oid,
                                    code=str(order.get("code") or ""))
        if not allow:
            return {"ok": False, "skipped": True, "why": why}
        return QM._do_cancel(order, st_row, reason, cfg, now_ts)
