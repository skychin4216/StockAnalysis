# -*- coding: utf-8 -*-
"""持仓管理 + 做T 通用体检入口（只读，不写生产账户/不下单）。"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT, os.path.join(ROOT, ".codebuddy", "skills", "pre-position-analysis", "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def run(code, bar_min=3):
    from t import t_auto_params as AP
    from t import intraday_ref as IR
    from t import combo_t_engine as CE
    from t import holding_plan_stats as HPS
    from t import t_sector_gate as SG
    from qmt import inflight_exposure as IE
    from qmt import manual_takeover as MT
    from market import market_env as ME
    from kline import kline_store as KS

    c6 = str(code or "")[-6:]
    snaps = ((KS.load_store_for([AP._full(c6)], bars=400) or {}).get(AP._full(c6)) or {}).get("snaps") or []
    idx = ((KS.load_store_for(["sh000001"], bars=400) or {}).get("sh000001") or {}).get("snaps") or []
    auto = AP.effective(c6)
    return {
        "code": c6, "as_of": auto.get("as_of"), "calc_mode": auto.get("calc_mode"),
        "window_hm": auto.get("window_hm"), "bar_min": auto.get("bar_min") or bar_min,
        "market_state3": ME.state3(idx).get("label"),
        "sector_gate": SG.gate(c6),
        "daily_bars": len(snaps),
        "holding_3m_ref": IR.holding_ref(c6, bar_min=bar_min),
        "t_auto_params": auto.get("active"),
        "t_auto_basis": auto.get("basis"),
        "combo_eval": CE.evaluate(c6),
        "holding_plan": {k: (HPS.compute(c6).get("plan") or {}).get(k)
                         for k in ("base_ratio", "t_enabled", "t_qty", "t_note", "t_cutoff")},
        "inflight": (IE.snapshot([c6]) or {}).get(c6) or {},
        "manual_takeover_active": MT.active(c6),
    }


def main():
    ap = argparse.ArgumentParser(description="持仓管理+做T 通用只读体检")
    ap.add_argument("--code", default="588170")
    ap.add_argument("--bar-min", type=int, default=3)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = run(a.code, a.bar_min)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return
    print("=== 持仓管理 + 做T 体检 %s（as_of=%s / %s）===" % (
        res["code"], res["as_of"], res["calc_mode"]))
    print("大盘三态 %s ｜ 板块 %s=%s allow_buy=%s allow_sell=%s" % (
        res["market_state3"], res["sector_gate"].get("sector"),
        res["sector_gate"].get("trend"), res["sector_gate"].get("allow_buy"),
        res["sector_gate"].get("allow_sell")))
    print(res["holding_3m_ref"]["text"])
    print("做T参数：", res["t_auto_basis"])
    print("组合条件：", res["combo_eval"])
    print("在途敞口：", res["inflight"])
    print("人工接管抑制：", res["manual_takeover_active"])


if __name__ == "__main__":
    main()
