# -*- coding: utf-8 -*-
"""exe 下单/撤单/改单多场景模拟（2026-12-30，tmp 沙箱零生产写入）。

覆盖 exe 真实入口 AutoQuant/ui/auto_jobs.py::cancel_order / amend_order 与
trade_gateway._bridge_place 的 request_id 贯通，以及用户先撤、机器后撤、人工接管抑制。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
AUTOQUANT = os.path.join(ROOT, "AutoQuant")
for _p in (TOOLS, ROOT, AUTOQUANT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SANDBOX = os.path.join(ROOT, "tmp", "_exe_cancel_sim")


def run():
    os.makedirs(SANDBOX, exist_ok=True)
    from ui import auto_jobs as AJ
    from trade import trade_gateway as TG
    from live import qmt_bridge_order as QBO
    from qmt import cancel_sync as CS
    from qmt import request_id as RID
    from qmt import manual_takeover as MT
    from qmt import qmt_order_monitor as QM

    # 全部重定向到沙箱
    AJ.ORDER_LOG = os.path.join(SANDBOX, "auto_jobs_log.jsonl")
    AJ.PAPER_ORDERS = os.path.join(SANDBOX, "paper_orders.json")
    QBO.BRIDGE_DIR = SANDBOX
    QBO.ORDERS_PATH = os.path.join(SANDBOX, "orders.json")
    QBO.PENDING_PATH = os.path.join(SANDBOX, "short_t_exit_pending.json")
    QBO.LOCAL_ONLY_PATH = os.path.join(SANDBOX, "local_only_orders.json")
    CS.BRIDGE = SANDBOX
    CS.EXPORT = os.path.join(SANDBOX, "orders_export.json")
    CS.LOCK = os.path.join(SANDBOX, ".cancel_sync.lock")
    MT.PATH = os.path.join(SANDBOX, "manual_takeover_suppress.json")
    QM.ORDERS_EXPORT = CS.EXPORT
    TG.ORDER_LOG = os.path.join(SANDBOX, "trade_orders.jsonl")
    # 本模拟只验证 ID 映射/撤单同步，不重复触发真实大幅减仓通知与生产风控
    from t import t_order_gate as _G
    _G.filter_orders = lambda orders, reason="": (list(orders or []), [])

    results = []
    def check(name, ok, detail=""):
        results.append((name, bool(ok)))
        print("  %s %-46s %s" % ("✅" if ok else "❌", name, detail))

    # 场景1：exe 下单（桥接）→ request_id 贯通 trade_gateway / qmt_bridge_order / remark
    order = TG.Order("sh588170", "sell", 20000, 0.706, "limit", "AUTO|exe撤单模拟")
    gw = TG.QmtGateway(dry_run=False)
    gw._bridged = True
    qres = gw._bridge_place(order)
    rec = {"live": True, "symbol": "sh588170", "side": "sell", "qty": 20000,
           "price": 0.706, "order_id": qres.get("order_id"),
           "request_id": qres.get("request_id"), "result": "submitted"}
    rid = RID.extract(rec["request_id"])
    rm = QM._remark_for(rec["order_id"])
    check("1 exe桥单 request_id 落流水且与 remark 同号",
          bool(rid) and RID.extract(rm) == rid, "%s / %s" % (rid, rm))

    # 场景2：用户先撤（券商导出 status=54）→ exe 点「❌ 撤单」跳过，不重复撤
    QBO._atomic_write(CS.EXPORT, {"ts": time.time(), "orders": [{
        "order_id": "88001", "remark": rm, "code": "sh588170", "side": "sell",
        "qty": 20000, "traded": 0, "price": 0.706, "status": 54, "status_text": "已撤"}]})
    rec_broker = dict(rec, order_id="88001")
    ans = AJ.cancel_order(rec_broker, reason="人工撤单")
    check("2 用户先撤 → exe撤单跳过", not ans.get("ok"), ans.get("reason", "")[:80])

    # 场景3：活跃单 → exe 撤单成功 + manual_takeover 抑制自动重挂
    QBO._atomic_write(CS.EXPORT, {"ts": time.time(), "orders": [{
        "order_id": "88002", "remark": rm, "code": "sh588170", "side": "sell",
        "qty": 20000, "traded": 0, "price": 0.706, "status": 50, "status_text": "已报"}]})
    ans3 = AJ.cancel_order(dict(rec, order_id="88002"), reason="人工撤单")
    check("3 活跃策略单 → exe撤单成功", ans3.get("ok"), ans3.get("reason", "")[:80])
    check("3b 人工撤策略单后抑制重挂", len(MT.active("588170", "sell")) >= 1,
          str(MT.active("588170", "sell")[-1].get("request_id")))

    # 场景4：paper 模拟单撤单/改单（exe 本地任务流水）
    AJ._save_paper_orders([{"order_id": "P261230TEST01", "ts": "2026-12-30 16:30:00",
                            "job_id": "j1", "symbol": "sh588170", "side": "sell",
                            "qty": 20000, "price": 0.706, "status": "pending"}])
    rec_p = {"paper_order_id": "P261230TEST01", "order_id": "P261230TEST01",
             "symbol": "sh588170", "side": "sell", "qty": 20000, "price": 0.706,
             "live": False, "result": "submitted"}
    a4 = AJ.cancel_order(rec_p)
    check("4 paper 在途单撤销", a4.get("ok"), a4.get("reason", "")[:80])
    AJ._save_paper_orders([{"order_id": "P261230TEST02", "ts": "2026-12-30 16:30:00",
                            "job_id": "j1", "symbol": "sh588170", "side": "sell",
                            "qty": 20000, "price": 0.706, "status": "pending"}])
    a5 = AJ.amend_order(dict(rec_p, paper_order_id="P261230TEST02",
                             order_id="P261230TEST02"), price=0.712, qty=20000)
    rows = AJ._load_paper_orders()
    check("5 paper 改单(价 0.706→0.712)", a5.get("ok") and any(
        r.get("price") == 0.712 for r in rows), str(rows[-1].get("price")))

    ok = all(r[1] for r in results)
    print("EXE_CANCEL_SIM %s：%d/%d 通过" % ("PASS" if ok else "FAIL",
                                             sum(r[1] for r in results), len(results)))
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        code = run()
    finally:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    sys.exit(code)
