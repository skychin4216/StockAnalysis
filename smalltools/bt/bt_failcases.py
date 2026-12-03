# -*- coding: utf-8 -*-
"""失败 case 根因分析（2026-10-01）。

目标：按用户口径找出「输家」并定位可规避信号——
  · 短线 / ：D+5 内都没涨 1%  →  fwd5 < 1.0
  · 中线：D+10 内都没涨 2%         →  fwd10 < 2.0（账面仅 fwd5，用 kline_store 现算）
  · 长线：D+20 内都没涨 3%         →  fwd20 < 3.0（参考）

对每笔从 kline_store 还原入市时点特征：
  深跌度 pull=1-close/hh60、RSI14、是否水下(below chip avg cost)、入市当月上证涨跌(sh_chg)。
失败 vs 成功 对比均值，找出判别性最强的「输家签名」，供新增规避闸门使用。

用法：
  python smalltools/bt/bt_failcases.py            # 全量统计 + 输家签名
  python smalltools/bt/bt_failcases.py --period 短线
"""
from __future__ import annotations
import argparse
import datetime
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from kline.kline_store import load_store
from signals import chip_dist as _chip_dist 

LEDGER = os.path.join("data", "selection_records", "engine_live", "pick_history_ledger.jsonl")
store = load_store()


def _rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    g = []; l = []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g.append(max(d, 0.0)); l.append(max(-d, 0.0))
    ag = sum(g[:n]) / n; al = sum(l[:n]) / n
    for i in range(n, len(g)):
        ag = (ag * (n - 1) + g[i]) / n; al = (al * (n - 1) + l[i]) / n
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + ag / al)


def _snaps(code):
    d = store.get(code)
    return (d or {}).get("snaps") or []


def _month_last(s):
    parts = s.split("-")
    y, m = int(parts[0]), int(parts[1])
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return (datetime.date(ny, nm, 1) - datetime.timedelta(days=1)).isoformat()


def _feats(snaps, date):
    pre = [s for s in snaps if s["date"] <= date]
    if len(pre) < 65:
        return None
    pre = pre[-130:]
    closes = [s["close"] for s in pre]
    cur = closes[-1]
    hi = max(s["high"] for s in pre[-60:]); lo = min(s["low"] for s in pre[-60:])
    pull = (1 - cur / hi) if hi > 0 else 0.0
    rsi = _rsi(closes)
    pos60 = (cur - lo) / (hi - lo) if hi > lo else 0.5
    res = _chip_dist.compute(pre[-120:])
    avg = res.get("avg_cost") if not res.get("error") else None
    below = (avg is not None and cur < avg)
    return dict(pull=pull, rsi=rsi, pos60=pos60, below=below, cur=cur)


def _fwd(snaps, date, n):
    fut = [s for s in snaps if s["date"] > date]
    if len(fut) < n:
        return None
    pre = [s for s in snaps if s["date"] <= date]
    if not pre:
        return None
    cur = pre[-1]["close"]
    return fut[n - 1]["close"] / cur - 1.0


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", default=None)
    args = ap.parse_args()
    rows = [json.loads(l) for l in open(LEDGER, encoding="utf-8") if l.strip()]

    fail_def = {"": ("fwd5", 1.0, None), "短线": ("fwd5", 1.0, None),
                "中线": ("fwd10", 2.0, 10), "长线": ("fwd20", 3.0, 20)}
    stats = {}
    feats_fail = []   # 每元素 dict(pull,rsi,below,sh_chg,period)
    feats_pass = []

    for r in rows:
        per = r["period"]
        if args.period and per != args.period:
            continue
        if per not in fail_def:
            continue
        key, thr, n = fail_def[per]
        snaps = _snaps(r["code"])
        if not snaps:
            continue
        date = _month_last(r["date"])
        if key.startswith("fwd"):
            if key == "fwd5":
                ret = float(r.get("fwd5") or 0)
            else:
                ret = _fwd(snaps, date, n)
                if ret is None:
                    continue
        else:
            ret = 0.0
        f = _feats(snaps, date)
        if f is None:
            continue
        is_fail = ret < thr
        sh_chg = (r.get("market") or {}).get("sh_chg")
        rec = (f["pull"], f["rsi"], f["below"], sh_chg, per, ret)
        (feats_fail if is_fail else feats_pass).append(rec)
        s = stats.setdefault(per, [0, 0])
        s[0] += 1
        if is_fail:
            s[1] += 1

    for per, (tot, fail) in stats.items():
        print("%s 样本=%d 失败(<阈值)=%d  失败率=%.1f%%" % (per, tot, fail, 100.0 * fail / max(1, tot)))

    if not feats_fail:
        return
    ff = [x for x in feats_fail]
    pp = [x for x in feats_pass]
    print("\n=== 输家签名（失败 vs 成功 均值对比）===")
    print("%-10s %10s %10s" % ("特征", "失败组", "成功组"))
    for i, name in enumerate(["深跌度%", "RSI", "水下占比%"]):
        fv = [x[i] for x in ff if x[i] is not None]
        pv = [x[i] for x in pp if x[i] is not None]
        if i == 2:
            fmv = 100.0 * sum(1 for v in fv if v) / len(fv) if fv else float("nan")
            pmv = 100.0 * sum(1 for v in pv if v) / len(pv) if pv else float("nan")
            print("%-10s %9.1f%% %9.1f%%" % (name, fmv, pmv))
        else:
            print("%-10s %10.2f %10.2f" % (name, _mean(fv), _mean(pv)))
    # 入市当月大盘（sh_chg）
    fsh = [x[3] for x in ff if x[3] is not None]
    psh = [x[3] for x in pp if x[3] is not None]
    print("%-10s %10.2f %10.2f  (上证当月涨跌%%)" % ("大盘环境", _mean(fsh), _mean(psh)))
    fdown = 100.0 * sum(1 for v in fsh if v < 0) / len(fsh) if fsh else float("nan")
    pdown = 100.0 * sum(1 for v in psh if v < 0) / len(psh) if psh else float("nan")
    print("%-10s %9.1f%% %9.1f%%  (熊市段占比)" % ("熊市占比", fdown, pdown))

    # 失败 case 中最常见的「签名组合」
    print("\n=== 失败 case 典型签名（深跌%|RSI|水下|大盘%）===")
    for x in ff[:12]:
        print("  pull=%.1f%% rsi=%.0f %s sh_chg=%.1f%% ret=%.1f%%" % (
            x[0] * 100, x[1] or -1, "水下" if x[2] else "水上", x[3] or 0, x[5] * 100))


if __name__ == "__main__":
    main()
