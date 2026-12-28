# -*- coding: utf-8 -*-
"""做T信号 → APK 通知推送（2026-12-28 §277）。

设计口径（用户 U50）：
  · **信号照发**：无论用户是否设了最低卖价/最高买价，策略信号一律生成并推 APK；
    价格条件只在真正写 QMT orders.json 之前由 `t/t_order_gate.py` 拦截。
  · **合规通道**：遵守 apk-pc-data-scope —— 不新增 APK 页面读 PC 缓存兜底，
    只走既有 `push.push_channel` → `AutoQuant/ui/relay_push.py` 中继箱 →
    APK `TradeNotifier(KIND_SIGNAL)` 通知卡片（与「持仓冲高回落提醒」同通道）。
  · **去重/节流**：同票同动作 cooldown 默认 600s，避免 2 分钟轮询刷屏；
    推送状态落 data/records/t_signal_push_state.json。

用法：
  python smalltools/t/t_signal_push.py --test      # 构造一条 588170 示例信号（force 推送）
  python smalltools/t/t_signal_push.py --collect   # 采集当前真实信号并推送
  python smalltools/t/t_signal_push.py --dry       # 只打印卡片不推送
"""
import argparse
import io
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

STATE = os.path.join(ROOT, "data", "records", "t_signal_push_state.json")
SHORT_T_PLAN = os.path.join(ROOT, "data", "_short_t_plan.json")
ETF_T_PLAN = os.path.join(ROOT, "data", "t_plans", "etf_t_plan.json")
COOLDOWN = int(os.environ.get("T_SIGNAL_PUSH_COOLDOWN", "600") or 600)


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


def _gate_note(row):
    g = row.get("user_gate") or {}
    parts = []
    if g.get("sell_blocked"):
        parts.append("卖价低于最低卖价 %.3f" % float(g["min_sell_price"] or 0))
    if g.get("buy_blocked"):
        parts.append("买价高于最高买价 %.3f" % float(g["max_buy_price"] or 0))
    if g.get("min_sell_price") or g.get("max_buy_price"):
        cond = "最低卖价 %s / 最高买价 %s" % (
            g.get("min_sell_price") or "—", g.get("max_buy_price") or "—")
        return "⚠ 下单前闸[%s]：%s（信号照发，QMT下单前拦截）" % (
            cond, "、".join(parts) if parts else "条件满足可成交")
    return ""


def format_card(row):
    """返回 (title, content, payload_item)；沿用用户偏好的通知卡片样式。"""
    c6 = str(row.get("code") or "")[-6:]
    name = row.get("name") or c6
    act = str(row.get("action") or "")
    ts = time.strftime("%m-%d %H:%M")
    px = float(row.get("price") or 0)
    qty = int(row.get("fwd_qty") or row.get("qty") or 0)
    lines = []
    if act == "ETF_FWD":
        buy = float(row.get("buy_limit") or 0)
        sell = float(row.get("sell_price") or 0)
        title = "%s 正T买入 - %s（%s）" % (ts, name, c6)
        lines.append("[ETF_FWD] 现价 %.3f → 低吸挂买 %.3f / 目标卖 %.3f" % (px, buy, sell))
        exp = ("%+.2f%%" % ((sell / buy - 1) * 100)) if (buy > 0 and sell > 0) else "—"
        lines.append("建议 %d 股 | 预期 %s | 2min斜率%+.2f%% | 1m量比%.2f" % (
            qty, exp, float(row.get("slope_2min_pct") or 0), float(row.get("vr_1m") or 1)))
    elif act in ("ETF_REV", "REVT", "SELL"):
        sell = float(row.get("sell_price") or 0)
        buy = float(row.get("buy_price") or 0)
        title = "%s 反T高抛 - %s（%s）" % (ts, name, c6)
        lines.append("[ETF_REV] 现价 %.3f → 高抛 %.3f / 低吸 %.3f" % (px, sell, buy))
        spread = ("%.2f%%" % ((sell - buy) / sell * 100)) if sell > 0 else "—"
        lines.append("建议 %d 股 | 差价 %s" % (qty, spread))
    else:
        title = "%s 做T信号 - %s（%s）" % (ts, name, c6)
        lines.append("[%s] 现价 %.3f" % (act or "SIGNAL", px))
        lines.append("建议 %d 股" % qty)
    why = str(row.get("why") or "").strip()
    if why:
        lines.append("依据：" + why[:110])
    gn = _gate_note(row)
    if gn:
        lines.append(gn)
    item = {
        "code": c6, "name": name, "action": act, "price": px, "qty": qty,
        "buy_limit": row.get("buy_limit"), "sell_price": row.get("sell_price"),
        "buy_price": row.get("buy_price"), "why": why[:140],
        "user_gate": row.get("user_gate") or {},
        "title": title, "content": "\n".join(lines),
    }
    return title, "\n".join(lines), item


def collect():
    """采集当前策略信号（不因用户价格条件过滤）。"""
    rows, seen = [], set()
    try:
        from t import etf_forward_t as FT
        for r in FT.live_plan_rows() or []:
            c6 = str(r.get("code") or "")[-6:]
            if c6 and c6 not in seen:
                seen.add(c6)
                rows.append(r)
    except Exception:  # noqa: BLE001
        pass
    for p in (SHORT_T_PLAN, ETF_T_PLAN):
        doc = _load(p, {}) or {}
        if str(doc.get("ts") or "")[:10] != time.strftime("%Y-%m-%d"):
            continue
        for r in (doc.get("rows") or []):
            c6 = str(r.get("code") or "")[-6:]
            if c6 in seen:
                continue
            if str(r.get("action") or "") in ("ETF_FWD", "ETF_REV", "REVT"):
                seen.add(c6)
                rows.append(r)
    return rows


def push_signals(rows=None, force=False, dry=False, cooldown=COOLDOWN, relay_only=True):
    """推送信号卡片到 APK；返回 {'pushed', 'skipped', 'cards'}。"""
    rows = collect() if rows is None else (rows or [])
    state = _load(STATE, {}) or {}
    last = state.setdefault("last", {})
    sent = state.setdefault("sent", [])
    now = time.time()
    cards, skipped = [], []
    for r in rows:
        c6 = str(r.get("code") or "")[-6:]
        if not c6:
            continue
        key = "%s|%s" % (c6, r.get("action") or "T")
        ts0 = float(last.get(key) or 0)
        if not force and cooldown > 0 and (now - ts0) < cooldown:
            skipped.append({"code": c6, "wait_sec": int(cooldown - (now - ts0))})
            continue
        title, content, item = format_card(r)
        cards.append((title, content, item))
        last[key] = now
    if not cards:
        state["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _dump(STATE, state)
        return {"pushed": 0, "skipped": skipped, "cards": []}
    if dry:
        for title, content, _ in cards:
            print("【DRY】" + title + "\n" + content)
        return {"pushed": 0, "skipped": skipped, "cards": [c[2] for c in cards]}
    try:
        from push import push_channel
        ok = push_channel.push(
            "做T信号 · %d 只" % len(cards),
            "\n\n".join(c[1] for c in cards),
            push_channel.load_notify_cfg(),
            kind="signal",
            payload={"list": [c[2] for c in cards], "source": "t_signal_push"},
            email_fallback=not relay_only,
            force=force,
        )
    except Exception as e:  # noqa: BLE001
        print("[做T信号推送] 失败: %s %s" % (type(e).__name__, str(e)[:120]))
        ok = False
    for _, _, item in cards:
        sent.append({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                     "code": item["code"], "action": item["action"],
                     "price": item["price"], "qty": item["qty"],
                     "gate": item["user_gate"], "ok": bool(ok)})
    state["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    state["sent"] = sent[-200:]
    _dump(STATE, state)
    if ok:
        print("[做T信号推送] 已推 %d 条到 APK：%s" % (
            len(cards), "、".join(c[2]["code"] + "/" + c[2]["action"] for c in cards)))
    return {"pushed": len(cards), "skipped": skipped, "ok": bool(ok),
            "cards": [c[2] for c in cards]}


def _demo_row():
    """构造一条 588170 示例（用于链路验证，不写 QMT 订单）。"""
    from t import stock_t_profile as STP
    p = STP.profile("588170") or {}
    return {"code": "588170", "name": "科创半导体ETF华夏", "action": "ETF_FWD",
            "price": 0.692, "buy_limit": 0.689, "sell_price": 0.712,
            "fwd_qty": 20000, "slope_2min_pct": 0.0, "vr_1m": 0.95,
            "why": "低开0.692<0.700 且2min斜率+0.00%不再下行→正T买20000/卖0.712",
            "user_gate": {"min_sell_price": p.get("min_sell_price"),
                          "max_buy_price": p.get("max_buy_price"),
                          "sell_blocked": bool(p.get("min_sell_price") and 0.712 < float(p["min_sell_price"])),
                          "buy_blocked": False}}


def main():
    ap = argparse.ArgumentParser(description="做T信号推送 APK（中继箱 signal 通道）")
    ap.add_argument("--collect", action="store_true", help="采集当前真实信号并推送")
    ap.add_argument("--test", action="store_true", help="推送一条 588170 示例信号")
    ap.add_argument("--dry", action="store_true", help="只打印卡片不推送")
    ap.add_argument("--cooldown", type=int, default=COOLDOWN)
    a = ap.parse_args()
    if a.test:
        res = push_signals([_demo_row()], force=True, dry=a.dry, cooldown=0)
    else:
        res = push_signals(force=False, dry=a.dry, cooldown=a.cooldown)
    print(json.dumps({k: v for k, v in res.items() if k != "cards"},
                     ensure_ascii=False, indent=1))
    for c in res.get("cards") or []:
        print("\n" + c["title"] + "\n" + c["content"])


if __name__ == "__main__":
    main()
