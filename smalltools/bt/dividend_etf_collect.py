# -*- coding: utf-8 -*-
"""低波红利 / 高股息 ETF 全集收集与质量筛选（2027-01-01）。

从 `data/etf_universe.json` 收集全部名称含「红利/股息/低波/分红」的 ETF，
腾讯前复权日线 420 根，计算 2026 全年收益/回撤/波动/收益波动比与指标闸+动态离场
策略统计；输出全集目录 `data/picks/etf_dividend_catalog.json`、生产可用精选
`data/picks/etf_dividend_selection.json`（rows 结构，供 multi_source_usecase 消费）
与统计归档 `data/stats_archive/dividend_etf_collect.json`。
"""
from __future__ import annotations

import concurrent.futures
import json
import math
import os
import sys
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bt.indicator_gate_bt import precompute, gate_at  # noqa: E402

UNIVERSE = os.path.join(ROOT, "data", "etf_universe.json")
CACHE = os.path.join(ROOT, "data", "etf_dividend_kline_cache.json")
OUT_CATALOG = os.path.join(ROOT, "data", "picks", "etf_dividend_catalog.json")
OUT_SELECTION = os.path.join(ROOT, "data", "picks", "etf_dividend_selection.json")
OUT_STATS = os.path.join(ROOT, "data", "stats_archive", "dividend_etf_collect.json")

URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get"
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
       "Referer": "https://finance.qq.com/"}
KEYS = ("红利", "股息", "低波", "分红")
HOLD = 20
MIN_LIQUIDITY = 0.5   # 成交额 ≥0.5 亿，避开流动性枯竭品种
MAX_VOL = 20.0        # 年化波动 ≤20%（低波口径）
MAX_MDD = -18.0       # 2026 最大回撤 ≥-18%


def _load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _fetch(code, bars=420):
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


def _ema(vals, n):
    out = [0.0] * len(vals)
    if not vals:
        return out
    k = 2.0 / (n + 1); e = vals[0]; out[0] = e
    for i in range(1, len(vals)):
        e = vals[i] * k + e * (1 - k); out[i] = e
    return out


def _kind(sym, name):
    if sym.startswith(("sh513", "sh520", "sz1595", "sz1592", "sz1597", "sz15969")) and any(
            k in name for k in ("港", "HK", "恒生", "香港")):
        return "港股红利"
    if "主动" in name or "精选" in name:
        return "主动红利"
    if any(k in name for k in ("低波", "低波动")):
        return "A股低波红利"
    return "A股高股息/红利"


def _metrics(snaps):
    rows = [s for s in snaps if str(s.get("date") or "").startswith("2026")]
    cl = [float(s["close"]) for s in rows]
    if len(cl) < 60:
        return None
    daily = [(cl[i] / cl[i - 1] - 1) for i in range(1, len(cl))]
    if any(abs(x) > 0.21 for x in daily):      # 复权/拆分坏点过滤
        return None
    ret = (cl[-1] / cl[0] - 1) * 100
    vol = (sum((x - sum(daily) / len(daily)) ** 2 for x in daily) / len(daily)) ** 0.5 * math.sqrt(242) * 100
    peak = cl[0]; mdd = 0.0
    for c in cl:
        peak = max(peak, c)
        mdd = min(mdd, (c / peak - 1) * 100)
    return {"n_days": len(cl), "ret_pct": round(ret, 2), "mdd_pct": round(mdd, 2),
            "vol_pct": round(vol, 2), "ret_vol": round(ret / vol, 2) if vol > 0 else 0}


def _dyn_exit(snaps):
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
        if not p["date"][i].startswith("2026") or cl[i] <= 0 or gate_at(p, i)["veto"]:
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
        out.append(r if r is not None else (cl[i + HOLD] / cl[i] - 1) * 100)
    if not out:
        return {"n": 0}
    g = sum(x for x in out if x > 0); l = -sum(x for x in out if x < 0)
    return {"n": len(out), "mean": round(sum(out) / len(out), 2),
            "win": round(100.0 * sum(1 for x in out if x > 0) / len(out), 1),
            "pf": round(g / l, 2) if l > 0 else 0}


def _one(row, cache):
    sym = str(row.get("symbol") or "")
    name = str(row.get("name") or "")
    if sym not in cache:
        cache[sym] = _fetch(sym)
    snaps = cache.get(sym) or []
    ym = _metrics(snaps)
    if not ym:
        return None
    return {"code": sym, "c6": sym[-6:], "name": name, "kind": _kind(sym, name),
            "amount_yi": round(float(row.get("amount_yi") or 0), 3),
            "year": ym, "dyn_exit": _dyn_exit(snaps)}


def run():
    uni = (_load(UNIVERSE, {}) or {}).get("rows") or []
    cands = [r for r in uni if any(k in str(r.get("name") or "") for k in KEYS)]
    cands.sort(key=lambda r: -float(r.get("amount_yi") or 0))
    cache = _load(CACHE, {}) or {}
    todo = [r for r in cands if r.get("symbol") not in cache]
    if todo:
        print("拉取 %d 只新增红利ETF日线..." % len(todo))
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(_fetch, r["symbol"]): r["symbol"] for r in todo}
            for fu in concurrent.futures.as_completed(futs):
                cache[futs[fu]] = fu.result()
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))

    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for rec in ex.map(lambda r: _one(r, cache), cands):
            if rec:
                rows.append(rec)
    rows.sort(key=lambda r: (-r["amount_yi"], -r["year"]["ret_pct"]))
    # A股精选：流动性≥0.5亿、低波(年化波动≤20%)、回撤≥-18%、动态离场 PF≥1.0、收益为正
    a_rows = [r for r in rows if not r["kind"].startswith("港股") and r["kind"] != "主动红利"]
    quality = [r for r in a_rows if r["amount_yi"] >= MIN_LIQUIDITY
               and r["year"]["vol_pct"] <= MAX_VOL and r["year"]["mdd_pct"] >= MAX_MDD
               and r["year"]["ret_pct"] > 0 and r["dyn_exit"].get("pf", 0) >= 1.0]
    # 按低波优先（收益波动比 + 策略PF），限 10 只
    quality.sort(key=lambda r: (r["year"]["ret_vol"] + 0.3 * r["dyn_exit"].get("pf", 0),
                                -r["year"]["vol_pct"]), reverse=True)
    selected = quality[:10]

    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "name": "dividend_etf_collect",
           "cmd": "python smalltools/bt/dividend_etf_collect.py",
           "n": len(rows), "window": "2026-01-01~2026-12-31",
           "filter": "名称含红利/股息/低波/分红；A股精选=成交额≥0.5亿&年化波动≤20%&回撤≥-18%&年收益>0&动态离场PF≥1.0",
           "rows": rows,
           "selected": [r["code"] for r in selected],
           "conclusion": "收集 %d 只低波红利/高股息相关 ETF，A股精选 %d 只（%s）；等权年收益 %+.2f%% / 回撤 %.2f%% / 波动 %.2f%%。" % (
               len(rows), len(selected), "、".join(r["code"] for r in selected),
               sum(r["year"]["ret_pct"] for r in selected) / max(1, len(selected)),
               sum(r["year"]["mdd_pct"] for r in selected) / max(1, len(selected)),
               sum(r["year"]["vol_pct"] for r in selected) / max(1, len(selected)))}
    for p, obj in ((OUT_CATALOG, {"generated_at": doc["ts"], "as_of": "2026-12-31",
                                  "count": len(rows), "rows": rows}),
                   (OUT_SELECTION, {"generated_at": doc["ts"], "as_of": "2026-12-31",
                                    "strategy": "低波红利/高股息ETF质量筛选（成交额≥0.5亿、波动≤20%、回撤≥-18%、动态离场PF≥1.0）",
                                    "rows": [{"code": r["code"], "name": r["name"], "kind": r["kind"],
                                              "amount_yi": r["amount_yi"], "ret_pct": r["year"]["ret_pct"],
                                              "vol_pct": r["year"]["vol_pct"], "mdd_pct": r["year"]["mdd_pct"],
                                              "score": round(r["year"]["ret_vol"], 2)} for r in selected]}),
                   (OUT_STATS, doc)):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    print(doc["conclusion"])
    for r in selected:
        print("  %s %-20s %-12s %5.2f亿 年%+.2f%% 回撤%.2f%% 波动%.2f%% 策略PF%.2f" % (
            r["code"], r["name"], r["kind"], r["amount_yi"], r["year"]["ret_pct"],
            r["year"]["mdd_pct"], r["year"]["vol_pct"], r["dyn_exit"].get("pf", 0)))
    return doc


if __name__ == "__main__":
    run()
