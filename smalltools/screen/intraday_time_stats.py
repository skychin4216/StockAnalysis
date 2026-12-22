# -*- coding: utf-8 -*-
"""持仓 / 巡诊（做T记录）股票 + 对应大盘：日内高低点时间段区域统计（2026-12-19）。

回答用户问题：「是否统计了持仓和巡诊股票的高点/低点时间段区域，叠加对应大盘，用于动态优化做T？」
之前没有；本脚本做第一版统计：
  · 股票池 = data/holdings.json 持仓 ∪ data/apk_picks/t_recs.jsonl（做T巡诊记录里的股票）
    （ETF 无 5 分钟源时自动跳过并记入 missing）。
  · 数据 = 新浪/腾讯 5 分钟 K（intraday.fetch_m5 n=1023 ≈ 近 21 交易日），按日切分：
      日高 = 当日最高价所在 5 分钟 bar；日低 = 当日最低价所在 bar；
      分 8 个时段：09:30-10:00 / 10:00-10:30 / 10:30-11:00 / 11:00-11:30 /
                  13:00-13:30 / 13:30-14:00 / 14:00-14:30 / 14:30-15:00。
      先后顺序：低点时段 < 高点时段 = 先低后高（正T：先买后卖）；
                低点时段 > 高点时段 = 先高后低（反T：先卖后买）；同段=同段。
  · 叠加大盘：每只票按所属板块选基准指数（688/689→科创50 sh000688，300/301→创业板 sz399006，
    其余→上证 sh000001）；当日指数涨跌 ≥+0.3% = 走强，≤-0.3% = 走弱，否则震荡。
    统计「大盘走强/震荡/走弱」三态下：个股日高/日低落在各时段的占比、先低后高/先高后低占比。
  · 另统计 4 大指数自身的日高/日低时段分布（按自身当日涨跌分档）。

产物：data/stats/intraday_time_stats.json
用法：python -m smalltools.screen.intraday_time_stats [--n 1023]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, OrderedDict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = os.path.join(ROOT, "data", "stats", "intraday_time_stats.json")
REGIONS = ["09:30-10:00", "10:00-10:30", "10:30-11:00", "11:00-11:30",
           "13:00-13:30", "13:30-14:00", "14:00-14:30", "14:30-15:00"]
REG_MID = [15, 45, 75, 105, 195, 225, 255, 285]     # 相对 09:30 的分钟（午休不计）
INDEXES = OrderedDict([
    ("sh000001", "上证"), ("sz399001", "深证成指"),
    ("sz399006", "创业板"), ("sh000688", "科创50"),
])


def _bucket(hhmm: str) -> int:
    h, m = int(hhmm[:2]), int(hhmm[3:5])
    t = h * 60 + m
    if t <= 600:
        return 0
    if t <= 630:
        return 1
    if t <= 660:
        return 2
    if t <= 690:
        return 3
    if t <= 810:
        return 4
    if t <= 840:
        return 5
    if t <= 870:
        return 6
    return 7


def _board_index(code: str) -> str:
    c = "".join(ch for ch in str(code) if ch.isdigit())[-6:]
    if c.startswith(("688", "689")):
        return "sh000688"
    if c.startswith(("300", "301")):
        return "sz399006"
    return "sh000001"


def _day_stats(bars):
    """5分钟 bars → {date: {hi_b, lo_b, chg, range_pct}}。"""
    by_day = {}
    for b in bars or []:
        day = str(b.get("day") or "")[:10]
        hhmm = str(b.get("day") or "")[11:16]
        if len(day) != 10 or not hhmm:
            continue
        try:
            hi, lo, cl = float(b.get("high") or 0), float(b.get("low") or 0), float(b.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if hi <= 0 or lo <= 0:
            continue
        by_day.setdefault(day, []).append((hhmm, hi, lo, cl))
    out = OrderedDict()
    prev_close = None
    for day in sorted(by_day):
        bs = by_day[day]
        hi_t, hi_v = bs[0][0], bs[0][1]
        lo_t, lo_v = bs[0][0], bs[0][2]
        for hhmm, hi, lo, _cl in bs[1:]:
            if hi > hi_v:
                hi_t, hi_v = hhmm, hi
            if lo < lo_v:
                lo_t, lo_v = hhmm, lo
        close = bs[-1][3]
        chg = ((close / prev_close - 1) * 100.0) if prev_close else None
        rng = (hi_v / lo_v - 1) * 100.0 if lo_v > 0 else 0.0
        out[day] = {"hi_b": _bucket(hi_t), "lo_b": _bucket(lo_t),
                    "hi_t": hi_t, "lo_t": lo_t, "chg": chg, "range_pct": rng}
        prev_close = close
    return out


def _regime(chg):
    if chg is None:
        return None
    if chg >= 0.3:
        return "走强"
    if chg <= -0.3:
        return "走弱"
    return "震荡"


def _dist(counter: Counter, n: int):
    return {REGIONS[i]: round(counter.get(i, 0) * 100.0 / n, 1) for i in range(8)} if n else {}


def _agg(rows):
    """rows: [(hi_b, lo_b, chg_index, regime)] → 分布 + 先后顺序。"""
    n = len(rows)
    if not n:
        return {"n": 0}
    hc, lc = Counter(), Counter()
    low_first = high_first = same = 0
    hsum = lsum = 0.0
    for hi_b, lo_b, _chg, _reg in rows:
        hc[hi_b] += 1
        lc[lo_b] += 1
        hsum += REG_MID[hi_b]
        lsum += REG_MID[lo_b]
        if lo_b < hi_b:
            low_first += 1
        elif lo_b > hi_b:
            high_first += 1
        else:
            same += 1
    def _mean_min(x):
        # 相对 09:30 的分钟 → HH:MM
        t = 9 * 60 + 30 + int(round(x))
        if t >= 11 * 60 + 30:
            t += 90
        return "%02d:%02d" % (t // 60, t % 60)
    return {
        "n": n,
        "high_region_pct": _dist(hc, n),
        "low_region_pct": _dist(lc, n),
        "high_mean_time": _mean_min(hsum / n),
        "low_mean_time": _mean_min(lsum / n),
        "low_first_pct": round(low_first * 100.0 / n, 1),
        "high_first_pct": round(high_first * 100.0 / n, 1),
        "same_region_pct": round(same * 100.0 / n, 1),
    }


def _load_codes():
    names = {}
    try:
        for h in json.load(open(os.path.join(ROOT, "data", "holdings.json"), encoding="utf-8")) or []:
            c = str(h.get("code") or "")[-6:]
            if c:
                names[c] = {"name": h.get("name") or c, "src": "持仓"}
    except Exception:  # noqa: BLE001
        pass
    try:
        for ln in open(os.path.join(ROOT, "data", "apk_picks", "t_recs.jsonl"), encoding="utf-8"):
            ln = ln.strip()
            if not ln:
                continue
            o = json.loads(ln)
            c = str(o.get("stock_code") or "").strip()
            if not c:
                continue
            bare = c[-6:]
            if bare not in names:
                names[bare] = {"name": o.get("stock_name") or c, "src": "巡诊"}
    except Exception:  # noqa: BLE001
        pass
    return names


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1023, help="5m bars 数（上限1023≈21交易日）")
    a = ap.parse_args()
    from intraday import intraday as I
    codes = _load_codes()
    # 1) 基准指数
    idx_stats = {}
    for ic in list(INDEXES.keys()):
        bars = I.fetch_m5(ic, n=a.n)
        if bars:
            idx_stats[ic] = _day_stats(bars)
    # 2) 个股
    stock_days = {}
    missing = []
    for bare, meta in codes.items():
        bars = I.fetch_m5(bare, n=a.n)
        if not bars:
            missing.append("%s(%s)" % (meta["name"], bare))
            continue
        ds = _day_stats(bars)
        if ds:
            stock_days[bare] = (meta, ds)
    # 3) 聚合
    overall_rows, by_reg = [], {}
    per_stock = {}
    for bare, (meta, ds) in stock_days.items():
        idx = _board_index(bare)
        ids = idx_stats.get(idx) or {}
        rows = []
        for day, st in ds.items():
            if st["range_pct"] <= 0.05:
                continue
            ichg = (ids.get(day) or {}).get("chg")
            reg = _regime(ichg)
            if reg is None:
                continue
            row = (st["hi_b"], st["lo_b"], ichg, reg)
            rows.append(row)
            overall_rows.append(row)
            by_reg.setdefault(reg, []).append(row)
        if rows:
            per_stock[bare] = {"name": meta["name"], "src": meta["src"],
                               "index": idx, "n_days": len(rows), **_agg(rows)}
    # 指数自身日高/低分布（按自身涨跌分档）
    idx_out = {}
    for ic, ds in idx_stats.items():
        rows = [(st["hi_b"], st["lo_b"], st["chg"], _regime(st["chg"]))
                for day, st in ds.items() if st["range_pct"] > 0.02 and st["chg"] is not None]
        idx_out[ic] = {"name": INDEXES[ic], "all": _agg(rows),
                       "by_regime": {r: _agg([x for x in rows if x[3] == r])
                                     for r in ("走强", "震荡", "走弱")}}
    res = {
        "generated_at": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "source": "sina/tencent 5m K (fetch_m5), 近%d根≈21交易日" % a.n,
        "regions": REGIONS,
        "n_stocks": len(stock_days), "missing": missing,
        "stocks": {"overall": _agg(overall_rows),
                   "by_market_regime": {r: _agg(by_reg.get(r, []))
                                        for r in ("走强", "震荡", "走弱")}},
        "indexes": idx_out,
        "per_stock": per_stock,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    so = res["stocks"]["overall"]
    print("样本股票 %d 只（缺分钟源 %d 只：%s）｜股票-日样本 %d"
          % (len(stock_days), len(missing), ",".join(missing[:8]), so.get("n", 0)))
    print("全体：日高均时 %s｜日低均时 %s｜先低后高(正T) %.1f%% / 先高后低(反T) %.1f%% / 同段 %.1f%%"
          % (so.get("high_mean_time"), so.get("low_mean_time"),
             so.get("low_first_pct", 0), so.get("high_first_pct", 0), so.get("same_region_pct", 0)))
    print("日高时段占比：", {k: v for k, v in so.get("high_region_pct", {}).items() if v > 0})
    print("日低时段占比：", {k: v for k, v in so.get("low_region_pct", {}).items() if v > 0})
    for r in ("走强", "震荡", "走弱"):
        x = res["stocks"]["by_market_regime"][r]
        if x.get("n"):
            hd = {k: v for k, v in x["high_region_pct"].items() if v >= 12}
            ld = {k: v for k, v in x["low_region_pct"].items() if v >= 12}
            print("大盘%s n=%d：高均%s 低均%s｜先低后高%.1f%% 先高后低%.1f%%｜高%s｜低%s"
                  % (r, x["n"], x["high_mean_time"], x["low_mean_time"],
                     x["low_first_pct"], x["high_first_pct"], hd, ld))
    for ic, v in idx_out.items():
        x = v["all"]
        print("指数 %s：n=%d 高均%s 低均%s｜先低后高%.1f%% 先高后低%.1f%%｜高%s"
              % (v["name"], x.get("n", 0), x.get("high_mean_time"), x.get("low_mean_time"),
                 x.get("low_first_pct", 0), x.get("high_first_pct", 0),
                 {k: p for k, p in x.get("high_region_pct", {}).items() if p >= 12}))
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
