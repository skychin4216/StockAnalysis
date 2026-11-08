#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""信号账本（2026-10-31）：把「抄底 / ETF低吸 / 热门埋伏 / 周期埋伏 / 高息 / 因子Top」
各类信号的命中，按 类型+代码+日期 幂等记到一本账，再算前向 3/5/10/20 日的
赚率 / 合格率 / 盈亏比 / 均值，用来回答一件事：

    「这类信号到底值不值得在选股里加分？该乘多少系数？」

为什么需要它：
  · 统计页那行「板块埋伏 N/赚率」读的 `_ambush_live_picks.json` 只有 1 条旧记录，
    且全仓库没有任何脚本再写它 → 恒无数据；
  · 「加分能不能提准确率」不能拍脑袋，必须有按类分组的实测前向表现。

用法：
  python smalltools/_signal_ledger.py sync           # 从当日产物同步进账本（幂等）
  python smalltools/_signal_ledger.py stat           # 按类型出前向统计
  python smalltools/_signal_ledger.py stat --json    # 机器可读（写 data/_stats/signal_ledger.json）
  python smalltools/_signal_ledger.py append --type 抄底 --code sh600101 --date 2026-10-31

数据源（sync）：
  smalltools/data/_etf_live_picks.json   → ETF低吸
  smalltools/data/_ambush_live_picks.json→ 热门埋伏
  data/dip_universe_cache.json           → 抄底（若含 signals/rows）
  data/_dividend_watch.json              → 高息（A/S 级）
  data/_score_layer_cache.json           → 因子Top（LLM 打分层的 Top）
"""
import argparse
import json
import os
import re
import sys
from statistics import mean, median

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

LEDGER = os.path.join(ROOT, "data", "_signal_ledger.jsonl")
OUT_JSON = os.path.join(ROOT, "data", "_stats", "signal_ledger.json")
HORIZONS = (3, 5, 10, 20)
WIN_T = 1.0      # 赚：≥ +1%
QUA_T = 0.1      # 合格：≥ +0.1%（≈真实费用盈亏平衡）


def _p(*parts):
    return os.path.join(ROOT, *parts)


# ── 账本读写 ────────────────────────────────────────────────

def _bare(code):
    s = str(code or "").strip().lower()
    return re.sub(r"^(sh|sz|bj)", "", s)


def _full(code):
    s = str(code or "").strip().lower()
    if len(s) > 6:
        return s
    if len(s) != 6 or not s.isdigit():
        return s
    return ("sh" if s[0] in "56" else ("bj" if s[0] in "489" else "sz")) + s


def load():
    if not os.path.exists(LEDGER):
        return []
    out = []
    with open(LEDGER, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    return out


def append(type_, code, date, name="", score=None, src="", note=""):
    """幂等追加一条（同 类型+代码+日期 只留一条）。"""
    rec = {"type": type_, "code": _full(code), "name": name or "",
           "date": date, "score": score, "src": src, "note": (note or "")[:80]}
    exist = load()
    key = (rec["type"], _bare(rec["code"]), rec["date"])
    for e in exist:
        if (e.get("type"), _bare(e.get("code")), e.get("date")) == key:
            return False
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return True


def _rows_of(obj):
    """从多种产物结构里尽量抠出 [(code,name,score)]。"""
    out = []
    if isinstance(obj, list):
        it = obj
    elif isinstance(obj, dict):
        it = None
        for k in ("signal_today", "approach", "rows", "picks", "items", "list", "signals"):
            v = obj.get(k)
            if isinstance(v, list):
                it = v
                break
        if it is None:
            return out
    else:
        return out
    for r in it:
        if not isinstance(r, dict):
            continue
        code = r.get("code") or r.get("secid") or r.get("stock_code") or ""
        if not code:
            continue
        name = r.get("name") or r.get("stock_name") or ""
        score = r.get("score") or r.get("total") or r.get("weight")
        out.append((code, name, score, r))
    return out


def _load_json(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def sync_from_sources(today, verbose=True):
    """把当日各产物里的命中同步进账本（幂等）。返回 {类型: 新增条数}。"""
    added = {}

    def _add(t, code, name, score, src, note="", date=None):
        # 用信号自身的日期（行内 date / 顶层 as_of），否则退回今天 —— 否则前向收益永远算不出来
        d = date or today
        if append(t, code, d, name, score, src, note):
            added[t] = added.get(t, 0) + 1

    def _top_date(o):
        if isinstance(o, dict):
            for k in ("as_of", "asof", "date", "generated_at"):
                v = o.get(k)
                if isinstance(v, str) and len(v) >= 8:
                    return v[:10]
        return None

    # ① ETF 低吸
    o = _load_json(os.path.join(HERE, "data", "_etf_live_picks.json"))
    td = _top_date(o)
    for code, name, score, r in _rows_of(o):
        _add("ETF低吸", code, name, score, "_etf_live_picks.json",
             date=(r.get("date") or td))

    # ② 热门埋伏 / 周期埋伏
    o = _load_json(os.path.join(HERE, "data", "_ambush_live_picks.json"))
    td = _top_date(o)
    for code, name, score, r in _rows_of(o):
        _add("热门埋伏", code, name, score, "_ambush_live_picks.json",
             date=(r.get("date") or td))

    # ③ 抄底（连跌/超跌宇宙）
    o = _load_json(_p("data", "dip_universe_cache.json"))
    td = _top_date(o)
    for code, name, score, r in _rows_of(o):
        _add("抄底", code, name, score, "dip_universe_cache.json",
             date=(r.get("date") or td))

    # ④ 高息（A/S 级）
    o = _load_json(_p("data", "_dividend_watch.json"))
    td = _top_date(o)
    for code, name, score, r in _rows_of(o):
        g = str(r.get("grade") or r.get("level") or "").upper()
        if g and g not in ("A", "S"):
            continue
        _add("高息", code, name, score, "_dividend_watch.json",
             date=(r.get("date") or td))

    # ⑤ 因子打分 Top（LLM 打分层的缓存）
    o = _load_json(_p("data", "_score_layer_cache.json"))
    if isinstance(o, dict):
        best = []
        for _k, v in o.items():
            if isinstance(v, dict) and isinstance(v.get("items"), list):
                best = v["items"]
                break
        for r in best:
            if not isinstance(r, dict):
                continue
            code = r.get("code") or r.get("secid") or ""
            if code:
                _add("因子Top", code, r.get("name") or "", r.get("score"), "_score_layer_cache.json")

    if verbose:
        print("账本同步：%s" % (added or "无新增"))
    return added


# ── 前向统计 ────────────────────────────────────────────────

def _store():
    import _kline_store as KS
    return KS.load_store()


def _snaps(store, code):
    for c in (code, _full(code), "sh" + _bare(code), "sz" + _bare(code)):
        e = store.get(c)
        if e and e.get("snaps"):
            return e["snaps"]
    return []


def _fwd(snaps, date, n):
    """信号日 date 之后第一个交易日开盘买入 → 第 n 个交易日收盘（%）。"""
    if not snaps:
        return None
    dates = [s.get("date") for s in snaps]
    if date not in dates:
        # 非交易日：取 date 之后最近的一个交易日当作信号日
        nxt = [i for i, d in enumerate(dates) if d and d > date]
        if not nxt:
            return None
        i = nxt[0] - 1
        if i < 0:
            return None
    else:
        i = dates.index(date)
    j = i + 1
    if j >= len(snaps):
        return None
    entry = snaps[j].get("open") or snaps[j].get("close")
    k = min(i + n, len(snaps) - 1)
    exit_ = snaps[k].get("close")
    if not entry or not exit_:
        return None
    return (float(exit_) / float(entry) - 1) * 100


def _agg(xs):
    if not xs:
        return None
    gains = [x for x in xs if x >= WIN_T]
    losses = [x for x in xs if x < QUA_T]
    return {
        "n": len(xs),
        "avg": round(mean(xs), 2),
        "median": round(median(xs), 2),
        "win%": round(len(gains) / len(xs) * 100, 1),
        "qual%": round(sum(1 for x in xs if x >= QUA_T) / len(xs) * 100, 1),
        "pl": round((mean(gains) / abs(mean(losses)), 2)) if gains and losses else None,
    }


def stat(verbose=True, write_json=False):
    recs = load()
    store = _store()
    buckets = {}
    for r in recs:
        t = r.get("type") or "?"
        snaps = _snaps(store, r.get("code"))
        for h in HORIZONS:
            v = _fwd(snaps, str(r.get("date") or ""), h)
            if v is None:
                continue
            buckets.setdefault(t, {}).setdefault(h, []).append(v)

    out = {"generated_at": __import__("datetime").date.today().isoformat(),
           "records": len(recs), "th_win": WIN_T, "th_qual": QUA_T, "types": {}}
    for t, hs in sorted(buckets.items()):
        out["types"][t] = {("d%d" % h): _agg(hs.get(h)) for h in HORIZONS}

    if verbose:
        print("账本 %d 条（%d 类）  赚≥%.1f%% 合格≥%.1f%%" % (len(recs), len(buckets), WIN_T, QUA_T))
        print("=" * 92)
        print("%-10s %-4s %5s %8s %8s %7s %7s %6s" %
              ("类型", "窗口", "N", "均值%", "中位%", "赚率%", "合格%", "盈亏比"))
        print("-" * 92)
        for t, hs in sorted(buckets.items()):
            for h in HORIZONS:
                a = out["types"][t].get("d%d" % h)
                if not a:
                    continue
                print("%-10s %-4s %5d %8.2f %8.2f %7.1f %7.1f %6s" %
                      (t, "D+%d" % h, a["n"], a["avg"], a["median"],
                       a["win%"], a["qual%"], a["pl"] if a["pl"] is not None else "—"))
            print("-" * 92)
        if not buckets:
            print("（账本还没有可统计的前向数据：先 sync，并把信号日期落到已有 K 线的区间内）")

    if write_json:
        os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        if verbose:
            print("已写 %s" % OUT_JSON)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="stat", choices=["sync", "stat", "append"])
    ap.add_argument("--type", default="")
    ap.add_argument("--code", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--date", default="")
    ap.add_argument("--score", type=float, default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    today = __import__("datetime").date.today().isoformat()
    if a.cmd == "sync":
        sync_from_sources(today)
    elif a.cmd == "append":
        if not (a.type and a.code and a.date):
            print("append 需要 --type --code --date")
            return 2
        append(a.type, a.code, a.date, a.name, a.score, "cli")
        print("已追加")
    else:
        stat(write_json=a.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
