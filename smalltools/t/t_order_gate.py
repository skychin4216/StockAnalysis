# -*- coding: utf-8 -*-
"""QMT 下单前「用户价格条件」统一拦截闸（2026-12-28 §275）。

口径（用户确认）：
  · **信号照发**：无论用户设了最低卖价/最高买价，策略信号都照常生成并推送 APK；
  · **下单前拦截**：只有真正要写 QMT orders.json / 生成订单之前，才检查用户条件决定
    是否放行；被拦截的单记入 data/records/t_order_gate.json（不进 QMT、不进本地留痕）。

价格条件（存在 data/t_stock_profiles.json，单一事实源 stock_t_profile.DEFAULTS）：
  · min_sell_price  ：最低卖出价，卖单 price < 此值 → 拦截
  · max_buy_price   ：最高买入价，买单 price > 此值 → 拦截
  · buyback_target_price / fwd_buy_below 只影响策略建议，不作为下单硬闸
    （fwd_buy_below 是「低开多少触发正T」的策略条件，非成交价上限）。
"""
import io
import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in __import__("sys").path:
        __import__("sys").path.insert(0, _p)

GATE_LOG = os.path.join(ROOT, "data", "records", "t_order_gate.json")
MAX_KEEP = 500


def _load(p, default=None):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _dump(p, obj):
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with io.open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def check(order, profile=None):
    """返回 (allow: bool, reason: str, gate: dict)。"""
    o = order or {}
    side = str(o.get("side") or o.get("action") or "").lower()
    raw_code = str(o.get("code") or o.get("qmt_code") or "").strip()
    c6 = raw_code.split(".")[0].split("_")[0][-6:]  # QMT 单 code 形如 588170.SH
    try:
        px = float(o.get("price") or 0)
    except (TypeError, ValueError):
        px = 0.0
    if profile is None:
        try:
            from t import stock_t_profile as STP
            profile = STP.profile(c6) if c6 else {}
        except Exception:  # noqa: BLE001
            profile = {}
    profile = profile or {}
    gate = {"code": c6, "side": side, "price": px,
            "min_sell_price": profile.get("min_sell_price"),
            "max_buy_price": profile.get("max_buy_price")}
    is_sell = ("sell" in side) or ("rts" in side) or ("反T" in str(o.get("reason") or ""))
    is_buy = ("buy" in side) or ("tbuy" in side) or ("正T" in str(o.get("reason") or ""))
    if is_sell and px > 0 and gate["min_sell_price"]:
        try:
            floor = float(gate["min_sell_price"])
        except (TypeError, ValueError):
            floor = 0.0
        if floor > 0 and px < floor:
            return False, ("卖价 %.3f < 用户最低卖价 %.3f → 下单前拦截（策略信号已发出）"
                           % (px, floor)), gate
    if is_buy and px > 0 and gate["max_buy_price"]:
        try:
            cap = float(gate["max_buy_price"])
        except (TypeError, ValueError):
            cap = 0.0
        if cap > 0 and px > cap:
            return False, ("买价 %.3f > 用户最高买价 %.3f → 下单前拦截（策略信号已发出）"
                           % (px, cap)), gate
    return True, "", gate


def filter_orders(orders, reason="", log=True):
    """把订单拆成 (allowed, blocked)；blocked 落盘留痕供复盘。"""
    allowed, blocked = [], []
    for o in (orders or []):
        ok, why, gate = check(o)
        if ok:
            allowed.append(o)
        else:
            blocked.append({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "reason": reason, "block_reason": why,
                            "gate": gate, "order": {k: o.get(k) for k in (
                                "id", "code", "qmt_code", "side", "qty", "price", "remark") if k in o}})
    if blocked and log:
        doc = _load(GATE_LOG, {}) or {}
        rows = list(doc.get("records") or [])
        rows.extend(blocked)
        doc.update(updated=time.strftime("%Y-%m-%d %H:%M:%S"), records=rows[-MAX_KEEP:])
        _dump(GATE_LOG, doc)
    return allowed, blocked


def gate_line(c6):
    """一行中文条件摘要（供操作参数窗/信号卡片展示）。"""
    try:
        from t import stock_t_profile as STP
        p = STP.profile(c6) or {}
    except Exception:  # noqa: BLE001
        p = {}
    parts = []
    if p.get("min_sell_price"):
        parts.append("最低卖价 %.3f" % float(p["min_sell_price"]))
    if p.get("max_buy_price"):
        parts.append("最高买价 %.3f" % float(p["max_buy_price"]))
    return " ｜ ".join(parts) if parts else "未设价格闸（模型价直接下单）"
