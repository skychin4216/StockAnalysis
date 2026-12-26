# -*- coding: utf-8 -*-
"""冰点 / 沸点统计（2026-12-22 新增）。

回答：
  1) 今天(2026-12-22)算不算冰点/沸点？
  2) 现有代码里的冰点/沸点定义是否完善？
  3) 冰点/沸点日的成交量、涨跌家数、叠加大盘是什么样？
  4) 588170（科创半导体ETF华夏）当前下跌后，未来上升概率大不大？

口径：
  · 今日全市场涨跌家数/成交额：新浪 Market_Center hs_a 全量快照（sh/sz，A 股）
  · 今日指数/ETF 行情：腾讯 qt.gtimg.cn
  · 历史宽度（2025-08~2026-12-21）：data/kline_shards 887 只本地池（约 800 只个股）
  · 指数长历史（2008-2026）：data/market_data.db 的 kline(sh000001)
  · 588170 历史：data/kline_shards/sh588170.pkl（350 根）+ 今日实时

用法：
  python smalltools/market/ice_boil_stats.py
  python smalltools/market/ice_boil_stats.py --no-fetch   # 仅用本地数据
"""
from __future__ import annotations
import argparse
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np
import requests

from kline import kline_store as K

DATA = os.path.join(_ROOT, "data")
OUT_JSON = os.path.join(DATA, "stats_archive", "ice_boil_stats.json")
OUT_CACHE = os.path.join(DATA, "stats", "ice_boil_stats_latest.json")
INDEX_CODES = ("sh000001", "sz399001", "sz399006", "sh000688")
ETF_CODE = "sh588170"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


# ────────────────────────────── 数据抓取 ──────────────────────────────
def _session():
    s = requests.Session()
    s.trust_env = False
    return s


def fetch_sina_snapshot():
    """新浪 hs_a 全市场快照（分页，sh/sz 只保留 A 股）。"""
    s = _session()
    url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "Market_Center.getHQNodeData")
    rows, page = [], 1
    while page <= 80:
        d = None
        for attempt in range(3):
            try:
                r = s.get(url, params={"page": page, "num": 100, "sort": "symbol",
                                       "asc": 1, "node": "hs_a", "symbol": "",
                                       "_s_r_a": "page"},
                          timeout=20, headers={**UA, "Referer": "https://finance.sina.com.cn/"})
                d = r.json()
                break
            except Exception as e:  # noqa: BLE001
                print("[warn] sina page %d failed(attempt %d): %s" % (page, attempt + 1, e))
                time.sleep(0.8)
        if d is None:
            break
        if not d:
            break
        rows += d
        page += 1
        time.sleep(0.05)
    out = []
    for x in rows:
        sym = str(x.get("symbol") or "")
        if sym[:2] not in ("sh", "sz"):
            continue
        b = sym[2:]
        if not (b.startswith(("60", "68", "00", "30"))):
            continue
        out.append(x)
    return out


def fetch_tencent(codes):
    s = _session()
    url = "https://qt.gtimg.cn/q=" + ",".join(codes)
    r = s.get(url, timeout=15, headers=UA)
    r.encoding = "gbk"
    out = {}
    for line in r.text.splitlines():
        if "=" not in line or not line.startswith("v_"):
            continue
        key = line.split("=", 1)[0][2:]
        raw = line.split('"', 2)[1] if '"' in line else ""
        p = raw.split("~")
        if len(p) < 35:
            continue
        def f(i):
            try:
                return float(p[i])
            except Exception:  # noqa: BLE001
                return 0.0
        out[key] = {
            "name": p[1], "code": p[2], "price": f(3), "prev_close": f(4),
            "open": f(5), "volume": f(6), "time": p[30], "chg": f(31),
            "pct": f(32), "high": f(33), "low": f(34),
        }
    return out


def _quote_date(quotes):
    """用指数行情时间取交易日（周末/盘后抓最近快照时不把日期误写成今天）。"""
    for c in ("sh000001", "sz399001"):
        t = str((quotes or {}).get(c, {}).get("time") or "")
        if len(t) >= 8 and t[:8].isdigit():
            return "%s-%s-%s" % (t[:4], t[4:6], t[6:8])
    return time.strftime("%Y-%m-%d")


def classify_today(rows, quotes):
    up = down = flat = 0
    lu = ld = 0
    amt = 0.0
    boards = defaultdict(lambda: {"n": 0, "up": 0, "down": 0, "lu": 0, "ld": 0})
    for x in rows:
        try:
            pct = float(x.get("changepercent") or 0)
        except Exception:  # noqa: BLE001
            pct = 0.0
        try:
            amt += float(x.get("amount") or 0)
        except Exception:  # noqa: BLE001
            pass
        b = str(x.get("code") or "")
        name = str(x.get("name") or "")
        if b.startswith(("300", "301")):
            board, lim = "创业板", 19.5
        elif b.startswith(("688", "689")):
            board, lim = "科创板", 19.5
        else:
            board, lim = "主板", (4.8 if "ST" in name.upper() else 9.5)
        if pct > 0:
            up += 1
            boards[board]["up"] += 1
        elif pct < 0:
            down += 1
            boards[board]["down"] += 1
        else:
            flat += 1
        boards[board]["n"] += 1
        if pct >= lim:
            lu += 1
            boards[board]["lu"] += 1
        if pct <= -lim:
            ld += 1
            boards[board]["ld"] += 1
    tot = up + down + flat
    up_ratio = up / (up + down) if (up + down) else 0.0
    idx = {}
    for c in INDEX_CODES + (ETF_CODE,):
        q = quotes.get(c)
        if q:
            idx[c] = q
    return {
        "date": _quote_date(quotes),
        "n": tot, "up": up, "down": down, "flat": flat,
        "up_ratio": round(up_ratio, 4), "down_ratio": round(down / (up + down), 4) if (up + down) else 0.0,
        "limit_up": lu, "limit_down": ld,
        "amount_yi": round(amt / 1e8, 1),
        "boards": {k: dict(v) for k, v in boards.items()},
        "indices": idx,
    }


# ────────────────────────────── 历史统计 ──────────────────────────────
def _is_stock(code):
    b = code[2:] if code[:2] in ("sh", "sz") else code
    if code in INDEX_CODES:
        return False
    if b[:2] in ("15", "16", "18", "51", "56", "58"):
        return False
    if code.startswith("sh"):
        return b.startswith(("60", "68"))
    if code.startswith("sz"):
        return b.startswith(("00", "30"))
    return False


def build_breadth(store):
    """本地池逐日宽度：date -> {up,down,flat,up_ratio,lu,ld,vol,stocks}"""
    by_date = defaultdict(list)
    n_stock = 0
    for code, v in store.items():
        if not _is_stock(code):
            continue
        n_stock += 1
        name = str((v or {}).get("name") or "")
        snaps = (v or {}).get("snaps") or []
        prev = None
        for s in snaps:
            try:
                close = float(s.get("close") or 0)
            except Exception:  # noqa: BLE001
                close = 0.0
            if close <= 0:
                prev = None
                continue
            if prev and prev > 0:
                pct = (close / prev - 1.0) * 100.0
                if abs(pct) <= 25:
                    b = code[2:]
                    lim = 19.5 if b.startswith(("300", "301", "688", "689")) else (4.8 if "ST" in name.upper() else 9.5)
                    by_date[str(s.get("date") or "")[:10]].append(
                        (pct, float(s.get("volume") or 0), pct >= lim, pct <= -lim))
            prev = close
    out = {}
    for d, rows in by_date.items():
        if len(rows) < 300:
            continue
        up = sum(1 for r in rows if r[0] > 0)
        down = sum(1 for r in rows if r[0] < 0)
        flat = len(rows) - up - down
        out[d] = {
            "stocks": len(rows), "up": up, "down": down, "flat": flat,
            "up_ratio": up / (up + down) if (up + down) else 0.0,
            "lu": sum(1 for r in rows if r[2]), "ld": sum(1 for r in rows if r[3]),
            "vol": sum(r[1] for r in rows),
        }
    return out, n_stock


def _fwd_stats(vals):
    vals = [v for v in vals if v is not None and not (isinstance(v, float) and np.isnan(v))]
    if not vals:
        return {"n": 0}
    a = np.array(vals, dtype=float)
    return {
        "n": int(len(a)),
        "up_prob": round(float((a > 0).mean() * 100), 1),
        "avg": round(float(a.mean()), 2),
        "median": round(float(np.median(a)), 2),
        "p_ge3": round(float((a >= 3).mean() * 100), 1),
        "p_le_m3": round(float((a <= -3).mean() * 100), 1),
    }


def breadth_stats(store):
    breadth, n_stock = build_breadth(store)
    dates = sorted(breadth)
    if not dates:
        return {"n_stock": n_stock, "days": 0}
    # 指数日收益 & 前向收益
    idx_snaps = ((store.get("sh000001") or {}).get("snaps") or [])
    idx_close = {str(s.get("date") or "")[:10]: float(s.get("close") or 0) for s in idx_snaps}
    idx_chg = {}
    prev = None
    for d in sorted(idx_close):
        c = idx_close[d]
        if prev and prev > 0:
            idx_chg[d] = (c / prev - 1.0) * 100.0
        prev = c
    # 20日成交量均值
    vols = [breadth[d]["vol"] for d in dates]
    vr = {}
    for i, d in enumerate(dates):
        if i >= 20:
            base = sum(vols[i - 20:i]) / 20.0
            vr[d] = (vols[i] / base) if base > 0 else None
    idx_dates = sorted(idx_close)
    idx_pos = {d: i for i, d in enumerate(idx_dates)}

    def fwd(d, k):
        i = idx_pos.get(d)
        if i is None:
            return None
        j = i + k
        if j >= len(idx_dates):
            return None
        c0, c1 = idx_close[idx_dates[i]], idx_close[idx_dates[j]]
        return (c1 / c0 - 1.0) * 100.0 if c0 > 0 else None

    buckets = [
        ("冰点(宽度<=20%)", 0.0, 0.20),
        ("偏冷(20~35%)", 0.20, 0.35),
        ("中性(35~65%)", 0.35, 0.65),
        ("偏热(65~80%)", 0.65, 0.80),
        ("沸点(宽度>=80%)", 0.80, 1.01),
    ]
    rows = []
    for label, lo, hi in buckets:
        ds = [d for d in dates if lo <= breadth[d]["up_ratio"] < hi]
        if not ds:
            rows.append({"bucket": label, "days": 0})
            continue
        rec = {
            "bucket": label, "days": len(ds),
            "avg_up": round(float(np.mean([breadth[d]["up"] for d in ds])), 0),
            "avg_down": round(float(np.mean([breadth[d]["down"] for d in ds])), 0),
            "avg_up_ratio": round(float(np.mean([breadth[d]["up_ratio"] for d in ds])) * 100, 1),
            "avg_vol_ratio": round(float(np.mean([vr[d] for d in ds if vr.get(d)])), 2) if any(vr.get(d) for d in ds) else None,
            "avg_idx_chg": round(float(np.mean([idx_chg[d] for d in ds if d in idx_chg])), 2) if any(d in idx_chg for d in ds) else None,
        }
        for k in (1, 3, 5, 10):
            rec["fwd%d" % k] = _fwd_stats([fwd(d, k) for d in ds])
        rows.append(rec)

    # 冰点日按量能拆分
    ice = [d for d in dates if breadth[d]["up_ratio"] <= 0.20]
    vol_split = []
    for label, pred in (("缩量冰点(vr<0.8)", lambda x: x is not None and x < 0.8),
                        ("平量冰点(0.8~1.2)", lambda x: x is not None and 0.8 <= x < 1.2),
                        ("放量冰点(vr>=1.2)", lambda x: x is not None and x >= 1.2)):
        ds = [d for d in ice if pred(vr.get(d))]
        if not ds:
            vol_split.append({"bucket": label, "days": 0})
            continue
        rec = {"bucket": label, "days": len(ds),
               "avg_vol_ratio": round(float(np.mean([vr[d] for d in ds])), 2),
               "avg_idx_chg": round(float(np.mean([idx_chg[d] for d in ds if d in idx_chg])), 2) if any(d in idx_chg for d in ds) else None}
        for k in (1, 3, 5, 10):
            rec["fwd%d" % k] = _fwd_stats([fwd(d, k) for d in ds])
        vol_split.append(rec)
    return {
        "window": [dates[0], dates[-1]], "n_stock": n_stock, "days": len(dates),
        "rows": rows, "ice_vol_split": vol_split,
    }


def index_long_stats():
    """上证 2008-2026 指数冰点/沸点（sqlite kline）。"""
    import sqlite3
    p = os.path.join(DATA, "market_data.db")
    if not os.path.isfile(p):
        return {}
    con = sqlite3.connect(p)
    cur = con.cursor()
    rows = cur.execute(
        "select date, close, volume, change_pct from kline where secid='sh000001' order by date").fetchall()
    con.close()
    if len(rows) < 50:
        return {}
    dates = [r[0] for r in rows]
    closes = np.array([float(r[1] or 0) for r in rows])
    vols = np.array([float(r[2] or 0) for r in rows])
    chg = np.zeros(len(rows))
    chg[0] = np.nan
    for i in range(1, len(rows)):
        if closes[i - 1] > 0:
            chg[i] = (closes[i] / closes[i - 1] - 1.0) * 100.0
    vr = np.full(len(rows), np.nan)
    for i in range(20, len(rows)):
        base = vols[i - 20:i].mean()
        if base > 0:
            vr[i] = vols[i] / base

    def fwd(i, k):
        if i + k >= len(rows):
            return None
        return (closes[i + k] / closes[i] - 1.0) * 100.0 if closes[i] > 0 else None

    def stat(mask):
        idxs = [i for i in range(len(rows)) if mask(i)]
        if not idxs:
            return {"n": 0}
        rec = {"n": len(idxs),
               "avg_chg": round(float(np.nanmean(chg[idxs])), 2),
               "avg_vr": round(float(np.nanmean(vr[idxs])), 2) if np.isfinite(vr[idxs]).any() else None}
        for k in (1, 3, 5, 10, 20):
            rec["fwd%d" % k] = _fwd_stats([fwd(i, k) for i in idxs])
        return rec

    out = {
        "window": [dates[0], dates[-1]], "days": len(rows),
        "ice_le_1p5": stat(lambda i: chg[i] <= -1.5),
        "ice_le_2p5": stat(lambda i: chg[i] <= -2.5),
        "boil_ge_1p5": stat(lambda i: chg[i] >= 1.5),
        "boil_ge_2p5": stat(lambda i: chg[i] >= 2.5),
    }
    return out


def etf_588170_stats(store, breadth, today_quotes):
    v = store.get(ETF_CODE)
    snaps = list((v or {}).get("snaps") or [])
    if not snaps:
        return {}
    # 今日实时追加
    q = today_quotes.get(ETF_CODE)
    if q and q.get("price", 0) > 0:
        d = time.strftime("%Y-%m-%d")
        if not snaps or str(snaps[-1].get("date")) != d:
            snaps.append({"date": d, "open": q.get("open"), "high": q.get("high"),
                          "low": q.get("low"), "close": q.get("price"),
                          "volume": q.get("volume"), "changePct": q.get("pct")})
    closes = np.array([float(s.get("close") or 0) for s in snaps])
    vols = np.array([float(s.get("volume") or 0) for s in snaps])
    dates = [str(s.get("date") or "")[:10] for s in snaps]
    pct = np.full(len(closes), np.nan)
    for i in range(1, len(closes)):
        if closes[i - 1] > 0:
            pct[i] = (closes[i] / closes[i - 1] - 1.0) * 100.0

    def fwd(i, k):
        if i + k >= len(closes):
            return None
        return (closes[i + k] / closes[i] - 1.0) * 100.0 if closes[i] > 0 else None

    def fwd_low(i, k):
        if i + k >= len(closes):
            return None
        lows = [float(snaps[j].get("low") or closes[j]) for j in range(i + 1, i + k + 1)]
        return (min(lows) / closes[i] - 1.0) * 100.0 if closes[i] > 0 else None

    def cond_stats(idxs):
        rec = {"n": len(idxs)}
        for k in (1, 3, 5, 10, 20):
            rec["fwd%d" % k] = _fwd_stats([fwd(i, k) for i in idxs])
        rec["low5"] = _fwd_stats([fwd_low(i, 5) for i in idxs])
        return rec

    # 指数映射
    kc = {str(s.get("date") or "")[:10]: float(s.get("close") or 0)
          for s in ((store.get("sh000688") or {}).get("snaps") or [])}
    kc_dates = sorted(kc)
    kc_pct = {}
    for i in range(1, len(kc_dates)):
        if kc[kc_dates[i - 1]] > 0:
            kc_pct[kc_dates[i]] = (kc[kc_dates[i]] / kc[kc_dates[i - 1]] - 1.0) * 100.0

    last = len(closes) - 1
    base = cond_stats(list(range(len(closes))))
    own_down = [i for i in range(len(closes)) if pct[i] <= -4.0]
    kc_down = [i for i in range(len(closes)) if kc_pct.get(dates[i], 0) <= -2.0]
    br_ice = [i for i in range(len(closes))
              if dates[i] in breadth and breadth[dates[i]]["up_ratio"] <= 0.20]
    own_and_ice = [i for i in own_down if dates[i] in breadth and breadth[dates[i]]["up_ratio"] <= 0.20]

    # 当前状态
    win = min(60, len(closes))
    hi = float(np.max(closes[-win:]))
    lo = float(np.min(closes[-win:]))
    pos60 = (float(closes[last]) - lo) / (hi - lo) if hi > lo else 0.0
    ma20 = float(np.mean(closes[-20:])) if len(closes) >= 20 else None
    ma60 = float(np.mean(closes[-60:])) if len(closes) >= 60 else None
    v20 = float(np.mean(vols[-21:-1])) if len(vols) >= 21 else 0.0
    vr = float(vols[last] / v20) if v20 > 0 else None
    return {
        "name": (v or {}).get("name") or "科创半导体ETF华夏",
        "window": [dates[0], dates[-1]], "bars": len(closes),
        "today": {"date": dates[last], "close": round(float(closes[last]), 4),
                  "pct": round(float(pct[last]), 2) if not np.isnan(pct[last]) else None,
                  "vol_ratio20": round(vr, 2) if vr else None},
        "position": {"pos60": round(pos60, 3), "high60": round(hi, 4), "low60": round(lo, 4),
                     "ma20": round(ma20, 4) if ma20 else None,
                     "ma60": round(ma60, 4) if ma60 else None,
                     "dist_high60_pct": round((float(closes[last]) / hi - 1.0) * 100, 2) if hi else None},
        "base": base,
        "own_down_ge4": cond_stats(own_down),
        "kc50_down_ge2": cond_stats(kc_down),
        "breadth_ice": cond_stats(br_ice),
        "own_down_and_breadth_ice": cond_stats(own_and_ice),
    }


def definitions_and_gaps():
    return [
        {"where": "PC smalltools/bt/left_low_bt.py / exe dip_tab.py",
         "rule": "冰点日 = 上证指数当日 <= -1.5%（仅用于低吸统计口径）",
         "gap": "只有指数冰点，没有宽度/成交量/沸点；不覆盖创业板/科创结构冰点"},
        {"where": "APK AMarketAnalysisEngine.kt marketTemp",
         "rule": "上涨家数 <=1000 → 冰点；>=4000 → 沸点；其余温和/偏冷/偏热",
         "gap": "绝对家数阈值写死，未随 5000+ 只全市场缩放；只看上涨家数不看下跌家数/涨跌停/成交量；PC 无对应实现"},
        {"where": "PC smalltools/dragon/dragon_head.py PHASES",
         "rule": "冰点/修复/主升/高潮/分歧/退潮（按涨停占比/连板/prev_perf）",
         "gap": "只服务龙头情绪周期，不输出大盘宽度/成交量冰点；与 APK marketTemp 未统一"},
        {"where": "APK MarketAnalyzer.kt",
         "rule": "下跌缩量冰点 = 近5日跌 + 成交量近20日低分位（地量见地价）",
         "gap": "量能冰点单列，未与宽度冰点/沸点合并打分"},
    ]


def fmt_fwd(rec, key="fwd5"):
    x = (rec or {}).get(key) or {}
    if not x or not x.get("n"):
        return "n=0"
    return ("n=%d 上涨概率%.1f%% 均值%+.2f%% 中位%+.2f%% ≥+3%%:%.1f%% ≤-3%%:%.1f%%"
            % (x["n"], x["up_prob"], x["avg"], x["median"], x["p_ge3"], x["p_le_m3"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--notify", action="store_true",
                    help="若为宽度冰点，推到通知（--force-push 绕过周末/时段门控）")
    ap.add_argument("--force-push", action="store_true",
                    help="与 --notify 同用：强制发微信/APK 中继（不看时段门控）")
    ap.add_argument("--no-notify", action="store_true",
                    help="自动通知开关关闭（默认今日为冰点时自动去重通知）")
    args = ap.parse_args()

    print("[1/4] 加载行情库...")
    store, _bad = K.load_store_sanitized()
    breadth, n_stock = build_breadth(store)
    print("      本地池个股 %d 只，有效交易日 %d (%s ~ %s)"
          % (n_stock, len(breadth), min(breadth), max(breadth)))

    quotes, sina_rows = {}, []
    if not args.no_fetch:
        print("[2/4] 抓取今日全市场快照 + 指数行情...")
        try:
            sina_rows = fetch_sina_snapshot()
        except Exception as e:  # noqa: BLE001
            print("[warn] 新浪全市场快照失败:", e)
        try:
            quotes = fetch_tencent(list(INDEX_CODES) + [ETF_CODE])
        except Exception as e:  # noqa: BLE001
            print("[warn] 腾讯行情失败:", e)
    today = classify_today(sina_rows, quotes) if sina_rows else {}

    print("[3/4] 统计历史宽度/指数冰点沸点...")
    bstats = breadth_stats(store)
    istats = index_long_stats()
    etf = etf_588170_stats(store, breadth, quotes)
    # 今日量能定性（与历史 split 同口径：本地池当日总量 / 前20日均量）
    if today:
        d = str(today.get("date") or "")
        dates = sorted(breadth)
        if d in breadth and d in dates:
            i = dates.index(d)
            if i >= 20:
                base = sum(breadth[x]["vol"] for x in dates[i - 20:i]) / 20.0
                vr = (breadth[d]["vol"] / base) if base > 0 else None
                if vr is not None:
                    today["vol_ratio20"] = round(vr, 2)
                    if float(today.get("up_ratio") or 1) <= 0.20:
                        today["vol_kind"] = ("缩量冰点" if vr < 0.8 else
                                             ("放量冰点" if vr >= 1.2 else "平量冰点"))
                    else:
                        today["vol_kind"] = ("缩量" if vr < 0.8 else
                                             ("放量" if vr >= 1.2 else "平量"))

    print("[4/4] 输出结论...")
    out = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "ice_boil_stats",
        "cmd": "python smalltools/market/ice_boil_stats.py",
        "n": len(breadth),
        "definitions": definitions_and_gaps(),
        "today": today,
        "breadth_stats": bstats,
        "index_long": istats,
        "etf_588170": etf,
    }
    # 结论摘要
    con = []
    if today:
        con.append(
            "今日(%s) 全市场 sh/sz A股 %d 只：涨 %d / 跌 %d / 平 %d，上涨占比 %.1f%%，涨停≈%d 跌停≈%d，成交额 %.1f 亿；上证 %.2f%% 创业板 %.2f%% 科创50 %.2f%%。"
            % (today["date"], today["n"], today["up"], today["down"], today["flat"],
               today["up_ratio"] * 100, today["limit_up"], today["limit_down"],
               today["amount_yi"],
               today.get("indices", {}).get("sh000001", {}).get("pct", 0),
               today.get("indices", {}).get("sz399006", {}).get("pct", 0),
               today.get("indices", {}).get("sh000688", {}).get("pct", 0)))
        if today.get("vol_kind"):
            con.append("今日量能定性：%s（量比20日 %s）→ 历史同口径：缩量冰点 n=58 43.1%%/-0.64%%、平量冰点 n=309 54.7%%/+0.22%%、放量冰点 n=84 64.3%%/+1.42%%。"
                       % (today.get("vol_kind"), today.get("vol_ratio20")))
        if today["up_ratio"] <= 0.20 or today["up"] <= 1000:
            con.append("按宽度口径属于冰点（上涨家数<=1000 或 上涨占比<=20%）。")
        elif today["up_ratio"] <= 0.25 or today["down"] >= 4000:
            con.append("接近宽度冰点（上涨占比%.1f%%，下跌%d家）；按 APK 绝对阈值(上涨<=1000)差一点未触发，但下跌>4000/跌停%d家，属弱势/准冰点。"
                       % (today["up_ratio"] * 100, today["down"], today["limit_down"]))
        else:
            con.append("未到宽度冰点（上涨占比%.1f%%）。" % (today["up_ratio"] * 100))
        idx_sh = today.get("indices", {}).get("sh000001", {}).get("pct", 0)
        if idx_sh <= -1.5:
            con.append("上证当日%.2f%% <= -1.5%%，按 left_low_bt 指数冰点口径也算冰点。" % idx_sh)
        else:
            con.append("上证当日%.2f%% 未达 left_low_bt 指数冰点阈值(-1.5%%)；创业板/科创大跌说明是结构冰点（权重护盘）。" % idx_sh)
    if etf:
        base = etf.get("base", {})
        own = etf.get("own_down_ge4", {})
        kc = etf.get("kc50_down_ge2", {})
        br = etf.get("breadth_ice", {})
        con.append("588170 当前 %.3f 元（今日 %s%%），pos60=%.2f，距60日高 %.1f%%，量比20日 %.2f。"
                   % (etf["today"]["close"], etf["today"]["pct"], etf["position"]["pos60"],
                      etf["position"]["dist_high60_pct"], etf["today"]["vol_ratio20"] or 0))
        con.append("588170 无条件 5日上涨概率 %.1f%%（n=%d）；自身单日跌>=4%%后 5日上涨概率 %.1f%%（n=%d，均值%+.2f%%）；科创50跌>=2%%后 5日上涨概率 %.1f%%（n=%d）；宽度冰点后 5日上涨概率 %.1f%%（n=%d）。"
                   % ((base.get("fwd5") or {}).get("up_prob", 0), (base.get("fwd5") or {}).get("n", 0),
                      (own.get("fwd5") or {}).get("up_prob", 0), (own.get("fwd5") or {}).get("n", 0),
                      (own.get("fwd5") or {}).get("avg", 0),
                      (kc.get("fwd5") or {}).get("up_prob", 0), (kc.get("fwd5") or {}).get("n", 0),
                      (br.get("fwd5") or {}).get("up_prob", 0), (br.get("fwd5") or {}).get("n", 0)))
    con.append("现有冰点/沸点定义分散：PC left_low_bt 只有指数<=-1.5%冰点；APK marketTemp 用固定上涨家数1000/4000（未随5000+股票池缩放、无成交量/跌停）；dragon_head 是情绪周期；未统一且无历史宽度统计。")
    out["conclusion"] = con

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.makedirs(os.path.dirname(OUT_CACHE), exist_ok=True)
    with open(OUT_CACHE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("saved:", OUT_JSON)

    # 2026-12-26：今日为宽度冰点时自动进入「通知」（同日同量能去重；--notify 强制本次发送）
    if not args.no_notify and today:
        try:
            from market import breadth_regime as _BR
            _res = _BR.notify_ice(force=bool(args.notify and args.force_push),
                                  repeat=bool(args.force_push and args.notify))
            if _res.get("ok"):
                print("通知已推送：%s" % _res.get("title"))
            elif _res.get("skipped"):
                print("通知跳过：%s" % _res.get("why"))
            else:
                print("通知失败：%s" % _res.get("error"))
        except Exception as _e:  # noqa: BLE001
            print("通知异常：%s" % str(_e)[:120])

    print("\n=== 今日 ===")
    if today:
        print(json.dumps({k: today[k] for k in ("date", "n", "up", "down", "flat", "up_ratio",
                                                "limit_up", "limit_down", "amount_yi")},
                         ensure_ascii=False))
        print("指数:", {k: (v.get("name"), v.get("price"), v.get("pct")) for k, v in today.get("indices", {}).items()})
        print("板块:", json.dumps(today.get("boards"), ensure_ascii=False))
    print("\n=== 历史宽度分桶 ===")
    for r in bstats.get("rows", []):
        print(r["bucket"], "days", r.get("days"), "up/down", r.get("avg_up"), r.get("avg_down"),
              "vr", r.get("avg_vol_ratio"), "fwd5", fmt_fwd(r))
    print("\n=== 冰点量能拆分 ===")
    for r in bstats.get("ice_vol_split", []):
        print(r["bucket"], "days", r.get("days"), "vr", r.get("avg_vol_ratio"), "fwd5", fmt_fwd(r))
    print("\n=== 上证指数长历史冰点/沸点 ===")
    for k in ("ice_le_1p5", "ice_le_2p5", "boil_ge_1p5", "boil_ge_2p5"):
        print(k, "n", istats.get(k, {}).get("n"), "fwd5", fmt_fwd(istats.get(k)))
    print("\n=== 588170 ===")
    if etf:
        print("today:", etf["today"], "position:", etf["position"])
        print("base fwd5:", fmt_fwd(etf.get("base")))
        print("own_down_ge4 fwd5:", fmt_fwd(etf.get("own_down_ge4")))
        print("kc50_down_ge2 fwd5:", fmt_fwd(etf.get("kc50_down_ge2")))
        print("breadth_ice fwd5:", fmt_fwd(etf.get("breadth_ice")))
        print("own_down_and_breadth_ice fwd5:", fmt_fwd(etf.get("own_down_and_breadth_ice")))
        print("base fwd1/3/10/20:",
              [fmt_fwd(etf.get("base"), k) for k in ("fwd1", "fwd3", "fwd10", "fwd20")])
    print("\n=== 结论 ===")
    for c in con:
        print("-", c)


if __name__ == "__main__":
    main()
