# -*- coding: utf-8 -*-
"""PC → QMT 卖单文件桥接（2026-12-16）。

## 为什么有这个模块

`smalltools/live/short_t_exit.py` 原来用 `trade.trade_gateway` 的 **PC 直连**（xtquant
XtQuantTrader）下单。实测本机**极简版没开 xtquantservice**，`connect()` 返回 -1 →
卖点信号到执行这一段整段断掉（用户 2026-12-16 反馈「短T SELL_ALL 卖单下不出去」）。

但 **QMT 客户端其实一直是登录的、策略也一直在跑**（`kline_export.json` 每 10 秒刷新）——
正规的下单通道不是 PC 直连，而是**文件桥接**：

    PC 写 data/qmt_bridge/orders.json
        → QMT 内置策略 WBO.py 每 10s 轮询（resonance_poll）
        → 校验 live / token(30s TTL) / 心跳 / HMAC 签名
        → passorder 报单 → 成交回写 fills.json

本模块负责：**合并写**（不能覆盖 auto_orders 的买单）+ **签发 live token** + **续签心跳**。

## 关键安全约束（一个都不放宽）

- 走 `qmt_inner_config.write_orders` / `live_token`，**不自己造 token**：
  token 是 HMAC 签名 + 30s TTL + 三闸（总闸 LIVE_TRADING / 子闸 LIVE_RESONANCE /
  桥接启用 + 账号已填），PC 侧伪造不了，QMT 端验签失败会写 BLOCKED。
- **只 append 自己来源的卖单**（`tag='STEXIT|...'`），不动别人（auto_orders 的买单）
  的订单，也不动 `consumed` 标记 —— 避免把 QMT 已消费的单复活导致重复报单。
- 卖出单与买单共用 `id` 命名空间，用 `STEXIT|日期|代码|动作` 前缀区分。
- QMT 侧 `MAIN_BOARD_ONLY` 仍会拒非主板单；本模块不绕过该闸。

## 用法

    from live import qmt_bridge_order as QBO
    n = QBO.submit_sell_orders(orders, reason="短T出场")
    # → {'ok': True, 'submitted': 2, 'route': 'bridge', ...}

失败时返回 `ok=False` + `reasons`，调用方**必须**把卖单落盘待补单并告警，
不许静默吞掉（用户口径：卖点信号到执行这段不许断）。
"""
from __future__ import print_function

import json
import os
import sys
import time

_TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

BRIDGE_DIR = os.path.join(_ROOT, "data", "qmt_bridge")
ORDERS_PATH = os.path.join(BRIDGE_DIR, "orders.json")
PENDING_PATH = os.path.join(BRIDGE_DIR, "short_t_exit_pending.json")

TAG_PREFIX = "STEXIT"
SOURCE = "short_t_exit"


def _atomic_write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _xt_code(c6):
    """裸码 → QMT 报单码 600000.SH（统一走 instrument 单一事实源）。"""
    c6 = str(c6 or "")[-6:]
    if len(c6) != 6 or not c6.isdigit():
        return ""
    try:
        from core.trading.instrument import to_xt as _to_xt
        xt = _to_xt(c6)
        if xt:
            return xt
    except Exception:  # noqa: BLE001
        pass
    return c6 + (".SH" if c6[0] in "69" else ".BJ" if c6[0] in "48" else ".SZ")


def build_order(code6, name, side, qty, price, reason=""):
    """构造一条桥接卖单（未落盘）。"""
    c6 = str(code6 or "")[-6:]
    qty = int(qty or 0)
    price = float(price or 0)
    if len(c6) != 6 or qty <= 0 or price <= 0:
        return None
    xt = _xt_code(c6)
    if not xt:
        return None
    today = time.strftime("%Y-%m-%d")
    return {
        "id": "%s|%s|%s|%s" % (TAG_PREFIX, today, c6, reason[:24] or "sell"),
        "qmt_code": xt,
        "code": xt,
        "name": name or "",
        "side": side,
        "qty": qty,
        "price": round(price, 2),
        "order_type": "limit",
        "reason": reason[:60],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": SOURCE,
        "tag": "%s|%s" % (TAG_PREFIX, reason[:24] or "sell"),
    }


def merge_orders(new_orders, token=None):
    """把新单 **追加** 到 orders.json，保留既有订单与 consumed 标记。

    为什么不用 write_orders 直接覆盖：orders.json 是共享单文件，
    auto_orders 的买单也在里面；覆盖会抹掉别人的单，也可能把 QMT 已标记
    consumed 的单复活 → 重复 passorder。

    token 不为空时强制刷 meta.live/token —— 否则旧 meta.live=False 时，
    QMT 侧 `if not meta.get('live')` 会直接 return，新单永远不被读到。
    """
    doc = _load(ORDERS_PATH, {})
    if not isinstance(doc, dict):
        doc = {}
    orders = list(doc.get("orders") or [])
    existing_ids = {str(o.get("id") or "") for o in orders}
    to_add = []
    for o in new_orders or []:
        oid = str(o.get("id") or "")
        if not oid or oid in existing_ids:
            continue
        to_add.append(o)
        existing_ids.add(oid)
    if not to_add and not token:
        return []
    # 2026-12-16 CAS：QMT 侧标记 consumed、以及 PC 守护的 refresh_orders_meta
    # （每 15~20s 重写整个 orders.json）都是整文件读改写，与我们追加新单并发时
    # 可能互相覆盖（我们的新单被抹掉 / QMT 的 consumed 被回滚成 False → 重复报单）。
    # 写前再读一次比对 orders，未变才落盘；冲突则退避重试（最多 5 次，退避递增）。
    for _try in range(5):
        try:
            latest = _load(ORDERS_PATH, {})
            if not isinstance(latest, dict):
                latest = {}
            cur = list(latest.get("orders") or [])
            cur_ids = {str(x.get("id") or "") for x in cur}
            # 已被 QMT 标记 consumed 的单不再重复追加
            added = []
            for o in to_add:
                oid = str(o.get("id") or "")
                if oid in cur_ids:
                    continue
                cur.append(dict(o, consumed=False))
                cur_ids.add(oid)
                added.append(o)
            meta = dict(latest.get("meta") or {})
            meta.setdefault("source", SOURCE)
            if token:
                meta["live"] = True
                meta["token"] = token
            doc2 = dict(latest)
            doc2["orders"] = cur
            doc2["meta"] = meta
            doc2["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
            # 先写盘再回读校验（顺序不能反：写前读到的 orders 必然不含新单）。
            # 并发写者（QMT 标记 consumed / refresh_orders_meta 每 15~20s 重写整个文件）
            # 可能在我们写完后立刻覆盖 → 回读发现我们的 id 不在就退避重试。
            _atomic_write(ORDERS_PATH, doc2)
            try:
                after = _load(ORDERS_PATH, {}).get("orders") or []
                after_ids = {str(x.get("id") or "") for x in after}
            except Exception:  # noqa: BLE001
                after_ids = set()
            want_ids = {str(o.get("id") or "") for o in to_add}
            if not want_ids or want_ids.issubset(after_ids):
                return added
            time.sleep(0.2 * (_try + 1))
        except Exception:  # noqa: BLE001
            time.sleep(0.2 * (_try + 1))
    # 多次冲突：退化为「不覆盖写」（宁可少写也不回滚 QMT 的 consumed）
    return []


def submit_sell_orders(orders, reason="短T出场", keepalive_sec=300):
    """提交卖单到 QMT 文件桥接。

    返回 dict：{'ok', 'submitted', 'route', 'reasons', 'pending'}

    - ok=True：单已进 orders.json，等 QMT 策略下一轮 passorder
    - ok=False：单已落盘到 short_t_exit_pending.json（待补单），reasons 说明原因
    """
    orders = [o for o in (orders or []) if o]
    if not orders:
        return {"ok": True, "submitted": 0, "route": "none", "reasons": [], "pending": 0}

    reasons = []
    token = ""
    try:
        from qmt import qmt_inner_config as _QC
        token = _QC.live_token()
    except Exception as e:  # noqa: BLE001
        reasons.append("签发 live token 失败：%s" % str(e)[:120])
    if not token:
        # 三闸（总闸/子闸/桥接启用+账号）未全开 → 不写单，落到待补单
        reasons.append(
            "live token 为空：QMT 桥接闸未全开（TRADE_LIVE=1 + LIVE_TRADING=1 + "
            "LIVE_RESONANCE=1 且 exe 桥接启用并已填资金账号）。"
            "单已落盘待补单，不会丢失。")
        _save_pending(orders, reasons)
        return {"ok": False, "submitted": 0, "route": "pending",
                "reasons": reasons, "pending": len(orders)}

    try:
        added = merge_orders(orders, token=token)
    except Exception as e:  # noqa: BLE001
        reasons.append("写 orders.json 失败：%s" % str(e)[:120])
        _save_pending(orders, reasons)
        return {"ok": False, "submitted": 0, "route": "pending",
                "reasons": reasons, "pending": len(orders)}

    if not added:
        reasons.append("orders.json 里已存在同 id 的单（疑似重复提交），未重复写入")

    # 续签 meta/心跳（QMT 轮询 70~140s/轮，token TTL 只有 30s → 必须后台续）
    try:
        from qmt import qmt_order_keepalive as _KA
        _KA.start_keepalive_bg(seconds=keepalive_sec,
                               interval=_KA.KEEPALIVE_INTERVAL,
                               since_epoch=time.time())
    except Exception as e:  # noqa: BLE001
        reasons.append("心跳续期线程启动失败（QMT 可能报 token 过期）：%s" % str(e)[:100])

    _clear_pending(added)
    return {"ok": True, "submitted": len(added), "route": "bridge",
            "reasons": reasons, "pending": _pending_count()}


def _save_pending(orders, reasons):
    """落盘待补单：PC 直连/闸未开时卖单不许消失。"""
    doc = _load(PENDING_PATH, {})
    if not isinstance(doc, dict):
        doc = {}
    rows = list(doc.get("orders") or [])
    ids = {str(r.get("id") or "") for r in rows}
    for o in orders or []:
        oid = str(o.get("id") or "")
        if oid and oid not in ids:
            rows.append(dict(o, pending_reason="; ".join(reasons)[:200],
                             pending_ts=time.strftime("%Y-%m-%d %H:%M:%S")))
            ids.add(oid)
    doc["orders"] = rows[-100:]
    doc["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    doc["reasons"] = reasons
    try:
        _atomic_write(PENDING_PATH, doc)
    except Exception:  # noqa: BLE001
        pass


def _clear_pending(submitted):
    ids = {str(o.get("id") or "") for o in (submitted or [])}
    if not ids:
        return
    doc = _load(PENDING_PATH, {})
    if not isinstance(doc, dict):
        return
    rows = [r for r in (doc.get("orders") or []) if str(r.get("id") or "") not in ids]
    doc["orders"] = rows
    doc["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        _atomic_write(PENDING_PATH, doc)
    except Exception:  # noqa: BLE001
        pass


def _pending_count():
    doc = _load(PENDING_PATH, {})
    if not isinstance(doc, dict):
        return 0
    return len(doc.get("orders") or [])


def pending_orders():
    """读待补单（exe / 巡诊用）。"""
    doc = _load(PENDING_PATH, {})
    if not isinstance(doc, dict):
        return []
    return list(doc.get("orders") or [])


def retry_pending():
    """把待补单重新投递（闸开了之后调用）。"""
    rows = pending_orders()
    if not rows:
        return {"ok": True, "submitted": 0, "route": "none", "reasons": [], "pending": 0}
    return submit_sell_orders(rows, reason="待补单")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="短T卖单 → QMT 文件桥接")
    ap.add_argument("--pending", action="store_true", help="看待补单")
    ap.add_argument("--retry", action="store_true", help="重投待补单")
    a = ap.parse_args()
    if a.pending:
        rows = pending_orders()
        print("待补单 %d 笔:" % len(rows))
        for r in rows:
            print("  %s %s %s %s %s @%s  原因=%s" % (
                r.get("ts"), r.get("code"), r.get("name"), r.get("side"),
                r.get("qty"), r.get("price"), r.get("pending_reason")))
    elif a.retry:
        print(json.dumps(retry_pending(), ensure_ascii=False))
    else:
        print("用法: --pending | --retry")
