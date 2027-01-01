# -*- coding: utf-8 -*-
"""低波红利/高股息 ETF 历史多年度稳定性与 ≥10% 年化筛选（2027-01-01）。

数据源：QMT 本地日线 DAT（`D:/QMT/datadir/{SH,SZ}/86400/*.DAT`，SH 覆盖 26619 只、
多数红利 ETF 可追溯 2019~2021），末日补 2026-12-31（来自本地 qfq 缓存）。
**口径注意：QMT DAT 为不复权价，分红除息未计入 → CAGR 为保守下限**（红利ETF 年分红
约 3~5%，实际全收益年化通常再高约 3pp）；同批给出 2026 前复权收益作对照。

稳定且年化≥10% 判据：CAGR≥10%、年化波动≤20%、最大回撤≥−25%、
≥3 个完整年度且年度正收益占比≥70%。
输出 `data/stats_archive/dividend_etf_history_bt.json` 与 `data/picks/etf_dividend_stable.json`。
"""
from __future__ import annotations

import json
import math
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from qmt import qmt_dat_reader as QR  # noqa: E402

CATALOG = os.path.join(ROOT, "data", "picks", "etf_dividend_catalog.json")
QFQ_CACHE = os.path.join(ROOT, "data", "etf_dividend_kline_cache.json")
OUT_STATS = os.path.join(ROOT, "data", "stats_archive", "dividend_etf_history_bt.json")
OUT_STABLE = os.path.join(ROOT, "data", "picks", "etf_dividend_stable.json")


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _metrics(rows):
    cl = [r["close"] for r in rows]
    dates = [r["date"] for r in rows]
    if len(cl) < 250:
        return None
    daily = [(cl[i] / cl[i - 1] - 1) for i in range(1, len(cl))]
    if any(abs(x) > 0.21 for x in daily):
        return None
    years = (len(cl) - 1) / 242.0
    cagr = ((cl[-1] / cl[0]) ** (1.0 / years) - 1) * 100
    vol = (sum((x - sum(daily) / len(daily)) ** 2 for x in daily) / len(daily)) ** 0.5 * math.sqrt(242) * 100
    peak = cl[0]; mdd = 0.0
    for c in cl:
        peak = max(peak, c)
        mdd = min(mdd, (c / peak - 1) * 100)
    by_year = {}
    for d, c in zip(dates, cl):
        by_year.setdefault(d[:4], []).append(c)
    annual = {}
    for y, vs in by_year.items():
        if len(vs) >= 150:
            annual[y] = round((vs[-1] / vs[0] - 1) * 100, 2)
    full = {y: v for y, v in annual.items() if y not in (dates[0][:4], dates[-1][:4])}
    pos_ratio = round(100.0 * sum(1 for v in full.values() if v > 0) / len(full), 1) if full else 0.0
    return {"start": dates[0], "end": dates[-1], "years": round(years, 2),
            "cagr_pct": round(cagr, 2), "vol_pct": round(vol, 2), "mdd_pct": round(mdd, 2),
            "annual": annual, "full_years": len(full), "pos_year_ratio": pos_ratio,
            "y2026": annual.get("2026")}


def run():
    rows = (_load(CATALOG, {}) or {}).get("rows") or []
    qfq = _load(QFQ_CACHE, {}) or {}
    out = []
    for r in rows:
        code = r["code"]
        mkt = code[:2].upper()
        dat = os.path.join(QR.DATDIR, mkt, "86400", code[2:] + ".DAT")
        if not os.path.isfile(dat):
            continue
        bars = QR.read_dat(dat)
        hist = [{"date": b["t"][:8], "close": b["c"]} for b in bars]
        # 末日补 2026-12-31（QMT DAT 最新到 12-30）
        q = qfq.get(code) or []
        if q and q[-1]["date"].replace("-", "") > (hist[-1]["date"] if hist else ""):
            hist.append({"date": q[-1]["date"].replace("-", ""), "close": q[-1]["close"]})
        m = _metrics(hist)
        if not m:
            continue
        q26 = [x for x in q if x["date"].startswith("2026")]
        y26_qfq = round((q26[-1]["close"] / q26[0]["close"] - 1) * 100, 2) if len(q26) >= 60 else None
        # 用 2025-04~2026-12 的 qfq/DAT 比值漂移估算年化股息率，补回不复权 CAGR
        qm = {b["t"][:8]: b["c"] for b in bars}
        qq = {x["date"].replace("-", ""): x["close"] for x in q}
        common = sorted(set(qm) & set(qq))
        div_yield = 0.0
        if len(common) >= 100:
            ratio0 = qq[common[0]] / qm[common[0]]
            span_y = (len(common) - 1) / 242.0
            if 0 < ratio0 < 1 and span_y > 0.5:
                div_yield = ((1.0 / ratio0) ** (1.0 / span_y) - 1) * 100
        cagr_total = ((1 + m["cagr_pct"] / 100) * (1 + div_yield / 100) - 1) * 100
        stable = (m["cagr_pct"] >= 10.0 and m["vol_pct"] <= 20.0
                  and m["mdd_pct"] >= -25.0 and m["full_years"] >= 3
                  and m["pos_year_ratio"] >= 70.0)
        stable_total = (cagr_total >= 10.0 and m["vol_pct"] <= 20.0
                        and m["mdd_pct"] >= -25.0 and m["full_years"] >= 3
                        and m["pos_year_ratio"] >= 60.0)
        out.append({"code": code, "c6": r["c6"], "name": r["name"],
                    "kind": r["kind"], "amount_yi": r["amount_yi"],
                    "y2026_qfq": y26_qfq, "div_yield_est": round(div_yield, 2),
                    "cagr_total_est": round(cagr_total, 2),
                    **m, "stable_ge10": stable, "stable_total_ge10": stable_total})
    out.sort(key=lambda x: (-int(x["stable_ge10"]), -int(x["stable_total_ge10"]), -x["cagr_total_est"]))
    stable = [r for r in out if r["stable_ge10"]]
    stable_tot = [r for r in out if r["stable_total_ge10"]]
    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "name": "dividend_etf_history_bt",
           "cmd": "python smalltools/bt/dividend_etf_history_bt.py",
           "n": len(out), "source": "QMT DAT 日线(不复权，分红未计→CAGR为下限) + 2026-12-31 qfq 补齐；qfq/DAT比值漂移估年化股息率",
           "criteria": "价差CAGR≥10%、波动≤20%、回撤≥−25%、≥3完整年度且年度正收益≥70%；含分红估算版年度正≥60%",
           "rows": out, "stable_codes": [r["code"] for r in stable],
           "stable_total_codes": [r["code"] for r in stable_tot],
           "conclusion": "检查 %d 只红利ETF长历史，价差年化≥10%%且稳定 %d 只（%s）；含分红估算年化≥10%%且稳定 %d 只（%s）。" % (
               len(out), len(stable), "、".join("%s %s(%.2f%%)" % (r["name"], r["code"], r["cagr_pct"])
                                               for r in stable[:12]),
               len(stable_tot), "、".join("%s %s(%.2f%%)" % (r["name"], r["code"], r["cagr_total_est"])
                                         for r in stable_tot[:12]))}
    for p, obj in ((OUT_STATS, doc),
                   (OUT_STABLE, {"generated_at": doc["ts"], "as_of": "2026-12-31",
                                 "source": doc["source"], "criteria": doc["criteria"],
                                 "rows": stable_tot or stable})):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    print(doc["conclusion"])
    for r in stable_tot[:20]:
        print("  %s %-20s %5.2f亿 %s~%s 价差年化%+.2f%% 股息约%.2f%% 含息%+.2f%% 波动%.2f%% 回撤%.2f%% 年度正%.0f%%(%d年) 2026qfq%+.2f%%" % (
            r["code"], r["name"], r["amount_yi"], r["start"][:4], r["end"][:4], r["cagr_pct"],
            r["div_yield_est"], r["cagr_total_est"], r["vol_pct"], r["mdd_pct"],
            r["pos_year_ratio"], r["full_years"], r["y2026_qfq"] or 0))
    return doc


if __name__ == "__main__":
    run()
