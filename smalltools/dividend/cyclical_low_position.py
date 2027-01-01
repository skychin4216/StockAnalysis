# -*- coding: utf-8 -*-
"""高息周期股「S 级低位候选」筛选（2027-01-01 用户口径）。

低位定义（取代股息率历史分位）：
  ① PB 处于近 10 年低位分位（≤30%）；
  ② 经营现金流能覆盖分红（经营现金流 TTM / 年度分红总额 ≥ 1.0）；
  ③ 周期位置不在景气顶部（cycle_stage 非「高位景气/高位转弱」，且价格3年分位<70%）；
  ④ 频繁定增直接剔除（东财 RPT_SEO_DETAIL 2019 起 ≥2 次），不进低位候选。
满足三项 → `grade=S`（唯一表示符合低位），满足两项 A、一项 B、否则 C。
定位：筛选低位候选、分批买入（收益 = 股息 + 价差）。

数据源（无 xtdata，全部文件/HTTP桥）：
  · 实时 PB/总市值/价格：qt.gtimg.cn
  · 10 年归母权益 TOTAL_EQUITY：东财 RPT_DMSK_FN_BALANCE（按 NOTICE_DATE 无未来函数）
  · 10 年经营现金流 NETCASH_OPERATE：东财 RPT_DMSK_FN_CASHFLOW（YTD → TTM）
  · 分红 DPS 历史：data/cache/_dividend_cache.json
  · 日线：data/kline_shards
输出：
  data/cache/cyclical_low_position_fundamentals.json（原始缓存）
  data/picks/cyclical_low_position.json（生产 rows 结构，含 grade/pb_pct_10y/ocf_div_cover/...）
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import os
import pickle
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bt import cyclical_dividend_wave_scan as CWS  # noqa: E402

WATCH = os.path.join(ROOT, "data", "picks", "dividend_watch.json")
DPS_CACHE = os.path.join(ROOT, "data", "cache", "_dividend_cache.json")
SHARDS = os.path.join(ROOT, "data", "kline_shards")
YEARS = os.path.join(ROOT, "data", "kline_years")
FUND_CACHE = os.path.join(ROOT, "data", "cache", "cyclical_low_position_fundamentals.json")
OUT = os.path.join(ROOT, "data", "picks", "cyclical_low_position.json")

EM = ("https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=__R__"
      "&columns=SECURITY_CODE,REPORT_DATE,NOTICE_DATE,__F__"
      "&filter=(SECURITY_CODE%3D%22__C__%22)(REPORT_DATE%3E%3D%272016-01-01%27)"
      "&pageSize=100&pageNumber=1&sortColumns=REPORT_DATE&sortTypes=1&source=WEB&client=WEB")
QT = "https://qt.gtimg.cn/q=__C__"
PB_LOW = 30.0
COVER_MIN = 1.0
PRICE_PCT_MAX = 70.0
DIV_YIELD_MIN = 4.0   # 高息周期股入池底线（收益=股息+价差，低息不算 S 级低位）


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _save(p, doc):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)


def _get(url, encoding="utf-8"):
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                             "Referer": "https://finance.qq.com/"}),
        timeout=10).read().decode(encoding, "ignore")


def _qt_batch(fulls):
    """腾讯批量实时：一次请求取 (price, PB, 总市值亿元) → 总股本(股)。"""
    out = {}
    try:
        txt = _get(QT.replace("__C__", ",".join(fulls)), "gbk")
        for line in txt.strip().split("\n"):
            p = line.split("~")
            if len(p) < 47:
                continue
            px = float(p[3]); pb = float(p[46]); cap_yi = float(p[45])
            out[p[2]] = {"price": px, "pb_now": pb, "cap_yi": cap_yi,
                         "shares": cap_yi * 1e8 / px if px > 0 else 0.0}
    except Exception:  # noqa: BLE001
        pass
    return out


def _qt(full):
    """腾讯实时：返回 (price, PB, 总市值亿元) → 总股本(股)。"""
    return _qt_batch([full]).get(full[-6:], {})


def _em_series(c6, report, field):
    url = EM.replace("__R__", report).replace("__F__", field).replace("__C__", c6)
    try:
        d = json.loads(_get(url))
        rows = (d.get("result") or {}).get("data") or []
        out = []
        for x in rows:
            v = x.get(field)
            if v is None:
                continue
            rd = str(x.get("REPORT_DATE") or "")[:10]
            nd = str(x.get("NOTICE_DATE") or "")[:10]
            # NOTICE_DATE 异常晚于报告期 180 天以上则按报告期+120 天保守截断
            try:
                d0 = dt.date.fromisoformat(rd); d1 = dt.date.fromisoformat(nd)
                if (d1 - d0).days > 180:
                    nd = (d0 + dt.timedelta(days=120)).isoformat()
            except Exception:  # noqa: BLE001
                pass
            out.append({"report": rd, "notice": nd, "v": float(v)})
        return out
    except Exception:  # noqa: BLE001
        return []


def _snaps(full):
    fp = os.path.join(SHARDS, full + ".pkl")
    if not os.path.isfile(fp):
        return []
    try:
        return pickle.load(open(fp, "rb")).get("snaps") or []
    except Exception:  # noqa: BLE001
        return []


def _long_history(full, c6, cache):
    """优先用已缓存 monthly/daily；否则从 data/kline_years 流式读近 10 年日线。"""
    if cache.get(c6, {}).get("monthly") and cache.get(c6, {}).get("daily750"):
        return cache[c6]["monthly"], cache[c6]["daily750"]
    by_month, daily = {}, []
    for y in range(2017, 2027):
        fp = os.path.join(YEARS, "kline_snap_%d.jsonl.gz" % y)
        if not os.path.isfile(fp):
            continue
        try:
            with gzip.open(fp, "rt", encoding="utf-8") as fh:
                for line in fh:
                    if ('"%s"' % full) not in line:
                        continue
                    obj = json.loads(line)
                    if obj.get("code") != full:
                        continue
                    for s in (obj.get("snaps") or []):
                        d = str(s.get("date") or "")[:10]
                        c = float(s.get("close") or 0)
                        if c > 0:
                            by_month[d[:7]] = (d, c)
                            daily.append((d, c))
        except Exception:  # noqa: BLE001
            continue
    # 分片补充最新日线（kline_years 可能截止 12-12）
    fp = os.path.join(SHARDS, full + ".pkl")
    if os.path.isfile(fp):
        try:
            for s in (pickle.load(open(fp, "rb")).get("snaps") or []):
                d = str(s.get("date") or "")[:10]
                c = float(s.get("close") or 0)
                if c > 0 and (not daily or d > daily[-1][0]):
                    daily.append((d, c))
                if c > 0:
                    by_month[d[:7]] = (d, c)
        except Exception:  # noqa: BLE001
            pass
    daily = sorted(set(daily))[-750:]
    monthly = [by_month[m] for m in sorted(by_month)[-120:]]
    cache.setdefault(c6, {})["monthly"] = monthly
    cache[c6]["daily750"] = daily
    return monthly, daily


def _pb_pct_10y(monthly, equity, shares, pb_now):
    """按 NOTICE_DATE 取当时已披露净资产，重构近 10 年 PB 序列并算当前分位。"""
    if shares <= 0 or not equity or len(monthly) < 40:
        return None
    eq = sorted(equity, key=lambda x: x["notice"])
    pbs = []
    j = 0
    for d, c in monthly:
        while j + 1 < len(eq) and eq[j + 1]["notice"] <= d:
            j += 1
        bv = eq[j]["v"] if eq[j]["notice"] <= d else None
        if bv and bv > 0:
            pbs.append({"d": d, "pb": c * shares / bv})
    if len(pbs) < 40:
        return None
    cur = pb_now if pb_now > 0 else pbs[-1]["pb"]
    pct = round(100.0 * sum(1 for x in pbs if x["pb"] <= cur) / len(pbs), 1)
    return {"pb_pct_10y": pct, "pb_now": round(cur, 2), "pb_med_10y": round(
        sorted(x["pb"] for x in pbs)[len(pbs) // 2], 2), "n_pb": len(pbs)}


def _ocf_ttm_yi(ocf):
    """累计 YTD 经营现金流 → 最新 TTM（亿元）。"""
    if not ocf:
        return None
    by_rep = {x["report"]: x["v"] for x in ocf}
    reps = sorted(by_rep)
    last = reps[-1]
    y, md = last[:4], last[5:]
    if md == "12-31":
        ttm = by_rep[last]
    else:
        prev_annual = "%s-12-31" % (int(y) - 1)
        prev_same = "%s-%s" % (int(y) - 1, md)
        if prev_annual in by_rep and prev_same in by_rep:
            ttm = by_rep[prev_annual] + by_rep[last] - by_rep[prev_same]
        else:
            ttm = by_rep[last]
    return round(ttm / 1e8, 2)


def _dps_ttm(c6):
    dd = (_load(DPS_CACHE, {}) or {}).get("data") or {}
    items = dd.get(c6) or []
    cutoff = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    return round(sum(float(x.get("dps") or 0) for x in items
                     if str(x.get("date") or "")[:10] >= cutoff), 4)


def run(refresh=False):
    pool = (_load(WATCH, {}) or {}).get("rows_all") or []
    cands = [r for r in pool if (r.get("sector") or "") in CWS.CYCLICAL]
    dil = CWS._dilution_map()
    cache = _load(FUND_CACHE, {}) or {}
    fulls = [("sh" if r["code"][-6:][0] in "569" else "sz") + r["code"][-6:] for r in cands]
    # 每轮刷新实时 PB/总市值（单次批量请求），10 年权益/现金流/月线仅在 --refresh 时重抓
    qmap = _qt_batch(fulls)
    for r, full in zip(cands, fulls):
        c6 = r["code"][-6:]
        ent = cache.setdefault(c6, {})
        if qmap.get(c6):
            ent["qt"] = qmap[c6]
        if refresh or not ent.get("equity") or not ent.get("ocf"):
            ent["qt"] = ent.get("qt") or _qt(full)
            ent["equity"] = _em_series(c6, "RPT_DMSK_FN_BALANCE", "TOTAL_EQUITY")
            ent["ocf"] = _em_series(c6, "RPT_DMSK_FN_CASHFLOW", "NETCASH_OPERATE")
    _save(FUND_CACHE, cache)

    rows = []
    for r in cands:
        c6 = r["code"][-6:]
        full = ("sh" if c6[0] in "569" else "sz") + c6
        c = cache.get(c6) or {}
        q = c.get("qt") or {}
        monthly, daily = _long_history(full, c6, cache)
        snaps = _snaps(full)
        pb = _pb_pct_10y(monthly, c.get("equity") or [], float(q.get("shares") or 0),
                         float(q.get("pb_now") or 0))
        ocf_yi = _ocf_ttm_yi(c.get("ocf") or [])
        dps = _dps_ttm(c6)
        div_yi = round(dps * float(q.get("shares") or 0) / 1e8, 2) if q.get("shares") else 0.0
        cover = round(ocf_yi / div_yi, 2) if (ocf_yi is not None and div_yi > 0) else None
        # 周期位置用近 3 年日线（750 根）计算，避免分片仅 350 根导致分位失真
        cl = [v for _, v in daily]
        px = cl[-1] if cl else 0.0
        w3 = cl[-750:]
        price_pct_3y = round(100.0 * sum(1 for x in w3 if x <= px) / len(w3), 1) if w3 else 50.0
        ma120 = [sum(cl[i - 119:i + 1]) / 120.0 for i in range(119, len(cl))] if len(cl) >= 180 else []
        slope = round((ma120[-1] / ma120[-61] - 1) * 100, 2) if len(ma120) >= 61 else 0.0
        if price_pct_3y <= 30 and slope <= 0.5:
            stage = "底部/左侧"
        elif price_pct_3y <= 65 and slope > 0:
            stage = "复苏早期"
        elif price_pct_3y >= 70 and slope > 1.0:
            stage = "高位景气"
        elif price_pct_3y >= 65 and slope <= 0:
            stage = "高位转弱"
        else:
            stage = "下行中段"
        dilute = bool(dil.get(c6) or "定增频繁" in str(r.get("flag") or ""))
        dy = float(r.get("div_yield") or 0)
        c0 = dy >= DIV_YIELD_MIN
        c1 = bool(pb and pb["pb_pct_10y"] <= PB_LOW)
        c2 = bool(cover is not None and cover >= COVER_MIN)
        c3 = (stage not in ("高位景气", "高位转弱") and price_pct_3y < PRICE_PCT_MAX)
        n_ok = int(c1) + int(c2) + int(c3)
        # 低息(<4%)直接不进 S/A/B 低位档；三条件全过且非频繁定增才 S
        grade = ("S" if (c0 and n_ok == 3 and not dilute) else
                 ("A" if (c0 and n_ok == 2 and not dilute) else
                  ("B" if (c0 and n_ok == 1 and not dilute) else "C")))
        rows.append({"code": full, "c6": c6, "name": r.get("name") or c6,
                     "sector": r.get("sector") or "", "div_yield": float(r.get("div_yield") or 0),
                     "grade": grade, "s_low_position": grade == "S",
                     "pb_pct_10y": pb["pb_pct_10y"] if pb else None,
                     "pb_now": pb["pb_now"] if pb else None,
                     "pb_med_10y": pb["pb_med_10y"] if pb else None,
                     "ocf_ttm_yi": ocf_yi, "dps_ttm": dps, "div_total_yi": div_yi,
                     "ocf_div_cover": cover, "cycle_stage": stage,
                     "price_pct_3y": price_pct_3y, "ma120_slope": slope,
                     "dilution_flag":
                         "❕定增频繁(%d次)" % int((dil.get(c6) or {}).get("count") or 0) if dilute else "",
                     "conditions": {"div_yield_ge4": c0, "pb_low_10y": c1,
                                    "ocf_cover_div": c2, "cycle_not_top": c3},
                     "wave_ok": bool(CWS.WP.buy_point(snaps).get("ok")) if len(snaps) >= 60 else False})
    rows.sort(key=lambda x: (int(x["grade"] == "S"), int(x["wave_ok"]),
                             x["ocf_div_cover"] or 0, -(x["pb_pct_10y"] if x["pb_pct_10y"] is not None else 999)),
              reverse=True)
    doc = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "as_of": "2026-12-31",
           "strategy": "低位=S级：股息率≥4% + PB近10年分位≤30% + 经营现金流TTM/年度分红≥1.0 + 周期非景气顶部；剔除频繁定增",
           "s_codes": [r["code"] for r in rows if r["grade"] == "S"],
           "s_rows": [r for r in rows if r["grade"] == "S"],
           "rows": rows}
    _save(FUND_CACHE, cache)
    _save(OUT, doc)
    print("S级低位候选 %d/%d 只：%s" % (len(doc["s_codes"]), len(rows),
                                       "、".join("%s %s" % (r["c6"], r["name"]) for r in rows if r["grade"] == "S")))
    for r in rows[:20]:
        print("  %-3s %-9s %-8s PB10y=%s%% 现金流覆盖=%s 周期=%s%s" % (
            r["grade"], r["code"], r["name"], r["pb_pct_10y"], r["ocf_div_cover"],
            r["cycle_stage"], r["dilution_flag"]))
    return doc


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    run(refresh=ap.parse_args().refresh)
