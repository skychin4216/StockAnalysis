# -*- coding: utf-8 -*-
"""分板块基本面质量筛选：高息红利/主板价值 vs 科创/创业双创（2026-12-31）。

修正「统一 PE≤50 会错杀优秀双创」的问题：
  · DIVIDEND_VALUE 主板/价值红利：净利润>0、PE 0<PE≤50、ROE>0、净利同比>−10%、营收同比>−15%；
  · GROWTH_STAR   科创板 688/689：净利润>0（不亏损）、PE≤150（研发 capitalise 与高成长容忍）、
                  营收同比>0 或 净利同比>0，ROE 不强制 >0（允许研发投入期低 ROE）；
  · GROWTH_GEM    创业板 300/301：净利润>0、PE≤80、营收同比>−5% 且 净利同比>−10%；
  · 其他主板成长按 DIVIDEND_VALUE 宽松档（PE≤60）。
本地无全市场个股 PE 快照（fund_cap.json 仅 11 只），有市值时算 PE≈市值/(净利×4/3)，
无市值时不因缺 PE 一刀切，改用盈利+ROE+增速分板块判定；ST/退市走 is_tradeable。
"""
from __future__ import annotations

import glob
import json
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

LIMITS = {"DIVIDEND_VALUE": 50.0, "MAIN_GROWTH": 60.0, "GROWTH_GEM": 80.0, "GROWTH_STAR": 150.0}


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def board_of(c6):
    c6 = str(c6 or "")[-6:]
    if c6.startswith(("688", "689")):
        return "GROWTH_STAR"
    if c6.startswith(("300", "301")):
        return "GROWTH_GEM"
    return "DIVIDEND_VALUE"


def judge(full_code, perf=None, profit=None, cap=None):
    c6 = str(full_code or "")[-6:]
    board = board_of(c6)
    if perf is None:
        files = sorted(glob.glob(os.path.join(ROOT, "data", "_em_perf_*.json")))
        perf = ((_load(files[-1], {}) or {}).get("perf", {}) if files else {}).get(c6) or {}
    if profit is None:
        profit = (_load(os.path.join(ROOT, "data", "fund_profit.json"), {}) or {}).get(full_code)
    if cap is None:
        cap = (_load(os.path.join(ROOT, "data", "fund_cap.json"), {}) or {}).get(full_code)
    p = dict(perf or {})
    roe, sj, ys = float(p.get("roe") or 0), float(p.get("sjltz") or 0), float(p.get("ystz") or 0)
    prof = None if profit is None else float(profit)
    pe = None
    if cap and prof and prof > 0:
        pe = round(float(cap) / (prof * 4.0 / 3.0), 1)
    pe_lim = LIMITS[board]
    pe_ok = (pe is None) or (0 < pe <= pe_lim)
    no_loss = (prof is not None and prof > 0)
    if board == "GROWTH_STAR":
        ok = no_loss and pe_ok and (ys > 0 or sj > 0)
        why = "科创：不亏损%s / PE≤%s%s / 营收或净利正增" % (
            ("(净利%.1f亿)" % prof) if no_loss else "(无净利数据)",
            int(pe_lim), ("(%.1f)" % pe) if pe else "(无PE)")
    elif board == "GROWTH_GEM":
        ok = no_loss and pe_ok and ys > -5 and sj > -10
        why = "创业：不亏损 / PE≤%d%s / 营收%+.1f%% 净利%+.1f%%" % (
            int(pe_lim), ("(%.1f)" % pe) if pe else "", ys, sj)
    else:
        ok = no_loss and pe_ok and roe > 0 and sj > -10 and ys > -15
        why = "主板价值/红利：不亏损 / PE≤%d%s / ROE%.1f%% 净利%+.1f%%" % (
            int(pe_lim), ("(%.1f)" % pe) if pe else "", roe, sj)
    return {"ok": bool(ok), "board": board, "pe": pe, "pe_limit": pe_lim,
            "profit": prof, "roe": roe, "sjltz": sj, "ystz": ys, "why": why}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="688981")
    a = ap.parse_args()
    full = ("sh" if a.code[-6:][0] in "569" else "sz") + a.code[-6:]
    print(json.dumps(judge(full), ensure_ascii=False, indent=1))
