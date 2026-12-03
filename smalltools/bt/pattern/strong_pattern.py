# -*- coding: utf-8 -*-
"""强势票启动特征扫描（PC 单一事实源，与 APK `LimitLeaderRank.patternScore` 同式）

用户 2026-12-02 口径：不是筛「已经 10 日 ≥5 板」的票，而是找**和它们启动前长得像**的票：
  - 首板：今日首板，强分 = 8 特征朴素贝叶斯分（≥40 才列）
  - 回踩：最后涨停后 1~3 日未板、收盘守住 MA5、回撤 ≥-15%，强分+35（≥55 才列）
  - 连板：2~4 板且当日仍涨停

权重与阈值来自 2008-2026 共 18804 个首板 / 403 个强票的研究：
  docs/选股思路/03_技术形态与量价/强势票启动特征_2008-2026.md
  data/stats/strong_pattern_20261202.json
2020-2026 校验：强分≥40 → 强票率 4.6%（基率 2.1%）、20 日 +6.5%；≥55 → 7.7% / +9.7%。

用法：
  python smalltools/bt/pattern/strong_pattern.py                 # 打印前 40
  python smalltools/bt/pattern/strong_pattern.py --top 80 --json # 落 data/_strong_pattern.json

⚠ 双端铁律：改本文件权重/阈值必须同步
  app/src/main/java/com/chin/stockanalysis/strategy/trade/LimitLeaderRank.kt
"""
from __future__ import print_function

import argparse
import datetime as dt
import json
import math
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

_HERE = TOOLS
_TOOLS = os.path.dirname(_HERE)      # smalltools/
_ROOT = os.path.dirname(_TOOLS)      # 仓库根
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kline.kline_store import load_store  # noqa: E402

OUT = os.path.join(_ROOT, "data", "_strong_pattern.json")

# ── 与 Kotlin 完全一致的权重（log 比值）──
W_ONE = (0.66, 7.68)
W_VR = (4.00, 0.77, 0.52, 0.32)
W_POS = (0.73, 1.04, 0.92, 0.84, 1.22)
W_R60 = (1.10, 0.93, 0.81, 0.92, 1.07, 1.09)
W_AMP = (0.88, 0.78, 0.93, 2.14)
W_DN = (0.93, 0.93, 0.88, 2.97)
W_ABOVE = (1.77, 0.72, 0.86, 0.95)
W_MA20S = (1.17, 0.81, 0.69, 1.09)

WINDOW = 260
FIRST_BOARD_MIN_SCORE = 40
PULLBACK_ADD = 35
PULLBACK_MIN_SCORE = 55
LIMIT_MAIN = 9.8
LIMIT_20 = 19.8
GEM_20_FROM = "2020-08-24"


def _board(code):
    c = code[2:] if code[:2] in ("sh", "sz", "bj") else code
    if code.startswith("bj"):
        return "bj"
    if c.startswith("688"):
        return "star"
    if c.startswith(("300", "301")):
        return "gem"
    return "main"


def _limit_thr(code, date):
    b = _board(code)
    if b == "star":
        return LIMIT_20
    if b == "gem":
        return LIMIT_20 if date >= GEM_20_FROM else LIMIT_MAIN
    return LIMIT_MAIN


def _ln(x):
    return math.log(x if x > 0 else 0.0001)


def _bucket(v, edges):
    for i, e in enumerate(edges):
        if v <= e:
            return i
    return len(edges)


def pattern_score(bars, i):
    """8 特征朴素贝叶斯强分 0~100，只用 bars[i] 及之前。"""
    if i < 60 or i >= len(bars):
        return 0
    c = bars[i]["close"]
    if c <= 0:
        return 0
    w = bars[max(0, i - 249):i + 1]
    lo = min(b["low"] for b in w)
    hi = max(b["high"] for b in w)
    pos = (c - lo) / (hi - lo) if hi > lo else 0.5
    r60 = c / bars[i - 60]["close"] - 1 if bars[i - 60]["close"] > 0 else 0.0

    amp_sum = 0.0
    for k in range(i - 20, i):
        b = bars[k]
        if b["close"] > 0:
            amp_sum += (b["high"] - b["low"]) / b["close"]
    amp = amp_sum / 20.0

    vavg = sum(bars[k]["volume"] for k in range(i - 5, i)) / 5.0
    vr = bars[i]["volume"] / vavg if vavg > 0 else 0.0
    one = (bars[i]["high"] - bars[i]["low"]) <= c * 0.002

    dn = 0
    for k in range(i - 1, max(0, i - 15), -1):
        prev = bars[k - 1]["close"]
        ch = bars[k]["close"] / prev - 1 if prev > 0 else 0.0
        if ch < 0:
            dn += 1
        else:
            break

    def ma(end, n):
        if end - n + 1 < 0:
            return 0.0
        return sum(b["close"] for b in bars[end - n + 1:end + 1]) / n

    ma5, ma10, ma20, ma60 = ma(i, 5), ma(i, 10), ma(i, 20), ma(i, 60)
    above = sum(1 for x in (ma5, ma10, ma20, ma60) if c > x)
    ma20p = ma(i - 5, 20)
    ma20s = ma20 / ma20p - 1 if ma20p > 0 else 0.0

    s = 0.0
    s += _ln(W_ONE[1] if one else W_ONE[0])
    s += _ln(W_VR[0] if vr <= 1.0 else W_VR[1] if vr <= 1.5 else W_VR[2] if vr <= 2.5 else W_VR[3])
    s += _ln(W_POS[0] if pos <= 0.2 else W_POS[1] if pos <= 0.4 else
             W_POS[2] if pos <= 0.6 else W_POS[3] if pos <= 0.8 else W_POS[4])
    s += _ln(W_R60[0] if r60 <= -0.30 else W_R60[1] if r60 <= -0.15 else W_R60[2] if r60 <= 0
             else W_R60[3] if r60 <= 0.15 else W_R60[4] if r60 <= 0.40 else W_R60[5])
    s += _ln(W_AMP[0] if amp <= 0.03 else W_AMP[1] if amp <= 0.05 else
             W_AMP[2] if amp <= 0.08 else W_AMP[3])
    s += _ln(W_DN[0] if dn == 0 else W_DN[1] if dn <= 2 else W_DN[2] if dn <= 4 else W_DN[3])
    s += _ln(W_ABOVE[0] if above <= 1 else W_ABOVE[1] if above == 2 else
             W_ABOVE[2] if above == 3 else W_ABOVE[3])
    s += _ln(W_MA20S[0] if ma20s <= -0.02 else W_MA20S[1] if ma20s <= 0 else
             W_MA20S[2] if ma20s <= 0.02 else W_MA20S[3])
    return int(max(0, min(100, (s + 3.2) / 9.5 * 100)))


def _ma(bars, n):
    if len(bars) < n:
        return 0.0
    return sum(b["close"] for b in bars[-n:]) / n


def scan(only_main=False, asof=None):
    store = load_store()
    dates = []
    for rec in store.values():
        snaps = rec.get("snaps") or []
        if snaps:
            dates.append(snaps[-1]["date"])
    if not dates:
        return []
    asof = asof or max(dates)

    out = []
    for code, rec in store.items():
        if code.startswith("sh000") or code.startswith("sz399"):
            continue
        bd = _board(code)
        if bd == "bj":
            continue
        if only_main and bd not in ("main",):
            continue
        name = (rec.get("name") or code).strip()
        if "ST" in name.upper() or "退" in name:
            continue
        bars_all = rec.get("snaps") or []
        bars = [b for b in bars_all if b["date"] <= asof][-WINDOW:]
        if len(bars) < 30 or bars[-1]["date"] != asof:
            continue

        lu = []
        for b in bars:
            ch = b.get("changePct")
            if ch is None:
                ch = 0.0
            lu.append(b["close"] > 0 and abs(ch) <= 21 and ch >= _limit_thr(code, b["date"]))

        start = max(0, len(bars) - 10)
        board10 = sum(1 for x in lu[start:] if x)
        streak = 0
        for i in range(len(bars) - 1, max(0, len(bars) - 20) - 1, -1):
            if lu[i]:
                streak += 1
            else:
                break

        last_lu = -1
        for i in range(len(bars) - 1, max(0, len(bars) - 20) - 1, -1):
            if lu[i]:
                last_lu = i
                break

        stage, prob, dd = "", 0, 0.0
        if board10 < 5 and streak < 5 and last_lu >= 0:
            since = len(bars) - 1 - last_lu
            if since == 0:
                stage = "首板" if board10 <= 1 else "%d连板" % streak
                prob = pattern_score(bars, last_lu)
                if stage == "首板" and prob < FIRST_BOARD_MIN_SCORE:
                    stage = ""
            elif 1 <= since <= 3:
                lp = bars[last_lu]["close"]
                if lp > 0:
                    dd = (bars[-1]["low"] / lp - 1.0) * 100.0
                ma5 = _ma(bars, 5)
                hold5 = ma5 > 0 and bars[-1]["close"] >= ma5 * 0.998
                if hold5 and dd >= -15.0:
                    stage = "回踩"
                    prob = min(99, pattern_score(bars, last_lu) + PULLBACK_ADD)
                    if prob < PULLBACK_MIN_SCORE:
                        stage = ""

        if not stage:
            continue

        sig_date = bars[last_lu]["date"] if last_lu >= 0 else asof
        sig_px = bars[last_lu]["close"] if last_lu >= 0 else 0.0
        dn = []
        for k in range(1, 6):
            j = last_lu + k
            if 0 <= j < len(bars) and sig_px > 0:
                dn.append((round((bars[j]["high"] / sig_px - 1) * 100, 1),
                           round((bars[j]["low"] / sig_px - 1) * 100, 1)))
            else:
                dn.append(None)

        advice = {
            "首板": "首板启动，次日不破板价可跟（≤1成）",
            "回踩": "断板回踩守MA5（回撤%.1f%%），等二板确认" % dd,
        }.get(stage, "连板中继，回踩不破MA5可低吸")

        out.append(dict(
            code=code, name=name, price=bars[-1]["close"], stage=stage, prob=prob,
            board10=board10, streak=streak, dd=round(dd, 2), signalDate=sig_date,
            signalPrice=sig_px, dn=dn, advice=advice,
        ))

    out.sort(key=lambda r: (0 if r["stage"] == "首板" else 1 if r["stage"] == "回踩" else 2,
                            -r["prob"], -r["board10"]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--main", action="store_true", help="只看主板")
    ap.add_argument("--json", action="store_true", help="落 data/_strong_pattern.json")
    a = ap.parse_args()

    rows = scan(only_main=a.main)
    print("强势启动候选 %d 只（%s）" % (len(rows), dt.datetime.now().strftime("%Y-%m-%d %H:%M")))
    print("%-10s %-8s %-8s %4s %4s %6s %10s %8s" % ("名称", "代码", "阶段", "强分", "板数", "回撤%", "信号日", "现价"))
    for r in rows[:a.top]:
        print("%-10s %-8s %-8s %4d %4d %6.1f %10s %8.2f" % (
            r["name"][:8], r["code"], r["stage"], r["prob"], r["board10"],
            r["dd"], r["signalDate"], r["price"]))
    if a.json:
        doc = {"ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "rows": rows}
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        print("→", OUT)


if __name__ == "__main__":
    main()
