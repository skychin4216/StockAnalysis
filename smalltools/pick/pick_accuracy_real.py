#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实际推送选股结果 → 合格率 / 盈亏比（2026-11-07 用户口径修正）。

背景：此前 `usecase_bt_accuracy.py` 是「月度锚点跑生产 usecase」的**引擎回测**口径，
最近 3 个月只有 3 个锚点 → 2 笔订单，被误读成「只选中 2 只股票」。
用户要的是「最近实际发出/选到的股票」的合格率，故本脚本直接吃真实推送产物：

  ① `data/round_tables/*.csv` —— 每轮盘中/盘外选股推送的 36 列主表，
     文件名带日期时刻，就是「实际发出去的表」；
  ② `data/apk_picks/orders.jsonl` —— APK 精选订单（有真实 buy_price）；
  ③ `data/selection_records/engine_live/pick_history_ledger.jsonl` —— 2008 起
     26000+ 条选股台账（含已算好的 fwd5），用于「2008 至今」全历史口径。

⚠ 统计起点（2026-12-18 用户口径）：**从 2026-12-15 起**，之前的推送记录已归档
（`data/round_tables/archive_before_20261215/`、`data/apk_picks/archive/`），
本脚本另以 `MIN_DATE` 硬下限兜底，早于该日的推送/订单不参与统计。

统计口径（与 `param_stats.py` 保持一致，便于横向对照）：
  · 入场 = asof 当日（或之前最后一根）**收盘**；不做事后假设；
  · 前向 = 之后第 N 个交易日收盘涨幅（N=1/3/5/10）；
  · 合格率 qual% = 收益 >= +0.1% 占比；胜率 win% = >= +1.0%；
  · 盈亏比 pl = mean(>=1% 的收益) / |mean(<0.1% 的收益)|；
  · 剔除 |收益| > 120% 的除权/拆分毛刺，剔除 close<=0 与单日 |涨跌|>21% 坏点。

⚠ 口径边界：本脚本统计的是「推送表里的票」与「历史台账」，与
`usecase_bt_accuracy.py`（月度锚点引擎回测 / 次日开盘买入 / 9 格卖出规则）
**不同口径，不可横向相减**。

用法：
  python smalltools/pick/pick_accuracy_real.py
  python smalltools/pick/pick_accuracy_real.py --start 2026-08-07 --end 2026-11-07
  python smalltools/pick/pick_accuracy_real.py --all-history
  python smalltools/pick/pick_accuracy_real.py --out data/stats/pick_accuracy_real.json
"""
import argparse
import csv
import datetime as dt
import glob
import json
import os
import re
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict
from statistics import mean, median

ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

ROUND_DIR = os.path.join(ROOT, "data", "round_tables")
HISTORY_LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live",
                             "pick_history_ledger.jsonl")
APK_ORDERS = os.path.join(ROOT, "data", "apk_picks", "orders.jsonl")
OUT = os.path.join(ROOT, "data", "stats", "pick_accuracy_real.json")
# 2026-12-18 用户口径：策略信号统计从 2026-12-15 起，之前的推送已清空归档
MIN_DATE = "2026-12-15"

HORIZONS = (1, 3, 5, 10)
WIN_T = 1.0
QUA_T = 0.1
MAX_ABS = 120.0
RE_CODE6 = re.compile(r"^\d{6}$")
RE_DATE8 = re.compile(r"(\d{8})")


def _agg(xs):
    raw = [x for x in xs if isinstance(x, (int, float))]
    xs = [x for x in raw if -MAX_ABS <= x <= MAX_ABS]
    if not xs:
        return None
    gains = [x for x in xs if x >= WIN_T]
    losses = [x for x in xs if x < QUA_T]
    return {
        "n": len(xs),
        "dropped": len(raw) - len(xs),
        "avg": round(mean(xs), 2),
        "median": round(median(xs), 2),
        "win%": round(len(gains) / len(xs) * 100, 1),
        "qual%": round(sum(1 for x in xs if x >= QUA_T) / len(xs) * 100, 1),
        "pl": (round(mean(gains) / abs(mean(losses)), 2)
               if gains and losses and abs(mean(losses)) > 1e-9 else None),
    }


def _snaps(store, code):
    c = str(code or "").lower()
    bare = re.sub(r"^(sh|sz|bj)", "", c)
    for k in (c, "sh" + bare, "sz" + bare, bare):
        e = store.get(k)
        if e and e.get("snaps"):
            return e["snaps"]
    return []


def _clean_snaps(snaps):
    """过滤 close<=0 与单日 |涨跌|>21% 的前复权坏点。"""
    out = []
    prev = None
    for s in snaps or []:
        c = float(s.get("close") or 0)
        if c <= 0:
            continue
        if prev and prev > 0 and abs(c / prev - 1) > 0.21:
            prev = c
            continue
        out.append(s)
        prev = c
    return out


def _fwd(store, code, asof, n):
    """asof 当日(或之前最后一根)收盘 → 之后第 n 个交易日收盘涨幅 %。"""
    snaps = _clean_snaps(_snaps(store, code))
    if len(snaps) < 2:
        return None
    dates = [str(s.get("date") or "")[:10] for s in snaps]
    le = [i for i, d in enumerate(dates) if d and d <= asof]
    if not le:
        return None
    i = le[-1]
    if dates[i] < asof and asof >= dt.date.today().isoformat():
        return None  # asof 是今天但数据只到昨天，避免用旧价当日后收益
    j = i + n
    if j >= len(snaps):
        return None
    c0 = float(snaps[i].get("close") or 0)
    c1 = float(snaps[j].get("close") or 0)
    if c0 <= 0 or c1 <= 0:
        return None
    return (c1 / c0 - 1) * 100


def _fwd_span(store, code, asof, n=5):
    """asof 收盘 → 之后 1~n 个交易日的最高/最低涨幅（%）。

    用户口径（2026-12-07）：不能只看固定持有期末尾，要看区间内**最高点**
    （有多少机会兑现）和**最低点**（最大浮亏多深）。跳空直接用当日 high/low，
    不做盘中路径假设。
    """
    snaps = _clean_snaps(_snaps(store, code))
    if len(snaps) < 2:
        return None
    dates = [str(s.get("date") or "")[:10] for s in snaps]
    le = [i for i, d in enumerate(dates) if d and d <= asof]
    if not le:
        return None
    i = le[-1]
    if dates[i] < asof and asof >= dt.date.today().isoformat():
        return None
    c0 = float(snaps[i].get("close") or 0)
    if c0 <= 0:
        return None
    hi = lo = None
    for s in snaps[i + 1: i + 1 + n]:
        h = float(s.get("high") or 0)
        l = float(s.get("low") or 0)
        if h > 0:
            v = (h / c0 - 1) * 100
            hi = v if hi is None else max(hi, v)
        if l > 0:
            v = (l / c0 - 1) * 100
            lo = v if lo is None else min(lo, v)
    if hi is None or lo is None:
        return None
    return {"hi": hi, "lo": lo}


def parse_round_csv(path):
    """一轮推送 CSV → [{date, code, name, src, period}]。"""
    m = RE_DATE8.search(os.path.basename(path))
    if not m:
        return []
    raw = m.group(1)
    date = "%s-%s-%s" % (raw[:4], raw[4:6], raw[6:8])
    header = None
    out = []
    with open(path, encoding="utf-8-sig") as f:
        for cells in csv.reader(f):
            if not cells:
                continue
            first = cells[0].strip()
            if first == "分段":
                header = [str(c).strip() for c in cells]
                continue
            if not header:
                continue
            idx = {h: i for i, h in enumerate(header)}
            ci = idx.get("代码")
            if ci is None or ci >= len(cells):
                continue
            code = cells[ci].strip()
            if not RE_CODE6.match(code):
                continue
            name = cells[idx["股票名称"]].strip() if "股票名称" in idx and idx["股票名称"] < len(cells) else ""
            src = first
            # 只统计「实际选股」段：推送 CSV 里还混有实仓镜像/账户/做T计划等非选股表，
            # 混进来会把「选股合格率」算成「持仓盈亏」，口径就错了。
            if not any(k in src for k in ("当日选股", "抄底", "精选")):
                continue
            if any(k in src for k in ("实仓镜像", "持仓", "账户", "做T", "监控", "风险")):
                continue
            period = ""
            pi = idx.get("备注")
            if pi is not None and pi < len(cells):
                rawp = cells[pi].strip()
                mp = re.search(r"超短|短线|中线|长线|抄底", rawp)
                period = mp.group(0) if mp else "其它"
            out.append({"date": date, "code": code, "name": name.lstrip("新·"),
                        "src": src, "period": period})
    return out


def collect_pushed(start, end):
    """最近窗口内实际推送的票：按 (date, code) 去重（同票一天推 10 次只算一次）。"""
    rows = []
    files = sorted(glob.glob(os.path.join(ROUND_DIR, "*.csv")))
    for p in files:
        rows.extend(parse_round_csv(p))
    rows = [r for r in rows if start <= r["date"] <= end]
    uniq = {}
    for r in rows:
        k = (r["date"], r["code"])
        if k not in uniq:
            uniq[k] = r
    return list(uniq.values()), len(rows), len(files)


def collect_orders(start, end):
    if not os.path.isfile(APK_ORDERS):
        return []
    out = []
    with open(APK_ORDERS, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            d = str(r.get("trade_date") or "")[:10]
            if not (start <= d <= end):
                continue
            px = r.get("buy_price")
            if not px or float(px) <= 0:
                continue
            out.append({"date": d, "code": str(r.get("stock_code") or ""),
                        "name": r.get("stock_name") or "", "buy_price": float(px),
                        "period": str(r.get("order_type") or ""),
                        "score": r.get("score_at_buy")})
    return out


def _clamp_start(start):
    """统计起点硬下限：早于 MIN_DATE 的一律截到 MIN_DATE。"""
    if not start or start < MIN_DATE:
        return MIN_DATE, start
    return start, None


def collect_history():
    """2008 至今台账口径：直接用已算好的 fwd5（%）。"""
    if not os.path.isfile(HISTORY_LEDGER):
        return []
    out = []
    with open(HISTORY_LEDGER, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            v = r.get("fwd5")
            if isinstance(v, (int, float)):
                out.append({"date": str(r.get("date") or ""), "code": r.get("code") or "",
                            "period": r.get("period") or "", "src": r.get("src") or "",
                            "fwd5": float(v)})
    return out


def _group_stats(items, keyfn, valuefn):
    g = defaultdict(list)
    for it in items:
        v = valuefn(it)
        if v is not None:
            g[keyfn(it)].append(v)
    return {str(k): _agg(v) for k, v in sorted(g.items(), key=lambda x: str(x[0])) if _agg(v)}


def run(start, end, all_history, out_path, no_store=False):
    today = dt.date.today().isoformat()
    start, old_start = _clamp_start(start)
    if old_start is not None:
        print("统计起点下限 %s：%s → %s（%s 之前的推送不参与统计）"
              % (MIN_DATE, old_start, start, MIN_DATE))
    result = {"generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
              "window": {"start": start, "end": end},
              "min_date": MIN_DATE,
              "caliber": "实际推送表 + APK订单 + 历史台账"}
    store = {}
    if not no_store:
        try:
            from kline import kline_store as KS 
            store = KS.load_store()
        except Exception as e:
            print("kline_store 加载失败（前向收益将为空）:", e)

    pushed, raw_n, n_files = collect_pushed(start, end)
    print("推送主表：%d 份 CSV / %d 行 → 去重后 %d 只（%s ~ %s）"
          % (n_files, raw_n, len(pushed), start, end))
    rets = {}
    for h in HORIZONS:
        vals = []
        for r in pushed:
            vals.append(_fwd(store, r["code"], r["date"], h))
        rets[h] = [v for v in vals if v is not None]
    result["pushed"] = {
        "round_tables_files": n_files, "raw_rows": raw_n, "unique_picks": len(pushed),
        "by_horizon": {("D+%d" % h): _agg(rets[h]) for h in HORIZONS},
        "by_period": {("D+%d" % h): _group_stats(
            [dict(r, v=_fwd(store, r["code"], r["date"], h)) for r in pushed],
            lambda x: x["period"] or "未标", lambda x: x["v"]) for h in (3, 5)},
        "by_month": {("D+%d" % h): _group_stats(
            [dict(r, v=_fwd(store, r["code"], r["date"], h)) for r in pushed],
            lambda x: x["date"][:7], lambda x: x["v"]) for h in (3, 5)},
        "by_src": {("D+%d" % h): _group_stats(
            [dict(r, v=_fwd(store, r["code"], r["date"], h)) for r in pushed],
            lambda x: re.sub(r"（.*", "", x["src"])[:16], lambda x: x["v"]) for h in (5,)},
    }
    # 2026-12-07 用户口径：D+1~D+5 区间最高/最低（不只看持有期末尾）
    spans = []
    for r in pushed:
        sp = _fwd_span(store, r["code"], r["date"], 5)
        if sp:
            spans.append(sp)
    if spans:
        his = [x["hi"] for x in spans]
        los = [x["lo"] for x in spans]
        n = len(spans)
        result["pushed"]["span_d1_d5"] = {
            "n": n,
            "hi_avg": round(sum(his) / n, 2),
            "hi_ge1": round(sum(1 for v in his if v >= 1.0) / n * 100, 1),
            "hi_ge3": round(sum(1 for v in his if v >= 3.0) / n * 100, 1),
            "hi_ge5": round(sum(1 for v in his if v >= 5.0) / n * 100, 1),
            "lo_avg": round(sum(los) / n, 2),
            "lo_le_m3": round(sum(1 for v in los if v <= -3.0) / n * 100, 1),
            "lo_le_m5": round(sum(1 for v in los if v <= -5.0) / n * 100, 1),
            "note": "区间最高=1~5日内 high 相对入选收盘；区间最低=low 相对入选收盘",
        }

    orders = collect_orders(start, end)
    if orders:
        orets = {}
        for h in HORIZONS:
            vals = []
            for r in orders:
                snaps = _clean_snaps(_snaps(store, r["code"]))
                dates = [str(s.get("date") or "")[:10] for s in snaps]
                le = [i for i, d in enumerate(dates) if d and d <= r["date"]]
                if not le or le[-1] + h >= len(snaps):
                    continue
                c1 = float(snaps[le[-1] + h].get("close") or 0)
                if c1 > 0:
                    vals.append((c1 / r["buy_price"] - 1) * 100)
            orets[h] = vals
        result["apk_orders"] = {"n": len(orders),
                                "by_horizon": {("D+%d" % h): _agg(orets[h]) for h in HORIZONS}}

    if all_history:
        hist = collect_history()
        allv = [r["fwd5"] for r in hist]
        result["history_2008_now"] = {
            "total_records": len(hist),
            "overall": _agg(allv),
            "by_year": _group_stats(hist, lambda x: x["date"][:4], lambda x: x["fwd5"]),
            "by_period": _group_stats(hist, lambda x: x["period"] or "未标", lambda x: x["fwd5"]),
            "by_src": _group_stats(hist, lambda x: x["src"] or "未标", lambda x: x["fwd5"]),
            "note": "fwd5 为台账已算好的 5 日前向收益(%)；|x|>120% 视为复权/退市毛刺剔除。"
                    "src=auto 为 selected_*.json 历史信号补录（日期精度到月），src=live_pick 为真实日推送。",
        }

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("已写出", os.path.relpath(out_path, ROOT))
    print("\n=== 实际推送选股（去重 %d 只）===" % len(pushed))
    for h in HORIZONS:
        a = result["pushed"]["by_horizon"]["D+%d" % h]
        print("  D+%-2d  n=%-5s 合格率 %-6s 胜率 %-6s 盈亏比 %-6s 均值 %s%%" % (
            h, a["n"] if a else 0, a["qual%"] if a else "—", a["win%"] if a else "—",
            a["pl"] if a else "—", a["avg"] if a else "—"))
    if "apk_orders" in result:
        a = result["apk_orders"]["by_horizon"]["D+5"]
        print("=== APK 精选订单（%d 笔，真实买入价）=== D+5 合格率 %s / 盈亏比 %s" % (
            result["apk_orders"]["n"], a["qual%"] if a else "—", a["pl"] if a else "—"))
    if all_history:
        a = result["history_2008_now"]["overall"]
        print("=== 2008 至今台账（%d 条，D+5）=== 合格率 %s / 胜率 %s / 盈亏比 %s / 均值 %s%%" % (
            result["history_2008_now"]["total_records"], a["qual%"], a["win%"],
            a["pl"], a["avg"]))
    return result


def main():
    ap = argparse.ArgumentParser(description="实际推送选股结果：合格率 / 盈亏比")
    ap.add_argument("--start", default=max((dt.date.today() - dt.timedelta(days=90)).isoformat(),
                                           MIN_DATE),
                    help="统计起始日（硬下限 %s）" % MIN_DATE)
    ap.add_argument("--end", default=dt.date.today().isoformat())
    ap.add_argument("--all-history", action="store_true", help="额外统计 2008 至今历史台账")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--no-store", action="store_true", help="不加载 kline_store（仅看轮询数）")
    a = ap.parse_args()
    run(a.start, a.end, a.all_history,
        a.out if os.path.isabs(a.out) else os.path.join(ROOT, a.out), a.no_store)
    return 0


if __name__ == "__main__":
    sys.exit(main())
