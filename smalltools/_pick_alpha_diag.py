#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选股「眼光」诊断：绝对收益 vs 全池等权横截面 alpha vs 指数基准（2026-11-07）。

用户质疑「短线选股眼光这么差么？还不如人选」。上一轮 `_pick_accuracy_real.py`
只算**绝对收益**，在 9~10 月急跌 regime 里，绝对收益为负不等于选股差：
若同期全池等权跌 5%、我们选的跌 2.5%，其实是 +2.5pp 的横截面 alpha。

本脚本给三个口径并列，回答「到底差不差」：
  ① absolute  个股 D+N 收益（原口径）
  ② alpha     个股 D+N − **同日全池 725 只等权 D+N 均值**（横截面选股能力，最公平）
  ③ excess    个股 D+N − 上证指数 D+N（相对指数，含仓位/β 效应）

并按「来源 / 每轮段内 rank / 月份」分桶，找出合格率到底是**选股**问题还是
**持有期 / regime / 候选池混入了展示级清单**问题。

用法：
  python smalltools/_pick_alpha_diag.py --start 2026-08-07 --end 2026-11-07
  python smalltools/_pick_alpha_diag.py --all --out data/_stats/pick_alpha_diag.json
"""
import argparse
import bisect
import csv
import datetime as dt
import glob
import json
import os
import re
import sys
from collections import defaultdict
from statistics import mean, median

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

ROUND_DIR = os.path.join(HERE, "data", "round_tables")
OUT = os.path.join(ROOT, "data", "_stats", "pick_alpha_diag.json")
HORIZONS = (1, 3, 5, 10)
RE_DATE8 = re.compile(r"(\d{8})")
RE_CODE6 = re.compile(r"^\d{6}$")
SELECT_KW = ("当日选股", "抄底", "精选")
EXCLUDE_KW = ("实仓镜像", "持仓", "账户", "做T", "监控", "风险")


def clean(snaps):
    """过滤 close<=0 与单日 |涨跌|>21% 的前复权坏点，返回 [(date, close)]。"""
    out, prev = [], None
    for s in snaps or []:
        c = float(s.get("close") or 0)
        if c <= 0:
            continue
        if prev and prev > 0 and abs(c / prev - 1) > 0.21:
            prev = c
            continue
        out.append((str(s.get("date") or "")[:10], c))
        prev = c
    return out


def build_px(store):
    """{code: (rows, dates)}；dates 供 bisect 用，避免每个 asof 线性扫全历史。"""
    px = {}
    for code, e in store.items():
        rows = clean(e.get("snaps"))
        if len(rows) >= 30:
            px[code] = (rows, [d for d, _ in rows])
    return px


def fwd(entry, asof, n):
    """asof 当日(或之前最后一根)收盘 → 第 n 个交易日后收盘涨幅 %。O(log n)。"""
    if not entry:
        return None
    rows, dates = entry
    i = bisect.bisect_right(dates, asof) - 1
    if i < 0 or i + n >= len(rows):
        return None
    c0, c1 = rows[i][1], rows[i + n][1]
    if c0 <= 0 or c1 <= 0:
        return None
    return (c1 / c0 - 1) * 100


def collect(codes):
    """每轮推送 CSV → 选股票（带段内 rank）。"""
    out = []
    for p in sorted(glob.glob(os.path.join(ROUND_DIR, "*.csv"))):
        m = RE_DATE8.search(os.path.basename(p))
        if not m:
            continue
        raw = m.group(1)
        date = "%s-%s-%s" % (raw[:4], raw[4:6], raw[6:8])
        header = None
        rank = 0
        with open(p, encoding="utf-8-sig") as f:
            for cells in csv.reader(f):
                if not cells:
                    continue
                first = cells[0].strip()
                if first == "分段":
                    header = [str(c).strip() for c in cells]
                    rank = 0
                    continue
                if not header:
                    continue
                if not any(k in first for k in SELECT_KW) or any(k in first for k in EXCLUDE_KW):
                    continue
                idx = {h: i for i, h in enumerate(header)}
                ci = idx.get("代码")
                if ci is None or ci >= len(cells):
                    continue
                code = cells[ci].strip()
                if not RE_CODE6.match(code):
                    continue
                rank += 1
                pi = idx.get("备注")
                rawp = cells[pi].strip() if pi is not None and pi < len(cells) else ""
                mp = re.search(r"超短|短线|中线|长线|抄底", rawp)
                key = next((k for k in (code, "sh" + code, "sz" + code, "bj" + code)
                            if k in codes), None)
                if key is None:
                    continue
                out.append({"date": date, "code": key, "bare": code,
                            "src": re.sub(r"（.*", "", first)[:16],
                            "period": mp.group(0) if mp else "其它", "rank": rank})
    return out


def agg(vals):
    raw = [v for v in vals if isinstance(v, (int, float)) and -120 <= v <= 120]
    if not raw:
        return None
    gains = [v for v in raw if v >= 1.0]
    losses = [v for v in raw if v < 0.1]
    return {
        "n": len(raw),
        "mean": round(mean(raw), 2),
        "median": round(median(raw), 2),
        "qual%": round(sum(1 for v in raw if v >= 0.1) / len(raw) * 100, 1),
        "win%": round(len(gains) / len(raw) * 100, 1),
        "beat%": round(sum(1 for v in raw if v > 0) / len(raw) * 100, 1),
        "pl": round(mean(gains) / abs(mean(losses)), 2)
        if gains and losses and abs(mean(losses)) > 1e-9 else None,
    }


def groups(items, keyfn, field):
    g = defaultdict(list)
    for it in items:
        if it.get(field) is not None:
            g[keyfn(it)].append(it[field])
    return {str(k): agg(v) for k, v in sorted(g.items(), key=lambda x: str(x[0])) if agg(v)}


def run(start, end, out_path):
    import _kline_store as KS
    px = build_px(KS.load_store())
    print("全池可用票", len(px))
    picks = [r for r in collect(set(px)) if start <= r["date"] <= end]
    uniq = {}
    for r in picks:
        uniq.setdefault((r["date"], r["code"]), r)
    picks = list(uniq.values())
    print("推送选股去重", len(picks), "窗口", start, end)

    dates = sorted(set(r["date"] for r in picks))
    idx_entry = px.get("sh000001") or px.get("sh000300")
    mkt, idxret = {}, {}
    for d in dates:
        for n in HORIZONS:
            vals = [fwd(e, d, n) for e in px.values()]
            vals = [v for v in vals if v is not None and -60 <= v <= 60]
            mkt[(d, n)] = mean(vals) if vals else 0.0
            idxret[(d, n)] = fwd(idx_entry, d, n) or 0.0

    for r in picks:
        entry = px[r["code"]]
        for n in HORIZONS:
            a = fwd(entry, r["date"], n)
            r["abs%d" % n] = a
            r["alpha%d" % n] = (a - mkt[(r["date"], n)]) if a is not None else None
            r["excess%d" % n] = (a - idxret[(r["date"], n)]) if a is not None else None

    res = {
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "选股眼光诊断：绝对/横截面alpha/相对指数",
        "cmd": "python smalltools/_pick_alpha_diag.py --start %s --end %s" % (start, end),
        "window": {"start": start, "end": end},
        "n_picks": len(picks), "n_universe": len(px),
        "caliber": "入场=asof当日收盘；D+N=之后第N交易日收盘涨幅；"
                   "alpha=个股-同日全池等权D+N；excess=个股-上证同期；剔除|收益|>120%毛刺",
        "rows": [], "by_horizon": {}, "by_src": {}, "by_rank": {}, "by_month": {},
        "bench": {},
    }
    for n in HORIZONS:
        res["by_horizon"]["D+%d" % n] = {
            "absolute": agg([r["abs%d" % n] for r in picks]),
            "alpha_vs_universe": agg([r["alpha%d" % n] for r in picks]),
            "excess_vs_sh000001": agg([r["excess%d" % n] for r in picks]),
            "market_mean": round(mean([mkt[(d, n)] for d in dates]), 2),
            "index_mean": round(mean([idxret[(d, n)] for d in dates]), 2),
        }
        res["bench"]["D+%d" % n] = {
            "mkt_by_day": {d: round(mkt[(d, n)], 2) for d in dates},
            "idx_by_day": {d: round(idxret[(d, n)], 2) for d in dates},
        }
    for n in (1, 5):
        res["by_src"]["D+%d" % n] = {
            "alpha": groups(picks, lambda x: x["src"], "alpha%d" % n),
            "absolute": groups(picks, lambda x: x["src"], "abs%d" % n),
        }
        res["by_month"]["D+%d" % n] = groups(picks, lambda x: x["date"][:7], "alpha%d" % n)
    res["by_rank"]["D+5"] = {
        "alpha": groups(picks, lambda x: "rank<=3" if x["rank"] <= 3 else
                        ("rank<=5" if x["rank"] <= 5 else "rank>5"), "alpha5"),
        "absolute": groups(picks, lambda x: "rank<=3" if x["rank"] <= 3 else
                           ("rank<=5" if x["rank"] <= 5 else "rank>5"), "abs5"),
    }
    a1 = res["by_horizon"]["D+1"]["alpha_vs_universe"]
    a5 = res["by_horizon"]["D+5"]["alpha_vs_universe"]
    a10 = res["by_horizon"]["D+10"]["alpha_vs_universe"]
    res["conclusion"] = (
        "D+1 横截面 alpha %s%% / 跑赢全池 %s%%；D+5 alpha %s%% / 跑赢 %s%%；"
        "D+10 alpha %s%% / 跑赢 %s%%。同期全池等权 D+5 均值 %s%%，上证 %s%%。"
        % (a1["mean"], a1["beat%"], a5["mean"], a5["beat%"],
           a10["mean"], a10["beat%"],
           res["by_horizon"]["D+5"]["market_mean"],
           res["by_horizon"]["D+5"]["index_mean"]))

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print("已写出", os.path.relpath(out_path, ROOT))
    print("\n=== 口径对照（n=%d）===" % len(picks))
    for n in HORIZONS:
        b = res["by_horizon"]["D+%d" % n]
        ab, al, ex = b["absolute"], b["alpha_vs_universe"], b["excess_vs_sh000001"]
        print("D+%-2d 绝对 %s%%(合格%s%% 赔率%s) | alpha %s%%(跑赢%s%% 赔率%s) | 超额 %s%%"
              % (n, ab["mean"], ab["qual%"], ab["pl"],
                 al["mean"], al["beat%"], al["pl"], ex["mean"]))
        print("      同期全池等权 %s%% / 上证 %s%%" % (b["market_mean"], b["index_mean"]))
    print("\n=== 分来源 D+5 alpha ===")
    for k, v in res["by_src"]["D+5"]["alpha"].items():
        print("  %-22s n=%-4d alpha %+6.2f%% 跑赢 %5.1f%%" % (k, v["n"], v["mean"], v["beat%"]))
    print("\n=== 段内排名 D+5 alpha ===")
    for k, v in res["by_rank"]["D+5"]["alpha"].items():
        print("  %-10s n=%-4d alpha %+6.2f%% 跑赢 %5.1f%%" % (k, v["n"], v["mean"], v["beat%"]))
    return res


def main():
    ap = argparse.ArgumentParser(description="选股眼光诊断（绝对/横截面alpha/相对指数）")
    ap.add_argument("--start", default="2026-08-07")
    ap.add_argument("--end", default=dt.date.today().isoformat())
    ap.add_argument("--all", action="store_true", help="用全量窗口 2026-09-01 起")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    start = "2026-09-01" if a.all else a.start
    run(start, a.end, a.out if os.path.isabs(a.out) else os.path.join(ROOT, a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
