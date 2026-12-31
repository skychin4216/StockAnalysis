# -*- coding: utf-8 -*-
"""四周期输入源 A/B：原选股链 vs 一键切换为备选池埋伏（含 ETF），2022~2026。

回答：
  · 把短/中/长/基金四周期的输入完全切换成备选池埋伏命中（ETF 同跑埋伏算法），
    相对各周期原链，D+1~D+5 最高价胜率/≥2%/≥3%(站住3%)/≥5% 与收盘 PF 如何？
  · 分板块基本面质量（主板PE≤50/创业≤80/科创≤150、均不亏损）作为输入过滤的效果？
  · 1m 分时覆盖样本上「最高价触及+3% 后站稳 1m（下一根 1m 不回落 +2%）」的概率。

口径：次日开盘买入（真实可执行、无未来函数）；最高价不含收盘价；ETF 代码 5*/15* 归基金。
归档 data/stats_archive/four_period_ambush_input_bt.json。
"""
from __future__ import annotations

import collections
import glob
import json
import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MIN_DIR = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "four_period_ambush_input_bt.json")
PERIODS = {"短线": 20, "中线": 60, "长线": 120, "基金": 60}


def _stat(vals):
    if not vals:
        return {"n": 0}
    pos, neg = sum(x for x in vals if x > 0), -sum(x for x in vals if x < 0)
    return {"n": len(vals), "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
            "avg_hi%": round(sum(vals) / len(vals), 2),
            "ge2%": round(sum(1 for x in vals if x >= 2) * 100.0 / len(vals), 1),
            "ge3%": round(sum(1 for x in vals if x >= 3) * 100.0 / len(vals), 1),
            "ge5%": round(sum(1 for x in vals if x >= 5) * 100.0 / len(vals), 1),
            "pf": round(pos / neg, 2) if neg > 0 else None}


def _is_etf(c6):
    return c6.startswith(("5", "15"))


def _hold_1m_prob(day_bars_by_code, buys):
    """1m 样本：触及+3%后**站稳 1 分钟**（下一根 1m 最低仍 ≥+2%）的概率。"""
    ok, tot = 0, 0
    for (date, c6), buy in buys.items():
        d8 = date.replace("-", "")
        p = os.path.join(MIN_DIR, d8 + ".json")
        if not os.path.isfile(p) or buy <= 0:
            continue
        bars = ((json.load(open(p, encoding="utf-8")).get("bars") or {})
                .get(c6 + (".SH" if c6[0] in "569" else ".SZ")) or [])
        if len(bars) < 30:
            continue
        tot += 1
        for i, b in enumerate(bars):
            if float(b.get("h") or 0) >= buy * 1.03:
                nxt = bars[i + 1:i + 2]     # 1 根 1m
                if nxt and float(nxt[0].get("l") or 0) >= buy * 1.02:
                    ok += 1
                break
    return {"n": tot, "hold_1m_after_tp3%": round(ok * 100.0 / tot, 1) if tot else None}


def run(step=10, start="2022-01-01"):
    from bt import ambush_multiyear_bt as AB
    from resonance import resonance_signals as RS
    from resonance import board_quality_filter as BQ
    amb_doc = json.load(open(AB.OUT, encoding="utf-8"))
    amb = {(r["date"], r["code"]) for r in amb_doc["rows"]}
    series = AB._load_series()
    codes = sorted(series)
    quality = {c[-6:]: BQ.judge(c) for c in codes}
    dates = sorted({d for arr in series.values() for d, *_ in arr})
    anchors = [d for d in dates if d >= start][::max(1, step)]
    acc = {p: {k: {"hi": [], "cl": []} for k in ("chain", "ambush", "ambush_quality")}
           for p in PERIODS}
    buys_3m = {}
    for day in anchors:
        day_hits = {c[-6:] for (d, c) in amb if d == day}
        score = {p: [] for p in PERIODS}
        for code in codes:
            arr = series[code]
            c6 = code[-6:]
            hi = {d: i for i, (d, *_x) in enumerate(arr)}
            i = hi.get(day)
            if i is None or i + 6 >= len(arr):
                continue
            try:
                if not RS.is_tradeable(code):
                    continue
            except Exception:  # noqa: BLE001
                pass
            c0, c1 = arr[i][4], arr[i + 1][1]
            if c0 <= 0 or c1 <= 0:
                continue
            fwd = arr[i + 1:i + 6]
            hp = (max(x[2] for x in fwd) / c1 - 1.0) * 100
            cp = (fwd[-1][4] / c1 - 1.0) * 100
            is_amb = c6 in day_hits
            is_q = quality[c6]["ok"]
            p = "基金" if _is_etf(c6) else None
            if p:
                sc = ((c0 / arr[i - 60][4] - 1.0) * 100 if i >= 60 else -999)
                score[p].append((sc, code, hp, cp, is_amb, is_q, c1))
            for pp, win in PERIODS.items():
                if pp == "基金" or i < win or arr[i - win][4] <= 0:
                    continue
                mom = (c0 / arr[i - win][4] - 1.0) * 100
                ma = sum(x[4] for x in arr[i - 20:i + 1]) / 20
                ma_l = sum(x[4] for x in arr[i - win:i + 1]) / win
                sc = mom + (5 if c0 > ma and ma > ma_l else 0)
                score[pp].append((sc, code, hp, cp, is_amb, is_q, c1))
        for p, rows in score.items():
            if not rows:
                continue
            chain = sorted(rows, key=lambda x: x[0], reverse=True)[:8]
            ambu = [x for x in rows if x[4]][:8]
            ambu_q = [x for x in ambu if x[5]][:8]
            for k, lst in (("chain", chain), ("ambush", ambu), ("ambush_quality", ambu_q)):
                for _sc, code, hp, cp, _a, _q, c1 in lst:
                    acc[p][k]["hi"].append(hp)
                    acc[p][k]["cl"].append(cp)
                    if k == "ambush" and hp >= 3:
                        buys_3m[(day, code[-6:])] = c1
    summary = {p: {k: {"hi": _stat(v["hi"]), "close": _stat(v["cl"])}
                   for k, v in d.items()} for p, d in acc.items()}
    doc = {"method": "2022~2026 step=%d；次日开盘买入；输入源A=各周期原链Top8 / B=埋伏命中(含ETF) / C=埋伏+分板块质量；"
                     "另在1m覆盖样本检验站稳1m(触及+3%后下一根1m不回落+2%)概率" % step,
           "summary": summary,
           "hold_1m_on_minute_sample": _hold_1m_prob(None, buys_3m)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps({"summary": summary, "hold_1m": doc["hold_1m_on_minute_sample"]},
                     ensure_ascii=False, indent=1))
    return doc


if __name__ == "__main__":
    run()
