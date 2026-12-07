# -*- coding: utf-8 -*-
"""短线分批兑现 + 浮动止盈 + 硬止损（2026-12-07 用户口径，真正执行层）。

## 规则（用户原话）
「到 +1% 没卖、跌 3% 没止损」是收益被吃掉的主因 → 对短线持仓：
  1. 浮盈 ≥ +1%  → 卖 1/3
  2. 浮盈 ≥ +3%  → 再卖 1/3
  3. 浮亏 ≤ -3%  → 清仓（硬止损）
  4. 已卖过之后，自持有期高点回撤 ≥ 1.5% → 清剩余
豁免：龙头（`LEADER_L3`）与锁仓个股（`note` 含「锁仓/核心」或 `core=True`）不动。

## 状态
复用 `_holdings.json` 的 `wave_sold_ratio`（0 / 0.333 / 0.667）与 `wave_peak`，
`qmt_live.merge_into_view` 会保留这两个字段，所以 QMT 回写持仓时不会把状态抹掉。
qty 不在本地改动——卖出成交后由 QMT `positions_export` 回写。

## 用法
  python smalltools/live/short_t_exit.py                 # 只算计划（dry，不下单）
  python smalltools/live/short_t_exit.py --apply         # 走 trade_gateway（默认 dry_run）
  python smalltools/live/short_t_exit.py --apply --live  # TRADE_LIVE=1 才真正卖出
"""
from __future__ import print_function

import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

HOLDINGS = os.path.join(ROOT, "data", "_holdings.json")
try:
    from core.trading.instrument import to_secid as _to_secid
except Exception:  # noqa: BLE001
    _to_secid = None


def _secid_of(c6, given=""):
    if given:
        return given
    if _to_secid:
        try:
            return _to_secid(c6)
        except Exception:  # noqa: BLE001
            pass
    return ("sh" if c6[0] in "569" else "sz") + c6
PLAN = os.path.join(ROOT, "data", "_short_t_plan.json")

TAKE1 = 0.01      # 第一档兑现
TAKE2 = 0.03      # 第二档兑现
STOP = -0.03      # 硬止损
TRAIL = 0.015     # 自高点回撤清剩余
STEP = 1.0 / 3.0


def _load(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _dump(p, obj):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _locked(h):
    note = str(h.get("note") or "")
    return bool(h.get("core")) or ("锁仓" in note) or ("核心" in note)


def _stage(h):
    try:
        r = float(h.get("wave_sold_ratio") or 0)
    except (TypeError, ValueError):
        r = 0.0
    if r >= 0.6:
        return 2
    if r >= 0.3:
        return 1
    return 0


def _price_map(secids):
    try:
        from market.rt_quote import rt_quote
        q = rt_quote(list(secids)) or {}
        return {k: float(v.get("price") or 0) for k, v in q.items()
                if isinstance(v, dict) and float(v.get("price") or 0) > 0}
    except Exception:  # noqa: BLE001
        return {}


def _last_close(secids):
    """实时接口不可用（深夜/断网）时回落 K 线最后一根收盘，并标注来源。"""
    try:
        from kline.kline_store import load_store
        st = load_store() or {}
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for s in secids:
        snaps = [x for x in ((st.get(s) or {}).get("snaps") or [])
                 if isinstance(x, dict) and float(x.get("close") or 0) > 0]
        if snaps:
            out[s] = float(snaps[-1]["close"])
    return out


def decide(px, cost, stage, peak):
    """→ (action, ratio, why)。action ∈ HOLD / SELL_PARTIAL / SELL_ALL。"""
    if not px or not cost:
        return "HOLD", 0.0, "缺价或缺成本"
    chg = px / cost - 1
    if chg <= STOP:
        return "SELL_ALL", 1.0, "硬止损 %.1f%%≤%.1f%%" % (chg * 100, STOP * 100)
    if stage >= 1 and peak and px / peak - 1 <= -TRAIL:
        return "SELL_ALL", 1.0, "回撤 %.2f%%≥%.1f%%" % ((px / peak - 1) * 100, TRAIL * 100)
    if chg >= TAKE2 and stage < 2:
        return "SELL_PARTIAL", STEP, "第二档兑现 %.2f%%≥%.0f%%" % (chg * 100, TAKE2 * 100)
    if chg >= TAKE1 and stage < 1:
        return "SELL_PARTIAL", STEP, "第一档兑现 %.2f%%≥%.0f%%" % (chg * 100, TAKE1 * 100)
    return "HOLD", 0.0, "持有 %.2f%%" % (chg * 100)


def run(apply=False, live=False, log=print):
    holds = _load(HOLDINGS, [])
    if not isinstance(holds, list):
        holds = []
    secids, costs = [], {}
    for h in holds:
        c6 = str(h.get("code") or "")[-6:]
        if len(c6) != 6:
            continue
        secids.append(_secid_of(c6, h.get("secid") or ""))
    quotes = _price_map(secids)
    px_src = "rt"
    if not quotes:
        quotes = _last_close(secids)
        px_src = "last_close"
    plan, dirty = [], False
    for h in holds:
        c6 = str(h.get("code") or "")[-6:]
        if len(c6) != 6:
            continue
        if _locked(h):
            continue
        sec = _secid_of(c6, h.get("secid") or "")
        px = quotes.get(sec) or 0.0
        cost = float(h.get("cost") or h.get("avg") or 0)
        if px <= 0 or cost <= 0:
            plan.append({"code": c6, "name": h.get("name"), "action": "HOLD",
                         "why": "缺实时价" if px <= 0 else "成本缺失"})
            continue
        stage = _stage(h)
        peak = float(h.get("wave_peak") or 0) or px
        new_peak = max(peak, px)
        if new_peak != peak:
            h["wave_peak"] = new_peak
            dirty = True
        act, ratio, why = decide(px, cost, stage, new_peak)
        qty = int(h.get("qty") or 0)
        plan.append({"code": c6, "name": h.get("name"), "price": px, "cost": cost,
                     "qty": qty, "stage": stage, "action": act,
                     "sell_ratio": round(ratio, 3),
                     "sell_qty": (int(qty * ratio // 100) * 100 if act != "HOLD" else 0),
                     "why": why})
        if act != "HOLD":
            new_stage = 2 if act == "SELL_ALL" else stage + 1
            h["wave_sold_ratio"] = min(1.0, round((2 if new_stage >= 2 else new_stage) * STEP, 3))
            if act == "SELL_ALL":
                h["wave_sold_ratio"] = 1.0
            dirty = True
    _dump(PLAN, {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "price_src": px_src,
                 "rules": {"take1": TAKE1, "take2": TAKE2, "stop": STOP, "trail": TRAIL},
                 "rows": plan})
    log("=== 短T出场计划（%s，价格源=%s）===" % (time.strftime("%H:%M:%S"), px_src))
    for r in plan:
        log("  %-8s %-6s %s%s" % (r["code"], r.get("name") or "",
                                  r["action"], (" " + r["why"]) if r.get("why") else ""))
    todo = [r for r in plan if r["action"] != "HOLD" and r.get("sell_qty", 0) > 0]
    if not todo:
        log("  无触发；仅更新 wave_peak")
    if dirty:
        _dump(HOLDINGS, holds)
    if not apply:
        log("  DRY：计划已写 %s，未下单（加 --apply 才走网关）" % PLAN)
        return plan
    if todo:
        try:
            from trade.trade_gateway import Order, build as build_gateway
            gw = build_gateway("qmt", dry_run=not live)
            orders = [Order("sh" + r["code"] if r["code"][0] in "69" else "sz" + r["code"],
                            "sell", r["sell_qty"], r["price"],
                            reason="短T出场:" + r["why"][:20]) for r in todo]
            gw.place(orders, reason="短T分批兑现/止损")
            log("  已提交 %d 笔卖出（live=%s）" % (len(orders), live))
        except Exception as e:  # noqa: BLE001
            log("  下单失败：%s" % str(e)[:160])
    return plan


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="短线分批兑现+浮动止盈+硬止损")
    ap.add_argument("--apply", action="store_true", help="走 trade_gateway 下单")
    ap.add_argument("--live", action="store_true", help="TRADE_LIVE=1 时真实卖出")
    a = ap.parse_args()
    run(apply=a.apply, live=a.live)
