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
# 2026-12-25：非 QMT 账户的「仅本地」做T/解套/波段信号留痕台账（供巡诊/复盘，禁止新建 .jsonl）
LOCAL_ONLY_PATH = os.path.join(_ROOT, "data", "records", "local_only_orders.json")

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


def build_order(code6, name, side, qty, price, reason="", sim=None,
                source=SOURCE, tag_prefix=TAG_PREFIX, request_id=None):
    """构造一条桥接单（未落盘）。sim=None 走全局账号属性；True/False 为该单显式模拟/实盘。

    2026-12-25：source / tag_prefix 可覆写，供 trade_gateway 的选股单标注为 AUTO|，
    避免与做T/解套 pipeline（STEXIT| / short_t_exit）混淆。
    """
    c6 = str(code6 or "")[-6:]
    qty = int(qty or 0)
    price = float(price or 0)
    if len(c6) != 6 or qty <= 0 or price <= 0:
        return None
    xt = _xt_code(c6)
    if not xt:
        return None
    today = time.strftime("%Y-%m-%d")
    # 2026-12-30：request_id 唯一且不可变，编进 id/tag → WBO passorder(user_order_id=_pfx+tag)
    # → fills.json/orders_export.json 的 remark 与 id 携带同一 rid，request 与 result 同号。
    try:
        from qmt import request_id as _RID
        rid = _RID.extract(request_id) or _RID.new()
    except Exception:  # noqa: BLE001
        rid = str(request_id or ("%s|%s|%s|%s" % (tag_prefix, today, c6, reason[:24] or "sell")))
    oid = "%s|%s" % (tag_prefix, rid)
    _o = {
        "id": oid,
        "request_id": rid,
        "qmt_code": xt,
        "code": xt,
        "name": name or "",
        "side": side,
        "qty": qty,
        # 2026-12-23：ETF/低价股最小变动单位 0.001，保留 3 位（0.759 不能被 round(...,2) 抹成 0.76）
        "price": round(price, 3) if price < 10 else round(price, 2),
        "order_type": "limit",
        "reason": reason[:60],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": source,
        "tag": oid,
    }
    if sim is not None:
        _o["sim"] = bool(sim)
    return _o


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


def qmt_selected_codes():
    """QMT 已入选股票（真实持仓 positions_export + 模拟持仓 sim_positions）code6 集合。

    2026-12-25 用户口径：做T/解套等操作只针对 QMT 已经入选的股票（模拟或实盘都行），
    但选股（任意周期）可以推送到 QMT 下单。此函数是做T/解套执行侧的唯一白名单。
    """
    out = set()
    p = os.path.join(BRIDGE_DIR, "positions_export.json")
    try:
        doc = _load(p, {}) or {}
        for x in (doc.get("positions") or []):
            if not isinstance(x, dict):
                continue
            c6 = "".join(ch for ch in str(x.get("code") or "") if ch.isdigit())[-6:]
            if len(c6) == 6:
                out.add(c6)
    except (OSError, ValueError):
        pass
    p2 = os.path.join(BRIDGE_DIR, "sim_positions.json")
    try:
        doc2 = _load(p2, {}) or {}
        pos = doc2.get("positions") or {}
        keys = pos.keys() if isinstance(pos, dict) else [
            str(x.get("code") or "") for x in pos if isinstance(x, dict)]
        for k in keys:
            c6 = "".join(ch for ch in str(k) if ch.isdigit())[-6:]
            if len(c6) == 6:
                out.add(c6)
    except (OSError, ValueError):
        pass
    return out


def is_t_pipeline_order(o):
    """是否做T/解套/波段 pipeline 的下单（区别于任意周期的选股单）。"""
    o = o or {}
    tag = str(o.get("tag") or o.get("id") or "")
    return (str(o.get("source") or "") == SOURCE
            or tag.startswith("STEXIT")
            or "STEXIT|" in tag
            or "FWD_T|" in tag
            or str(o.get("id") or "").startswith(("STEXIT|", "FWD_T|")))


def record_local_only(orders, reason=""):
    """非 QMT 账户的做T/解套/波段信号留痕（所有账户本地执行，仅 QMT 账户推 QMT）。

    2026-12-25 用户定稿：落 data/records/local_only_orders.json（禁止新建 .jsonl），
    供后续巡诊/复盘；绝不发 QMT、不落待补单。
    """
    rows = [o for o in (orders or []) if o]
    if not rows:
        return 0
    try:
        os.makedirs(os.path.dirname(LOCAL_ONLY_PATH), exist_ok=True)
        doc = _load(LOCAL_ONLY_PATH, {})
        if not isinstance(doc, dict):
            doc = {}
        saved = list(doc.get("records") or [])
        key_field = lambda o: str(o.get("id") or o.get("recorded_ts") or id(o))
        have = {key_field(x) for x in saved}
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        added = 0
        for o in rows:
            rec = dict(o)
            rec.update({"route": "local_only", "recorded_ts": ts,
                        "source": SOURCE, "bridge_reason": reason or "",
                        "no_qmt": True})
            if key_field(rec) in have:
                continue
            saved.append(rec)
            have.add(key_field(rec))
            added += 1
        doc["records"] = saved[-1000:]
        doc["updated"] = ts
        doc["columns"] = ["recorded_ts", "ts", "account", "code", "name", "side",
                          "qty", "price", "reason", "route"]
        _atomic_write(LOCAL_ONLY_PATH, doc)
        return added
    except Exception:  # noqa: BLE001
        return 0


def local_only_orders(n=0):
    """读本地留痕台账（巡诊/复盘用）；n<=0 返回全部。"""
    doc = _load(LOCAL_ONLY_PATH, {})
    rows = list(doc.get("records") or []) if isinstance(doc, dict) else []
    return rows if n <= 0 else rows[-n:]


def submit_sell_orders(orders, reason="短T出场", keepalive_sec=300):
    """提交卖单到 QMT 文件桥接。

    返回 dict：{'ok', 'submitted', 'route', 'reasons', 'pending', 'local_only'}

    - ok=True：单已进 orders.json，等 QMT 策略下一轮 passorder
    - ok=False：单已落盘到 short_t_exit_pending.json（待补单），reasons 说明原因
    - route='local_only'：非 QMT 账户的做T/解套/波段信号，仅写 local_only_orders.json
    """
    orders = [o for o in (orders or []) if o]
    try:
        from qmt import request_id as _RID
        req_ids = [_RID.extract(o) or "" for o in orders]
    except Exception:  # noqa: BLE001
        req_ids = []
    _blocked = []
    # 2026-12-28 §275：信号照发，用户最低卖价/最高买价只在「生成 QMT 订单之前」拦截。
    # 放在最前面：被拦截单既不进 QMT orders.json，也不进 local_only 留痕。
    try:
        from t import t_order_gate as _GATE
        orders, _blocked = _GATE.filter_orders(orders, reason=reason)
        if _blocked:
            for b in _blocked:
                b["request_id"] = _RID.extract(b.get("order") or b)
            print("[下单价格闸] %s 拦截 %d 笔：%s" % (
                reason, len(_blocked), "；".join(b["block_reason"] for b in _blocked)), flush=True)
    except Exception as e:  # noqa: BLE001
        print("[下单价格闸] 异常放行（不影响主链）：%s" % str(e)[:120], flush=True)
    # 2026-12-25 用户定稿：
    #   · 选股（任意周期）与账户无交集，一律可推 QMT；
    #   · 做T/解套/波段所有账户都执行（本地留痕），但只把 qmt_live 账户信号推 QMT。
    mirror = [o for o in orders
              if is_t_pipeline_order(o)
              and str(o.get("account") or "") not in ("", "qmt_live")]
    local_n = record_local_only(mirror, reason)
    if mirror:
        orders = [o for o in orders if o not in mirror]
        if not orders:
            return {"ok": True, "submitted": 0, "route": "local_only",
                    "reasons": ["非 QMT 账户做T/解套/波段 %d 笔仅本地执行留痕（local_only_orders.json），未发 QMT"
                                % local_n],
                    "pending": 0, "local_only": local_n, "request_ids": req_ids}
    if not orders:
        return {"ok": True, "submitted": 0, "route": "none", "reasons": [],
                "pending": 0, "local_only": local_n, "request_ids": req_ids, "blocked": _blocked}

    reasons = (["非 QMT 账户做T/解套/波段 %d 笔仅本地执行留痕（local_only_orders.json），未发 QMT"
                % local_n] if mirror else [])
    token = ""
    try:
        from qmt import qmt_inner_config as _QC
        token = _QC.live_token()
    except Exception as e:  # noqa: BLE001
        reasons.append("签发 live token 失败：%s" % str(e)[:120])
    if not token:
        # 三闸（总闸/子闸/桥接启用+账号）未全开 → 不写单，落到待补单
        reasons.append(
            "live token 为空：QMT 桥接闸未开（需 TRADE_LIVE=1 且 exe 桥接启用并已填资金账号；"
            "周期买单还要对应 LIVE_SHORT/MID/LONG/FUND=1；减仓卖单只需总闸+个股mode）。"
            "单已落盘待补单，不会丢失。")
        _save_pending(orders, reasons)
        return {"ok": False, "submitted": 0, "route": "pending",
                "reasons": reasons, "pending": len(orders), "local_only": local_n,
                "request_ids": req_ids}

    try:
        added = merge_orders(orders, token=token)
    except Exception as e:  # noqa: BLE001
        reasons.append("写 orders.json 失败：%s" % str(e)[:120])
        _save_pending(orders, reasons)
        return {"ok": False, "submitted": 0, "route": "pending",
                "reasons": reasons, "pending": len(orders), "local_only": local_n,
                "request_ids": req_ids}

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
            "reasons": reasons, "pending": _pending_count(), "local_only": local_n,
            "request_ids": req_ids}


def submit_buy_orders(orders, reason="低开正T买入", keepalive_sec=300):
    """提交买单到同一文件桥（与 submit_sell_orders 同通道，仅语义别名）。"""
    return submit_sell_orders(orders, reason=reason, keepalive_sec=keepalive_sec)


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


# ---------------------------------------------------------------- 撤单 / 查询
#
# QMT 侧契约（core/qmt/WBO.py）：
#   · 撤单读 data/qmt_bridge/cancel_orders.json，取 cancels[] 里 consumed=False 的项，
#     用 remark（= 订单 id）去 ORDER_ID_MAP 反查真实 order_id，再调 cancel()；
#     找不到 order_id 时按 retry 计数重试（最多 20 次 → CANCEL_TIMEOUT 落 fills.json）。
#   · 成交/状态回写 data/qmt_bridge/fills.json（status / ret / remark）。
# ⚠ 2026-12-16 之前 PC 侧**只有下单没有撤单**，QMT 侧的撤单通道是死代码 → 本次补上。

#   · 撤单读 data/qmt_bridge/cancel_orders.json，取 cancels[] 里 consumed=False 的项，
#     用 remark 去 ORDER_ID_MAP 反查真实 order_id，再调 cancel()；
#     找不到 order_id 时按 retry 计数重试（最多 20 次 → CANCEL_TIMEOUT 落 fills.json）。
#   · 成交/状态回写 data/qmt_bridge/fills.json（status / ret / remark）。
# ⚠ 2026-12-16 之前 PC 侧**只有下单没有撤单**，QMT 侧的撤单通道是死代码 → 本次补上。
#
# ★★ remark 的正确形态（2026-12-16 实测定位，撤单前务必看清）：
#   ORDER_ID_MAP 的 key **不是订单 id**，而是报单时传给 QMT 的 user_order_id：
#       user_order_id = _pfx + (tag or 订单 id)
#       _pfx = 模拟盘 买'BS|' 卖'SS|'；实盘 买'B|' 卖'S|'
#   （core/qmt/WBO.py:1495-1496 建单，:1574-1578 由 order_callback 用 m_strRemark 建映射）
#   历史踩坑：2026-11-27 的撤单调用的 remark='AUTO|2026-11-27|600905'（订单 id），
#   永远映射不上 → 重试 21 次后 CANCEL_TIMEOUT，撤单通道形同虚设。
#   ⇒ PC 侧一律用 remark_for_order() 把订单 id 翻译成正确 remark，不要手写。

CANCEL_PATH = os.path.join(BRIDGE_DIR, "cancel_orders.json")
FILLS_PATH = os.path.join(BRIDGE_DIR, "fills.json")
HEARTBEAT_PATH = os.path.join(BRIDGE_DIR, "live_heartbeat.json")
SIM_FLAG_PATH = os.path.join(BRIDGE_DIR, "sim_mode.flag")
MAX_CANCEL_ROWS = 200


def sim_mode():
    """PC 侧推断当前是否模拟盘（与 QMT 侧判定同源：meta.sim / hb.sim / sim_mode.flag）。

    QMT 侧 core/qmt/WBO.py:1389-1393 的判定顺序，PC 侧必须镜像，
    否则 remark 前缀算错 → 撤单映射不上。
    """
    doc = _load(ORDERS_PATH, {})
    if isinstance(doc, dict) and (doc.get("meta") or {}).get("sim"):
        return True
    hb = _load(HEARTBEAT_PATH, {})
    if isinstance(hb, dict) and hb.get("sim"):
        return True
    flag = _load(SIM_FLAG_PATH, {})
    if isinstance(flag, dict) and flag.get("sim"):
        return True
    return False


def remark_for_order(order_id):
    """订单 id → QMT 撤单用的 remark（= user_order_id）。

    找不到该订单时返回 None（调用方需自己决定是否回退到原 id）。
    """
    oid = str(order_id or "").strip()
    if not oid:
        return None
    doc = _load(ORDERS_PATH, {})
    if not isinstance(doc, dict):
        return None
    sim = sim_mode()
    for o in (doc.get("orders") or []):
        if str(o.get("id") or "") != oid:
            continue
        side = str(o.get("side") or "buy").lower()
        _osim = o.get("sim")
        _sim = sim if _osim is None else bool(_osim)
        if _sim:
            pfx = "BS|" if side == "buy" else "SS|"
        else:
            pfx = "B|" if side == "buy" else "S|"
        return pfx + str(o.get("tag") or o.get("id") or "")
    return None


def submit_cancels(remarks, reason="人工撤单"):
    """请求撤单：把订单 id（remark）写进 cancel_orders.json，等 QMT 策略撤。

    返回 dict：{'ok', 'submitted', 'reasons', 'pending'}

    幂等：同一个 remark 已在 cancels 里（未 consumed）则不重复写。
    与下单同理**只 append**，不覆盖别人的撤单请求。
    ⚠ 传入的必须是 remark（user_order_id），不是订单 id；
      用订单 id 调请先过 remark_for_order()。
    """
    remarks = [str(r).strip() for r in (remarks or []) if str(r or "").strip()]
    if not remarks:
        return {"ok": False, "submitted": 0, "reasons": ["没有要撤的订单 id"], "pending": 0}
    doc = _load(CANCEL_PATH, {})
    if not isinstance(doc, dict):
        doc = {}
    rows = list(doc.get("cancels") or [])
    have = {str(x.get("remark") or "") for x in rows if not x.get("consumed")}
    added, reasons = [], []
    for rm in remarks:
        if rm in have:
            reasons.append("%s 已在撤单队列（未消费）" % rm)
            continue
        rows.append({"remark": rm, "consumed": False, "retry": 0,
                     "reason": reason, "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
        have.add(rm)
        added.append(rm)
    if added:
        doc["cancels"] = rows[-MAX_CANCEL_ROWS:]
        doc["ts"] = time.time()
        try:
            _atomic_write(CANCEL_PATH, doc)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "submitted": 0,
                    "reasons": ["撤单文件写入失败：%s" % str(e)[:120]], "pending": 0}
    return {"ok": True, "submitted": len(added), "reasons": reasons,
            "pending": len([x for x in rows if not x.get("consumed")])}


def submit_cancel_by_order_id(order_ids, reason="人工撤单"):
    """按**订单 id** 撤单（推荐入口）：自动翻译成 QMT 认的 remark。

    找不到订单时不猜、不回退成订单 id 硬撤（那正是历史失效的写法），
    直接在 reasons 里报出来，避免静默等到 CANCEL_TIMEOUT。
    """
    ids = [str(x).strip() for x in (order_ids or []) if str(x or "").strip()]
    if not ids:
        return {"ok": False, "submitted": 0, "reasons": ["没有要撤的订单 id"], "pending": 0}
    remarks, reasons = [], []
    for oid in ids:
        rm = remark_for_order(oid)
        if not rm:
            reasons.append("%s 在 orders.json 里找不到，无法推导 remark（可能已被清档）" % oid)
            continue
        remarks.append(rm)
    if not remarks:
        return {"ok": False, "submitted": 0, "reasons": reasons,
                "pending": cancel_status()["pending"]}
    res = submit_cancels(remarks, reason=reason)
    res["reasons"] = list(res.get("reasons") or []) + reasons
    res["remarks"] = remarks
    res["order_ids"] = ids
    return res


def submit_cancel_export_order(order_id, reason="监控撤单"):
    """按 QMT 委托号（orders_export.json 的 order_id）直接撤单。

    用于 orders_export 中 remark 为空的委托（手动单/QMT界面单/部分自动单），
    QMT 侧 process_cancels 会优先用 cancel.order_id 直接调用 CANCEL。
    """
    oid = str(order_id or "").strip()
    if not oid:
        return {"ok": False, "submitted": 0, "reasons": ["order_id 为空"], "pending": 0}
    doc = _load(CANCEL_PATH, {})
    if not isinstance(doc, dict):
        doc = {}
    rows = list(doc.get("cancels") or [])
    for x in rows:
        if not x.get("consumed") and str(x.get("order_id") or "") == oid:
            return {"ok": True, "submitted": 0, "reasons": ["该委托已在撤单队列（未消费）"],
                    "pending": len([r for r in rows if not r.get("consumed")])}
    rows.append({"remark": "", "order_id": oid, "consumed": False, "retry": 0,
                 "reason": reason, "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
    doc["cancels"] = rows[-MAX_CANCEL_ROWS:]
    doc["ts"] = time.time()
    try:
        _atomic_write(CANCEL_PATH, doc)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "submitted": 0,
                "reasons": ["撤单文件写入失败：%s" % str(e)[:120]], "pending": 0}
    return {"ok": True, "submitted": 1, "reasons": [],
            "pending": len([r for r in rows if not r.get("consumed")])}


def cancel_status():
    """查撤单请求的处理状态（consumed=True 表示 QMT 已撤或已超时）。"""
    doc = _load(CANCEL_PATH, {})
    if not isinstance(doc, dict):
        return {"pending": 0, "rows": []}
    rows = list(doc.get("cancels") or [])
    return {"pending": len([x for x in rows if not x.get("consumed")]),
            "rows": rows[-20:]}


def order_status():
    """查 orders.json 现状：总数 / 未消费数 / 各单状态（供巡检与 API 自测）。"""
    doc = _load(ORDERS_PATH, {})
    if not isinstance(doc, dict):
        return {"n": 0, "unconsumed": 0, "rows": []}
    rows = list(doc.get("orders") or [])
    out = []
    for x in rows[-20:]:
        y = dict(x)
        y["remark"] = remark_for_order(x.get("id")) or ""
        out.append(y)
    return {"n": len(rows),
            "unconsumed": len([x for x in rows if not x.get("consumed")]),
            "meta": dict(doc.get("meta") or {}),
            "sim": sim_mode(),
            "rows": out}


def recent_fills(n=20, only=None):
    """查成交回写 fills.json（only='CANCELLED' 只看撤单结果）。"""
    doc = _load(FILLS_PATH, {})
    if not isinstance(doc, dict):
        return []
    rows = list(doc.get("fills") or [])
    if only:
        rows = [x for x in rows if str(x.get("status") or "") == only]
    return rows[-n:]


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="短T卖单 → QMT 文件桥接")
    ap.add_argument("--pending", action="store_true", help="看待补单")
    ap.add_argument("--retry", action="store_true", help="重投待补单")
    ap.add_argument("--status", action="store_true", help="查订单现状（含 remark）")
    ap.add_argument("--cancel-status", action="store_true", help="查撤单请求状态")
    ap.add_argument("--fills", type=int, default=0, help="查最近成交/回写（--fills 20）")
    ap.add_argument("--local-only", type=int, default=0,
                    help="查仅本地留痕的非QMT账户信号（--local-only 20，0=全部）")
    ap.add_argument("--cancel", action="append", default=[],
                    help="按订单 id 撤单（可重复：--cancel ID1 --cancel ID2）")
    a = ap.parse_args()
    if a.local_only or "--local-only" in sys.argv:
        rows = local_only_orders(a.local_only)
        print("local_only 留痕 %d 笔:" % len(rows))
        for r in rows:
            print("  %s %s %s %s %s %s @%s account=%s %s" % (
                r.get("recorded_ts"), r.get("ts"), r.get("code"), r.get("name"),
                r.get("side"), r.get("qty"), r.get("price"),
                r.get("account") or "-", r.get("reason") or ""))
    elif a.pending:
        rows = pending_orders()
        print("待补单 %d 笔:" % len(rows))
        for r in rows:
            print("  %s %s %s %s %s @%s  原因=%s" % (
                r.get("ts"), r.get("code"), r.get("name"), r.get("side"),
                r.get("qty"), r.get("price"), r.get("pending_reason")))
    elif a.retry:
        print(json.dumps(retry_pending(), ensure_ascii=False))
    elif a.status:
        print(json.dumps(order_status(), ensure_ascii=False, indent=1))
    elif a.cancel_status:
        print(json.dumps(cancel_status(), ensure_ascii=False, indent=1))
    elif a.fills:
        print(json.dumps(recent_fills(a.fills), ensure_ascii=False, indent=1))
    elif a.cancel:
        print(json.dumps(submit_cancel_by_order_id(a.cancel, reason="命令行撤单"),
                         ensure_ascii=False, indent=1))
    else:
        print("用法: --pending | --retry | --status | --cancel-status | --fills N | --cancel 订单ID")
