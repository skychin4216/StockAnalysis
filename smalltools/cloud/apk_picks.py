# -*- coding: utf-8 -*-
"""APK 选股 / 做T记录 → 共用选股/做T统计台账（2026-09-25 新增，2026-12-30 去 PC 账户命名）

## 背景
手机端 `CloudSyncManager.buildDataPackage()` 每天把三张关键表打包上传 COS：
  - `strategy_trade_orders`   APK 选股/下单结果（buy_price/buy_time/quantity/reason/score_at_buy）
  - `t_trade_records`         做T实际执行（T_BUY/T_SELL/RT_SELL/RT_BUY，含配对价与盈亏）
  - `t_trade_recommendations` 做T推荐（建议价/目标价/预期收益/是否触及）

但 PC 侧此前**没有任何脚本消费**它们（只在 cloud_download.TABLE_KEYS 里列了个名字），
导致「手机选出来的票」无法进入 PC 复盘链路。本模块补齐这段：

  镜像 data.json → 增量归档 jsonl → T+N 收益回填 → 复盘/推送可读

## 落点（一律 data/ 下，遵守「新增数据文件一律放 data/」口径）
  data/apk_picks/orders.jsonl    APK 选股记录
  data/apk_picks/t_trades.jsonl  做T买卖点（买点/卖点/数量/配对价/盈亏）
  data/apk_picks/t_recs.jsonl    做T推荐（含预期与结果）

## 用法
  python smalltools/cloud/apk_picks.py sync              # 把所有镜像增量归档
  python smalltools/cloud/apk_picks.py picks --days 30   # APK 选股复盘（T+1/3/5）
  python smalltools/cloud/apk_picks.py ttrades           # 做T买卖点台账
  python smalltools/cloud/apk_picks.py recs              # 做T推荐命中率
  python smalltools/cloud/apk_picks.py picks --push      # 推送企微
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from datetime import datetime

sys.path.insert(0, HERE)

from util.prod_paths import apk_picks_dir, review_dir  # noqa: E402
RECORD_DIR = os.path.join(HERE, "records", "cloud")
OUT_DIR = apk_picks_dir()
# 2026-12-18 用户口径：策略信号统计从 2026-12-15 起，之前的推送/订单清空归档不再入库
ORDERS_MIN_DATE = "2026-12-15"

# 镜像表名 → 台账文件名
TABLES = {
    "strategy_trade_orders": "orders.jsonl",
    "t_trade_records": "t_trades.jsonl",
    "t_trade_recommendations": "t_recs.jsonl",
}

# 各类台账的去重键（同一条记录重复归档只留一份）
DEDUP_KEYS = {
    "orders.jsonl": ("trade_date", "stock_code", "strategy_id"),
    "t_trades.jsonl": ("trade_date", "stock_code", "trade_type", "price", "quantity"),
    "t_recs.jsonl": ("trade_date", "stock_code", "signal_type", "suggested_price"),
}


def _ensure_out():
    os.makedirs(OUT_DIR, exist_ok=True)
    return OUT_DIR


def mirrors():
    """本地所有 phone_* 镜像目录名（按名升序，名内含时间戳）。"""
    try:
        return sorted(d for d in os.listdir(RECORD_DIR)
                      if d.startswith("phone_")
                      and os.path.isdir(os.path.join(RECORD_DIR, d)))
    except OSError:
        return []


def _data_of(mirror_name):
    p = os.path.join(RECORD_DIR, mirror_name, "data.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _rows_of(mirror_name, table):
    rows = _data_of(mirror_name).get(table) or []
    return rows if isinstance(rows, list) else []


def _load_ledger(fname):
    p = os.path.join(OUT_DIR, fname)
    if not os.path.exists(p):
        return []
    out = []
    with open(p, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    return out


def _append_ledger(fname, rows):
    p = os.path.join(OUT_DIR, fname)
    with open(p, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def sync(log=print):
    """把所有本地镜像的三张表增量归档到 data/apk_picks/*.jsonl。

    去重按 DEDUP_KEYS，重复 sync 不会产生重复行。返回 dict 统计，绝不抛异常。
    """
    _ensure_out()
    stat = {}
    try:
        ms = mirrors()
        if not ms:
            return {"error": "无本地镜像（smalltools/records/cloud/phone_*）"}
        for table, fname in TABLES.items():
            keys = DEDUP_KEYS[fname]
            seen = {tuple(str(r.get(k) or "") for k in keys)
                    for r in _load_ledger(fname)}
            fresh = []
            for m in ms:
                for r in _rows_of(m, table):
                    if not isinstance(r, dict):
                        continue
                    # 2026-12-18 用户口径：策略信号统计从 2026-12-15 起，之前的推送/订单清空不再入库
                    if fname == "orders.jsonl" and str(r.get("trade_date") or "")[:10] < ORDERS_MIN_DATE:
                        continue
                    k = tuple(str(r.get(x) or "") for x in keys)
                    if k in seen:
                        continue
                    seen.add(k)
                    r = dict(r)
                    r["_mirror"] = m
                    r["_archived_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    fresh.append(r)
            if fresh:
                _append_ledger(fname, fresh)
            stat[table] = len(fresh)
        stat["mirrors"] = len(ms)
        return stat
    except Exception as e:  # noqa: BLE001
        return {"error": "%s: %s" % (type(e).__name__, e)}


# ────────────────────────── 行情回填 ──────────────────────────

def _store():
    from kline.kline_store import load_store
    return load_store()


def _bars():
    """K线统一视图（_review_tools._Bars：kline_store 优先 + 新浪兜底 + 按码缓存）。

    池外票（如宁波银行 sz002142 不在 688 池）靠这条兜底才有 T+N 收益。
    """
    try:
        from review.review_tools import _Bars
        return _Bars()
    except Exception:  # noqa: BLE001
        return None


def _snaps(code, store, bars=None):
    """取日线：_Bars 优先（含新浪兜底），否则直读 kline_store。"""
    if bars is not None:
        try:
            return bars.snaps(code) or []
        except Exception:  # noqa: BLE001
            pass
    v = store.get(code)
    sn = (v or {}).get("snaps") if isinstance(v, dict) else None
    return sn or []


from pick.pick_eval import reached_breakeven


def _fwd(snaps, date, base_price, horizons=(1, 3, 5)):
    """从 date 起算未来 N 日相对 base_price 的收益%（无数据→None）。"""
    idx = None
    for i, b in enumerate(snaps):
        if str(b.get("date")) == str(date):
            idx = i
            break
    if idx is None:
        # 允许 date 是最新一日之后（当日盘中单）：用最后一根作基准
        return {n: None for n in horizons}
    out = {}
    last = len(snaps) - 1
    for n in horizons:
        j = idx + n
        out[n] = (float(snaps[j].get("close")) / base_price - 1.0) * 100 if j <= last else None
    return out


def annotate_orders(rows, horizons=(1, 3, 5)):
    """给 APK 选股记录回填 T+1/3/5 收益%（基准=buy_price）。"""
    try:
        store = _store()
    except Exception:  # noqa: BLE001
        store = {}
    bars = _bars()
    out = []
    for r in rows:
        r = dict(r)
        code = r.get("stock_code") or ""
        bp = float(r.get("buy_price") or 0)
        sn = _snaps(code, store, bars)
        if sn and bp > 0:
            f = _fwd(sn, r.get("trade_date"), bp, horizons)
            # 5 日保本判定（2026-10-12）：买入后 5 交易日最高价未触及买入价×(1+0.1%费) → 选股失败
            reached = None
            for i, b in enumerate(sn):
                if str(b.get("date")) == str(r.get("trade_date")):
                    reached = reached_breakeven(sn, i, entry=bp, n=5)
                    break
            r["reached5"] = reached
            for n in horizons:
                r["fwd%d" % n] = f.get(n)
        else:
            for n in horizons:
                r["fwd%d" % n] = None
        out.append(r)
    return out


def annotate_t_trades(rows):
    """做T记录：补齐是否配对、配对差价%（用 pairedPrice vs price）。"""
    out = []
    for r in rows:
        r = dict(r)
        p = float(r.get("price") or 0)
        pp = float(r.get("pairedPrice") or 0)
        t = (r.get("tradeType") or r.get("trade_type") or "").upper()
        if p > 0 and pp > 0:
            # 做T先买后卖：卖价>买价盈利；反T先卖后买：买回价<卖出价盈利
            sign = 1.0 if t.startswith("T_") else -1.0
            r["pair_pct"] = sign * (pp / p - 1.0) * 100
        else:
            r["pair_pct"] = None
        r["tradeType"] = t or r.get("tradeType")
        out.append(r)
    return out


# ────────────────────────── 复盘输出 ──────────────────────────

def _fmt(v, pct=False):
    if v is None:
        return "—"
    try:
        return ("%+.2f%%" % v) if pct else ("%.2f" % v)
    except (TypeError, ValueError):
        return "—"


def review_picks(days=30, limit=60):
    rows = _load_ledger("orders.jsonl")
    if days:
        cutoff = (datetime.now().date().toordinal() - days)
        rows = [r for r in rows
                if (datetime.strptime(str(r.get("trade_date"))[:10], "%Y-%m-%d").date().toordinal()
                    >= cutoff) if r.get("trade_date")]
    rows = annotate_orders(rows)[-limit:]
    head = ["日期", "名称", "代码", "策略", "买入价", "数量", "评分", "T+1", "T+3", "T+5", "状态", "理由"]
    body = []
    for r in rows:
        body.append([
            str(r.get("trade_date") or "")[:10],
            r.get("stock_name") or "",
            r.get("stock_code") or "",
            r.get("order_type") or "",
            _fmt(r.get("buy_price")),
            str(r.get("quantity") or ""),
            str(r.get("score_at_buy") or ""),
            _fmt(r.get("fwd1"), True), _fmt(r.get("fwd3"), True), _fmt(r.get("fwd5"), True),
            r.get("status") or "",
            (r.get("reason") or "")[:28],
        ])
    return head, body


def review_t_trades(limit=80):
    rows = annotate_t_trades(_load_ledger("t_trades.jsonl"))[-limit:]
    head = ["日期", "名称", "代码", "类型", "价格", "数量", "配对价", "差价%", "盈亏%", "底仓", "状态"]
    body = []
    for r in rows:
        body.append([
            str(r.get("tradeDate") or r.get("trade_date") or "")[:10],
            r.get("stockName") or r.get("stock_name") or "",
            r.get("stockCode") or r.get("stock_code") or "",
            r.get("tradeType") or "",
            _fmt(r.get("price")),
            str(r.get("quantity") or ""),
            _fmt(r.get("pairedPrice")),
            _fmt(r.get("pair_pct"), True),
            _fmt(r.get("profitPct"), True),
            str(r.get("basePositionQty") or ""),
            r.get("status") or "",
        ])
    return head, body


def review_recs(limit=80):
    rows = _load_ledger("t_recs.jsonl")[-limit:]
    head = ["日期", "名称", "代码", "信号", "建议价", "目标价", "数量", "预期%", "虚拟%", "触及", "状态", "理由"]
    body = []
    for r in rows:
        body.append([
            str(r.get("trade_date") or "")[:10],
            r.get("stock_name") or "",
            r.get("stock_code") or "",
            r.get("signal_type") or "",
            _fmt(r.get("suggested_price")),
            _fmt(r.get("target_price")),
            str(r.get("quantity") or ""),
            _fmt(r.get("expected_profit_pct"), True),
            _fmt(r.get("virtual_profit_pct"), True),
            "是" if r.get("target_hit") else "否",
            r.get("status") or "",
            (r.get("reason") or "")[:24],
        ])
    return head, body


def summary():
    """台账规模摘要。"""
    s = {}
    for fname in TABLES.values():
        s[fname] = len(_load_ledger(fname))
    return s


def main():
    ap = argparse.ArgumentParser(description="APK 选股/做T记录 → 共用选股/做T统计台账")
    ap.add_argument("cmd", nargs="?", default="sync",
                    choices=["sync", "picks", "ttrades", "recs", "stat"])
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--push", action="store_true")
    args = ap.parse_args()

    if args.cmd == "sync":
        print(json.dumps(sync(), ensure_ascii=False, indent=2))
        return
    if args.cmd == "stat":
        print(json.dumps(summary(), ensure_ascii=False, indent=2))
        return

    fn = {"picks": review_picks, "ttrades": review_t_trades, "recs": review_recs}[args.cmd]
    head, body = (fn(args.days, args.limit) if args.cmd == "picks" else fn(args.limit))

    if args.json:
        print(json.dumps({"head": head, "rows": body}, ensure_ascii=False))
        return

    title = {"picks": "APK 选股复盘", "ttrades": "做T买卖点台账", "recs": "做T推荐命中"}[args.cmd]
    print("\n【%s】%d 行\n" % (title, len(body)))
    print(" | ".join(head))
    for row in body:
        print(" | ".join(str(c) for c in row))

    if args.push:
        try:
            from report.table_img import render_table
            from _push import push_text  # noqa: F401
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            png = os.path.join(review_dir(), "%s_%s.png" % (title, ts))
            os.makedirs(os.path.dirname(png), exist_ok=True)
            render_table(title, head, body, png)
            print("\nPNG →", png)
        except Exception as e:  # noqa: BLE001
            print("(出图/推送跳过: %s)" % e)


if __name__ == "__main__":
    main()
