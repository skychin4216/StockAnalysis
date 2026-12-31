# -*- coding: utf-8 -*-
"""动态量能 / 地量 / 冰点 / 沸点 / 科技板块拉升量能统计（2026-12-29）。

用户口径：不要写死「多少亿」，要动态统计什么时候才是地量、什么时候是冰点/沸点，
大概多少量能才会拉升科技板块，用于尾盘是否继续卖出的趋势例外判断。

数据：data/kline_store.json 单键流式提取（sh588170 / sh000688 / sh588000 / sh000001），
不整库 json.loads，遵守 kline-memory-discipline。

用法：python smalltools/market/etf_volume_regime_stats.py
"""
from __future__ import annotations
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, os.path.join(TOOLS, "bt")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sa588170_hold_plan_stats import pct_rank, q  # noqa: E402


def extract_key(raw, key):
    """单键流式提取，兼容 `\"key\":{` 与 `\"key\": {`（不整库 loads）。"""
    needle = ('"' + key + '":').encode("utf-8")
    i = raw.find(needle)
    if i < 0:
        return {}
    j = i + len(needle)
    while j < len(raw) and raw[j:j + 1] in (b" ", b"\n", b"\r", b"\t"):
        j += 1
    if raw[j:j + 1] != b"{":
        return {}
    depth, instr, esc = 0, False, False
    for k in range(j, len(raw)):
        c = raw[k]
        if instr:
            if esc:
                esc = False
            elif c == 92:
                esc = True
            elif c == 34:
                instr = False
        else:
            if c == 34:
                instr = True
            elif c == 123:
                depth += 1
            elif c == 125:
                depth -= 1
                if depth == 0:
                    return json.loads(raw[j:k + 1])
    return {}

STORE = os.path.join(ROOT, "data", "kline_store.json")
OUT = os.path.join(ROOT, "data", "stats_archive", "etf_volume_regime_stats.json")
KEYS = ("sh588170", "sh000688", "sh588000", "sh000001")
NAMES = {"sh588170": "科创半导体ETF华夏", "sh000688": "科创50",
         "sh588000": "科创50ETF", "sh000001": "上证指数"}


def _ma(vals, n):
    return sum(vals[-n:]) / min(n, len(vals)) if vals else 0.0


def _rows(snaps):
    out = []
    for r in snaps or []:
        c = float(r.get("close") or 0)
        h = float(r.get("high") or c)
        l = float(r.get("low") or c)
        amt = float(r.get("amount") or 0)
        if amt <= 0:
            amt = float(r.get("volume") or 0) * c
        if c > 0 and amt > 0:
            out.append({"date": str(r.get("date") or r.get("day") or "")[:10],
                        "close": c, "high": h, "low": l, "amt": amt})
    return out


def _bucket(p):
    if p < 10:
        return "地量(<10%)"
    if p < 25:
        return "偏低(10~25%)"
    if p < 50:
        return "中低(25~50%)"
    if p < 75:
        return "中高(50~75%)"
    if p < 90:
        return "偏高(75~90%)"
    return "天量(>=90%)"


def enrich(rows):
    amts = [r["amt"] for r in rows]
    closes = [r["close"] for r in rows]
    for i, r in enumerate(rows):
        win = amts[max(0, i - 249):i + 1]
        win60 = amts[max(0, i - 59):i + 1]
        r["pct250"] = pct_rank(r["amt"], win)
        r["pct60"] = pct_rank(r["amt"], win60)
        r["amt_ma20"] = _ma(amts[max(0, i - 19):i + 1], 20)
        r["amt_ma60"] = _ma(win60, 60)
        r["vr20"] = round(r["amt"] / max(1.0, r["amt_ma20"]), 3)
        r["vr60"] = round(r["amt"] / max(1.0, r["amt_ma60"]), 3)
        r["ma20"] = _ma(closes[max(0, i - 19):i + 1], 20)
        r["amp20"] = round(_ma([(rows[j]["high"] - rows[j]["low"]) / max(1e-9, rows[j - 1]["close"]) * 100
                                for j in range(max(1, i - 19), i + 1)], 20), 3)
        aw = [rows[j]["amp20"] for j in range(max(0, i - 249), i + 1)]
        r["amp_pct250"] = pct_rank(r["amp20"], aw)
        r["chg5"] = round((closes[i] / closes[max(0, i - 5)] - 1) * 100, 2) if i >= 5 else 0.0
        r["chg20"] = round((closes[i] / closes[max(0, i - 20)] - 1) * 100, 2) if i >= 20 else 0.0
        for k in (5, 10, 20):
            j = i + k
            r["fwd%d" % k] = round((closes[j] / closes[i] - 1) * 100, 2) if j < len(rows) else None
            r["hi%d" % k] = round(max(rows[i + 1:j + 1][t]["high"] for t in range(j - i))
                                  / closes[i] * 100 - 100, 2) if j < len(rows) else None
    return rows


def bucket_stats(rows):
    by = {}
    for r in rows:
        if r["fwd5"] is None:
            continue
        b = _bucket(r["pct250"])
        d = by.setdefault(b, {"n": 0, "fwd5": [], "fwd10": [], "fwd20": [],
                              "hi5": [], "up5": 0, "rally5": 0, "rally10": 0,
                              "amt": [], "vr20": [], "amp20": []})
        d["n"] += 1
        d["fwd5"].append(r["fwd5"])
        if r["fwd10"] is not None:
            d["fwd10"].append(r["fwd10"])
        if r["fwd20"] is not None:
            d["fwd20"].append(r["fwd20"])
        if r["hi5"] is not None:
            d["hi5"].append(r["hi5"])
        d["up5"] += 1 if r["fwd5"] > 0 else 0
        d["rally5"] += 1 if (r["hi5"] or 0) >= 3.0 else 0
        d["rally10"] += 1 if (r["fwd10"] or 0) >= 5.0 else 0
        d["amt"].append(r["amt"])
        d["vr20"].append(r["vr20"])
        d["amp20"].append(r["amp20"])
    out = {}
    for b, d in by.items():
        n = d["n"]
        out[b] = {"n": n,
                  "amt_med_yi": round(q(d["amt"], 0.5) / 1e8, 2),
                  "vr20_med": round(q(d["vr20"], 0.5), 3),
                  "amp20_med": round(q(d["amp20"], 0.5), 2),
                  "fwd5_mean": round(sum(d["fwd5"]) / n, 2),
                  "fwd5_med": round(q(d["fwd5"], 0.5), 2),
                  "fwd10_mean": round(sum(d["fwd10"]) / max(1, len(d["fwd10"])), 2),
                  "fwd20_mean": round(sum(d["fwd20"]) / max(1, len(d["fwd20"])), 2),
                  "up5_prob": round(100.0 * d["up5"] / n, 1),
                  "rally5_prob": round(100.0 * d["rally5"] / n, 1),
                  "rally10_prob": round(100.0 * d["rally10"] / n, 1)}
    return out


def _state(rows, key):
    r = rows[-1]
    amts = [x["amt"] for x in rows[-250:]]
    amps = [x["amp20"] for x in rows[-250:]]
    thresh = {str(p): round(q(amts, p / 100.0) / 1e8, 2) for p in (10, 25, 50, 75, 90)}
    amts60 = [x["amt"] for x in rows[-60:]]
    thresh60 = {str(p): round(q(amts60, p / 100.0) / 1e8, 2) for p in (10, 25, 50, 75, 90)}
    # 地量按近60日动态分位（ETF 规模逐年扩张，250日绝对额非平稳）
    vol_kind = ("地量" if r["pct60"] < 15 else "缩量" if r["pct60"] < 35
                else "平量" if r["pct60"] < 75 else "放量" if r["pct60"] < 90 else "天量")
    if r["pct60"] <= 20 and r["chg5"] <= -2.0 and r["close"] < r["ma20"]:
        regime = "量价冰点（60日地量+下跌+MA20下方）"
    elif r["pct60"] >= 85 and r["chg5"] >= 3.0:
        regime = "量价沸点（60日天量+急涨）"
    elif r["pct60"] <= 20 and r["amp_pct250"] <= 35:
        regime = "磨底地量（低量+低振幅，方向未定）"
    else:
        regime = "中性（%s / 60日分位 %.0f%% / 振幅分位 %.0f%%）" % (
            vol_kind, r["pct60"], r["amp_pct250"])
    return {"code": key, "name": NAMES[key], "date": r["date"], "close": r["close"],
            "amt_yi": round(r["amt"] / 1e8, 2), "amt_ma20_yi": round(r["amt_ma20"] / 1e8, 2),
            "amt_ma60_yi": round(r["amt_ma60"] / 1e8, 2),
            "vr20": r["vr20"], "vr60": r["vr60"],
            "pct60": r["pct60"], "pct250": r["pct250"], "amp20": r["amp20"],
            "amp_pct250": r["amp_pct250"], "chg5": r["chg5"], "chg20": r["chg20"],
            "vol_kind": vol_kind, "regime": regime,
            "amt_thresholds_yi_250d": thresh, "amt_thresholds_yi_60d": thresh60,
            "amp_thresholds_pct_250d": {str(p): round(q(amps, p / 100.0), 2)
                                        for p in (10, 25, 50, 75, 90)}}


def main():
    with open(STORE, "rb") as f:
        raw = f.read()
    data, series = {}, {}
    for k in KEYS:
        obj = extract_key(raw, k)
        rows = enrich(_rows((obj or {}).get("snaps") or []))
        data[k] = rows
        series[k] = {"n": len(rows), "current": _state(rows, k),
                     "bucket_stats": bucket_stats(rows)}
    # 科技板块拉升量能：科创50 / 588170 按 vr20 分档统计 5日冲高>=3%、10日>=+5% 概率
    lift = {}
    for k in ("sh588170", "sh000688"):
        rows = data[k]
        grp = {}
        for r in rows:
            if r["hi5"] is None:
                continue
            b = ("<0.65" if r["vr20"] < 0.65 else "0.65~0.85" if r["vr20"] < 0.85
                 else "0.85~1.2" if r["vr20"] < 1.2 else "1.2~1.6" if r["vr20"] < 1.6
                 else ">=1.6")
            d = grp.setdefault(b, {"n": 0, "hi5": [], "fwd5": [], "fwd10": [],
                                   "rally5": 0, "rally10": 0, "amt": []})
            d["n"] += 1
            d["hi5"].append(r["hi5"])
            d["fwd5"].append(r["fwd5"])
            if r["fwd10"] is not None:
                d["fwd10"].append(r["fwd10"])
            d["rally5"] += 1 if r["hi5"] >= 3.0 else 0
            d["rally10"] += 1 if (r["fwd10"] or 0) >= 5.0 else 0
            d["amt"].append(r["amt"])
        lift[k] = {b: {"n": d["n"],
                       "hi5_mean": round(sum(d["hi5"]) / d["n"], 2),
                       "fwd5_mean": round(sum(d["fwd5"]) / d["n"], 2),
                       "fwd10_mean": round(sum(d["fwd10"]) / max(1, len(d["fwd10"])), 2),
                       "rally5_prob": round(100.0 * d["rally5"] / d["n"], 1),
                       "rally10_prob": round(100.0 * d["rally10"] / d["n"], 1),
                       "amt_med_yi": round(q(d["amt"], 0.5) / 1e8, 2)}
                   for b, d in grp.items()}
    out = {"current": {k: series[k]["current"] for k in KEYS},
           "bucket_stats": {k: series[k]["bucket_stats"] for k in KEYS},
           "volume_lift": lift}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    for k in KEYS:
        c = out["current"][k]
        print("%s %s %s | 成交 %.2f亿(MA20 %.2f亿, vr20=%.2f, vr60=%.2f, 60日分位%.0f%%, 250日分位%.0f%%) "
              "20日振幅%.2f%%(分位%.0f%%) 5日%+.1f%% → %s" % (
                  k, c["name"], c["date"], c["amt_yi"], c["amt_ma20_yi"], c["vr20"],
                  c["vr60"], c["pct60"], c["pct250"], c["amp20"], c["amp_pct250"],
                  c["chg5"], c["regime"]))
        print("   动态阈值(亿元, 60日分位 10/25/50/75/90):", c["amt_thresholds_yi_60d"])
    print("--- 588170 量比(vr20)分档：5日冲高≥3% / 10日≥+5% 概率 ---")
    for b, v in lift["sh588170"].items():
        print("  %-10s n=%4d 中位成交%5.2f亿 hi5均%+5.2f%% 冲高%%=%5.1f 十日≥5%%=%5.1f" % (
            b, v["n"], v["amt_med_yi"], v["hi5_mean"], v["rally5_prob"], v["rally10_prob"]))
    print("saved:", OUT)


if __name__ == "__main__":
    main()
