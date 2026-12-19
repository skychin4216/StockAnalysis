# -*- coding: utf-8 -*-
"""首次涨停积累池（2026-12-19 改为 SQLite 数据库 + 趋势剔除 + 只留最近5交易日首次涨停）。

口径（用户 2026-12-19 确认）：
  · 存储：`data/first_limit_pool.db`（sqlite 表 pool，主键 date+code），不再写裸 jsonl；
    `data/first_limit_pool.jsonl` 仅作历史归档（首次建库时迁移一次后不再追加）。
  · 只添加「最近 KEEP_DAYS(默认5) 个交易日」内、且为**首次涨停**（前 5 个交易日无涨停收盘）的票。
  · 趋势向下（个股 收盘<MA20 或 MA20 下行，或所属板块 ETF 趋势 down）→ 直接从数据库剔除。
  · 输出：`data/first_limit_pool.json`（汇总）+ APK 资产
    `app/src/main/assets/data/recent_limit_pullback.json`（池内涨停后回调 3%~15% 的票）。

窗口回测（`data/stats_archive/first_limit_window_5v10_20261219.json`，557 只/近180日）：
  5 日 D+1 -0.12% / D+5 +0.45%；10 日 D+1 +0.05% / D+5 +0.49% —— 10 日略优但差距在噪声内；
  按「池只留最近5交易日首次涨停」口径，回调窗口默认 5 日（--days 10 --keep-days 10 可放宽）。

用法：python smalltools/first_limit/first_limit_archive.py [--keep-days 5] [--days 5] [--json]
"""
import argparse
import json
import os
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)
ROOT = os.path.dirname(SMALL)
for _p in (SMALL, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

POOL_JSONL = os.path.join(ROOT, "data", "first_limit_pool.jsonl")
POOL_DB = os.path.join(ROOT, "data", "first_limit_pool.db")
POOL_JSON = os.path.join(ROOT, "data", "first_limit_pool.json")
APK_ASSET = os.path.join(ROOT, "app", "src", "main", "assets", "data",
                         "recent_limit_pullback.json")
KEEP_DAYS = 5          # 最近 N 个交易日内的首次涨停才入池
FIRST_LOOKBACK = 5     # 首次涨停判定：前 N 个交易日无涨停收盘
PULLBACK_DAYS = 5      # 涨停后回调选股窗口（交易日）

DDL = """
CREATE TABLE IF NOT EXISTS pool (
  date TEXT NOT NULL,
  code TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  close REAL NOT NULL DEFAULT 0,
  chg REAL NOT NULL DEFAULT 0,
  limit_thr REAL NOT NULL DEFAULT 0,
  is_first INTEGER NOT NULL DEFAULT 1,
  trend TEXT NOT NULL DEFAULT '',
  sector TEXT NOT NULL DEFAULT '',
  added_at TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (date, code)
)
"""


def _conn():
    os.makedirs(os.path.dirname(POOL_DB), exist_ok=True)
    conn = sqlite3.connect(POOL_DB, timeout=30)
    conn.execute(DDL)
    return conn


def _migrate_jsonl(conn):
    """旧 jsonl → sqlite 首次迁移（表空且 jsonl 存在时）。"""
    try:
        n = conn.execute("SELECT COUNT(*) FROM pool").fetchone()[0]
    except Exception:  # noqa: BLE001
        n = 0
    if n or not os.path.isfile(POOL_JSONL):
        return 0
    rows = []
    with open(POOL_JSONL, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            rows.append((str(r.get("date") or ""), str(r.get("code") or ""), "",
                         float(r.get("close") or 0), float(r.get("chg") or 0),
                         float(r.get("limit_thr") or 0), 1, "", "",
                         time.strftime("%Y-%m-%d %H:%M:%S")))
    if rows:
        conn.executemany(
            "INSERT OR IGNORE INTO pool(date,code,name,close,chg,limit_thr,is_first,"
            "trend,sector,added_at) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        conn.commit()
    return len(rows)


def _thr(code):
    d = str(code or "")[-6:]
    if d.startswith("688") or d.startswith("300") or d.startswith("301"):
        return 19.8
    if d.startswith("8") or d.startswith("4"):
        return 29.5
    return 9.8


def _is_limit_close(code, b, prev):
    try:
        close = float(b.get("close") or 0)
        high = float(b.get("high") or 0)
        pc = float(prev.get("close") or 0)
    except (TypeError, ValueError):
        return False, 0.0
    if pc <= 0 or close <= 0 or high <= 0:
        return False, 0.0
    chg = (close / pc - 1) * 100
    if chg < _thr(code) - 0.3 or abs(close - high) > 0.005:
        return False, chg
    return True, chg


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
            out.update(load_store_for(codes[i:i + 200] + ["sh000001"], bars=400))
        except Exception:
            continue
    return out


def _trading_dates(store):
    idx = (store.get("sh000001") or {}).get("snaps") or []
    ds = sorted({str(b.get("date") or "")[:10] for b in idx if b.get("date")})
    if ds:
        return ds
    all_d = set()
    for ent in store.values():
        for b in (ent or {}).get("snaps") or []:
            if b.get("date"):
                all_d.add(str(b["date"])[:10])
    return sorted(all_d)


def _sector_map():
    try:
        d = json.load(open(os.path.join(ROOT, "data", "etf_sector_trend.json"),
                           encoding="utf-8")) or {}
        out = {}
        for k, v in (d.get("stock_overrides") or {}).items():
            out[str(k)[-6:]] = str((v or {}).get("trend") or "")
        return out
    except Exception:  # noqa: BLE001
        return {}


def _trend_latest(code, snaps, sector_map):
    """当前趋势（用于数据库剔除）：个股 MA20 破位/下行 或 所属板块 down → down。"""
    closes = [float(b.get("close") or 0) for b in snaps if b.get("close")]
    if len(closes) < 21:
        return "flat"
    px = closes[-1]
    ma20 = sum(closes[-20:]) / 20.0
    ma20p = sum(closes[-25:-5]) / 20.0 if len(closes) >= 25 else ma20
    t = "down" if (px < ma20 or ma20 < ma20p) else ("up" if (px > ma20 and ma20 >= ma20p) else "flat")
    if sector_map.get(str(code or "")[-6:]) == "down":
        return "down"
    return t


def scan(store=None, keep_days=KEEP_DAYS, with_trend=True):
    """扫描最近 keep_days 个交易日的「首次涨停收盘」票（含当前趋势判定）。"""
    store = store if store is not None else _load_store()
    dates = _trading_dates(store)
    recent = set(dates[-int(keep_days):]) if dates else set()
    if not recent:
        return []
    sec = _sector_map() if with_trend else {}
    rows = []
    for code, ent in store.items():
        if str(code).startswith(("sh000", "sz399")):
            continue
        snaps = (ent or {}).get("snaps") or []
        if len(snaps) < 2:
            continue
        trend = _trend_latest(code, snaps, sec) if with_trend else ""
        for i in range(1, len(snaps)):
            b = snaps[i]
            d = str(b.get("date") or "")[:10]
            if d not in recent:
                continue
            ok, chg = _is_limit_close(code, b, snaps[i - 1])
            if not ok:
                continue
            # 首次涨停：前 FIRST_LOOKBACK 个交易日无涨停收盘
            first = True
            for j in range(max(1, i - FIRST_LOOKBACK), i):
                okp, _ = _is_limit_close(code, snaps[j], snaps[j - 1])
                if okp:
                    first = False
                    break
            if not first:
                continue
            rows.append({"date": d, "code": code, "name": (ent or {}).get("name") or "",
                         "close": round(float(b.get("close") or 0), 3),
                         "chg": round(float(chg), 2),
                         "limit_thr": _thr(code), "is_first": 1, "trend": trend,
                         "sector": sec.get(str(code)[-6:], "")})
    rows.sort(key=lambda r: (r["date"], r["code"]))
    return rows


def sync_db(rows, conn=None, keep_days=KEEP_DAYS):
    """重建窗口池（只保留最近 keep_days 交易日首次涨停；趋势 down 剔除）。"""
    own = conn is None
    conn = conn or _conn()
    _migrate_jsonl(conn)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    down = [r for r in rows if str(r.get("trend") or "") == "down"]
    keep = [r for r in rows if str(r.get("trend") or "") != "down"]
    try:
        conn.execute("BEGIN")
        conn.execute("DELETE FROM pool")
        conn.executemany(
            "INSERT OR REPLACE INTO pool(date,code,name,close,chg,limit_thr,is_first,"
            "trend,sector,added_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(r["date"], r["code"], r.get("name") or "", float(r.get("close") or 0),
              float(r.get("chg") or 0), float(r.get("limit_thr") or 0),
              int(r.get("is_first") or 1), r.get("trend") or "",
              r.get("sector") or "", now) for r in keep])
        conn.commit()
    except Exception:  # noqa: BLE001
        conn.rollback()
        raise
    finally:
        if own:
            conn.close()
    return {"kept": len(keep), "down_pruned": len(down)}


def _db_rows(conn):
    try:
        cur = conn.execute(
            "SELECT date,code,name,close,chg,limit_thr,is_first,trend,sector FROM pool "
            "ORDER BY date DESC, code")
        return [dict(zip(("date", "code", "name", "close", "chg", "limit_thr",
                          "is_first", "trend", "sector"), r)) for r in cur.fetchall()]
    except Exception:  # noqa: BLE001
        return []


def build_pullback(days=PULLBACK_DAYS, store=None):
    """池内近 days 交易日首次涨停 + 当前回调 3%~15% 的票（优先选股）。"""
    conn = _conn()
    _migrate_jsonl(conn)
    rows = _db_rows(conn)
    conn.close()
    if not rows:
        return {"asof": "", "days": days, "rows": [], "n": 0, "source": "sqlite"}
    dates = sorted({r["date"] for r in rows})
    last_day = dates[-1]
    window = set(dates[-int(days):])
    recent = {}
    for r in rows:
        if r["date"] not in window:
            continue
        d = recent.setdefault(r["code"], {"code": r["code"], "name": r.get("name") or "",
                                          "last_limit_date": r["date"],
                                          "limit_close": r["close"]})
        if r["date"] > d["last_limit_date"]:
            d.update({"last_limit_date": r["date"], "limit_close": r["close"],
                      "name": r.get("name") or d.get("name") or ""})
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
        out.append({"code": code, "name": d.get("name") or (store.get(code) or {}).get("name") or "",
                    "last_limit_date": d["last_limit_date"],
                    "limit_close": d["limit_close"], "close": round(cur, 3),
                    "pullback_pct": round(pull, 2)})
    out.sort(key=lambda x: x["last_limit_date"], reverse=True)
    return {"asof": last_day, "days": days, "rows": out, "n": len(out), "source": "sqlite"}


def refresh(keep_days=KEEP_DAYS, days=PULLBACK_DAYS, store=None, write=True):
    """完整一轮：扫描最近 keep_days 首次涨停 → 重建 SQLite 池（剔趋势向下）→ 输出回调名单。"""
    store = store if store is not None else _load_store()
    rows = scan(store, keep_days=keep_days)
    conn = _conn()
    st = sync_db(rows, conn=conn, keep_days=keep_days)
    conn.close()
    pb = build_pullback(days, store)
    res = {"asof": pb["asof"], "scanned_first": len(rows), "kept": st["kept"],
           "down_pruned": st["down_pruned"], "keep_days": keep_days,
           "pullback": pb, "db": POOL_DB}
    if write:
        for path, obj in ((POOL_JSON, {"asof": pb["asof"], "total": st["kept"],
                                       "down_pruned": st["down_pruned"],
                                       "keep_days": keep_days, "db": "first_limit_pool.db",
                                       "pullback": pb}),
                          (APK_ASSET, pb)):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=1)
    return res


def main():
    ap = argparse.ArgumentParser(description="首次涨停积累池（SQLite + 趋势剔除）")
    ap.add_argument("--days", type=int, default=PULLBACK_DAYS)
    ap.add_argument("--keep-days", type=int, default=KEEP_DAYS)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--show", action="store_true", help="只看数据库当前内容")
    a = ap.parse_args()
    if a.show:
        conn = _conn()
        rows = _db_rows(conn)
        conn.close()
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            print("SQLite 池 %s：%d 条" % (POOL_DB, len(rows)))
            for r in rows[:20]:
                print("  %s %s %s %.2f %+.2f%% trend=%s" % (
                    r["date"], r["code"], r["name"], r["close"], r["chg"], r["trend"]))
        return 0
    res = refresh(keep_days=a.keep_days, days=a.days)
    pb = res["pullback"]
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    print("首次涨停池：最近%d交易日首次涨停 %d 条 → 入池 %d 条（趋势向下剔除 %d）｜DB %s"
          % (res["keep_days"], res["scanned_first"], res["kept"], res["down_pruned"], POOL_DB))
    print("涨停回调(%d日) %d 只（asof %s）" % (pb["days"], pb["n"], pb["asof"]))
    for r in pb["rows"][:10]:
        print("  %s %s 涨停日%s 回调%.1f%%" % (
            r["code"], r["name"], r["last_limit_date"], r["pullback_pct"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
