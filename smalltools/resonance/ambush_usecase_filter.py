# -*- coding: utf-8 -*-
"""备选池埋伏结果注入短/中/长线选股（2026-12-31 五年 A/B 实证落地）。

实证（bt/ambush_filter_usecase_bt.py，2022~2026）：
  · 中线硬过滤：收盘胜率 44.8%→51.0%、均 +1.14%→+2.84%、PF 1.26→1.74；
  · 长线硬过滤：收盘胜率 42.4%→50.6%、均 +0.76%→+3.38%、PF 1.19→1.91；
  · 短线硬过滤略差（PF 1.28→1.23），软优先略优（PF 1.28→1.31）。
故：中线/长线用共振伏击命中做交集硬过滤（交集为空则保留基线避免空仓），
短线只做软优先排序；候选不再设额外日限，最终订单笔数由 auto_orders 下单 pipeline
和 auto_orders_config.json::daily_max_orders 控制。

开关：AMBUSH_USECASE_FILTER=off 或 auto_orders_config.json::ambush_usecase_filter=false 关闭。
"""
from __future__ import annotations

import json
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

AMBUSH = os.path.join(ROOT, "data", "picks", "resonance_ambush.json")
CFG = os.path.join(ROOT, "data", "qmt_bridge", "auto_orders_config.json")
def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def config():
    return _load(CFG, {}) or {}


def ambush_codes(days=2):
    """PC 备选池埋伏近 days 个交易日的命中裸码集合。"""
    doc = _load(AMBUSH, {}) or {}
    out = set()
    for g in (doc.get("groups") or [])[:max(1, days)]:
        for h in (g.get("hits") or []):
            c6 = str(h.get("code") or "")[-6:]
            if len(c6) == 6:
                out.add(c6)
    return out


def input_source():
    """四周期输入源：chain（原选股链，默认）| ambush（一键切换为备选池埋伏命中，含ETF）。"""
    cfg = config()
    env = str(os.environ.get("USECASE_INPUT_SOURCE", "")).strip().lower()
    return env if env in ("chain", "ambush") else str(cfg.get("usecase_input_source") or "chain").lower()


def switch_to_ambush(groups, cap=None):
    """把四周期输入完全切到备选池埋伏命中（ETF 也跑埋伏→基金，其余按周期分）。"""
    hits = ambush_codes(days=2)
    if not hits:
        return groups, "备选池埋伏无命中→保留原链"
    out = dict(groups)
    for period in ("短线", "中线", "长线", "基金"):
        rows = list(groups.get(period) or [])
        def _c6(x):
            return str(x.get("secid") or x.get("code") or "")[-6:]
        matched = []
        for x in rows:
            c6 = _c6(x)
            if c6 not in hits:
                continue
            is_etf = c6.startswith(("5", "15"))
            if (period == "基金") == is_etf:
                matched.append(dict(x, ambush_hit=True))
        out[period] = matched
    return out, "四周期输入源=共振伏击(含ETF)：%s" % ", ".join(
        "%s %d" % (p, len(out.get(p) or [])) for p in ("短线", "中线", "长线", "基金"))


def apply(groups, cap=None):
    """对 publish_candidates 的 groups（短线/中线/长线/基金）应用备选池埋伏过滤。"""
    cfg = config()
    if str(os.environ.get("AMBUSH_USECASE_FILTER", "")).lower() in ("off", "0", "false") \
            or str(cfg.get("ambush_usecase_filter", "on")).lower() in ("off", "0", "false"):
        return groups, None
    if input_source() == "ambush":
        return switch_to_ambush(groups, cap)
    hits = ambush_codes(days=2)
    if not hits:
        return groups, None
    # 交集本身已完成收窄；最终下单笔数由 auto_orders.py::configured_daily_max_orders() 与下单 pipeline 控制。
    out, notes = dict(groups), []
    for period in ("短线", "中线", "长线"):
        rows = list(groups.get(period) or [])
        if not rows:
            continue
        def _c6(x):
            return str(x.get("secid") or x.get("code") or "")[-6:]
        hit_rows = [dict(x, ambush_hit=True) for x in rows if _c6(x) in hits]
        rest = [x for x in rows if _c6(x) not in hits]
        if period in ("中线", "长线"):
            if hit_rows:
                out[period] = hit_rows
                notes.append("%s共振伏击交集 %d→%d 只" % (period, len(rows), len(hit_rows)))
            else:
                notes.append("%s伏击无命中→保留基线%d只" % (period, len(rows)))
        else:
            out[period] = (hit_rows + rest)[:len(rows)]
            if hit_rows:
                notes.append("短线伏击优先 %d 只" % len(hit_rows))
    return out, ("；".join(notes) if notes else None)


if __name__ == "__main__":
    print("hits", len(ambush_codes()))
