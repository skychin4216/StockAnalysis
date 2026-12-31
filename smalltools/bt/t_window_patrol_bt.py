# -*- coding: utf-8 -*-
"""588170 分时做T时段胜率实证（2026-12-30）：11:10~11:30 买入，下午能否卖出？

数据：data/minute_history/YYYYMMDD.json（QMT 真实 1m 归档，240 根/日）。
口径：窗口内每 5 分钟取一根 1m 收盘价买入，考察**下午 13:00~14:55** 的最高价
      相对买入价的涨幅，统计不同止盈档（+0.3% / +0.5% / +0.8% / +1.0%）触及率，
      并给出「先不破 -0.5% 止损」的保守达标率；按买入时段分组对照。
输出 data/stats_archive/t_588170_window_bt.json。
"""
from __future__ import annotations

import glob
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HIST = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_window_bt.json")
CODE = "588170.SH"
WINDOWS = [
    ("09:31-09:45", "0931", "0945"),
    ("09:45-10:30", "0945", "1030"),
    ("10:30-11:10", "1030", "1110"),
    ("11:10-11:30", "1110", "1130"),
    ("13:00-14:00", "1300", "1400"),
    ("14:00-14:30", "1400", "1430"),
    ("14:30-14:50", "1430", "1450"),
]
STEPS = (0.3, 0.5, 0.8, 1.0)


def _to_bridge_key(code):
    """'588170'/'sh588170'/'588170.SH' → '588170.SH'（与 minute_history bars 键一致）。"""
    digits = "".join(ch for ch in str(code or CODE) if ch.isdigit())[-6:]
    if len(digits) != 6:
        return CODE
    return digits + (".SH" if digits[0] in "569" else ".BJ" if digits[0] in "48" else ".SZ")


def run(code=CODE, save=True, verbose=True):
    code = _to_bridge_key(code)
    files = sorted(glob.glob(os.path.join(HIST, "20??????.json")))
    buckets = {name: [] for name, _, _ in WINDOWS}
    days = 0
    for p in files:
        try:
            doc = json.load(open(p, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        bars = (doc.get("bars") or {}).get(code) or []
        if len(bars) < 200:
            continue
        days += 1
        aft = [b for b in bars if "1300" <= str(b.get("t") or "")[8:12] <= "1455"]
        if not aft:
            continue
        aft_hi = [float(b.get("h") or 0) for b in aft]
        aft_close = float(aft[-1].get("c") or 0)
        for name, lo, hi in WINDOWS:
            for b in bars:
                hm = str(b.get("t") or "")[8:12]
                if not (lo <= hm <= hi) or int(hm[-1]) % 5 != 0:
                    continue
                entry = float(b.get("c") or 0)
                if entry <= 0:
                    continue
                highs = aft_hi
                hi_px = max(highs) if highs else 0.0
                hi_pct = (hi_px / entry - 1.0) * 100.0 if hi_px > 0 else 0.0
                cl_pct = (aft_close / entry - 1.0) * 100.0 if aft_close > 0 else 0.0
                hits = {("s%.1f" % s): (hi_pct >= s) for s in STEPS}
                # 保守：下午先不跌破 -0.5% 再触及止盈（用 1m 最低价近似路径）
                safe = True
                for bb in aft:
                    low = float(bb.get("l") or 0)
                    high = float(bb.get("h") or 0)
                    if low > 0 and (low / entry - 1.0) * 100.0 <= -0.5:
                        safe = False
                        break
                    if high > 0 and (high / entry - 1.0) * 100.0 >= 0.5:
                        break
                buckets[name].append({"hi": hi_pct, "cl": cl_pct,
                                      "hits": hits, "safe_s0.5": safe and hits["s0.5"]})
    rows = []
    for name, _, _ in WINDOWS:
        r = buckets[name]
        n = len(r)
        if not n:
            rows.append({"window": name, "n": 0})
            continue
        item = {
            "window": name, "n": n,
            "aft_hi_avg%": round(sum(x["hi"] for x in r) / n, 3),
            "aft_close_avg%": round(sum(x["cl"] for x in r) / n, 3),
            "aft_hi_gt0%": round(sum(1 for x in r if x["hi"] > 0) * 100.0 / n, 1),
            "safe_s0.5%": round(sum(1 for x in r if x["safe_s0.5"]) * 100.0 / n, 1),
        }
        for s in STEPS:
            item["hit_%.1f%%" % s] = round(sum(1 for x in r if x["hits"]["s%.1f" % s]) * 100.0 / n, 1)
        rows.append(item)
    target = next((x for x in rows if x["window"] == "11:10-11:30"), {})
    doc = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "%s QMT 1m 分时做T时段胜率（买入后下午能否卖出）" % code.split(".")[0],
        "cmd": "python smalltools/bt/t_window_patrol_bt.py",
        "data": "data/minute_history/20??????.json (588170.SH, 1m)",
        "days": days, "n": sum(x["n"] for x in rows),
        "method": "窗口内每5分钟1m收盘买入，下午13:00~14:55最高价相对买入价涨幅判定各止盈档触及率",
        "rows": rows,
        "conclusion": (
            "11:10~11:30 窗口 n=%d：下午最高价>买入价 %.1f%%，+0.3%% %.1f%%，+0.5%% %.1f%%，"
            "+0.8%% %.1f%%，+1.0%% %.1f%%，先不破-0.5%%再达+0.5%% %.1f%%，均下午最高 %+.2f%%；"
            "对照各窗口最优时段见 rows。" % (
                target.get("n", 0), target.get("aft_hi_gt0%", 0),
                target.get("hit_0.3%", 0), target.get("hit_0.5%", 0),
                target.get("hit_0.8%", 0), target.get("hit_1.0%", 0),
                target.get("safe_s0.5%", 0), target.get("aft_hi_avg%", 0)))
    }
    out = OUT if code.split(".")[0] == "588170" else os.path.join(
        os.path.dirname(OUT), "t_%s_window_bt.json" % code.split(".")[0])
    if save:
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
    if verbose:
        print("days", days, "samples", doc["n"])
        for r in rows:
            print(" ", r)
        print(doc["conclusion"])
    return doc


if __name__ == "__main__":
    run()
