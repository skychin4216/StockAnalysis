# -*- coding: utf-8 -*-
"""成交量 × 时段 大盘走势统计（2026-12-22，回答「成交量+哪个时段放量能否预测当日强弱/正T反T」）。

数据：新浪 30 分钟 K（`intraday.fetch_m5(code, n=1023, scale="30")`，约 128 个交易日，
覆盖 4 大指数 + 588170）。30m 一天 8 根：10:00/10:30/11:00/11:30/13:30/14:00/14:30/15:00。

统计（全部无未来函数，只用当日当时及之前数据）：
  1) 开盘 30 分钟量能分档（相对前 20 日同一时段均量）：
       缩量 <0.7 / 平量 0.7~1.3 / 放量 >1.3
     × 开盘 30 分钟方向（涨/跌）→ 当日收阳率、10:00 后剩余时段收益、先低后高(正T) / 先高后低(反T) 占比。
  2) 各时段放量分档（该时段量 / 前 20 日同一时段均量）：看该时段之后（下一根 / 至收盘 / 次日）
     的平均收益与上涨概率 → 哪个时段放量偏强/偏弱。
  3) 上午累计量能（前 4 根 = 09:30~11:30）相对前 20 日同期：判断午后/尾盘走强概率。
  4) 指数自身日高/日低所在时段分布（正T/反T 时段环境）。

用法：python smalltools/market/volume_timing_stats.py [--no-fetch]
产物：data/stats/volume_timing_stats_latest.json + data/stats_archive/volume_timing_stats.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import OrderedDict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT_LATEST = os.path.join(ROOT, "data", "stats", "volume_timing_stats_latest.json")
OUT_ARCHIVE = os.path.join(ROOT, "data", "stats_archive", "volume_timing_stats.json")
CACHE = os.path.join(ROOT, "data", "cache", "volume_timing_30m.json")

CODES = OrderedDict([
    ("sh000001", "上证指数"), ("sz399001", "深证成指"),
    ("sz399006", "创业板指"), ("sh000688", "科创50"),
    ("sh588170", "科创半导体ETF华夏"),
])
SLOTS = ["09:30-10:00", "10:00-10:30", "10:30-11:00", "11:00-11:30",
         "13:00-13:30", "13:30-14:00", "14:00-14:30", "14:30-15:00"]
SLOT_HHMM = ["1000", "1030", "1100", "1130", "1330", "1400", "1430", "1500"]


def _slot_idx(hhmm):
    for i, h in enumerate(SLOT_HHMM):
        if hhmm <= h:
            return i
    return len(SLOT_HHMM) - 1


def _fetch(code):
    from intraday import intraday as I
    I._MEMO.clear()
    return I.fetch_m5(code, n=1023, scale="30")


def _load_bars(no_fetch=False):
    try:
        with open(CACHE, encoding="utf-8") as f:
            c = json.load(f)
        if c.get("date") == time.strftime("%Y-%m-%d"):
            return c.get("bars") or {}
    except Exception:  # noqa: BLE001
        pass
    bars = {}
    for code in CODES:
        try:
            bars[code] = _fetch(code)
        except Exception as e:  # noqa: BLE001
            print("  [skip] %s: %s" % (code, str(e)[:80]))
            bars[code] = []
    if any(bars.values()):
        try:
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            with open(CACHE, "w", encoding="utf-8") as f:
                json.dump({"date": time.strftime("%Y-%m-%d"), "bars": bars}, f)
        except Exception:  # noqa: BLE001
            pass
    return bars


def _days(bars):
    """30m bars → OrderedDict{date: [slot, ...]}，每 slot=[hhmm, open, high, low, close, vol]。"""
    by = {}
    for b in bars or []:
        day = str(b.get("day") or "")[:10]
        hhmm = str(b.get("day") or "")[11:16].replace(":", "")
        if len(day) != 10 or len(hhmm) != 4:
            continue
        try:
            row = [hhmm, float(b["open"]), float(b["high"]), float(b["low"]),
                   float(b["close"]), float(b.get("vol") or 0)]
        except (KeyError, TypeError, ValueError):
            continue
        if row[4] <= 0:
            continue
        by.setdefault(day, []).append(row)
    out = OrderedDict()
    for d in sorted(by):
        bs = sorted(by[d], key=lambda r: r[0])
        if len(bs) >= 4:
            out[d] = bs
    return out


def _pct(vals, cond):
    xs = list(vals)
    if not xs:
        return None
    return round(100.0 * sum(1 for x in xs if cond(x)) / len(xs), 1)


def _mean(xs):
    xs = list(xs)
    return round(sum(xs) / len(xs), 3) if xs else None


def _build_days(by_day):
    """逐日特征 + 前向收益（只用当日当时及之前）。"""
    rows = []
    prev_close = None
    hist = []  # 过去交易日的 slot vols（用于同时段均量，严格只用之前的日子）
    for d, bs in by_day.items():
        full = [None] * 8
        for r in bs:
            full[_slot_idx(r[0])] = r
        if not any(full):
            prev_close = bs[-1][4]
            hist.append([r[5] for r in bs])
            continue
        first = next(r for r in full if r)
        last = [r for r in full if r][-1]
        # 同时段前 20 日均量（仅用历史）
        slot_avg = []
        for i in range(8):
            hv = [h[i] for h in hist[-20:] if i < len(h) and h[i] > 0]
            slot_avg.append(sum(hv) / len(hv) if hv else 0.0)
        # 日高/日低所在时段
        hi_i = lo_i = None
        hi_v, lo_v = -1, 1e18
        for i, r in enumerate(full):
            if not r:
                continue
            if r[2] > hi_v:
                hi_v, hi_i = r[2], i
            if r[3] < lo_v:
                lo_v, lo_i = r[3], i
        day_open, day_close = first[1], last[4]
        chg = ((day_close / prev_close - 1) * 100) if prev_close else None
        rest = ((day_close / first[4] - 1) * 100) if first[4] else None
        f30_ret = ((first[4] / first[1] - 1) * 100) if first[1] else None
        f30_vr = (first[5] / slot_avg[0]) if slot_avg[0] > 0 else None
        # 逐时段相对量 + 该时段之后至收盘收益 / 下一时段收益
        slot_vr = []
        for i, r in enumerate(full):
            slot_vr.append((r[5] / slot_avg[i]) if (r and slot_avg[i] > 0) else None)
        fwd_rest = []
        fwd_next = []
        for i in range(8):
            if i >= 7 or not full[i]:
                fwd_rest.append(None)
                fwd_next.append(None)
                continue
            nxt = next((full[j] for j in range(i + 1, 8) if full[j]), None)
            fwd_next.append(((nxt[4] / full[i][4] - 1) * 100) if (nxt and full[i][4]) else None)
            fwd_rest.append(((day_close / full[i][4] - 1) * 100) if full[i][4] else None)
        am_v = sum(r[5] for r in full[:4] if r)
        am_avg = sum(slot_avg[:4])
        am_vr = (am_v / am_avg) if am_avg > 0 else None
        rows.append({
            "date": d, "chg": chg, "day_open": day_open, "day_close": day_close,
            "rest_ret": rest, "f30_ret": f30_ret, "f30_vr": f30_vr,
            "slot_vr": slot_vr, "fwd_rest": fwd_rest, "fwd_next": fwd_next,
            "am_vr": am_vr, "hi_i": hi_i, "lo_i": lo_i,
            "low_first": (lo_i is not None and hi_i is not None and lo_i < hi_i),
            "high_first": (lo_i is not None and hi_i is not None and hi_i < lo_i),
            "same_slot": (lo_i is not None and hi_i is not None and hi_i == lo_i),
            "close_pos": (((day_close - lo_v) / (hi_v - lo_v)) if hi_v > lo_v else 0.5),
            "prev_close": prev_close, "hist": [r[5] for r in bs],
        })
        prev_close = day_close
        hist.append([r[5] for r in bs])
    return rows


def _bucket_vr(vr):
    if vr is None:
        return None
    if vr < 0.7:
        return "缩量(<0.7)"
    if vr > 1.3:
        return "放量(>1.3)"
    return "平量(0.7~1.3)"


def _summarize(rows):
    # ── 1) 开盘30分钟量能 × 方向 ──
    f30 = OrderedDict()
    for vr_b in ("缩量(<0.7)", "平量(0.7~1.3)", "放量(>1.3)"):
        for dir_b in ("涨", "跌"):
            xs = [r for r in rows if _bucket_vr(r["f30_vr"]) == vr_b
                  and r["f30_ret"] is not None
                  and (("涨" if r["f30_ret"] > 0 else "跌") == dir_b)]
            if not xs:
                continue
            key = "%s·%s" % (vr_b, dir_b)
            f30[key] = {
                "n": len(xs),
                "当日收阳率%": _pct(xs, lambda r: r["day_close"] > r["day_open"]),
                "当日均涨%": _mean(r["chg"] for r in xs if r["chg"] is not None),
                "10点后均涨%": _mean(r["rest_ret"] for r in xs if r["rest_ret"] is not None),
                "10点后上涨概率%": _pct((r["rest_ret"] for r in xs if r["rest_ret"] is not None),
                                    lambda x: x > 0),
                "正T环境(先低后高)%": _pct(xs, lambda r: r["low_first"]),
                "反T环境(先高后低)%": _pct(xs, lambda r: r["high_first"]),
                "收盘位于日内区间位置(0~1)": _mean(r["close_pos"] for r in xs),
            }
    # ── 2) 各时段放量分档 → 后续收益 ──
    slots_tbl = OrderedDict()
    for i, name in enumerate(SLOTS):
        if i == 7:
            continue
        d = OrderedDict()
        for tag, cond in (("放量(>1.3)", lambda v: v is not None and v > 1.3),
                          ("缩量(<0.7)", lambda v: v is not None and v < 0.7),
                          ("平量(0.7~1.3)", lambda v: v is not None and 0.7 <= v <= 1.3)):
            xs = [r for r in rows if cond(r["slot_vr"][i])]
            if not xs:
                continue
            nr = [r["fwd_next"][i] for r in xs if r["fwd_next"][i] is not None]
            fr = [r["fwd_rest"][i] for r in xs if r["fwd_rest"][i] is not None]
            d[tag] = {
                "n": len(xs),
                "下一时段均涨%": _mean(nr),
                "下一时段上涨概率%": _pct(nr, lambda x: x > 0),
                "该时段后至收盘均涨%": _mean(fr),
                "该时段后至收盘上涨概率%": _pct(fr, lambda x: x > 0),
            }
        if d:
            slots_tbl[name] = d
    # ── 3) 上午量能 → 午后/收盘 ──
    am = OrderedDict()
    for vr_b in ("缩量(<0.7)", "平量(0.7~1.3)", "放量(>1.3)"):
        xs = [r for r in rows if _bucket_vr(r["am_vr"]) == vr_b]
        if not xs:
            continue
        am[vr_b] = {
            "n": len(xs),
            "当日均涨%": _mean(r["chg"] for r in xs if r["chg"] is not None),
            "当日收阳率%": _pct(xs, lambda r: r["day_close"] > r["day_open"]),
            "上午后(11:30→收盘)均涨%": _mean(r["fwd_rest"][3] for r in xs if r["fwd_rest"][3] is not None),
            "正T环境(先低后高)%": _pct(xs, lambda r: r["low_first"]),
            "反T环境(先高后低)%": _pct(xs, lambda r: r["high_first"]),
        }
    # ── 4) 日高/日低时段分布 ──
    hi_dist = {SLOTS[i]: _pct(rows, lambda r, i=i: r["hi_i"] == i) for i in range(8)}
    lo_dist = {SLOTS[i]: _pct(rows, lambda r, i=i: r["lo_i"] == i) for i in range(8)}
    overall = {
        "n_days": len(rows),
        "正T环境(先低后高)%": _pct(rows, lambda r: r["low_first"]),
        "反T环境(先高后低)%": _pct(rows, lambda r: r["high_first"]),
        "同日同段%": _pct(rows, lambda r: r["same_slot"]),
        "日高时段分布%": hi_dist,
        "日低时段分布%": lo_dist,
    }
    return {"overall": overall, "open30_volume_x_dir": f30,
            "slot_volume_forward": slots_tbl, "morning_volume": am}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    a = ap.parse_args()
    bars = _load_bars(a.no_fetch)
    res = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "source": "新浪 30m K（fetch_m5 scale=30，n<=1023 ≈ 128 交易日）",
           "slots": SLOTS, "codes": OrderedDict()}
    for code, name in CODES.items():
        by_day = _days(bars.get(code) or [])
        rows = _build_days(by_day)
        if not rows:
            continue
        res["codes"][code] = {"name": name, "range": [rows[0]["date"], rows[-1]["date"]],
                              "n_days": len(rows), **_summarize(rows)}
        print("== %s %s (%s ~ %s, n=%d)" % (code, name, rows[0]["date"], rows[-1]["date"], len(rows)))
        s = res["codes"][code]
        print("   整体 正T环境=%.1f%% 反T环境=%.1f%% | 日低在开盘30m=%.1f%% 日高在开盘30m=%.1f%%" % (
            s["overall"]["正T环境(先低后高)%"] or 0, s["overall"]["反T环境(先高后低)%"] or 0,
            s["overall"]["日低时段分布%"]["09:30-10:00"] or 0,
            s["overall"]["日高时段分布%"]["09:30-10:00"] or 0))
        for k, v in s["open30_volume_x_dir"].items():
            print("   开盘30m %-16s n=%-3d 收阳%5.1f%% 全天%+6.2f%% 10点后%+6.2f%%(涨%5.1f%%) 正T%5.1f%% 反T%5.1f%%" % (
                k, v["n"], v["当日收阳率%"] or 0, v["当日均涨%"] or 0,
                v["10点后均涨%"] or 0, v["10点后上涨概率%"] or 0,
                v["正T环境(先低后高)%"] or 0, v["反T环境(先高后低)%"] or 0))
    os.makedirs(os.path.dirname(OUT_LATEST), exist_ok=True)
    os.makedirs(os.path.dirname(OUT_ARCHIVE), exist_ok=True)
    for p in (OUT_LATEST, OUT_ARCHIVE):
        with open(p, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    print("->", OUT_LATEST)


if __name__ == "__main__":
    main()
