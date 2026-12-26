# -*- coding: utf-8 -*-
"""红利/低波 ETF + 高息周期股 入场位置统计（2026-12-26）

回答两个问题（只用历史日线，无未来函数）：
  1. 红利/低波 ETF：当前处在历史什么位置？按「上证指数位置」和「ETF 自身位置」
     分组看未来 20/60/120/250 交易日收益、胜率与相对上证超额；
  2. 高息且有周期性的股票：当前有哪些候选？按「上证位置」和「个股自身位置」
     （60 日位置 / 250 日位置 / 距 250 日高回撤）分组看未来收益。

数据源：
  - A 股 / 指数日线：data/kline_store.json（§146 全池重建后的干净库）
  - 红利/低波 ETF 日线：腾讯 newfqkline（前复权，缓存 data/cache/dividend_etf_kline.json）
  - ETF 名单与成交额：data/cache/dividend_etf_list.json（东财 ETF 列表 2026-12-25 快照）
  - 高息池与 TTM 分红：dividend_watch.POOL_GROUPS + data/cache/_dividend_cache.json

口径：
  - 前向收益 = 信号日收盘买入、第 H 个交易日收盘卖出（前复权，含分红回补；不含费用滑点）
  - 超额 = ETF/个股前向收益 − 上证指数同期前向收益
  - 股票样本窗口 2021-01-01 起（避开 53 只高分红票 2016 年前加法复权负收盘）
  - ETF 样本窗口 2015-01-01 起
  - 每 STEP=5 个交易日采样一次（降低重叠）；n 为「样本日」数，不是独立交易笔数
  - 数据卫生：剔除 close<=0、单日 |涨跌|>21%（ETF 25%）的坏点所在持有窗口

用法：
    python smalltools/dividend/dividend_entry_bt.py                # 用已有缓存计算并落盘
    python smalltools/dividend/dividend_entry_bt.py --refresh-etf  # 先补抓/更新 ETF 日线
    python smalltools/dividend/dividend_entry_bt.py --no-write     # 只看结果不落盘
"""
import argparse
import json
import math
import os
import statistics
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for path in (TOOLS, ROOT):
    if path not in sys.path:
        sys.path.insert(0, path)

from kline import kline_store as ks  # noqa: E402
from dividend import dividend_watch as dw  # noqa: E402

CACHE_DIR = os.path.join(ROOT, "data", "cache")
ETF_LIST_CACHE = os.path.join(CACHE_DIR, "dividend_etf_list.json")
ETF_KLINE_CACHE = os.path.join(CACHE_DIR, "dividend_etf_kline.json")
DIV_CACHE = os.path.join(CACHE_DIR, "_dividend_cache.json")
WATCH_JSON = os.path.join(ROOT, "data", "picks", "dividend_watch.json")
OUT_LOWVOL = os.path.join(ROOT, "data", "stats_archive", "dividend_lowvol_etf_entry.json")
OUT_CYC = os.path.join(ROOT, "data", "stats_archive", "dividend_cyclical_stock_entry.json")

# 主力红利/低波 ETF（按 2026-12-25 成交额排序，组别=低波红利/普通红利）
ETF_MAIN = [
    ("sh512890", "红利低波ETF华泰柏瑞", "低波红利"),
    ("sh515100", "红利低波100ETF景顺", "低波红利"),
    ("sh515450", "红利低波50ETF南方", "低波红利"),
    ("sh563020", "红利低波ETF易方达", "低波红利"),
    ("sz159547", "红利低波ETF华夏", "低波红利"),
    ("sz159307", "红利低波100ETF博时", "低波红利"),
    ("sh515300", "300红利低波ETF嘉实", "低波红利"),
    ("sh510880", "红利ETF华泰柏瑞", "普通红利"),
    ("sh515080", "中证红利ETF招商", "普通红利"),
    ("sh515180", "红利ETF易方达", "普通红利"),
    ("sh510720", "红利国企ETF国泰", "普通红利"),
    ("sh561580", "央企红利ETF华泰柏瑞", "普通红利"),
]

CYCLICAL_SECTORS = ("煤炭", "石油", "钢铁", "建材", "化工资源", "有色")
HORIZONS = (20, 60, 120, 250)
STEP = 5
ETF_BT_START = "2015-01-01"
STOCK_START = "2021-01-01"
MIN_STOCK_BARS = 260
MIN_YIELD = 4.0          # 高息门槛：TTM 股息率 >= 4%
MAX_DAILY_MOVE = 0.21    # 个股单日 |涨跌| 超过 21% 视为坏点
MAX_DAILY_MOVE_ETF = 0.25


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)


def http_json(url, timeout=20, retries=5):
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            raw = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")
            return json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise last


def fetch_etf_kline(code, start="2008-01-01", end=None):
    """腾讯 newfqkline 前复权日线，按 640 根向前翻页。"""
    end = end or date.today().isoformat()
    rows = []
    cur_end = end
    for page in range(30):
        url = ("https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
               "?param=%s,day,%s,%s,640,qfq" % (code, start, cur_end))
        doc = http_json(url)
        node = (doc.get("data") or {}).get(code) or {}
        arr = node.get("qfqday") or node.get("day") or []
        if not arr:
            break
        rows = list(arr) + rows
        first = str(arr[0][0])
        if first <= start:
            break
        cur_end = (date.fromisoformat(first) - timedelta(days=1)).isoformat()
        time.sleep(0.2)
    by_date = {}
    for row in rows:
        try:
            day = str(row[0])
            open_p, close_p, high_p, low_p = float(row[1]), float(row[2]), float(row[3]), float(row[4])
            vol = float(row[5] or 0)
        except (TypeError, ValueError, IndexError):
            continue
        if close_p > 0 and high_p >= low_p > 0:
            by_date[day] = [day, open_p, close_p, high_p, low_p, vol]
    return [by_date[d] for d in sorted(by_date)]


def refresh_etf_cache(full=False):
    cache = read_json(ETF_KLINE_CACHE) or {}
    rows = cache.get("rows") or {}
    for code, name, group in ETF_MAIN:
        if not full and rows.get(code):
            continue
        try:
            data = fetch_etf_kline(code)
            if data:
                rows[code] = data
                print("[etf] %s %s -> %d bars (%s ~ %s)" % (
                    code, name, len(data), data[0][0], data[-1][0]))
        except Exception as exc:  # noqa: BLE001
            print("[etf] WARN %s fetch failed: %s" % (code, exc))
        write_json(ETF_KLINE_CACHE, {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "tencent newfqkline qfq",
            "rows": rows,
        })
    return rows


def snaps_from_etf(bars):
    out = []
    for row in bars or []:
        try:
            out.append({"date": str(row[0]), "close": float(row[2]),
                        "high": float(row[3]), "low": float(row[4])})
        except (TypeError, ValueError, IndexError):
            continue
    return [s for s in out if s["close"] > 0 and s["high"] >= s["low"] > 0]


def metrics_series(snaps):
    """逐日位置/均线/波动率（只用 t 及之前数据）。"""
    n = len(snaps)
    closes = [s["close"] for s in snaps]
    highs = [s["high"] for s in snaps]
    lows = [s["low"] for s in snaps]
    out = []
    for i in range(n):
        m = {"date": snaps[i]["date"], "close": closes[i]}
        if i >= 20:
            m["ma20"] = sum(closes[i - 19:i + 1]) / 20.0
            m["ret20"] = (closes[i] / closes[i - 20] - 1.0) * 100
            rets = [closes[k] / closes[k - 1] - 1.0 for k in range(i - 19, i + 1) if closes[k - 1] > 0]
            if len(rets) >= 15:
                m["vol20"] = statistics.pstdev(rets) * math.sqrt(252.0) * 100
        if i >= 60:
            m["ma60"] = sum(closes[i - 59:i + 1]) / 60.0
            m["ret60"] = (closes[i] / closes[i - 60] - 1.0) * 100
            lo, hi = min(lows[i - 59:i + 1]), max(highs[i - 59:i + 1])
            if hi > lo:
                m["pos60"] = (closes[i] - lo) / (hi - lo)
        if i >= 250:
            m["ma250"] = sum(closes[i - 249:i + 1]) / 250.0
            m["ret250"] = (closes[i] / closes[i - 250] - 1.0) * 100
            lo, hi = min(lows[i - 249:i + 1]), max(highs[i - 249:i + 1])
            if hi > lo:
                m["pos250"] = (closes[i] - lo) / (hi - lo)
            if hi > 0:
                m["dd250"] = closes[i] / hi - 1.0
            m["above250"] = closes[i] > m["ma250"]
        out.append(m)
    return out


def bad_prefix(closes, max_move=MAX_DAILY_MOVE):
    pref = [0] * (len(closes) + 1)
    for i in range(len(closes)):
        bad = closes[i] <= 0
        if i > 0 and closes[i - 1] > 0:
            chg = closes[i] / closes[i - 1] - 1.0
            if abs(chg) > max_move:
                bad = True
        pref[i + 1] = pref[i] + (1 if bad else 0)
    return pref


def window_clean(pref, i, j):
    return pref[j + 1] - pref[i + 1] == 0


def bucket_pos(x):
    if x is None:
        return None
    if x < 0.2:
        return "0-20%"
    if x < 0.4:
        return "20-40%"
    if x < 0.6:
        return "40-60%"
    if x < 0.8:
        return "60-80%"
    return "80-100%"


def bucket_pos_coarse(x):
    if x is None:
        return None
    if x < 0.3:
        return "低位<30%"
    if x < 0.6:
        return "中位30-60%"
    if x < 0.8:
        return "偏高60-80%"
    return "高位>=80%"


def bucket_dd(x):
    if x is None:
        return None
    dd = -x
    if dd < 0.05:
        return "距年高<5%"
    if dd < 0.10:
        return "回撤5-10%"
    if dd < 0.15:
        return "回撤10-15%"
    if dd < 0.20:
        return "回撤15-20%"
    return "回撤>20%"


def bucket_dd_coarse(x):
    if x is None:
        return None
    dd = -x
    if dd < 0.10:
        return "距年高<10%"
    if dd < 0.20:
        return "回撤10-20%"
    return "回撤>20%"


def bucket_yield(y):
    if y is None:
        return None
    if y < 4.0:
        return "<4%"
    if y < 5.0:
        return "4-5%"
    if y < 6.0:
        return "5-6%"
    return ">=6%"


def forward_returns(series, pref, i):
    out = {}
    clean_upto = {}
    for h in HORIZONS:
        j = i + h
        if j < len(series) and window_clean(pref, i, j):
            base = series[i]["close"]
            if base > 0:
                out["fwd%d" % h] = (series[j]["close"] / base - 1.0) * 100.0
                clean_upto[h] = j
    return out


def stat_block(rows):
    out = {}
    for h in HORIZONS:
        vals, excess = [], []
        for row in rows:
            v = row.get("fwd%d" % h)
            if v is None:
                continue
            vals.append(v)
            e = row.get("exc%d" % h)
            if e is not None:
                excess.append(e)
        if not vals:
            continue
        out["h%d" % h] = {
            "n": len(vals),
            "mean": round(statistics.fmean(vals), 2),
            "median": round(statistics.median(vals), 2),
            "win": round(sum(1 for v in vals if v > 0) / len(vals) * 100.0, 1),
            "excess": round(statistics.fmean(excess), 2) if excess else None,
            "excess_win": round(sum(1 for e in excess if e > 0) / len(excess) * 100.0, 1) if excess else None,
        }
    return out


def grouped(rows, key_fn):
    buckets = {}
    for row in rows:
        key = key_fn(row)
        if key is None:
            continue
        buckets.setdefault(key, []).append(row)
    return {k: stat_block(v) for k, v in buckets.items()}


def bucket_table(rows, spec_list):
    """spec_list: [(key, key_fn)] -> {key: stat_block}"""
    out = {}
    for key, fn in spec_list:
        out[key] = grouped(rows, fn)
    return out


def index_snapshot(idx_series):
    last = idx_series[-1]
    snap = {
        "date": last["date"],
        "close": round(last["close"], 2),
        "pos60": round(last["pos60"], 3) if last.get("pos60") is not None else None,
        "pos250": round(last["pos250"], 3) if last.get("pos250") is not None else None,
        "dd250": round(last["dd250"], 3) if last.get("dd250") is not None else None,
        "above250": last.get("above250"),
        "ma20": round(last["ma20"], 2) if last.get("ma20") else None,
        "ma60": round(last["ma60"], 2) if last.get("ma60") else None,
        "ma250": round(last["ma250"], 2) if last.get("ma250") else None,
        "ret20": round(last["ret20"], 2) if last.get("ret20") is not None else None,
        "ret60": round(last["ret60"], 2) if last.get("ret60") is not None else None,
        "ret250": round(last["ret250"], 2) if last.get("ret250") is not None else None,
    }
    snap["zone"] = {
        "pos60": bucket_pos(last.get("pos60")),
        "pos250": bucket_pos(last.get("pos250")),
        "dd250": bucket_dd(last.get("dd250")),
        "above250": "站上年线" if last.get("above250") else "年线下方",
    }
    return snap


def index_bench(idx_series, idx_pref, idx_by_date):
    cache = {}

    def bench_for(day):
        if day in cache:
            return cache[day]
        idx_i = idx_by_date.get(day)
        if idx_i is None:
            cache[day] = {}
            return {}
        cache[day] = forward_returns(idx_series, idx_pref, idx_i)
        return cache[day]

    return bench_for


def build_etf_section(store, etf_rows, etf_meta, idx_series, idx_pref, idx_by_date):
    bench_for = index_bench(idx_series, idx_pref, idx_by_date)
    rows = []
    snapshot = []
    skipped = 0
    for code, name, group in ETF_MAIN:
        snaps = snaps_from_etf(etf_rows.get(code) or [])
        if len(snaps) < MIN_STOCK_BARS:
            continue
        series = metrics_series(snaps)
        pref = bad_prefix([s["close"] for s in snaps], MAX_DAILY_MOVE_ETF)
        first_i = None
        for i, m in enumerate(series):
            if m["date"] >= ETF_BT_START and m.get("pos250") is not None:
                first_i = i
                break
        if first_i is None:
            continue
        for i in range(first_i, len(series)):
            if (i - first_i) % STEP != 0:
                continue
            m = series[i]
            bench = bench_for(m["date"])
            if not bench:
                continue
            fwd = forward_returns(series, pref, i)
            if not fwd:
                skipped += 1
                continue
            row = {
                "code": code, "name": name, "group": group, "date": m["date"],
                "idx_pos60": None, "idx_pos250": None, "idx_dd250": None,
                "idx_above250": None,
                "etf_pos60": m.get("pos60"), "etf_pos250": m.get("pos250"),
                "etf_dd250": m.get("dd250"), "etf_above250": m.get("above250"),
            }
            idx_i = idx_by_date.get(m["date"])
            if idx_i is not None:
                im = idx_series[idx_i]
                row["idx_pos60"] = im.get("pos60")
                row["idx_pos250"] = im.get("pos250")
                row["idx_dd250"] = im.get("dd250")
                row["idx_above250"] = im.get("above250")
            for h in HORIZONS:
                fv = fwd.get("fwd%d" % h)
                if fv is not None:
                    row["fwd%d" % h] = fv
                    bv = bench.get("fwd%d" % h)
                    if bv is not None:
                        row["exc%d" % h] = fv - bv
            rows.append(row)
        last = series[-1]
        turnover = (etf_meta.get(code) or {}).get("turnover_yi")
        item = {
            "code": code, "name": name, "group": group, "asof": last["date"],
            "bars": len(snaps), "bars_start": snaps[0]["date"],
            "close": round(last["close"], 3),
            "ret20": round(last["ret20"], 2) if last.get("ret20") is not None else None,
            "ret60": round(last["ret60"], 2) if last.get("ret60") is not None else None,
            "ret250": round(last["ret250"], 2) if last.get("ret250") is not None else None,
            "pos60": round(last["pos60"], 3) if last.get("pos60") is not None else None,
            "pos250": round(last["pos250"], 3) if last.get("pos250") is not None else None,
            "dd250": round(last["dd250"], 3) if last.get("dd250") is not None else None,
            "above250": last.get("above250"),
            "ma20": round(last["ma20"], 3) if last.get("ma20") else None,
            "ma60": round(last["ma60"], 3) if last.get("ma60") else None,
            "ma250": round(last["ma250"], 3) if last.get("ma250") else None,
            "vol20": round(last["vol20"], 1) if last.get("vol20") is not None else None,
            "turnover_yi": turnover,
            "since_listing_ann": round(
                ((last["close"] / snaps[0]["close"]) ** (250.0 / max(1, len(snaps) - 1)) - 1.0) * 100.0, 2),
        }
        snapshot.append(item)

    timing = {}
    for scope, scope_rows in (
        ("全部", rows),
        ("低波红利", [r for r in rows if r["group"] == "低波红利"]),
        ("普通红利", [r for r in rows if r["group"] == "普通红利"]),
    ):
        timing[scope] = {
            "by_index_pos60": grouped(scope_rows, lambda r: bucket_pos(r["idx_pos60"])),
            "by_index_pos250": grouped(scope_rows, lambda r: bucket_pos(r["idx_pos250"])),
            "by_index_dd250": grouped(scope_rows, lambda r: bucket_dd(r["idx_dd250"])),
            "by_index_above250": grouped(
                scope_rows, lambda r: None if r["idx_above250"] is None else ("年线上" if r["idx_above250"] else "年线下")),
            "by_etf_pos60": grouped(scope_rows, lambda r: bucket_pos(r["etf_pos60"])),
            "by_etf_pos250": grouped(scope_rows, lambda r: bucket_pos(r["etf_pos250"])),
            "by_etf_dd250": grouped(scope_rows, lambda r: bucket_dd(r["etf_dd250"])),
            "by_etf_above250": grouped(
                scope_rows, lambda r: None if r["etf_above250"] is None else ("年线上" if r["etf_above250"] else "年线下")),
            "cross_index_pos60_x_etf_pos250": grouped(
                scope_rows,
                lambda r: None if bucket_pos_coarse(r["idx_pos60"]) is None or bucket_pos_coarse(r["etf_pos250"]) is None
                else bucket_pos_coarse(r["idx_pos60"]) + " × ETF " + bucket_pos_coarse(r["etf_pos250"])),
        }
    return {
        "universe": "红利/低波 ETF（主力 12 只，2015-01 起每 5 日采样）",
        "n_rows": len(rows),
        "skipped_bad_windows": skipped,
        "snapshot": snapshot,
        "timing": timing,
    }


def ttm_yield(recs, day_str, close):
    if not recs or close <= 0:
        return None
    end = date.fromisoformat(day_str)
    start = end - timedelta(days=365)
    total = 0.0
    found = False
    for rec in recs:
        try:
            d = date.fromisoformat(str(rec.get("date")))
        except ValueError:
            continue
        if start < d <= end:
            total += float(rec.get("dps") or 0)
            found = True
    if not found:
        return 0.0
    return total / close * 100.0


def build_stock_section(store, div_data, idx_series, idx_pref, idx_by_date):
    bench_for = index_bench(idx_series, idx_pref, idx_by_date)
    pool = []
    for sector in CYCLICAL_SECTORS:
        for bare in dw.POOL_GROUPS.get(sector, "").split():
            full = ("sh" if bare[0] in "56" else "sz") + bare
            pool.append((full, bare, sector))

    rows = []
    snapshot = []
    skipped = 0
    stock_count = 0
    missing = []
    for full, bare, sector in pool:
        item = store.get(full) or {}
        snaps_raw = item.get("snaps") or []
        snaps = [{"date": s["date"], "close": s["close"], "high": s["high"], "low": s["low"]}
                 for s in snaps_raw if s.get("close", 0) > 0 and s.get("high", 0) >= s.get("low", 0) > 0]
        recs = div_data.get(bare) or []
        if len(snaps) < MIN_STOCK_BARS:
            missing.append(full)
            continue
        stock_count += 1
        series = metrics_series(snaps)
        pref = bad_prefix([s["close"] for s in snaps], MAX_DAILY_MOVE)
        for i, m in enumerate(series):
            if m["date"] < STOCK_START or m.get("pos60") is None or m.get("pos250") is None:
                continue
            if (i - 0) % STEP != 0:
                continue
            yld = ttm_yield(recs, m["date"], m["close"])
            if yld is None:
                continue
            fwd = forward_returns(series, pref, i)
            bench = bench_for(m["date"])
            idx_i = idx_by_date.get(m["date"])
            if not fwd or not bench or idx_i is None:
                skipped += 1
                continue
            im = idx_series[idx_i]
            row = {
                "code": full, "sector": sector, "date": m["date"], "yield": yld,
                "pos60": m.get("pos60"), "pos250": m.get("pos250"),
                "dd250": m.get("dd250"), "above250": m.get("above250"),
                "idx_pos60": im.get("pos60"), "idx_pos250": im.get("pos250"),
                "idx_dd250": im.get("dd250"), "idx_above250": im.get("above250"),
            }
            for h in HORIZONS:
                fv = fwd.get("fwd%d" % h)
                if fv is not None:
                    row["fwd%d" % h] = fv
                    bv = bench.get("fwd%d" % h)
                    if bv is not None:
                        row["exc%d" % h] = fv - bv
            rows.append(row)

        last = series[-1]
        yld_now = ttm_yield(recs, last["date"], last["close"])
        rec_name = (recs[0].get("name") if recs else "") or full
        pos60, pos250 = last.get("pos60"), last.get("pos250")
        dist = last.get("dd250")
        years = len({str(r.get("date", ""))[:4] for r in recs if r.get("date")})
        gscore = None
        grade = None
        if yld_now is not None and pos60 is not None:
            gscore = dw.grade_score_of(yld_now, pos60, dist, years, sector, 0.0)
            grade = dw.grade_of(gscore)
        snapshot.append({
            "code": full, "name": rec_name, "sector": sector, "asof": last["date"],
            "close": round(last["close"], 2),
            "div_yield": round(yld_now, 2) if yld_now is not None else None,
            "div_years": years,
            "pos60": round(pos60, 3) if pos60 is not None else None,
            "pos250": round(pos250, 3) if pos250 is not None else None,
            "dd250": round(dist, 3) if dist is not None else None,
            "above250": last.get("above250"),
            "ret20": round(last["ret20"], 2) if last.get("ret20") is not None else None,
            "ret60": round(last["ret60"], 2) if last.get("ret60") is not None else None,
            "ret250": round(last["ret250"], 2) if last.get("ret250") is not None else None,
            "vol20": round(last["vol20"], 1) if last.get("vol20") is not None else None,
            "grade_score": gscore, "grade": grade,
            "state": dw.state_of(pos60, dist),
        })
    snapshot.sort(key=lambda r: (-(r.get("grade_score") or 0), -(r.get("div_yield") or 0)))

    high_rows = [r for r in rows if r["yield"] >= MIN_YIELD]
    timing = {
        "by_index_pos60": grouped(high_rows, lambda r: bucket_pos(r["idx_pos60"])),
        "by_index_pos250": grouped(high_rows, lambda r: bucket_pos(r["idx_pos250"])),
        "by_index_dd250": grouped(high_rows, lambda r: bucket_dd(r["idx_dd250"])),
        "by_index_above250": grouped(
            high_rows, lambda r: None if r["idx_above250"] is None else ("年线上" if r["idx_above250"] else "年线下")),
        "by_stock_pos60": grouped(high_rows, lambda r: bucket_pos(r["pos60"])),
        "by_stock_pos250": grouped(high_rows, lambda r: bucket_pos(r["pos250"])),
        "by_stock_dd250": grouped(high_rows, lambda r: bucket_dd(r["dd250"])),
        "by_stock_above250": grouped(
            high_rows, lambda r: None if r["above250"] is None else ("年线上" if r["above250"] else "年线下")),
        "by_yield": grouped(high_rows, lambda r: bucket_yield(r["yield"])),
        "cross_index_pos60_x_stock_pos60": grouped(
            high_rows,
            lambda r: None if bucket_pos_coarse(r["idx_pos60"]) is None or bucket_pos_coarse(r["pos60"]) is None
            else bucket_pos_coarse(r["idx_pos60"]) + " × 个股 " + bucket_pos_coarse(r["pos60"])),
        "cross_index_dd250_x_stock_pos60": grouped(
            high_rows,
            lambda r: None if bucket_dd_coarse(r["idx_dd250"]) is None or bucket_pos_coarse(r["pos60"]) is None
            else bucket_dd_coarse(r["idx_dd250"]) + " × 个股 " + bucket_pos_coarse(r["pos60"])),
    }
    return {
        "universe": "高息周期股（%s）" % "/".join(CYCLICAL_SECTORS),
        "pool_total": len(pool),
        "covered": stock_count,
        "missing": missing,
        "n_rows_all_yield": len(rows),
        "n_rows_high_yield": len(high_rows),
        "min_yield": MIN_YIELD,
        "window_start": STOCK_START,
        "skipped_bad_windows": skipped,
        "snapshot": snapshot,
        "timing": timing,
    }


def cell(timing, key, bucket, h):
    return ((timing.get(key) or {}).get(bucket) or {}).get("h%d" % h) or {}


def fmt_cell(c):
    if not c:
        return "n=0"
    return "n=%d 均%.2f%% 中位%.2f%% 胜%.1f%% 超额%.2f%%" % (
        c.get("n", 0), c.get("mean", 0), c.get("median", 0), c.get("win", 0), c.get("excess") or 0)


def conclusions_lowvol(section, idx_snap):
    t = (section["timing"] or {}).get("全部") or {}
    out = [
        "样本：%s；共 %d 条 ETF-日样本（每 5 个交易日采样，n 为样本日非独立笔数）。"
        % (section["universe"], section["n_rows"]),
        "当前上证 %s 收 %.2f：pos60=%s、pos250=%s、距250日高 %s、%s。"
        % (idx_snap["date"], idx_snap["close"], idx_snap["pos60"], idx_snap["pos250"],
           idx_snap["dd250"], idx_snap["zone"]["above250"]),
    ]
    for label, key, buckets, h in (
        ("上证位置(pos60)", "by_index_pos60", ("0-20%", "20-40%", "40-60%", "60-80%", "80-100%"), 120),
        ("ETF自身位置(pos250)", "by_etf_pos250", ("0-20%", "20-40%", "40-60%", "60-80%", "80-100%"), 120),
        ("ETF回撤(距250日高)", "by_etf_dd250", ("距年高<5%", "回撤5-10%", "回撤10-15%", "回撤15-20%", "回撤>20%"), 120),
    ):
        parts = []
        for b in buckets:
            c = cell(t, key, b, h)
            if c:
                parts.append("%s: n=%d 均%.2f%% 胜%.1f%% 超额%.2f%%" % (
                    b, c["n"], c["mean"], c["win"], c.get("excess") or 0))
        out.append("持有%d日 | %s → %s" % (h, label, "；".join(parts) if parts else "样本不足"))
    return out


def conclusions_cyclical(section, idx_snap):
    t = section["timing"]
    out = [
        "高息周期池：%d 只中 %d 只有行情（缺 %s）；TTM股息率≥%.1f%% 有效样本 %d 条（%s 起每 5 日采样）。"
        % (section["pool_total"], section["covered"], ",".join(section["missing"]) or "无",
           section["min_yield"], section["n_rows_high_yield"], section["window_start"]),
        "当前上证 pos60=%s、pos250=%s、距250日高=%s。"
        % (idx_snap["pos60"], idx_snap["pos250"], idx_snap["dd250"]),
    ]
    for label, key, buckets, h in (
        ("上证位置(pos60)", "by_index_pos60", ("0-20%", "20-40%", "40-60%", "60-80%", "80-100%"), 120),
        ("个股位置(pos60)", "by_stock_pos60", ("0-20%", "20-40%", "40-60%", "60-80%", "80-100%"), 120),
        ("个股位置(pos250)", "by_stock_pos250", ("0-20%", "20-40%", "40-60%", "60-80%", "80-100%"), 120),
    ):
        parts = []
        for b in buckets:
            c = cell(t, key, b, h)
            if c:
                parts.append("%s: n=%d 均%.2f%% 胜%.1f%% 超额%.2f%%" % (
                    b, c["n"], c["mean"], c["win"], c.get("excess") or 0))
        out.append("持有%d日 | %s → %s" % (h, label, "；".join(parts) if parts else "样本不足"))
    return out


def main():
    parser = argparse.ArgumentParser(description="红利低波ETF + 高息周期股 入场位置统计")
    parser.add_argument("--refresh-etf", action="store_true", help="重新抓取 ETF 前复权日线")
    parser.add_argument("--full-etf", action="store_true", help="配合 --refresh-etf：全部重抓")
    parser.add_argument("--no-write", action="store_true", help="只打印摘要，不写 JSON")
    args = parser.parse_args()

    if args.refresh_etf:
        refresh_etf_cache(full=args.full_etf)
    etf_cache = read_json(ETF_KLINE_CACHE) or {}
    etf_rows = etf_cache.get("rows") or {}
    etf_list = read_json(ETF_LIST_CACHE) or {}
    etf_meta = {}
    for row in (etf_list.get("rows") or []):
        raw_code = str(row.get("code") or "")
        if not raw_code:
            continue
        if raw_code[:2] not in ("sh", "sz"):
            raw_code = ("sh" if raw_code[0] == "5" else "sz") + raw_code
        etf_meta[raw_code] = row

    store = ks.load_store()
    idx_snaps_raw = (store.get("sh000001") or {}).get("snaps") or []
    idx_snaps = [{"date": s["date"], "close": s["close"], "high": s["high"], "low": s["low"]}
                 for s in idx_snaps_raw if s.get("close", 0) > 0 and s.get("high", 0) >= s.get("low", 0) > 0]
    idx_series = metrics_series(idx_snaps)
    idx_pref = bad_prefix([s["close"] for s in idx_snaps], MAX_DAILY_MOVE)
    idx_by_date = {m["date"]: i for i, m in enumerate(idx_series)}
    idx_snap = index_snapshot(idx_series)

    etf_section = build_etf_section(store, etf_rows, etf_meta, idx_series, idx_pref, idx_by_date)
    div_cache = read_json(DIV_CACHE) or {}
    div_data = div_cache.get("data") or {}
    stock_section = build_stock_section(store, div_data, idx_series, idx_pref, idx_by_date)

    lowvol_out = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "红利/低波 ETF 入场位置统计（上证位置 × ETF自身位置）",
        "cmd": "python smalltools/dividend/dividend_entry_bt.py",
        "asof": idx_snap["date"],
        "index": idx_snap,
        **etf_section,
        "conclusion": conclusions_lowvol(etf_section, idx_snap),
        "caveat": [
            "ETF 前复权日线来自腾讯 newfqkline，前复权含分红回补；不扣交易费用。",
            "2015 起每 5 个交易日采样一次，持有窗口重叠导致 n 非独立，只能看方向不能做显著性检验。",
            "跨 ETF 高度相关（同指数/同风格），合并样本的 n 不能当独立交易数。",
            "新 ETF 历史短（2023~2024 上市），近年行情占比高，结论需随样本外滚动复核。",
        ],
    }
    cyc_out = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "高息周期股入场位置统计（上证位置 × 个股位置）",
        "cmd": "python smalltools/dividend/dividend_entry_bt.py",
        "asof": idx_snap["date"],
        "index": idx_snap,
        **stock_section,
        "conclusion": conclusions_cyclical(stock_section, idx_snap),
        "caveat": [
            "池=dividend_watch.POOL_GROUPS 周期 6 行业 28 只，store 有行情 %d 只，缺失 %s。"
            % (stock_section["covered"], ",".join(stock_section["missing"]) or "无"),
            "kline_store 为前复权（qcf），收益已含分红回补；单日 |涨跌|>21%/close<=0 的持有窗口已剔除。",
            "TTM 股息率只用除权日 <= 当日的分红记录（无未来函数）；分红缓存只覆盖池内 94 只票。",
            "%s 起每 5 个交易日采样一次，窗口重叠导致 n 非独立，结论为方向性参考。" % STOCK_START,
        ],
    }

    print("=== 上证指数 %s ===" % idx_snap["date"])
    print(json.dumps(idx_snap, ensure_ascii=False))
    print("\n=== 红利/低波 ETF 当前位置 ===")
    for item in etf_section["snapshot"]:
        print("%s %-14s %-6s close=%.3f pos60=%s pos250=%s dd250=%s 年线%s 成交%.2f亿 成立以来年化%s%%"
              % (item["code"], item["name"], item["group"], item["close"], item["pos60"], item["pos250"],
                 item["dd250"], "上" if item["above250"] else "下", item["turnover_yi"] or 0,
                 item["since_listing_ann"]))
    print("\n=== 红利/低波 ETF 统计（全部） ===")
    for k, v in etf_section["timing"]["全部"].items():
        print("--", k)
        for b, c in v.items():
            print("   %-40s h60: %s" % (b, fmt_cell(c.get("h60"))))
    print("\n=== 高息周期股当前快照 ===")
    for item in stock_section["snapshot"]:
        print("%s %-6s %-6s %s dy=%s pos60=%s pos250=%s dd250=%s 年线%s %s"
              % (item["code"], item["name"], item["sector"], item["grade"], item["div_yield"],
                 item["pos60"], item["pos250"], item["dd250"], "上" if item["above250"] else "下",
                 item["state"]))
    print("\n=== 高息周期股统计（TTM>=%.1f%%） ===" % MIN_YIELD)
    for k, v in stock_section["timing"].items():
        print("--", k)
        for b, c in v.items():
            print("   %-44s h60: %s" % (b, fmt_cell(c.get("h60"))))

    if not args.no_write:
        write_json(OUT_LOWVOL, lowvol_out)
        write_json(OUT_CYC, cyc_out)
        print("\n已写入 %s" % OUT_LOWVOL)
        print("已写入 %s" % OUT_CYC)
    return 0


if __name__ == "__main__":
    sys.exit(main())
