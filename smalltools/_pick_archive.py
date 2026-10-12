# -*- coding: utf-8 -*-
"""
实盘选股归档（2026-09-25 新增）——把「每天真正选了什么票」完整落盘，供后续复盘。

背景
----
- `smalltools/_records/selected_YYYY-MM.json` 是 **walk-forward 回溯**的产出，不是实盘。
- 实盘每日选股只落在 `smalltools/_records/_pick_ledger.jsonl`，而且实测有明显缺口：
  · 只记到 2026-09-21（alpha）/ 09-24（StockAnalysis），断更；
  · `picks[].close` 约 70% 为 null，入选价缺失 → 复盘算不了收益；
  · 实盘 picks **没有进入** `data/pick_history/ledger.jsonl` 台账（台账里全是回溯数据）。
- 守护日志 `smalltools/_daemon_*.log` 只在启动时轮转保留最近 7 份，没有按日归档。

本脚本补上这三块：

    python smalltools/_pick_archive.py sync     # 实盘 picks 补价 + 算 T+5 + 写入台账（幂等）
    python smalltools/_pick_archive.py fill     # 只把缺失的入选价回填进 _pick_ledger.jsonl
    python smalltools/_pick_archive.py logs     # 增量归档守护日志到 data/logs/YYYY-MM-DD/
    python smalltools/_pick_archive.py show --days 10   # 最近 N 天实盘选股 + 后续表现

设计口径
--------
- 台账格式与 `_pick_history.py` 完全一致（date/code/name/period/usecase/params/
  market/fwd5/verdict/src/note），`src="live_pick"` 区分实盘与回溯（回溯 src="auto"）。
- 去重键 = (date, code, period)，与 `seen_keys()` 一致，重复跑不会重复入库。
- 入选价：kline_store（688 池，key 形如 sh600188）优先，池外票走腾讯 qfq 日线兜底。
- T+5：入选日收盘 → 之后第 5 个交易日收盘 的收益率；数据不足则跳过（不入库）。
- 日志归档走**增量偏移**（`data/logs/_offset.json`），同一天的日志只追加新增部分。
- 只做归档、不改动守护运行时行为，可安全重复执行。
"""
from __future__ import annotations

import argparse
import bisect
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                      # 仓库根
RECORD_DIR = os.path.join(HERE, "_records")
PICK_LEDGER = os.path.join(HERE, "..", "data", "selection_records", "engine_live", "_pick_ledger.jsonl")
LEDGER_DIR = os.path.join(ROOT, "data", "pick_history")
LEDGER = os.path.join(LEDGER_DIR, "ledger.jsonl")
LOG_DIR = os.path.join(ROOT, "data", "logs")
OFFSET_FILE = os.path.join(LOG_DIR, "_offset.json")
DAILY_DIR = os.path.join(LEDGER_DIR, "daily")

HORIZON = 5          # 与 _pick_history.HORIZON 保持一致
SRC_LIVE = "live_pick"

sys.path.insert(0, HERE)

from _full_cycle_backtest import load_cache  # noqa: E402
from _pick_eval import reached_breakeven      # noqa: E402


# --------------------------------------------------------------------------
# K 线：kline_store 优先 + 腾讯 qfq 兜底
# --------------------------------------------------------------------------
_store = None
_net_cache = {}          # secid -> [(date, close), ...] 升序


def _load_store():
    global _store
    if _store is None:
        try:
            from _kline_store import load_store
            _store = load_store() or {}
        except Exception:                                    # noqa: BLE001
            _store = {}
    return _store


def _tencent_day(secid, n=160):
    """腾讯前复权日线，返回 [(date, close), ...]。失败返回 []。"""
    if secid in _net_cache:
        return _net_cache[secid]
    out = []
    try:
        import requests
        url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
        r = requests.get(url, params={"param": "%s,day,,,%d,qfq" % (secid, n)},
                         timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        k = (r.json().get("data") or {}).get(secid) or {}
        for x in (k.get("qfqday") or k.get("day") or []):
            out.append((x[0], float(x[2])))
    except Exception:                                        # noqa: BLE001
        out = []
    _net_cache[secid] = out
    return out


def series(secid):
    """统一 (dates, closes) 升序；kline_store 命中就用它，否则腾讯兜底。"""
    v = _load_store().get(secid) or {}
    sn = [s for s in (v.get("snaps") or []) if s.get("date") and s.get("close")]
    if sn:
        return ([s["date"] for s in sn], [float(s["close"]) for s in sn])
    net = _tencent_day(secid)
    if net:
        return ([d for d, _ in net], [c for _, c in net])
    return ([], [])


def close_on(secid, day):
    """某日收盘价；没数据返回 None。"""
    dates, closes = series(secid)
    if not dates:
        return None
    i = bisect.bisect_right(dates, day) - 1
    return closes[i] if i >= 0 else None


def fwd5(secid, asof, entry=None):
    """入选日收盘 → 第 5 个交易日收盘 的收益率（小数）。数据不足返回 None。"""
    dates, closes = series(secid)
    if len(dates) < HORIZON + 1:
        return None
    i = bisect.bisect_right(dates, asof) - 1
    if i < 0 or i + HORIZON >= len(dates):
        return None
    e = entry if entry else closes[i]
    if not e:
        return None
    return closes[i + HORIZON] / e - 1.0


# --------------------------------------------------------------------------
# 台账
# --------------------------------------------------------------------------
def _ensure():
    for d in (LEDGER_DIR, LOG_DIR, DAILY_DIR, RECORD_DIR):
        if not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)


def load_ledger():
    if not os.path.exists(LEDGER):
        return []
    out = []
    with open(LEDGER, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except Exception:                            # noqa: BLE001
                    pass
    return out


def read_pick_ledger():
    if not os.path.exists(PICK_LEDGER):
        return []
    out = []
    with open(PICK_LEDGER, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except Exception:                            # noqa: BLE001
                    pass
    return out


def cmd_fill(args):
    """回填 _pick_ledger.jsonl 里缺失的入选价（close）。"""
    recs = read_pick_ledger()
    if not recs:
        print("无 _pick_ledger 记录")
        return
    miss = filled = 0
    for rec in recs:
        asof = rec.get("asof")
        for p in (rec.get("picks") or []):
            if p.get("close"):
                continue
            miss += 1
            c = close_on(p.get("secid") or "", asof)
            if c:
                p["close"] = round(c, 3)
                filled += 1
    tmp = PICK_LEDGER + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for rec in recs:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    os.replace(tmp, PICK_LEDGER)
    print("入选价缺失 %d 处，回填成功 %d 处 → %s" % (miss, filled, PICK_LEDGER))


def cmd_sync(args):
    """实盘 picks → 台账（补价 + T+5 + verdict），幂等。"""
    _ensure()
    recs = read_pick_ledger()
    if not recs:
        print("无 _pick_ledger 记录")
        return
    if args.since:
        recs = [r for r in recs if r.get("asof", "") >= args.since]
    ledger = load_ledger()
    seen = {(r.get("date"), r.get("code"), r.get("period")) for r in ledger}
    good_t = args.good / 100.0
    bad_t = args.bad / 100.0
    cache = load_cache()  # 仅加载一次（kline_store 较大）

    added = skipped = nodata = 0
    daily = {}
    with open(LEDGER, "a", encoding="utf-8") as fh:
        for rec in recs:
            asof = rec.get("asof")
            state = rec.get("state")
            for p in (rec.get("picks") or []):
                secid = p.get("secid") or ""
                period = p.get("period") or ""
                key = (asof, secid, period)
                if key in seen:
                    skipped += 1
                    continue
                entry = p.get("close")
                if not entry:
                    entry = close_on(secid, asof)
                    if entry:
                        p["close"] = round(entry, 3)      # 顺手补全内存态
                fwd = fwd5(secid, asof, entry)
                # 5 日保本判定（2026-10-12）：买入后 5 交易日最高价未触及买入价×(1+0.1%费) → 选股失败
                reached = None
                if entry:
                    snaps = (cache.get(secid) or {}).get("snaps") or []
                    dates = [s.get("date") for s in snaps]
                    i = bisect.bisect_right(dates, asof) - 1
                    if i >= 0:
                        reached = reached_breakeven(snaps, i, entry=entry, n=HORIZON)
                if fwd is None:
                    verdict = "unknown"
                elif reached is None:
                    verdict = "unknown"
                elif reached:
                    verdict = "good"
                else:
                    verdict = "bad"
                if fwd is None:
                    nodata += 1
                ent = {
                    "date": asof, "code": secid, "name": p.get("name") or "",
                    "period": period, "usecase": p.get("src") or "",
                    "params": "", "market": {"direction": state},
                    "fwd5": None if fwd is None else round(fwd * 100, 2),
                    "reached": reached,
                    "verdict": verdict, "src": SRC_LIVE,
                    "note": "entry=%s" % (round(entry, 2) if entry else ""),
                }
                fh.write(json.dumps(ent, ensure_ascii=False) + "\n")
                seen.add(key)
                added += 1
                daily.setdefault(asof, []).append(ent)

    # 补价写回 _pick_ledger，保证记录永久完整
    try:
        tmp = PICK_LEDGER + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            for r in recs:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(tmp, PICK_LEDGER)
    except Exception as e:                                   # noqa: BLE001
        print("（写回 _pick_ledger 失败，不影响台账：%s）" % e)

    # 每日快照，便于直接翻
    for day, items in daily.items():
        p = os.path.join(DAILY_DIR, "%s.json" % day)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"date": day, "n": len(items), "picks": items},
                      fh, ensure_ascii=False, indent=1)

    print("实盘归档：新增 %d 条，已存在跳过 %d 条，T+5 数据不足 %d 条" % (added, skipped, nodata))
    print("台账 → %s" % LEDGER)
    if daily:
        print("每日快照 → %s (%d 天)" % (DAILY_DIR, len(daily)))


# --------------------------------------------------------------------------
# 日志归档（增量偏移）
# --------------------------------------------------------------------------
def _off():
    if os.path.exists(OFFSET_FILE):
        try:
            return json.load(open(OFFSET_FILE, encoding="utf-8"))
        except Exception:                                    # noqa: BLE001
            return {}
    return {}


def cmd_logs(args):
    _ensure()
    today = args.day or datetime.date.today().isoformat()
    outdir = os.path.join(LOG_DIR, today)
    os.makedirs(outdir, exist_ok=True)
    off = _off()
    names = sorted(f for f in os.listdir(HERE)
                   if f.startswith("_daemon_") and f.endswith(".log"))
    if not names:
        print("无 _daemon_*.log")
        return
    moved = 0
    for name in names:
        src = os.path.join(HERE, name)
        try:
            size = os.path.getsize(src)
        except OSError:
            continue
        last = off.get(name, 0)
        if size <= last:
            continue
        with open(src, "rb") as fh:
            fh.seek(last)
            chunk = fh.read()
        with open(os.path.join(outdir, name), "ab") as fh:
            fh.write(chunk)
        off[name] = size
        moved += 1
    json.dump(off, open(OFFSET_FILE, "w", encoding="utf-8"), ensure_ascii=False)
    print("日志增量归档 %d 个文件 → %s" % (moved, outdir))


# --------------------------------------------------------------------------
# 查看
# --------------------------------------------------------------------------
def cmd_show(args):
    ledger = [r for r in load_ledger() if r.get("src") == SRC_LIVE]
    if not ledger:
        print("台账里还没有实盘记录，先跑 `sync`")
        return
    days = sorted({r.get("date") for r in ledger if r.get("date")}, reverse=True)
    days = days[:args.days]
    for d in days:
        rows = [r for r in ledger if r.get("date") == d]
        print("\n==== %s  实盘选股 %d 只  (%s) ====" % (d, len(rows), rows[0].get("market", {}).get("direction") or ""))
        print("%-10s %-8s %-6s %8s %8s  %s" % ("代码", "名称", "周期", "入选价", "T+5%", "判定"))
        for r in sorted(rows, key=lambda x: -(x.get("fwd5") if x.get("fwd5") is not None else -999)):
            f = r.get("fwd5")
            print("%-10s %-8s %-6s %8s %8s  %s" % (
                r.get("code", ""), r.get("name", "")[:8], r.get("period", ""),
                (r.get("note") or "").replace("entry=", "") or "-",
                ("%+.2f" % f) if f is not None else "-",
                r.get("verdict", "")))
        done = [r["fwd5"] for r in rows if r.get("fwd5") is not None]
        if done:
            win = sum(1 for x in done if x > 0)
            print("  → 已到期 %d 只：胜率 %.0f%%  均值 %+.2f%%" % (
                len(done), 100.0 * win / len(done), sum(done) / len(done)))


def main():
    ap = argparse.ArgumentParser(description="实盘选股归档（复盘用）")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("sync", help="实盘 picks 补价 + T+5 + 入台账")
    p.add_argument("--since", default="")
    p.add_argument("--good", type=float, default=3.0)
    p.add_argument("--bad", type=float, default=-3.0)
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("fill", help="回填 _pick_ledger 缺失的入选价")
    p.set_defaults(func=cmd_fill)

    p = sub.add_parser("logs", help="增量归档守护日志")
    p.add_argument("--day", default="")
    p.set_defaults(func=cmd_logs)

    p = sub.add_parser("show", help="查看最近实盘选股表现")
    p.add_argument("--days", type=int, default=10)
    p.set_defaults(func=cmd_show)

    args = ap.parse_args()
    if not getattr(args, "func", None):
        ap.print_help()
        return
    args.func(args)


if __name__ == "__main__":
    main()
