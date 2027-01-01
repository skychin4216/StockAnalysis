# -*- coding: utf-8 -*-
"""优质基金池筛选与 2026 回测：低波红利 ETF vs 进攻性 ETF（2026-12-31）。

背景：此前「高息长线 / 基金」回测的基金池实际只有 data/picks/etf_stat_pool.json
里的 22 只行业/主题 ETF（全为进攻型），不含低波红利 ETF；本脚本补齐低波红利
候选并做同口径 A/B，输出候选池 data/picks/etf_quality_pool.json 与统计
data/stats_archive/quality_fund_pool_bt.json。

口径：
  · 日线前复权，2026-01-01~2026-12-31；已有 kline_shards 直接复用，缺的从
    腾讯 proxy.finance.qq.com 拉取并缓存到 data/etf_quality_kline_cache.json；
  · 买入持有：区间收益 / 最大回撤 / 年化波动 / 收益波动比；
  · 动态离场策略：每日(!指标闸)收盘入场，最多持有 20 日，首次 MACD 红→绿或
    OBV 下穿 MAOBV(30) 或收盘下穿 BOLL 中轨(20) 次日收盘卖出；
  · 组合：等权低波红利 Top、等权进攻 Top、60/40 混合（日收益等权再平衡）。
"""
from __future__ import annotations

import json
import math
import os
import pickle
import sys
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bt.indicator_gate_bt import precompute, gate_at  # noqa: E402

SHARDS = os.path.join(ROOT, "data", "kline_shards")
CACHE = os.path.join(ROOT, "data", "etf_quality_kline_cache.json")
UNIVERSE = os.path.join(ROOT, "data", "etf_universe.json")
OUT_POOL = os.path.join(ROOT, "data", "picks", "etf_quality_pool.json")
OUT_STATS = os.path.join(ROOT, "data", "stats_archive", "quality_fund_pool_bt.json")

# 低波红利候选（按成交额 ≥1 亿筛自 etf_universe.json，A股红利/红利低波为主，含 2 只港股红利）
DIVIDEND = [
    ("sh512890", "红利低波ETF华泰柏瑞", "低波红利"),
    ("sh515080", "中证红利ETF招商", "低波红利"),
    ("sh510880", "红利ETF华泰柏瑞", "低波红利"),
    ("sh515450", "红利低波50ETF南方", "低波红利"),
    ("sh563020", "红利低波ETF易方达", "低波红利"),
    ("sh515100", "红利低波100ETF景顺", "低波红利"),
    ("sh515180", "红利ETF易方达", "低波红利"),
    ("sh510720", "红利国企ETF国泰", "低波红利"),
    ("sh513630", "港股低波红利ETF摩根", "港股红利"),
    ("sh513530", "港股通红利ETF华泰柏瑞", "港股红利"),
]
# 进攻性候选（沿用旧基金池核心 + 科创50/人工智能/机器人/半导体等弹性品种）
AGGRESSIVE = [
    ("sh512480", "半导体ETF国联安", "科技进攻"),
    ("sz159995", "芯片ETF华夏", "科技进攻"),
    ("sh515070", "人工智能ETF华夏", "科技进攻"),
    ("sh562500", "机器人ETF华夏", "科技进攻"),
    ("sh588000", "科创50ETF华夏", "科技进攻"),
    ("sh515880", "通信ETF国泰", "科技进攻"),
    ("sh512720", "计算机ETF国泰", "科技进攻"),
    ("sh512400", "有色金属ETF南方", "周期进攻"),
    ("sh515790", "光伏ETF华泰柏瑞", "新能源进攻"),
    ("sz159755", "电池ETF广发", "新能源进攻"),
    ("sh512660", "军工ETF国泰", "军工进攻"),
    ("sh516010", "游戏ETF国泰", "传媒进攻"),
]

HOLD = 20
URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get"
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
       "Referer": "https://finance.qq.com/"}


def _load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _fetch(code, bars=420):
    """腾讯前复权日线 → 统一 shard snap 结构。"""
    try:
        r = requests.get(URL, params={"param": "%s,day,,,%d,qfq" % (code, bars)},
                         timeout=8, headers=HDR)
        d = (r.json().get("data") or {}).get(code) or {}
        rows = d.get("qfqday") or d.get("day") or []
        return [{"date": str(x[0])[:10], "open": float(x[1]), "close": float(x[2]),
                 "high": float(x[3]), "low": float(x[4]), "volume": float(x[5])}
                for x in rows if len(x) >= 6 and float(x[2]) > 0]
    except Exception:  # noqa: BLE001
        return []


def _snaps(code, cache):
    """统一腾讯前复权日线（kline_shards 部分 ETF 未复权，如 sh512480 12-14 份额折算 -70%）。"""
    if code not in cache:
        cache[code] = _fetch(code)
        if cache[code]:
            print("  拉取 %s: %d 根" % (code, len(cache[code])))
    s = cache.get(code) or []
    if len(s) >= 100:
        return s
    fp = os.path.join(SHARDS, code + ".pkl")
    if os.path.isfile(fp):
        try:
            return pickle.load(open(fp, "rb")).get("snaps") or []
        except Exception:  # noqa: BLE001
            pass
    return []


def _ema(vals, n):
    out = [0.0] * len(vals)
    if not vals:
        return out
    k = 2.0 / (n + 1); e = vals[0]; out[0] = e
    for i in range(1, len(vals)):
        e = vals[i] * k + e * (1 - k); out[i] = e
    return out


def _year_metrics(snaps):
    rows = [s for s in snaps if str(s.get("date") or "").startswith("2026")]
    cl = [float(s["close"]) for s in rows]
    if len(cl) < 60:
        return None
    ret = (cl[-1] / cl[0] - 1) * 100
    daily = [(cl[i] / cl[i - 1] - 1) for i in range(1, len(cl))]
    vol = (sum((x - sum(daily) / len(daily)) ** 2 for x in daily) / len(daily)) ** 0.5 * math.sqrt(242) * 100
    peak = cl[0]; mdd = 0.0
    for c in cl:
        peak = max(peak, c)
        mdd = min(mdd, (c / peak - 1) * 100)
    return {"n_days": len(cl), "ret_pct": round(ret, 2), "mdd_pct": round(mdd, 2),
            "vol_pct": round(vol, 2), "ret_vol": round(ret / vol, 2) if vol > 0 else 0,
            "daily": daily, "dates": [str(s["date"]) for s in rows]}


def _strategy(snaps):
    """指标闸 + 动态离场事件收益（同 dividend_etf_dynamic_exit_bt 口径）。"""
    p = precompute(snaps)
    cl = p["cl"]
    dif = [a - b for a, b in zip(_ema(cl, 12), _ema(cl, 26))]
    dea = _ema(dif, 9)
    hist = [2 * (a - b) for a, b in zip(dif, dea)]
    vol = [float(s.get("volume") or 0) for s in snaps]
    obv = [0.0] * len(cl)
    for i in range(1, len(cl)):
        obv[i] = obv[i - 1] + (vol[i] if cl[i] > cl[i - 1] else (-vol[i] if cl[i] < cl[i - 1] else 0))
    maobv = [None] * len(cl); mid = [None] * len(cl)
    for i in range(30, len(cl)):
        maobv[i] = sum(obv[i - 29:i + 1]) / 30
        mid[i] = sum(cl[i - 19:i + 1]) / 20
    out = []
    for i in range(40, len(cl) - HOLD - 1):
        if not p["date"][i].startswith("2026") or cl[i] <= 0:
            continue
        if gate_at(p, i)["veto"]:
            continue
        r = None
        for j in range(i + 1, i + HOLD + 1):
            sig = (hist[j] < 0 and hist[j - 1] >= 0)
            if not sig and maobv[j] and maobv[j - 1]:
                sig = obv[j - 1] >= maobv[j - 1] and obv[j] < maobv[j]
            if not sig and mid[j] and mid[j - 1]:
                sig = cl[j - 1] >= mid[j - 1] and cl[j] < mid[j]
            if sig:
                r = (cl[j] / cl[i] - 1) * 100
                break
        if r is None:
            r = (cl[i + HOLD] / cl[i] - 1) * 100
        out.append(r)
    if not out:
        return {"n": 0}
    g = sum(x for x in out if x > 0); l = -sum(x for x in out if x < 0)
    return {"n": len(out), "mean": round(sum(out) / len(out), 2),
            "win": round(100.0 * sum(1 for x in out if x > 0) / len(out), 1),
            "pf": round(g / l, 2) if l > 0 else 0}


def _portfolio(rows, weight=1.0):
    """等权日收益再平衡组合（2026 年，按各 ETF 共同交易日对齐）。"""
    by_date = {}
    for r in rows:
        for d, x in zip(r["daily_dates"], r["daily"]):
            by_date.setdefault(d, []).append(x)
    dates = sorted(d for d, xs in by_date.items() if len(xs) >= 3)
    eq = [sum(by_date[d]) / len(by_date[d]) * weight for d in dates]
    nav = 1.0; peak = 1.0; mdd = 0.0
    for x in eq:
        nav *= (1 + x); peak = max(peak, nav); mdd = min(mdd, nav / peak - 1)
    return {"n_days": len(eq), "ret_pct": round((nav - 1) * 100, 2),
            "mdd_pct": round(mdd * 100, 2)}


def run():
    cache = _load_json(CACHE, {}) or {}
    uni = {str(r.get("symbol") or ""): r for r in (_load_json(UNIVERSE, {}) or {}).get("rows", [])}
    rows = []
    for code, name, kind in DIVIDEND + AGGRESSIVE:
        snaps = _snaps(code, cache)
        if len(snaps) < 100:
            print("  跳过 %s（数据不足）" % code)
            continue
        ym = _year_metrics(snaps)
        if not ym:
            continue
        st = _strategy(snaps)
        rec = {"code": code, "c6": code[-6:], "name": name, "kind": kind,
               "amount_yi": float((uni.get(code) or {}).get("amount_yi") or 0),
               "year": {k: v for k, v in ym.items() if k not in ("daily", "dates")},
               "dyn_exit": st, "daily": ym["daily"], "daily_dates": ym["dates"]}
        rows.append(rec)
        print("  %s %-18s %-8s 年%+.2f%% 回撤%.2f%% 波动%.2f%% | 策略 n=%d 均%+.2f%% 胜%.1f%% PF%.2f" % (
            code, name, kind, rec["year"]["ret_pct"], rec["year"]["mdd_pct"],
            rec["year"]["vol_pct"], st["n"], st.get("mean", 0), st.get("win", 0), st.get("pf", 0)))
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))

    # 按「低波红利：收益波动比 + 回撤小」「进攻：年收益 + 策略 PF」选 Top
    div = [r for r in rows if r["kind"] in ("低波红利", "港股红利")]
    agg = [r for r in rows if r["kind"] not in ("低波红利", "港股红利")]
    div_top = sorted(div, key=lambda r: (r["year"]["ret_vol"], -r["year"]["mdd_pct"]), reverse=True)[:5]
    agg_ranked = sorted(agg, key=lambda r: (r["year"]["ret_pct"] + 15 * r["dyn_exit"].get("pf", 0)), reverse=True)
    agg_top = agg_ranked[:6]
    # 进攻 Top10 = 上述 Top6 + 其余按动态离场 PF 前 4（保留做T/离场适配品种）
    agg_top10 = agg_top + sorted(agg_ranked[6:],
                                 key=lambda r: (r["dyn_exit"].get("pf", 0), r["year"]["ret_pct"]),
                                 reverse=True)[:4]
    p_div = _portfolio(div_top)
    p_agg = _portfolio(agg_top)
    dates = sorted(set([r["daily_dates"] for r in div_top][0]) |
                   set([r["daily_dates"] for r in agg_top][0]))
    mix_eq = []
    dmap = {}
    for r in div_top:
        for d, x in zip(r["daily_dates"], r["daily"]):
            ent = dmap.setdefault(d, [0.0, 0.0])
            ent[0] += x * 0.6; ent[1] += 0.6
    for r in agg_top:
        for d, x in zip(r["daily_dates"], r["daily"]):
            ent = dmap.setdefault(d, [0.0, 0.0])
            ent[0] += x * 0.4; ent[1] += 0.4
    nav = 1.0; peak = 1.0; mdd = 0.0
    for d in sorted(dmap):
        v, wt = dmap[d]
        if wt < 0.5:
            continue
        nav *= (1 + v / wt); peak = max(peak, nav); mdd = min(mdd, nav / peak - 1)
    p_blend = {"n_days": len(dates), "ret_pct": round((nav - 1) * 100, 2),
               "mdd_pct": round(mdd * 100, 2)}

    pool = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "as_of": "2026-12-31",
            "note": "优质基金候选池（低波红利+进攻性ETF），尚未自动并入生产 multi_source_usecase 基金源",
            "low_vol_dividend": [{"code": r["code"], "name": r["name"], "kind": r["kind"]} for r in div_top],
            "aggressive": [{"code": r["code"], "name": r["name"], "kind": r["kind"]} for r in agg_top],
            "aggressive_top10": [{"code": r["code"], "name": r["name"], "kind": r["kind"],
                                  "ret_pct_2026": r["year"]["ret_pct"],
                                  "dyn_exit_pf": r["dyn_exit"].get("pf", 0),
                                  "amount_yi": r["amount_yi"]} for r in agg_top10]}
    os.makedirs(os.path.dirname(OUT_POOL), exist_ok=True)
    with open(OUT_POOL, "w", encoding="utf-8") as f:
        json.dump(pool, f, ensure_ascii=False, indent=1)

    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "name": "quality_fund_pool_bt",
           "cmd": "python smalltools/bt/quality_fund_pool_bt.py",
           "n": len(rows), "window": "2026-01-01~2026-12-31",
           "old_fund_source": "data/picks/etf_stat_pool.json (22 只行业/主题 ETF，无低波红利)",
           "rows": [{k: v for k, v in r.items() if k not in ("daily", "daily_dates")} for r in rows],
           "dividend_top": [r["code"] for r in div_top],
           "aggressive_top": [r["code"] for r in agg_top],
           "portfolio": {"低波红利Top5等权": p_div, "进攻Top6等权": p_agg,
                         "60%红利+40%进攻": p_blend},
           "conclusion": ("低波红利Top5等权 2026 年 %+.2f%% / 回撤 %.2f%%，进攻Top6等权 %+.2f%% / 回撤 %.2f%%，"
                          "60/40 混合 %+.2f%% / 回撤 %.2f%%；旧基金池 22 只全为进攻型，缺低波红利对冲。"
                          % (p_div["ret_pct"], p_div["mdd_pct"], p_agg["ret_pct"], p_agg["mdd_pct"],
                             p_blend["ret_pct"], p_blend["mdd_pct"]))}
    os.makedirs(os.path.dirname(OUT_STATS), exist_ok=True)
    with open(OUT_STATS, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("\n组合:", doc["portfolio"])
    print("结论:", doc["conclusion"])
    return doc


if __name__ == "__main__":
    run()
