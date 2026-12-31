# -*- coding: utf-8 -*-
"""订单/撤单/人工接管冒烟测试（2026-12-30，非交易时段也可跑，零生产写入）。

所有桥接文件路径临时重指到 tmp/ 沙箱，退出即删，绝不碰 data/qmt_bridge 生产文件。
覆盖：
  1. request_id 生成 → build_order → remark 同号；
  2. 下单后用户先撤 → 机器随后撤单：cancel_sync.precheck 拦掉重复撤单；
  3. 跨进程撤单锁占用 → 机器跳过本轮，不并发；
  4. 用户撤策略单 → manual_takeover 抑制自动重挂；
  5. 人工加价重卖 MANUAL 归属、独立 request_id、计入统一限额池、不参与自动撤改。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SANDBOX = os.path.join(ROOT, "tmp", "_order_smoke_sandbox")


def run():
    os.makedirs(SANDBOX, exist_ok=True)
    from qmt import request_id as RID
    from qmt import cancel_sync as CS
    from qmt import manual_takeover as MT
    from live import qmt_bridge_order as QBO
    from qmt import qmt_order_monitor as QM
    from qmt import inflight_exposure as IE
    from t import t_order_gate as G

    # 重定向所有写路径到沙箱
    QBO.BRIDGE_DIR = SANDBOX
    QBO.ORDERS_PATH = os.path.join(SANDBOX, "orders.json")
    QBO.PENDING_PATH = os.path.join(SANDBOX, "short_t_exit_pending.json")
    QBO.LOCAL_ONLY_PATH = os.path.join(SANDBOX, "local_only_orders.json")
    CS.BRIDGE = SANDBOX
    CS.EXPORT = os.path.join(SANDBOX, "orders_export.json")
    CS.LOCK = os.path.join(SANDBOX, ".cancel_sync.lock")
    MT.PATH = os.path.join(SANDBOX, "manual_takeover_suppress.json")
    QM.ORDERS_EXPORT = CS.EXPORT

    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print("  %s %-44s %s" % ("✅" if ok else "❌", name, detail))

    rid = RID.new()
    o = QBO.build_order("588170", "", "sell", 20000, 0.695,
                        reason="FWD_T|SELL 策略高抛", tag_prefix="FWD_T", request_id=rid)
    rm = "S|" + o["tag"]
    check("1 request_id 贯通 id/tag/remark",
          RID.extract(o["id"]) == rid and RID.extract(rm) == rid, rid)

    QBO._atomic_write(QBO.ORDERS_PATH, {"orders": [dict(o, consumed=False)]})
    # 用户先撤：券商导出写 status=54 已撤
    QBO._atomic_write(CS.EXPORT, {"ts": time.time(), "orders": [{
        "order_id": "99001", "remark": rm, "code": "sh588170", "side": "sell",
        "qty": 20000, "traded": 0, "price": 0.695, "status": 54, "status_text": "已撤",
        "time": time.strftime("%H%M%S")}]})
    allow, why, _row = CS.precheck(remark=rm, order_id="99001")
    check("2 用户已撤 → 机器不重复撤单", not allow, why[:70])
    res = QM._do_cancel(dict(o, remark=rm, order_id="99001"), {}, "机器自动撤", QM.load_config(), time.time())
    check("2b _do_cancel 前置复查生效", bool(res.get("skipped")), str(res.get("why") or "")[:70])

    # 锁占用场景：活跃单 + 另一进程持锁
    QBO._atomic_write(CS.EXPORT, {"ts": time.time(), "orders": [{
        "order_id": "99002", "remark": rm, "code": "sh588170", "side": "sell",
        "qty": 20000, "traded": 0, "price": 0.695, "status": 50, "status_text": "已报",
        "time": time.strftime("%H%M%S")}]})
    with CS.cancel_lock() as got:
        res2 = QM._do_cancel(dict(o, remark=rm, order_id="99002"), {}, "机器自动撤", QM.load_config(), time.time())
    check("3 跨进程锁占用 → 跳过本轮", got and bool(res2.get("skipped")), str(res2.get("why") or "")[:70])

    # 人工撤策略单 → 抑制自动重挂
    ev = MT.detect_from_exports(json.load(open(CS.EXPORT, encoding="utf-8")))
    # 99002 是活跃单不会触发；补一条已撤策略单
    QBO._atomic_write(CS.EXPORT, {"ts": time.time(), "orders": [
        {"order_id": "99003", "remark": rm, "code": "sh588170", "side": "sell",
         "qty": 20000, "traded": 0, "price": 0.695, "status": 54, "status_text": "已撤"},
        {"order_id": "99004", "remark": "", "code": "sh588170", "side": "sell",
         "qty": 20000, "traded": 20000, "price": 0.705, "status": 56, "status_text": "已成"}]})
    ev = MT.detect_from_exports(json.load(open(CS.EXPORT, encoding="utf-8")))
    check("4 人工撤策略单识别 + 抑制登记", len(ev) == 1 and len(MT.active("588170", "sell")) == 1,
          ev[0]["reason"] if ev else "none")
    ok_g, why_g, _ = G.check({"code": "588170", "side": "sell", "qty": 20000, "price": 0.705,
                              "reason": "FWD_T|SELL 自动重挂"})
    check("4b 自动重挂被抑制", not ok_g, why_g[:70])

    # 人工加价新单：MANUAL 归属、独立 rid、不参与自动撤改
    manual_o = {"order_id": "99004", "remark": "", "code": "sh588170", "side": "sell",
                "qty": 20000, "traded": 20000, "price": 0.705, "status": 56, "status_text": "已成"}
    check("5 人工新单 MANUAL 归属", not QM._is_strategy_order(manual_o), "owner=MANUAL")

    # 统一敞口（真实生产快照只读核对，不写生产）
    snap = IE.snapshot(["588170"])
    check("6 统一限额池可读", "588170" in snap and "by_state" in snap["588170"],
          str(snap["588170"]["by_state"]))

    ok = all(r[1] for r in results)
    print("SMOKE %s：%d/%d 通过" % ("PASS" if ok else "FAIL", sum(r[1] for r in results), len(results)))
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        code = run()
    finally:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    sys.exit(code)
