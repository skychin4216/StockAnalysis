# -*- coding: utf-8 -*-
"""人工大额减仓意图记录与保守护栏（2026-12-30 用户口径）。

用户口径：ETF/股票总持仓基准仍按既有统计（如底仓60%、做T 40000股），
但因下跌**暂时主动减仓、找机会低位再买回**，不应把减仓误当作「目标仓位永久调低」，
更不应由自动算法立刻买回。

设计：
  · 从 orders_export.json 识别当日无策略标记的人工大额净卖出（≥原持仓 20%）；
  · 落 data/records/manual_intent.json，mode=temporary_defensive / auto_rebuy=False；
  · t_order_gate.check 对同票自动买单拦截，直到用户显式解除或满足「大盘三类买点 + 板块转非下行」
    且手工确认；基准持仓参数不变；
  · 算法不猜用户用意：用户若想长期调仓/永久降底仓，须在「持仓管理」保存新底仓比例，
    若想允许自动低吸买回，须显式清除本意图（--clear 或面板按钮）。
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

PATH = os.path.join(ROOT, "data", "records", "manual_intent.json")
EXPORT = os.path.join(ROOT, "data", "qmt_bridge", "orders_export.json")
THRESHOLD_PCT = 20.0        # 当日人工净卖 ≥ 原持仓 20% 视为「暂时防守减仓」


def _c6(raw):
    d = "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]
    return d if len(d) == 6 else ""


def _load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save(doc):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)


def _today_sells(c6, export=None):
    try:
        doc = export if isinstance(export, dict) else json.load(open(EXPORT, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return 0, 0
    from qmt import qmt_order_monitor as QM
    sell, buy = 0, 0
    for r in (doc.get("orders") or []):
        if not isinstance(r, dict) or _c6(r.get("code")) != c6:
            continue
        if QM._is_strategy_order(r):
            continue
        side = str(r.get("side") or "").lower()
        tr = int(r.get("traded") or 0)
        if side == "sell":
            sell += tr
        elif side == "buy":
            buy += tr
    return sell, buy


def detect(c6, hold_now=None, export=None, pct=THRESHOLD_PCT, date=None):
    """检测并登记当日人工暂时防守减仓，返回意图 dict 或 None。"""
    from qmt import qmt_live as QL
    c6 = _c6(c6)
    if not c6:
        return None
    date = date or time.strftime("%Y-%m-%d")
    sell, buy = _today_sells(c6, export)
    net = sell - buy
    if hold_now is None:
        hold_now = sum(int(p.get("qty") or 0) for p in (QL.load() or [])
                       if _c6(p.get("code")) == c6)
    prior = hold_now + net
    if prior <= 0 or net <= 0 or (net / prior * 100.0) < pct:
        return None
    doc = _load()
    rec = {"code": c6, "date": date, "mode": "temporary_defensive",
           "net_sell": net, "sell_filled": sell, "buy_filled": buy,
           "prior_hold": prior, "hold_now": hold_now,
           "pct_of_prior": round(net / prior * 100.0, 1),
           "base_plan_ref": "holding_plan_stats（总持仓基准未改）",
           "auto_rebuy": False,
           "note": "下跌中人工暂时减仓，自动算法不买回；待低位/趋势确认或显式解除后再低吸",
           "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    pos = doc.setdefault("positions", {})
    old = pos.get(c6) or {}
    if old.get("date") == date and old.get("mode") == rec["mode"]:
        rec["cleared"] = old.get("cleared", False)
    pos[c6] = rec
    doc["updated"] = rec["updated"]
    _save(doc)
    return rec


def active(c6, today=None):
    today = today or time.strftime("%Y-%m-%d")
    rec = (_load().get("positions") or {}).get(_c6(c6)) or {}
    if not rec or rec.get("cleared") or rec.get("placed"):
        return None
    d = str(rec.get("date") or "")
    if rec.get("mode") == "overnight_reverse_t":
        # 隔日反T：今日高抛 → 次日（允许跨日 3 天内）低点买回，不追高
        try:
            import datetime as _dt
            delta = (_dt.date.fromisoformat(today) - _dt.date.fromisoformat(d)).days
            if 0 <= delta <= 3:
                return rec
        except Exception:  # noqa: BLE001
            if d == today:
                return rec
        return None
    if d == today and rec.get("mode") == "temporary_defensive":
        return rec
    return None


def set_intent(c6, mode, buyback_price=None, qty=None, note="", date=None, source="user_ui"):
    """用户显式设置持仓意图：temporary_defensive（暂不买回）或 overnight_reverse_t（隔日反T待低点接回）。"""
    c6 = _c6(c6)
    if mode not in ("temporary_defensive", "overnight_reverse_t"):
        return None
    doc = _load()
    pos = doc.setdefault("positions", {})
    rec = dict(pos.get(c6) or {})
    rec.update({"code": c6, "date": date or time.strftime("%Y-%m-%d"),
                "mode": mode, "auto_rebuy": (mode == "overnight_reverse_t"),
                "buyback_price": float(buyback_price or 0) or None,
                "buyback_qty": int(qty or 0) or None,
                "note": note or ("隔日反T：待更低价接回，不追高" if mode == "overnight_reverse_t"
                                 else "暂时防守减仓，暂不买回"),
                "source": source, "cleared": False,
                "updated": time.strftime("%Y-%m-%d %H:%M:%S")})
    pos[c6] = rec
    doc["updated"] = rec["updated"]
    _save(doc)
    return rec


def clear(c6, reason="用户显式解除暂时防守减仓意图"):
    c6 = _c6(c6)
    doc = _load()
    rec = (doc.get("positions") or {}).get(c6)
    if rec:
        rec["cleared"] = True
        rec["cleared_reason"] = reason
        rec["cleared_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _save(doc)
    return rec


def status_line(c6):
    r = active(c6)
    if not r:
        return ""
    if r.get("mode") == "overnight_reverse_t":
        return ("🔁 隔日反T：已卖 %d 股（原持仓 %.1f%%），买回触发价 ≤ %.3f%s，"
                "未触发不追高、总持仓基准不变"
                % (r.get("net_sell") or 0, float(r.get("pct_of_prior") or 0),
                   float(r.get("buyback_price") or 0),
                   (" / %d股" % r["buyback_qty"]) if r.get("buyback_qty") else ""))
    return ("🛡 人工暂时防守减仓：今日净卖 %d 股（原持仓 %d 的 %.1f%%），总持仓基准仍按统计，"
            "自动算法暂不买回；待低位/趋势确认或显式解除后再低吸"
            % (r["net_sell"], r["prior_hold"], r["pct_of_prior"]))


def main():
    import argparse
    ap = argparse.ArgumentParser(description="人工减仓意图识别")
    ap.add_argument("--code", default="588170")
    ap.add_argument("--clear", action="store_true")
    ap.add_argument("--detect", action="store_true")
    a = ap.parse_args()
    if a.clear:
        print(json.dumps(clear(a.code), ensure_ascii=False, indent=1))
    elif a.detect:
        print(json.dumps(detect(a.code), ensure_ascii=False, indent=1))
    else:
        print(status_line(a.code) or "无生效的人工减仓意图")


if __name__ == "__main__":
    main()
