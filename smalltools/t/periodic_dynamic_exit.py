# -*- coding: utf-8 -*-
"""高息中长线 / ETF 基金动态离场（2026-12-31）。

一年回测（`bt/dividend_etf_dynamic_exit_bt.py`）显示：静态持有 20/60 日在 2026 弱势里
长线 −3.11%/PF0.57、基金 −2.73%/PF0.42；入场后首次「MACD 红→绿 或 OBV/BB 自上向下穿均线」
即离场可把亏损收窄至 −0.57%/PF0.75、−0.82%/PF0.65。本模块把该规则接入持仓信号：
只出提醒/信号（不发 QMT 真单），由 holdings_flow_daemon 推送。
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

from signals import indicator_gate as IG  # noqa: E402

OUT = os.path.join(ROOT, "data", "records", "periodic_dynamic_exit.json")


def _c6(raw):
    return "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]


def _snaps(c6):
    try:
        from kline import kline_store as KS
        full = ("sh" if c6[0] in "569" else ("bj" if c6[0] in "48" else "sz")) + c6
        st = KS.load_store_for([full], bars=120) or {}
        return next(iter(st.values())).get("snaps") or []
    except Exception:  # noqa: BLE001
        return []


def evaluate(c6):
    sn = _snaps(c6)
    if len(sn) < 60:
        return None
    g = IG.evaluate(sn)
    ob = g.get("obv_bb") or {}
    mc = g.get("macd") or {}
    why = []
    if mc.get("just_green"):
        why.append("MACD %s" % mc.get("label"))
    if ob.get("obv_cross_down_ago"):
        why.append("OBV 下穿均%d日" % ob["obv_cross_down_ago"])
    if ob.get("bb_cross_down_ago"):
        why.append("BB 下穿中轨%d日" % ob["bb_cross_down_ago"])
    if not why:
        return None
    return {"code": c6, "action": "PERIODIC_EXIT", "why": "；".join(why),
            "macd": mc.get("label"), "obv_bb": ob.get("label"),
            "ts": time.strftime("%Y-%m-%d %H:%M:%S")}


def collect():
    """扫描持仓中属于高息池 / ETF 池的周期票，返回动态离场信号。"""
    from resonance import multi_source_usecase as MSU
    pools = {p: {MSU._c6(it["code"]) for it in MSU.collect(p)}
             for p in ("中线", "长线", "基金")}
    periodic = pools["中线"] | pools["长线"] | pools["基金"]
    try:
        from qmt import qmt_live as QL
        holds = [_c6(h.get("code")) for h in (QL.load() or [])]
    except Exception:  # noqa: BLE001
        holds = []
    try:
        holds += [_c6(h.get("code")) for h in (json.load(open(os.path.join(ROOT, "data", "holdings.json"),
                                                              encoding="utf-8")) or [])]
    except Exception:  # noqa: BLE001
        pass
    out = []
    for c6 in sorted(set(holds) & periodic):
        r = evaluate(c6)
        if r:
            out.append(r)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "signals": out},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return out


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=1))
