# -*- coding: utf-8 -*-
"""涨停收盘票积累池（2026-12-18 用户口径）。

每天把「当日触及涨停且到收盘仍封住」的票逐日累计到
`data/first_limit_pool.jsonl`（date+code 去重，永久留痕），并生成
`data/first_limit_pool.json` 与 APK 资产 `app/src/main/assets/data/recent_limit_pullback.json`：
近 N 个交易日有过涨停收盘、且当前已从涨停价回调 3%~15% 的票（优先选股用）。

用法：python smalltools/first_limit/first_limit_archive.py [--days 10] [--json]
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)
ROOT = os.path.dirname(SMALL)
for _p in (SMALL, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

POOL_JSONL = os.path.join(ROOT, "data", "first_limit_pool.jsonl")
POOL_JSON = os.path.join(ROOT, "data", "first_limit_pool.json")
APK_ASSET = os.path.join(ROOT, "app", "src", "main", "assets", "data",
                         "recent_limit_pullback.json")


def _thr(code):
    d = str(code or "")[-6:]
    if d.startswith("688") or d.startswith("300") or d.startswith("301"):
        return 19.8
    if d.startswith("8") or d.startswith("4"):
        return 29.5
    return 9.8


def _load_store():
    from kline.kline_store import load_store_for
    meta_path = os.path.join(ROOT, "data", "kline_shards", "meta.json")
    if not os.path.isfile(meta_path):
        return {}
    meta = json.load(open(meta_path, encoding="utf-8")) or {}
    codes = [c for c in (meta.get("codes") or {})
             if not c.startswith("sh000") and not c.startswith("sz399")]
    out = {}
    for i in range(0, len(codes), 200):
        try:
            out.update(load_store_for(codes[i:i + 200], bars=400))
        except Exception:
            continue
    return out


def scan(store=None):
    store = store if store is not None else _load_store()
    rows = []
    for code, ent in store.items():
        snaps = (ent or {}).get("snaps") or []
        need = _thr(code) - 0.3
        for i in range(1, len(snaps)):
            b = snaps[i]
            prev = snaps[i - 1]
            try:
                close = float(b.get("close") or 0)
                high = float(b.get("high") or 0)
                pc = float(prev.get("close") or 0)
            except (TypeError, ValueError):
                continue
            if pc <= 0 or close <= 0 or high <= 0:
                continue
            chg = (close / pc - 1) * 100
            if chg < need or abs(close - high) > 0.005:   # 收盘仍封在最高=涨停收盘
                continue
            rows.append({"date": str(b.get("date") or "")[:10],
                         "code": code,
                         "close": round(close, 3),
                         "chg": round(chg, 2),
                         "limit_thr": _thr(code)})
    rows.sort(key=lambda r: (r["date"], r["code"]))
    return rows


def append_pool(rows):
    seen = set()
    if os.path.isfile(POOL_JSONL):
        with open(POOL_JSONL, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                seen.add((r.get("date"), r.get("code")))
    fresh = [r for r in rows if (r["date"], r["code"]) not in seen]
    if fresh:
        os.makedirs(os.path.dirname(POOL_JSONL), exist_ok=True)
        with open(POOL_JSONL, "a", encoding="utf-8") as f:
            for r in fresh:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return len(fresh)


def build_pullback(days=10, store=None):
    """近 N 日涨停收盘 + 当前回调 3%~15% 的票（优先选股）。"""
    if not os.path.isfile(POOL_JSONL):
        return {"asof": "", "rows": [], "n": 0}
    rows = []
    with open(POOL_JSONL, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if ln:
                try:
                    rows.append(json.loads(ln))
                except ValueError:
                    pass
    if not rows:
        return {"asof": "", "rows": [], "n": 0}
    last_day = max(r["date"] for r in rows)
    recent = {}
    for r in rows:
        if r["date"] > last_day:
            continue
        # 以自然日窗口粗筛（日线无交易日历时足够稳）
        if (time.mktime(time.strptime(last_day, "%Y-%m-%d"))
                - time.mktime(time.strptime(r["date"], "%Y-%m-%d"))) > days * 86400:
            continue
        d = recent.setdefault(r["code"], {"code": r["code"], "last_limit_date": r["date"],
                                          "limit_close": r["close"]})
        if r["date"] > d["last_limit_date"]:
            d.update({"last_limit_date": r["date"], "limit_close": r["close"]})
    store = store if store is not None else _load_store()
    out = []
    for code, d in recent.items():
        snaps = (store.get(code) or {}).get("snaps") or []
        if not snaps:
            continue
        cur = float(snaps[-1].get("close") or 0)
        pull = (cur / d["limit_close"] - 1) * 100 if d["limit_close"] else 0
        if not (-15.0 <= pull <= -3.0):
            continue
        out.append({"code": code, "name": (store.get(code) or {}).get("name") or "",
                    "last_limit_date": d["last_limit_date"],
                    "limit_close": d["limit_close"], "close": round(cur, 3),
                    "pullback_pct": round(pull, 2)})
    out.sort(key=lambda x: x["last_limit_date"], reverse=True)
    return {"asof": last_day, "days": days, "rows": out, "n": len(out)}


def main():
    ap = argparse.ArgumentParser(description="涨停收盘票积累池")
    ap.add_argument("--days", type=int, default=10)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    store = _load_store()
    rows = scan(store)
    fresh = append_pool(rows)
    pb = build_pullback(a.days, store)
    for path, obj in ((POOL_JSON, {"asof": pb["asof"], "total": len(rows),
                                   "pullback": pb}), (APK_ASSET, pb)):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    if a.json:
        print(json.dumps({"scan": len(rows), "fresh": fresh, "pullback": pb}, ensure_ascii=False))
        return 0
    print("涨停收盘：本轮扫描 %d 条，新增 %d 条；近%d日涨停回调 %d 只（asof %s）"
          % (len(rows), fresh, a.days, pb["n"], pb["asof"]))
    for r in pb["rows"][:10]:
        print("  %s %s 涨停日%s 回调%.1f%%" % (r["code"], r["name"], r["last_limit_date"], r["pullback_pct"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
