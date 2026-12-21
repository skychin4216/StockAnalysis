# -*- coding: utf-8 -*-
"""涨停强趋势候选池（2026-12-21 用户确认落地 规则4）。

选股条件（全部只用截至 asof 的历史日线，无未来函数）：
  1) 近 5~10 个交易日内至少出现过一次涨停（主板 9.5% / 双创 19.0% / 北交 29.0%）；
  2) 趋势向上：MA5 > MA10 > MA20 且 MA20 >= 5 日前 MA20；
  3) 未破 10 日线：最新收盘 >= MA10；
  4) 回踩缩量（加分项/买点标记）：涨停后自高点回撤 2%~15%，且最新低点 >= MA10，
     且 5 日均量 < 10 日均量（缩量洗盘）。

输出: data/limit_trend_pool.json + APK 资产
      app/src/main/assets/data/limit_trend_pool.json
用法:
  python smalltools/first_limit/limit_trend_pool.py [--asof YYYY-MM-DD] [--json]
"""
from __future__ import print_function

import argparse
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)
ROOT = os.path.dirname(SMALL)
for _p in (SMALL, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = os.path.join(ROOT, "data", "limit_trend_pool.json")
APK_ASSET = os.path.join(ROOT, "app", "src", "main", "assets", "data",
                         "limit_trend_pool.json")
LU_WIN = 10          # 近 10 个交易日内有涨停
MIN_BARS = 25


def _thr(code, name=""):
    c = str(code or "")[-6:]
    nm = str(name or "").upper().replace("*", "")
    if nm.startswith("ST") or "退" in str(name or ""):
        return 4.8
    if c.startswith(("30", "68")):
        return 19.0
    if c.startswith(("8", "4")):
        return 29.0
    return 9.5


def _is_etf(code):
    c = str(code or "")[-6:]
    return c[:2] in ("51", "56", "58", "15", "16", "18")


def _f(x, k):
    try:
        return float(x.get(k) or 0)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def eval_code(code, name, snaps, asof=None, i=None):
    """单票评估；返回候选 dict 或 None。"""
    if _is_etf(code):
        return None
    rows = [s for s in (snaps or []) if _f(s, "close") > 0 and
            (asof is None or str(s.get("date") or "") <= str(asof))]
    n = len(rows)
    if n < MIN_BARS:
        return None
    if i is None:
        i = n - 1
    if i >= n or i < MIN_BARS - 1:
        return None
    cl = [_f(s, "close") for s in rows]
    thr = _thr(code, name)
    lu = None
    for j in range(max(1, i - LU_WIN + 1), i + 1):
        if cl[j - 1] > 0 and (cl[j] / cl[j - 1] - 1.0) * 100.0 >= thr:
            lu = j
    if lu is None:
        return None
    ma5 = sum(cl[i - 4:i + 1]) / 5.0
    ma10 = sum(cl[i - 9:i + 1]) / 10.0
    ma20 = sum(cl[i - 19:i + 1]) / 20.0
    ma20p = sum(cl[i - 24:i - 4]) / 20.0
    if not (ma5 > ma10 > ma20 and ma20 >= ma20p):
        return None
    px = cl[i]
    if px < ma10 * 0.99:
        return None
    lows = [_f(s, "low") or _f(s, "close") for s in rows]
    if lows[i] < ma10 * 0.99:
        return None
    highs = [_f(s, "high") or _f(s, "close") for s in rows]
    post_hi = max(highs[lu:i + 1]) if highs[lu:i + 1] else highs[i]
    pullback_pct = (px / post_hi - 1.0) * 100.0 if post_hi > 0 else 0.0
    vols = [_f(s, "volume") for s in rows]
    v5 = sum(vols[max(0, i - 4):i + 1]) / max(1, len(vols[max(0, i - 4):i + 1]))
    v10 = sum(vols[max(0, i - 9):i + 1]) / max(1, len(vols[max(0, i - 9):i + 1]))
    shrink = bool(v10 > 0 and v5 < v10 * 0.95)
    pullback_ok = bool(-15.0 <= pullback_pct <= -2.0 and shrink and i > lu)
    kind = "回踩缩量不破MA10" if pullback_ok else (
        "涨停强趋势(不追高)" if i <= lu else "涨停后整理")
    return {
        "code": code, "name": name or code, "asof": str(rows[i].get("date") or ""),
        "close": round(px, 3), "limit_date": str(rows[lu].get("date") or ""),
        "limit_gain": round((cl[lu] / cl[lu - 1] - 1.0) * 100.0, 2) if cl[lu - 1] > 0 else 0.0,
        "ma5": round(ma5, 3), "ma10": round(ma10, 3), "ma20": round(ma20, 3),
        "pullback_pct": round(pullback_pct, 2), "vol5_10": round(v5 / v10, 2) if v10 > 0 else 0.0,
        "shrink": shrink, "pullback_ok": pullback_ok, "buy_type": kind,
        "reason": "%s 涨停+趋势向上(MA5>MA10>MA20 且MA20上行)+守MA10 %.2f%s"
                  % (kind, ma10, "，回撤%.1f%%缩量%.2f" % (pullback_pct, v5 / v10)
                     if pullback_ok else ""),
    }


def scan(store, asof=None):
    out = []
    for code, ent in (store or {}).items():
        try:
            r = eval_code(code, (ent or {}).get("name") or code,
                          (ent or {}).get("snaps") or [], asof=asof)
        except Exception:
            r = None
        if r:
            out.append(r)
    out.sort(key=lambda x: (not x.get("pullback_ok"), x.get("asof") or "", x["code"]))
    return out


def save(rows, asof=None):
    doc = {"asof": asof or (rows[0]["asof"] if rows else ""), "n": len(rows),
           "rule": "近5~10交易日有涨停 + MA5>MA10>MA20 且 MA20 上行 + 守MA10；回踩缩量优先",
           "rows": rows}
    for p in (OUT, APK_ASSET):
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with io.open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=1)
            os.replace(tmp, p)
        except Exception:
            pass
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    from kline.kline_store import load_store
    store = load_store()
    try:
        from ingest import dynamic_kline as DK
        for sc, se in (DK.load_short_store() or {}).items():
            store.setdefault(sc, se)
    except Exception:
        pass
    rows = scan(store, asof=a.asof)
    doc = save(rows, a.asof)
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
    else:
        print("涨停强趋势候选 %d 只（asof %s）" % (len(rows), doc.get("asof")))
        for r in rows[:30]:
            print("  %-8s %-6s %-8s 收%.2f 回撤%.1f%% 量比%.2f %s"
                  % (r["code"], r["name"], r["limit_date"], r["close"],
                     r["pullback_pct"], r["vol5_10"], r["buy_type"]))
        print("落盘 %s ｜ %s" % (OUT, APK_ASSET))


if __name__ == "__main__":
    main()
