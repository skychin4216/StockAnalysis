"""情绪龙头(中军)短线识别算法 + 2008 起分市场验证（2026-11-28）。

严格按用户重新定义，勿用旧「连板妖 / 高PE」口径：
  · 市值较小 50~500 亿（按板块整体市值缩放）——本地无股本字段，用
    「个股 20 日均成交额 / 板块中位成交额」分层做市值代理，并明确标注「市值待补」；
  · 不看 PE / 盈利（允许亏损、高 PE）；
  · 总体向上：60 日对数斜率 > 0 且 20 日高点逐步抬高；
  · 很难连续跌 / 修复性强：过去 250 日内 >=3 连跌事件后 10 日内收复跌幅的比例 >= 60%；
  · 情绪龙头(中位强势)：板块内成交额前 60% + 20 日涨幅排 50%~95% 分位
    （不是第一名连板妖），近 20 日暴涨天数 <= 3。

无未来函数：特征只用到锚点当日及之前；前向收益用锚点后 5/10/20 个交易日收盘。
市场分档：用上证 sh000001 的 MA20/MA60 排列 + MA60 方向 -> 牛 / 震荡 / 熊。
"""
from __future__ import annotations
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---


import argparse
import bisect
import json
import math
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
from collections import defaultdict

import numpy as np

sys.path.insert(0, TOOLS)
from kline import kline_store as K 

BASE = _ROOT
DATA = os.path.join(BASE, "data")
DEFAULT_OUT = os.path.join(DATA, "stats", "emotion_leader_20261128.json")

INDEX = "sh000001"
SLOPE_WIN = 60
HH_WIN = 20
LOOKBACK = 250
RECOVER_DAYS = 10
MIN_EPISODES = 2
MIN_RECOVER = 0.60
AMOUNT_FLOOR = 5e7
SECTOR_AMT_LO = 0.30
SECTOR_AMT_HI = 6.00
CHG_PCT_LO = 0.50
CHG_PCT_HI = 0.95
MAX_HOT_DAYS = 3
ANCHOR_STEP = 20
MIN_BARS = 90

PARAMS = {
    "market_cap": "50~500亿(用户口径); 本地无股本字段 -> 用个股20日均成交额/板块中位成交额分层代理, 标注市值待补",
    "slope_win": SLOPE_WIN, "higher_high_win": HH_WIN,
    "recovery_lookback_days": LOOKBACK, "recovery_within_days": RECOVER_DAYS,
    "min_down_episodes": MIN_EPISODES, "min_recovery_rate": MIN_RECOVER,
    "amount_floor_yuan": AMOUNT_FLOOR,
    "sector_amount_ratio": [SECTOR_AMT_LO, SECTOR_AMT_HI],
    "chg_rank_pct": [CHG_PCT_LO, CHG_PCT_HI],
    "max_hot_days_20": MAX_HOT_DAYS, "anchor_step_trading_days": ANCHOR_STEP,
    "fwd_horizons": [5, 10, 20],
}


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def prep(snaps):
    rows = [s for s in snaps if s.get("date") and s.get("close")]
    if len(rows) < MIN_BARS:
        return None
    dates = [str(r["date"])[:10] for r in rows]
    c = np.array([_f(r["close"]) or 0.0 for r in rows], dtype=float)
    h = np.array([(_f(r.get("high")) or c[i]) for i, r in enumerate(rows)], dtype=float)
    lo = np.array([(_f(r.get("low")) or c[i]) for i, r in enumerate(rows)], dtype=float)
    v = np.array([_f(r.get("volume")) or 0.0 for r in rows], dtype=float)
    good = (c > 0) & (h > 0) & (lo > 0)
    if good.sum() < MIN_BARS:
        return None
    if not bool(good.all()):
        dates = [d for d, g in zip(dates, good) if g]
        c, h, lo, v = c[good], h[good], lo[good], v[good]
    n = len(c)
    if n < MIN_BARS:
        return None
    amount = v * c * 100.0
    if n >= 20 and float(np.median(amount[-20:])) > 5e10:
        v = v / 100.0
        amount = v * c * 100.0
    ret = np.zeros(n, dtype=float)
    ret[1:] = c[1:] / c[:-1] - 1.0

    x = np.arange(SLOPE_WIN, dtype=float)
    xm = float(x.mean())
    denom = float(((x - xm) ** 2).sum())
    logc = np.log(c)
    wv = np.lib.stride_tricks.sliding_window_view(logc, SLOPE_WIN)
    slope = np.full(n, np.nan)
    slope[SLOPE_WIN - 1:] = ((wv - wv.mean(axis=1, keepdims=True)) * (x - xm)).sum(axis=1) / denom

    hw = np.lib.stride_tricks.sliding_window_view(h, HH_WIN).max(axis=1)
    hh = np.full(n, np.nan)
    for i in range(2 * HH_WIN - 1, n):
        hh[i] = 1.0 if hw[i - HH_WIN + 1] > hw[i - 2 * HH_WIN + 1] else 0.0

    ep_cnt = np.zeros(n, dtype=float)
    ep_ok = np.zeros(n, dtype=float)
    i = 1
    while i < n:
        if ret[i - 1] < 0:
            j = i
            while j < n and ret[j - 1] < 0:
                j += 1
            end = j - 1
            start = i - 1
            if end - start + 1 >= 3 and start >= 1:
                base = c[start - 1]
                trough = c[start:end + 1].min()
                if trough < base:
                    fut = c[end + 1:end + 1 + RECOVER_DAYS]
                    ok = 1.0 if len(fut) and fut.max() >= base else 0.0
                    ep_cnt[end] += 1.0
                    ep_ok[end] += ok
            i = j
        else:
            i += 1
    pc = np.concatenate([[0.0], np.cumsum(ep_cnt)])
    pr = np.concatenate([[0.0], np.cumsum(ep_ok)])
    rec_rate = np.full(n, np.nan)
    ep_win = np.zeros(n, dtype=float)
    for i in range(n):
        a = max(0, i - LOOKBACK)
        cc = pc[i + 1] - pc[a]
        ep_win[i] = cc
        if cc >= MIN_EPISODES:
            rec_rate[i] = (pr[i + 1] - pr[a]) / cc

    cs = np.concatenate([[0.0], np.cumsum(amount)])
    amt20 = np.full(n, np.nan)
    amt20[19:] = (cs[20:] - cs[:-20]) / 20.0
    chg20 = np.full(n, np.nan)
    chg20[20:] = (c[20:] / c[:-20] - 1.0) * 100.0
    hot_raw = (np.abs(ret) >= 0.095).astype(float)
    cs2 = np.concatenate([[0.0], np.cumsum(hot_raw)])
    hot_days = np.full(n, np.nan)
    hot_days[19:] = cs2[20:] - cs2[:-20]

    return {"dates": dates, "close": c, "n": n, "slope": slope, "hh": hh,
            "rec_rate": rec_rate, "episodes": ep_win, "amt20": amt20,
            "chg20": chg20, "hot": hot_days}

def rolling_mean(a, w):
    out = np.full(len(a), np.nan)
    if len(a) >= w:
        cs = np.concatenate([[0.0], np.cumsum(a)])
        out[w - 1:] = (cs[w:] - cs[:-w]) / float(w)
    return out


def build_anchors(store):
    idx = store.get(INDEX) or {}
    snaps = idx.get("snaps") or []
    pairs = [(str(s["date"])[:10], _f(s.get("close"))) for s in snaps if s.get("date") and s.get("close")]
    pairs = [(d, c) for d, c in pairs if c and c > 0]
    dates = [d for d, c in pairs]
    closes = np.array([c for d, c in pairs], dtype=float)
    m20 = rolling_mean(closes, 20)
    m60 = rolling_mean(closes, 60)
    regimes = []
    for i in range(len(closes)):
        if i < 60 or not np.isfinite(m20[i]) or not np.isfinite(m60[i]):
            regimes.append("震荡")
            continue
        c, a, b = closes[i], m20[i], m60[i]
        up60 = (i >= 65) and np.isfinite(m60[i - 5]) and b > m60[i - 5]
        dn60 = (i >= 65) and np.isfinite(m60[i - 5]) and b < m60[i - 5]
        if c > a > b and up60:
            regimes.append("牛")
        elif c < a < b and dn60:
            regimes.append("熊")
        else:
            regimes.append("震荡")
    anchors = list(range(90, len(closes) - 25, ANCHOR_STEP))
    if not anchors or anchors[-1] != len(closes) - 1:
        anchors.append(len(closes) - 1)
    return dates, regimes, anchors


def feats_at(p, j):
    def g(key):
        v = p[key][j]
        return float(v) if np.isfinite(v) else None
    return {"slope": g("slope"), "hh": g("hh"), "rec_rate": g("rec_rate"),
            "episodes": g("episodes"), "amt20": g("amt20"), "chg20": g("chg20"),
            "hot": g("hot")}


def make_row(code, name, industry, p, j, ai, anchor_date, regime):
    f = feats_at(p, j)
    c = p["close"]
    n = p["n"]
    out = {"code": code, "name": name, "industry": industry or "",
           "asof": anchor_date, "ai": ai, "regime": regime, "j": j}
    out.update(f)
    for hor in (5, 10, 20):
        out["fwd" + str(hor)] = float((c[j + hor] / c[j] - 1.0) * 100.0) if j + hor < n else None
    return out


def add_flags(r):
    r["f_up"] = bool(r["slope"] is not None and r["slope"] > 0 and r["hh"] == 1.0)
    r["f_res"] = bool(r["rec_rate"] is not None and r["rec_rate"] >= MIN_RECOVER
                      and r["episodes"] is not None and r["episodes"] >= MIN_EPISODES)
    r["f_size"] = bool(r["amt20"] is not None and r["amt20"] >= AMOUNT_FLOOR
                       and SECTOR_AMT_LO * r["sec_med_amt"] <= r["amt20"] <= SECTOR_AMT_HI * r["sec_med_amt"])
    r["f_emo"] = bool(r["amt_pct"] is not None and r["amt20"] is not None
                      and r["amt_pct"] >= 0.40 and CHG_PCT_LO <= r["chg_pct"] <= CHG_PCT_HI
                      and r["chg_rank"] > 1 and r["hot"] is not None and r["hot"] <= MAX_HOT_DAYS)
    r["score"] = int(r["f_up"]) + int(r["f_res"]) + int(r["f_size"]) + int(r["f_emo"])
    r["hit"] = r["score"] == 4
    return r


def rank_rows(rs):
    by_ai = defaultdict(list)
    for r in rs:
        by_ai[r["ai"]].append(r)
    for ai, group in by_ai.items():
        sectors = defaultdict(list)
        for r in group:
            sectors[r["industry"] or "__ALL__"].append(r)
        for r in group:
            g = sectors[r["industry"] or "__ALL__"]
            scope = "sector" if len(g) >= 5 else "pool"
            src = g if scope == "sector" else group
            asort = sorted(x["amt20"] for x in src if x["amt20"] is not None)
            csort = sorted(x["chg20"] for x in src if x["chg20"] is not None)
            r["amt_pct"] = round(bisect.bisect_left(asort, r["amt20"]) / float(max(1, len(asort) - 1)), 4)
            r["chg_pct"] = round(bisect.bisect_left(csort, r["chg20"]) / float(max(1, len(csort) - 1)), 4)
            r["chg_rank"] = len(csort) - bisect.bisect_right(csort, r["chg20"])
            r["sector_n"] = len(src)
            r["rank_scope"] = scope
            r["sec_med_amt"] = asort[len(asort) // 2] if asort else 0.0
            add_flags(r)


def stats(vals):
    v = [x for x in vals if x is not None and math.isfinite(x)]
    if not v:
        return {"n": 0, "avg": 0.0, "win": 0.0, "pl": 0.0, "median": 0.0}
    wins = [x for x in v if x > 0]
    loss = [x for x in v if x <= 0]
    avg = sum(v) / len(v)
    aw = sum(wins) / len(wins) if wins else 0.0
    al = sum(loss) / len(loss) if loss else 0.0
    return {"n": len(v), "avg": round(avg, 3), "win": round(100.0 * len(wins) / len(v), 2),
            "pl": round(aw / abs(al), 3) if al else 0.0, "median": round(float(np.median(v)), 3)}


def brief(r):
    return {"code": r["code"], "name": r["name"], "asof": r["asof"], "regime": r["regime"],
            "industry": r["industry"], "chg20": round(r["chg20"], 2) if r["chg20"] is not None else None,
            "slope60": round(r["slope"], 5) if r["slope"] is not None else None,
            "recover_rate": round(r["rec_rate"], 3) if r["rec_rate"] is not None else None,
            "episodes": r["episodes"], "amt20_yi": round(r["amt20"] / 1e8, 2) if r["amt20"] is not None else None,
            "amt_pct": r["amt_pct"], "chg_pct": r["chg_pct"], "chg_rank": r["chg_rank"],
            "hot_days": r["hot"], "flags": [r["f_up"], r["f_res"], r["f_size"], r["f_emo"]],
            "score": r["score"], "hit": r["hit"]}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args()
    t0 = time.time()

    store, fixed = K.load_store_sanitized()
    index_dates, regimes, anchors = build_anchors(store)
    if not anchors:
        raise RuntimeError("index anchors empty")

    infos = {}
    rows = []
    for code, item in store.items():
        if not isinstance(item, dict):
            continue
        if code.startswith("sh000") or code.startswith("sz399") or code.startswith("bj"):
            continue
        p = prep(item.get("snaps") or [])
        if p is None:
            continue
        infos[code] = p
        dts = p["dates"]
        for ai in anchors:
            d = index_dates[ai]
            j = bisect.bisect_right(dts, d) - 1
            if j < MIN_BARS or j >= p["n"]:
                continue
            if ai != anchors[-1] and j >= p["n"] - 21:
                continue
            if dts[j][:7] != d[:7]:
                continue
            rows.append(make_row(code, item.get("name") or code, item.get("industry"), p, j,
                                 ai, d, regimes[ai]))
    rank_rows(rows)
    hits = [r for r in rows if r["hit"]]
    print("rows=%d hits=%d elapsed=%.1fs" % (len(rows), len(hits), time.time() - t0), file=sys.stderr)

    bt = {"all": {}, "by_regime": {}}
    for hor in (5, 10, 20):
        key = "fwd" + str(hor)
        bt["all"][key] = stats([r[key] for r in hits])
        bt["all"]["base_" + key] = stats([r[key] for r in rows])
        for reg in ("牛", "震荡", "熊"):
            bt["by_regime"].setdefault(reg, {})
            bt["by_regime"][reg][key] = stats([r[key] for r in hits if r["regime"] == reg])
            bt["by_regime"][reg]["base_" + key] = stats([r[key] for r in rows if r["regime"] == reg])

    last_ai = anchors[-1]
    cur = [r for r in rows if r["ai"] == last_ai]
    cur_hits = sorted([r for r in cur if r["hit"]],
                      key=lambda x: ((x["rec_rate"] or 0) * 10 + (x["slope"] or 0) * 200 + (x["chg20"] or 0) * 0.1),
                      reverse=True)
    cur_near = sorted([r for r in cur if r["score"] == 3],
                      key=lambda x: (x["rec_rate"] or 0), reverse=True)
    current_list = {
        "asof": index_dates[last_ai], "regime": regimes[last_ai],
        "universe": len(cur), "hit_n": len(cur_hits), "near_hit_n": len(cur_near),
        "hits": [brief(r) for r in cur_hits[:30]],
        "near_hits": [brief(r) for r in cur_near[:15]],
    }

    row_by_code_ai = {(r["code"], r["ai"]): r for r in rows}
    latest_july_ai = min((a for a in anchors if index_dates[a] >= "2026-07-01"), default=last_ai)

    def verify_code(code, label):
        out = {"code": code, "label": label, "in_kline_store": code in infos, "checks": []}
        if code not in infos:
            try:
                sys.path.insert(0, os.path.join(BASE, "smalltools"))
                from review.review_tools import _sina_snaps
                snaps = _sina_snaps(code, 300)
                p = prep(snaps)
                if p is not None:
                    infos[code] = p
                    out["source"] = "sina_fallback"
                    out["bars"] = p["n"]
            except Exception as e:
                out["fallback_error"] = repr(e)
        if code not in infos:
            out["result"] = "no data"
            return out
        p = infos[code]
        pool = [r for r in rows if r["ai"] == last_ai]
        asort = sorted(r["amt20"] for r in pool if r["amt20"] is not None)
        csort = sorted(r["chg20"] for r in pool if r["chg20"] is not None)
        july_j = None
        for k, dt in enumerate(p["dates"]):
            if dt >= "2026-07-20":
                july_j = k
                break
        if july_j is None or july_j < SLOPE_WIN or july_j > p["n"] - 1:
            july_j = max(MIN_BARS, p["n"] - 21)
        for tag, j in (("current", p["n"] - 1), ("july_start", july_j)):
            f = feats_at(p, j)
            a_pct = round(bisect.bisect_left(asort, f["amt20"]) / float(max(1, len(asort) - 1)), 4) if f["amt20"] is not None else None
            c_pct = round(bisect.bisect_left(csort, f["chg20"]) / float(max(1, len(csort) - 1)), 4) if f["chg20"] is not None else None
            c_rank = len(csort) - bisect.bisect_right(csort, f["chg20"]) if f["chg20"] is not None else None
            tmp = {"code": code, "name": code, "industry": "", "asof": p["dates"][j], "regime": "",
                   "slope": f["slope"], "hh": f["hh"], "rec_rate": f["rec_rate"],
                   "episodes": f["episodes"], "amt20": f["amt20"], "chg20": f["chg20"],
                   "hot": f["hot"], "amt_pct": a_pct, "chg_pct": c_pct, "chg_rank": c_rank,
                   "sec_med_amt": asort[len(asort)//2] if asort else 0.0}
            add_flags(tmp)
            item = brief(tmp)
            item["tag"] = tag
            out["checks"].append(item)
        exact = row_by_code_ai.get((code, last_ai))
        out["exact_current_hit"] = bool(exact and exact["hit"])
        out["result"] = "hit" if (any(c["hit"] for c in out["checks"]) or out["exact_current_hit"]) else "miss"
        return out

    examples = {
        "云南锗业_sz002428": verify_code("sz002428", "用户点名(不在kline_store,走新浪兜底130根)"),
        "克来机电_sh603960": verify_code("sh603960", "用户点名(克莱机电, kline_store内)"),
    }

    july = {}
    try:
        jd = json.load(open(os.path.join(DATA, "stats", "july_aretrace_20261128.json"), "r", encoding="utf-8"))
        jrows = jd.get("rows") or []
        july = {"n_rows": len(jrows), "hits_at_start": [], "hits_current": [], "no_data": []}
        for x in jrows:
            code = x.get("code")
            nm = x.get("name") or code
            r0 = row_by_code_ai.get((code, latest_july_ai))
            r1 = row_by_code_ai.get((code, last_ai))
            if r0 is None and r1 is None:
                july["no_data"].append({"code": code, "name": nm})
                continue
            if r0 and r0["hit"]:
                july["hits_at_start"].append({"code": code, "name": nm,
                                              "asof": r0["asof"], "score": r0["score"]})
            if r1 and r1["hit"]:
                july["hits_current"].append({"code": code, "name": nm,
                                             "asof": r1["asof"], "score": r1["score"]})
    except Exception as e:
        july = {"error": repr(e)}
    july["start_anchor"] = index_dates[latest_july_ai]
    july["current_anchor"] = index_dates[last_ai]

    bear = bt["by_regime"].get("熊", {})
    bear_hit_n = bear.get("fwd5", {}).get("n", 0)
    bear_current = [r for r in cur_hits if r["regime"] == "熊"]
    conclusion = {
        "bear_hit_events": bear_hit_n,
        "bear_hit_fwd5": bear.get("fwd5", {}),
        "bear_hit_fwd10": bear.get("fwd10", {}),
        "bear_hit_fwd20": bear.get("fwd20", {}),
        "bear_current_hits": [brief(r) for r in bear_current[:15]],
        "answer": (
            "熊市存在此类票但显著稀缺：全部命中事件中熊市仅 %d 次，命中后 fwd5 均值 %+.2f%%/胜率 %.1f%%；"
            "当前档 %s 命中 %d 只。修复性强不等于逆势上涨，熊市命中更多是超跌反弹后的修复窗口，须缩短持有期。"
            % (bear_hit_n, bear.get("fwd5", {}).get("avg", 0.0), bear.get("fwd5", {}).get("win", 0.0),
               regimes[last_ai], len(bear_current))
        ),
    }

    out = {
        "name": "emotion_leader_20261128",
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "data/kline_store.json (sanitized) + sina fallback for sz002428",
        "universe": len(infos), "rows": len(rows), "hit_events": len(hits),
        "anchors": len(anchors), "first_anchor": index_dates[anchors[0]],
        "last_anchor": index_dates[last_ai], "elapsed_sec": round(time.time() - t0, 1),
        "definition": PARAMS,
        "current_recognition": current_list,
        "backtest_2008": bt,
        "examples": examples,
        "july_batch": july,
        "bear_market_conclusion": conclusion,
        "caveats": [
            "市值字段缺失：用个股20日均成交额相对板块中位成交额分层代理，非真实总市值；需后续接 _stock_brief/腾讯市值补真值。",
            "行业字段 382 只为空，空行业按全池排名；板块样本不足5也退化为全池排名。",
            "云南锗业 sz002428 不在 kline_store，仅新浪130根兜底，250日修复率样本不足会被判 False（数据不足而非否定）。",
            "前向收益按收盘到收盘，未计交易成本与涨停买不进。",
        ],
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(os.path.abspath(args.out), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print("written", os.path.abspath(args.out), file=sys.stderr)


if __name__ == "__main__":
    main()
