# -*- coding: utf-8 -*-
"""ETF/个股分时量价规律验证（2026-12-24）。

动机：2026-12-24 588170 实盘观察——
  ① 早上有量但下跌；② 上午 10 点附近放量上涨到 0.748 后下午缩量回跌；
  ③ 前日尾盘大V喊卖导致尾盘放量下跌。
本脚本用 data/minute_history/YYYYMMDD.json 的 1 分钟 OHLCV 横截面逐条检验：
  - 早盘放量下跌后，当日是否修复、低点出现在哪个时段；
  - 上午放量上涨后，下午缩量回撤≥0.8%/1.2% 的概率（决定「高抛后能否低吸」）；
  - 尾盘放量下跌对次日开盘/收盘的预测力；
  - 588170 自身 4 天分时逐段复盘。

全部特征只用「决策时点已发生」的数据，无未来函数；统计输出落
data/stats_archive/etf_intraday_volume_price.json。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HIST = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "etf_intraday_volume_price.json")
TARGET = "588170.SH"


def seg_bars(bars, lo, hi):
    return [b for b in bars if lo <= int(b["t"][8:12]) < hi]


def mean(values):
    return sum(values) / len(values) if values else 0.0


def feature_of(bars):
    """一根完整交易日的分时特征；bars 已按时间升序。"""
    if len(bars) < 120:
        return None
    o = float(bars[0]["o"])
    c = float(bars[-1]["c"])
    hi = max(float(b["h"]) for b in bars)
    lo = min(float(b["l"]) for b in bars)
    hi_at = next(int(b["t"][8:12]) for b in bars if float(b["h"]) == hi)
    lo_at = next(int(b["t"][8:12]) for b in bars if float(b["l"]) == lo)
    v_all = mean([float(b["v"]) for b in bars])
    if v_all <= 0:
        return None

    op = seg_bars(bars, 930, 1000)
    am = seg_bars(bars, 930, 1130)
    pm = seg_bars(bars, 1300, 1500)
    tail = seg_bars(bars, 1430, 1500)
    if not (op and am and pm):
        return None
    tail = tail or pm[-10:]

    v_op = mean([float(b["v"]) for b in op])
    v_am = mean([float(b["v"]) for b in am])
    v_pm = mean([float(b["v"]) for b in pm])
    v_tail = mean([float(b["v"]) for b in tail])

    op_c = float(op[-1]["c"])
    am_hi = max(float(b["h"]) for b in am)
    am_c = float(am[-1]["c"])
    pm_lo = min(float(b["l"]) for b in pm)
    tail_c = float(tail[-1]["c"])
    tail_o = float(tail[0]["o"])

    # 高点之后最大回撤 = 高抛在日高后能买回的最大价差（无未来函数用于统计评估）
    after_hi = [b for b in bars if int(b["t"][8:12]) >= hi_at]
    after_hi_lo = min(float(b["l"]) for b in after_hi) if after_hi else c
    hi_retrace_pct = (hi - after_hi_lo) / hi * 100 if hi > 0 else 0.0

    return {
        "open": o, "close": c, "high": hi, "low": lo,
        "high_at": hi_at, "low_at": lo_at,
        "chg_day_pct": (c / o - 1) * 100,
        "chg_op30_pct": (op_c / float(op[0]["o"]) - 1) * 100,
        "chg_am_pct": (am_c / o - 1) * 100,
        "chg_pm_pct": (c / float(pm[0]["o"]) - 1) * 100,
        "chg_tail_pct": (tail_c / tail_o - 1) * 100,
        "vr_op30": v_op / v_all,
        "vr_pm_am": v_pm / v_am,
        "vr_tail": v_tail / v_all,
        "am_rise_pct": (am_hi / o - 1) * 100,
        "pm_giveback_pct": (hi - c) / hi * 100,
        "hi_retrace_pct": hi_retrace_pct,
        "pm_vs_am_lo_pct": (pm_lo - am_hi) / am_hi * 100,
        "low_in_op30": 930 <= lo_at < 1000,
        "low_in_am": 930 <= lo_at < 1130,
        "low_in_pm": lo_at >= 1300,
        "high_in_am": 930 <= hi_at < 1130,
    }


def load_days():
    """加载分钟历史；并把当日实时 minute_export.json 合并（同 (code,t) 去重）。"""
    docs = {}
    for path in sorted(glob.glob(os.path.join(HIST, "*.json"))):
        try:
            doc = json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        day = str(doc.get("date") or os.path.basename(path)[:8])
        docs[day] = dict(doc.get("bars") or {})
    exp = os.path.join(ROOT, "data", "qmt_bridge", "minute_export.json")
    if os.path.isfile(exp):
        try:
            edoc = json.load(open(exp, encoding="utf-8"))
            day = time.strftime("%Y%m%d", time.localtime(float(edoc.get("ts") or time.time())))
            for code, bars in (edoc.get("bars") or {}).items():
                cur = docs.setdefault(day, {}).setdefault(code, [])
                seen = {b["t"] for b in cur}
                cur.extend(b for b in bars if b["t"] not in seen)
                cur.sort(key=lambda x: x["t"])
        except (OSError, ValueError):
            pass

    rows = []
    target_rows = []
    for day, bars_map in sorted(docs.items()):
        for code, bars in bars_map.items():
            f = feature_of(bars or [])
            if f is None:
                continue
            f["date"] = day
            f["code"] = code
            rows.append(f)
            if code == TARGET:
                target_rows.append(f)
    rows.sort(key=lambda x: (x["date"], x["code"]))
    target_rows.sort(key=lambda x: x["date"])
    return rows, target_rows


def bucket_stats(rows, name, pred):
    hit = [r for r in rows if pred(r)]
    if not hit:
        return {"name": name, "n": 0}
    out = {"name": name, "n": len(hit)}
    keys = ("chg_day_pct", "chg_pm_pct", "chg_tail_pct", "am_rise_pct",
            "pm_vs_am_lo_pct", "pm_giveback_pct", "hi_retrace_pct",
            "vr_op30", "vr_pm_am", "vr_tail")
    for k in keys:
        out[k] = round(mean([r[k] for r in hit]), 3)
    out["low_in_op30_pct"] = round(100 * sum(r["low_in_op30"] for r in hit) / len(hit), 1)
    out["low_in_am_pct"] = round(100 * sum(r["low_in_am"] for r in hit) / len(hit), 1)
    out["low_in_pm_pct"] = round(100 * sum(r["low_in_pm"] for r in hit) / len(hit), 1)
    out["high_in_am_pct"] = round(100 * sum(r["high_in_am"] for r in hit) / len(hit), 1)
    out["pm_retrace_ge_08_pct"] = round(
        100 * sum(r["hi_retrace_pct"] >= 0.8 for r in hit) / len(hit), 1)
    out["pm_retrace_ge_12_pct"] = round(
        100 * sum(r["hi_retrace_pct"] >= 1.2 for r in hit) / len(hit), 1)
    out["day_up_pct"] = round(100 * sum(r["chg_day_pct"] > 0 for r in hit) / len(hit), 1)
    return out


def next_day_stats(rows):
    """尾盘放量下跌 → 次日开盘/收盘（仅相邻交易日）。"""
    by_code = {}
    for r in rows:
        by_code.setdefault(r["code"], []).append(r)
    pairs = []
    for code, lst in by_code.items():
        lst.sort(key=lambda x: x["date"])
        for a, b in zip(lst, lst[1:]):
            # 只取真正相邻交易日（间隔 ≤4 天，避开长假）
            da = time.strptime(a["date"], "%Y%m%d")
            db = time.strptime(b["date"], "%Y%m%d")
            gap = (time.mktime(db) - time.mktime(da)) / 86400
            if gap > 4:
                continue
            pairs.append((a, b))
    base = [b for _, b in pairs]
    hit_pairs = [(a, b) for a, b in pairs
                 if a["vr_tail"] >= 1.2 and a["chg_tail_pct"] <= -0.2]
    out = {
        "n_pairs": len(pairs),
        "baseline": {
            "n": len(base),
            "next_open_pct": round(mean([(b["open"] / a["close"] - 1) * 100
                                         for a, b in pairs]), 3),
            "next_day_pct": round(mean([b["chg_day_pct"] for b in base]), 3),
        },
        "tail_vol_down": {
            "n": len(hit_pairs),
            "next_open_pct": round(mean([(b["open"] / a["close"] - 1) * 100
                                         for a, b in hit_pairs]), 3) if hit_pairs else None,
            "next_day_pct": round(mean([b["chg_day_pct"] for _, b in hit_pairs]), 3)
            if hit_pairs else None,
        },
    }
    return out


def detail_588170(rows):
    out = []
    for r in rows:
        out.append({k: (round(v, 4) if isinstance(v, float) else v)
                    for k, v in r.items()})
    return out


def main():
    ap = argparse.ArgumentParser(description="分时量价规律验证（588170 + 全池横截面）")
    ap.add_argument("--json", default=OUT, help="输出 JSON 路径")
    a = ap.parse_args()
    rows, target_rows = load_days()
    buckets = [
        bucket_stats(rows, "基线(全样本)", lambda r: True),
        bucket_stats(rows, "早盘放量下跌 vr_op30>=1.2 & chg_op30<=-0.3%",
                     lambda r: r["vr_op30"] >= 1.2 and r["chg_op30_pct"] <= -0.3),
        bucket_stats(rows, "早盘缩量下跌 vr_op30<1.0 & chg_op30<=-0.3%",
                     lambda r: r["vr_op30"] < 1.0 and r["chg_op30_pct"] <= -0.3),
        bucket_stats(rows, "上午放量上涨 am_rise>=0.8% & vr_op30>=1.2",
                     lambda r: r["am_rise_pct"] >= 0.8 and r["vr_op30"] >= 1.2),
        bucket_stats(rows, "上午放量上涨+下午缩量 vr_pm_am<0.9",
                     lambda r: r["am_rise_pct"] >= 0.8 and r["vr_op30"] >= 1.2
                     and r["vr_pm_am"] < 0.9),
        bucket_stats(rows, "尾盘放量下跌 vr_tail>=1.2 & chg_tail<=-0.2%",
                     lambda r: r["vr_tail"] >= 1.2 and r["chg_tail_pct"] <= -0.2),
    ]
    day_counts = {}
    for r in rows:
        day_counts[r["date"]] = day_counts.get(r["date"], 0) + 1
    top_days = sorted(day_counts.items(), key=lambda x: -x[1])[:8]
    doc = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "etf_intraday_volume_price",
        "cmd": "python smalltools/bt/etf_intraday_volume_price.py",
        "n": len(rows),
        "n_days": len(day_counts),
        "n_codes": len({r["code"] for r in rows}),
        "top_days": [{"date": d, "n": n} for d, n in top_days],
        "target": TARGET,
        "target_n_days": len(target_rows),
        "rows": buckets,
        "next_day": next_day_stats(rows),
        "target_days": detail_588170(target_rows),
        "conclusion": "",
    }
    os.makedirs(os.path.dirname(a.json), exist_ok=True)
    with open(a.json, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("样本 股票×日 n=%d / 天数 %d / 票数 %d / 588170 天数 %d"
          % (doc["n"], doc["n_days"], doc["n_codes"], doc["target_n_days"]))
    for b in buckets:
        print("%-46s n=%4d 日均%+.2f%% 下午%+.2f%% 高点回撤%.2f%% "
              "回撤≥0.8%%:%4.1f%% ≥1.2%%:%4.1f%% 低点在早盘30分:%4.1f%% 高点在上午:%4.1f%%"
              % (b["name"], b["n"], b["chg_day_pct"], b["chg_pm_pct"],
                 b["hi_retrace_pct"], b["pm_retrace_ge_08_pct"],
                 b["pm_retrace_ge_12_pct"], b["low_in_op30_pct"], b["high_in_am_pct"]))
    print("次日:", json.dumps(doc["next_day"], ensure_ascii=False))
    print("588170 逐日:")
    for r in doc["target_days"]:
        print("  %s 开%.3f 高%.3f(%04d) 低%.3f(%04d) 收%.3f 日%+.2f%% "
              "早盘量比%.2f/涨跌%+.2f%% 下午/上午量比%.2f 高后回撤%.2f%% 尾盘%+.2f%%"
              % (r["date"], r["open"], r["high"], r["high_at"], r["low"],
                 r["low_at"], r["close"], r["chg_day_pct"], r["vr_op30"],
                 r["chg_op30_pct"], r["vr_pm_am"], r["hi_retrace_pct"],
                 r["chg_tail_pct"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
