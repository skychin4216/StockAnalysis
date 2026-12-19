# -*- coding: utf-8 -*-
"""涨停积累池（2026-12-19 改 SQLite 数据库 + 趋势剔除 + 3/2/1 星强弱分级）。

口径（用户 2026-12-19 确认）：
  · 存储：`data/first_limit_pool.db`（sqlite 表 pool，主键 date+code）唯一事实源；
    旧 `data/first_limit_pool.jsonl` 已删除，不再读写裸 jsonl。
  · 只添加「最近 KEEP_DAYS(默认10) 个交易日」内、且为**首次触板/涨停**（前 5 个交易日无触板）的票。
  · 星级（强弱，供回调选股加权）：
      3星 = 开盘即涨停且全天未开板（一字/开盘封死，最强）；
      2星 = 盘中/尾盘涨停，或炸板后尾盘回封（曾炸板但收回涨停）；
      1星 = 触及涨停后炸板且未回封（冲高回落，仅观察）。
  · 趋势向下（个股 收盘<MA20 或 MA20 下行，或所属板块 ETF 趋势 down）→ 直接从数据库剔除。
  · 输出：`data/first_limit_pool.json`（汇总）+ APK 资产
    `app/src/main/assets/data/recent_limit_pullback.json`（池内自涨停/触板价回调 3%~15% 的票，含星级）。

窗口回测（`data/stats_archive/first_limit_window_5v10_20261219.json`，557 只/近180日）：
  5 日 D+1 -0.12% / D+5 +0.45%；10 日 D+1 +0.05% / D+5 +0.49%（10 日更优，故默认 10 日）。

用法：python smalltools/first_limit/first_limit_archive.py [--keep-days 10] [--days 10] [--json]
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

POOL_DB = os.path.join(ROOT, "data", "first_limit_pool.db")
POOL_JSON = os.path.join(ROOT, "data", "first_limit_pool.json")
APK_ASSET = os.path.join(ROOT, "app", "src", "main", "assets", "data",
                         "recent_limit_pullback.json")
KEEP_DAYS = 10         # 最近 N 个交易日内的首次涨停才入池（5v10 回测 10 日略优：D+1 +0.05% vs -0.12%）
FIRST_LOOKBACK = 5     # 首次涨停判定：前 N 个交易日无触板/涨停
PULLBACK_DAYS = 10     # 涨停后回调选股窗口（交易日）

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
  stars INTEGER NOT NULL DEFAULT 2,
  star_state TEXT NOT NULL DEFAULT '',
  limit_px REAL NOT NULL DEFAULT 0,
  open REAL NOT NULL DEFAULT 0,
  high REAL NOT NULL DEFAULT 0,
  low REAL NOT NULL DEFAULT 0,
  added_at TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (date, code)
)
"""
# 旧库（无星级列）自动迁移
_MIGRATE_COLS = (("stars", "INTEGER NOT NULL DEFAULT 2"),
                 ("star_state", "TEXT NOT NULL DEFAULT ''"),
                 ("limit_px", "REAL NOT NULL DEFAULT 0"),
                 ("open", "REAL NOT NULL DEFAULT 0"),
                 ("high", "REAL NOT NULL DEFAULT 0"),
                 ("low", "REAL NOT NULL DEFAULT 0"))


def _conn():
    os.makedirs(os.path.dirname(POOL_DB), exist_ok=True)
    conn = sqlite3.connect(POOL_DB, timeout=30)
    conn.execute(DDL)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(pool)").fetchall()}
        for _name, _ddl in _MIGRATE_COLS:
            if _name not in cols:
                conn.execute("ALTER TABLE pool ADD COLUMN %s %s" % (_name, _ddl))
        conn.commit()
    except Exception:  # noqa: BLE001
        pass
    return conn


def _thr(code):
    d = str(code or "")[-6:]
    if d.startswith("688") or d.startswith("300") or d.startswith("301"):
        return 19.8
    if d.startswith("8") or d.startswith("4"):
        return 29.5
    return 9.8


def _is_fund(code):
    """ETF/LOF/基金（沪 51/56/58、深 15/16/18）不进涨停个股池。"""
    c = str(code or "")[-6:]
    return c[:2] in ("51", "56", "58", "15", "16", "18")


def _limit_pct(code, name=None):
    """该票涨跌停幅度（%）。

    A 股规则（2026-12-19 修正顺序）：
      · 创业板 300/301、科创板 688/689（含其 ST）→ 20%；
      · 北交所 43/83/87/92/4/8（含 ST）→ 30%；
      · 主板 ST/*ST（Special Treatment，退市风险/其他风险警示）→ 5%；
      · 其余主板 → 10%。
    注意：ST 股在创业板/科创板仍是 20%，不能先判 ST 再判板块（旧顺序会把它们误算 5%）。
    """
    c = str(code or "")[-6:]
    nm = str(name or "").upper().lstrip("*")
    if c.startswith(("300", "301", "688", "689")):
        return 20.0
    if c.startswith(("43", "83", "87", "92", "4", "8")):
        return 30.0
    if nm.startswith("ST"):
        return 5.0
    return 10.0


def _limit_px(code, prev_close, name=None):
    """昨收 → 今日涨停价（按 A 股最小变动 0.01 四舍五入）。"""
    try:
        pc = float(prev_close or 0)
    except (TypeError, ValueError):
        return 0.0
    if pc <= 0:
        return 0.0
    return round(pc * (1.0 + _limit_pct(code, name) / 100.0), 2)


def _limit_bar(code, b, prev, name=None):
    """判当日触板/涨停 + 星级。

    返回 (touched: bool, close_limit: bool, stars: int, state: str, limit_px: float)：
      3星 开盘即涨停且全天未开板（open=low=limit，最强）
      2星 涨停收盘但盘中曾开板/炸板回封，或盘中/尾盘拉至涨停
      1星 触板炸板且未回封（收盘 < 涨停价）
    """
    try:
        close = float(b.get("close") or 0)
        high = float(b.get("high") or 0)
        low = float(b.get("low") or 0)
        op = float(b.get("open") or 0)
        pc = float(prev.get("close") or 0)
    except (TypeError, ValueError):
        return False, False, 0, "", 0.0
    lpx = _limit_px(code, pc, name)
    if lpx <= 0 or close <= 0 or high <= 0:
        return False, False, 0, "", 0.0
    tol = max(0.011, lpx * 0.0006)
    touched = high >= lpx - tol
    close_limit = abs(close - lpx) <= tol and (not high or high >= lpx - tol)
    if not touched:
        # 容错：旧口径 chg 达阈值且收盘=最高（少数四舍五入边界）
        chg = (close / pc - 1) * 100 if pc > 0 else 0
        if chg >= _limit_pct(code, name) - 0.3 and abs(close - high) <= 0.005:
            close_limit = True
            touched = True
    if not touched:
        return False, False, 0, "", lpx
    if close_limit:
        if op >= lpx - tol and low >= lpx - tol:
            return True, True, 3, "开盘封死(一字)", lpx
        if op >= lpx - tol:
            return True, True, 2, "炸板回封(尾盘回封)", lpx
        return True, True, 2, "盘中/尾盘封板", lpx
    return True, False, 1, "炸板未回封", lpx


def _is_limit_close(code, b, prev, name=None):
    """兼容旧调用：是否涨停收盘。"""
    _t, cl, _s, _st, _lpx = _limit_bar(code, b, prev, name)
    return bool(cl), ((float(b.get("close") or 0) / float(prev.get("close") or 1) - 1) * 100
                      if float(prev.get("close") or 0) > 0 else 0.0)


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


def _limit_down_hit(code, snaps, recent, name=None):
    """最近窗口内是否触及/收盘跌停（有跌停的票直接从积累池剔除）。"""
    for i in range(1, len(snaps)):
        b = snaps[i]
        d = str(b.get("date") or "")[:10]
        if d not in recent:
            continue
        try:
            lo = float(b.get("low") or 0)
            hi = float(b.get("high") or 0)
            pc = float(snaps[i - 1].get("close") or 0)
        except (TypeError, ValueError):
            continue
        if pc <= 0:
            continue
        ldp = round(pc * (1.0 - _limit_pct(code, name) / 100.0), 2)
        if ldp <= 0:
            continue
        tol = max(0.011, ldp * 0.0006)
        if lo > 0 and lo <= ldp + tol:
            return True
        try:
            close = float(b.get("close") or 0)
            chg = (close / pc - 1) * 100 if pc > 0 else 0.0
            if chg <= -_limit_pct(code, name) + 0.3 and abs(close - lo) <= 0.005:
                return True
        except (TypeError, ValueError):
            pass
    return False


def scan(store=None, keep_days=KEEP_DAYS, with_trend=True):
    """扫描最近 keep_days 个交易日的「首次触板/涨停」票（含趋势 + 星级判定 + 跌停剔除）。"""
    store = store if store is not None else _load_store()
    dates = _trading_dates(store)
    recent = set(dates[-int(keep_days):]) if dates else set()
    if not recent:
        return []
    sec = _sector_map() if with_trend else {}
    rows = []
    for code, ent in store.items():
        if str(code).startswith(("sh000", "sz399")) or _is_fund(code):
            continue
        snaps = (ent or {}).get("snaps") or []
        if len(snaps) < 2:
            continue
        nm = (ent or {}).get("name") or ""
        # 2026-12-19 用户口径：ST/*ST/退市不进涨停积累池（与股池同一过滤口径）
        try:
            from util.stock_filter import is_st_name as _is_st
            if _is_st(nm):
                continue
        except Exception:  # noqa: BLE001
            if "ST" in nm.upper() or "退" in nm or "*" in nm:
                continue
        trend = _trend_latest(code, snaps, sec) if with_trend else ""
        ld_hit = _limit_down_hit(code, snaps, recent, nm)
        for i in range(1, len(snaps)):
            b = snaps[i]
            d = str(b.get("date") or "")[:10]
            if d not in recent:
                continue
            touched, close_limit, stars, state, lpx = _limit_bar(code, b, snaps[i - 1], nm)
            if not touched:
                continue
            # 首次触板：前 FIRST_LOOKBACK 个交易日无触板记录
            first = True
            for j in range(max(1, i - FIRST_LOOKBACK), i):
                okp, _cl = _is_limit_close(code, snaps[j], snaps[j - 1], nm)
                if okp:
                    first = False
                    break
            if not first:
                continue
            rows.append({"date": d, "code": code, "name": (ent or {}).get("name") or "",
                         "close": round(float(b.get("close") or 0), 3),
                         "chg": round((float(b.get("close") or 0) / float(snaps[i - 1].get("close") or 1) - 1) * 100, 2)
                         if float(snaps[i - 1].get("close") or 0) > 0 else 0.0,
                         "limit_thr": _limit_pct(code, nm), "is_first": 1, "trend": trend,
                         "sector": sec.get(str(code)[-6:], ""),
                         "limit_down": bool(ld_hit),
                         "stars": int(stars), "star_state": state,
                         "limit_px": round(float(lpx), 3),
                         "open": round(float(b.get("open") or 0), 3),
                         "high": round(float(b.get("high") or 0), 3),
                         "low": round(float(b.get("low") or 0), 3)})
    rows.sort(key=lambda r: (r["date"], r["code"]))
    return rows


def sync_db(rows, conn=None, keep_days=KEEP_DAYS):
    """重建窗口池（只保留最近 keep_days 交易日首次触板；趋势 down 剔除）。"""
    own = conn is None
    conn = conn or _conn()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    down = [r for r in rows if str(r.get("trend") or "") == "down"]
    ld = set(r["code"] for r in rows if r.get("limit_down"))
    # 2026-12-19 用户口径：窗口内出现过跌停（触及/收盘跌停）的票也从积累池剔除
    down_ld = [r for r in rows if r.get("limit_down") and str(r.get("trend") or "") != "down"]
    keep = [r for r in rows if str(r.get("trend") or "") != "down"
            and not r.get("limit_down")]
    try:
        conn.execute("BEGIN")
        conn.execute("DELETE FROM pool")
        conn.executemany(
            "INSERT OR REPLACE INTO pool(date,code,name,close,chg,limit_thr,is_first,"
            "trend,sector,stars,star_state,limit_px,open,high,low,added_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(r["date"], r["code"], r.get("name") or "", float(r.get("close") or 0),
              float(r.get("chg") or 0), float(r.get("limit_thr") or 0),
              int(r.get("is_first") or 1), r.get("trend") or "",
              r.get("sector") or "", int(r.get("stars") or 1), r.get("star_state") or "",
              float(r.get("limit_px") or r.get("close") or 0),
              float(r.get("open") or 0), float(r.get("high") or 0),
              float(r.get("low") or 0), now) for r in keep])
        conn.commit()
    except Exception:  # noqa: BLE001
        conn.rollback()
        raise
    finally:
        if own:
            conn.close()
    return {"kept": len(keep), "down_pruned": len(down),
            "limit_down_pruned": len(rows) - len(down) - len(keep), "limit_down_codes": len(ld)}


def _db_rows(conn):
    cols = ("date", "code", "name", "close", "chg", "limit_thr", "is_first", "trend",
            "sector", "stars", "star_state", "limit_px", "open", "high", "low")
    try:
        cur = conn.execute(
            "SELECT %s FROM pool ORDER BY date DESC, code" % ",".join(cols))
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception:  # noqa: BLE001
        return []


def build_pullback(days=PULLBACK_DAYS, store=None):
    """池内近 days 交易日首次涨停/触板 + 当前回调 3%~15% 的票（按星级高者优先）。"""
    conn = _conn()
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
                                          "limit_close": r["limit_px"] or r["close"],
                                          "stars": int(r.get("stars") or 1),
                                          "star_state": r.get("star_state") or ""})
        if r["date"] > d["last_limit_date"]:
            d.update({"last_limit_date": r["date"],
                      "limit_close": r.get("limit_px") or r["close"],
                      "name": r.get("name") or d.get("name") or "",
                      "stars": int(r.get("stars") or 1),
                      "star_state": r.get("star_state") or ""})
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
                    "pullback_pct": round(pull, 2),
                    "stars": d["stars"], "star_state": d["star_state"]})
    # 星级优先（尾盘回封/一字更强），同星级按最近涨停日（新→旧）
    out.sort(key=lambda x: (-x["stars"], x["last_limit_date"]))
    return {"asof": last_day, "days": days, "rows": out, "n": len(out), "source": "sqlite"}


def refresh(keep_days=KEEP_DAYS, days=PULLBACK_DAYS, store=None, write=True):
    """完整一轮：扫描最近 keep_days 首次涨停 → 重建 SQLite 池（剔趋势向下）→ 输出回调名单。"""
    store = store if store is not None else _load_store()
    rows = scan(store, keep_days=keep_days)
    conn = _conn()
    st = sync_db(rows, conn=conn, keep_days=keep_days)
    conn.close()
    pb = build_pullback(days, store)
    star_cnt = {1: 0, 2: 0, 3: 0}
    for r in rows:
        if r.get("trend") != "down":
            star_cnt[int(r.get("stars") or 1)] = star_cnt.get(int(r.get("stars") or 1), 0) + 1
    res = {"asof": pb["asof"], "scanned_first": len(rows), "kept": st["kept"],
           "down_pruned": st["down_pruned"],
           "limit_down_pruned": st.get("limit_down_pruned", 0),
           "keep_days": keep_days,
           "stars": {"3": star_cnt.get(3, 0), "2": star_cnt.get(2, 0), "1": star_cnt.get(1, 0)},
           "pullback": pb, "db": POOL_DB}
    if write:
        for path, obj in ((POOL_JSON, {"asof": pb["asof"], "total": st["kept"],
                                       "down_pruned": st["down_pruned"],
                                       "limit_down_pruned": st.get("limit_down_pruned", 0),
                                       "keep_days": keep_days, "db": "first_limit_pool.db",
                                       "stars": res["stars"], "pullback": pb}),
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
                print("  %s %s %s %.2f %+.2f%% trend=%s %d星(%s)" % (
                    r["date"], r["code"], r["name"], r["close"], r["chg"], r["trend"],
                    int(r.get("stars") or 1), r.get("star_state") or ""))
        return 0
    res = refresh(keep_days=a.keep_days, days=a.days)
    pb = res["pullback"]
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    _sc = res.get("stars") or {}
    print("涨停积累池：最近%d交易日首次触板/涨停 %d 条 → 入池 %d 条（趋势向下剔除 %d / 跌停剔除 %d）｜3星%d/2星%d/1星%d｜DB %s"
          % (res["keep_days"], res["scanned_first"], res["kept"], res["down_pruned"],
             res.get("limit_down_pruned", 0),
             _sc.get("3", 0), _sc.get("2", 0), _sc.get("1", 0), POOL_DB))
    print("涨停回调(%d日) %d 只（asof %s）" % (pb["days"], pb["n"], pb["asof"]))
    for r in pb["rows"][:12]:
        print("  %s %s %d星(%s) 涨停日%s 回调%.1f%%" % (
            r["code"], r["name"], r["stars"], r["star_state"],
            r["last_limit_date"], r["pullback_pct"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
