# -*- coding: utf-8 -*-
"""均线多头排列（MA5>MA10>MA20>MA60）前向收益回测 —— 回答「选股是否该全部改成多头排列」。

口径：
  · 全池 = data/kline_store.json；采样日 = 2015-01 起每 step 个交易日；
  · 每个(票,采样日)只用到当日及之前的收盘价（无未来函数）；
  · 前向 = 未来 5/10/20 个交易日收盘相对当日收盘的收益；
  · 数据卫生：剔除 close<=0 与单日 |涨跌|>21% 的坏点（前复权加法复权的负价/毛刺）；
  · 分档：pos60 = 当日收盘在近 60 日最高/最低之间的位置（0=贴近60日低，1=贴近60日高）。

输出：data/_stats/ma_stack_bt.json（机器可读）+ 控制台摘要。

用法：
  python smalltools/ma_stack_bt.py --step 5 --start 2015-01-01
  python smalltools/ma_stack_bt.py --step 10 --since 2021-01-01   # 只看近几年
"""
from __future__ import annotations
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---


import argparse
import json
import os
import statistics
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

BASE = _ROOT
SMALL = os.path.join(BASE, "smalltools")
if SMALL not in sys.path:
    sys.path.insert(0, SMALL)

OUT = os.path.join(BASE, "data", "_stats", "ma_stack_bt.json")
PCT = chr(37)


def snaps_of(store, code):
    d = store.get(code) or {}
    return d.get("snaps") or d.get("bars") or []


def clean(snaps):
    """剔除负价与异常跳变（保留 index 连续，用 None 标记坏点）。"""
    out = []
    prev = None
    for s in snaps:
        c = float(s.get("close") or 0.0)
        o = float(s.get("open") or c)
        if c <= 0 or o <= 0:
            out.append(None)
            prev = None
            continue
        if prev and (abs(c / prev - 1.0) > 0.21):
            out.append(None)
            prev = c
            continue
        out.append({"date": str(s.get("date") or "")[:10], "close": c,
                    "high": float(s.get("high") or c), "low": float(s.get("low") or c)})
        prev = c
    return out


def ma(vals, i, n):
    if i + 1 < n:
        return None
    seg = vals[i + 1 - n:i + 1]
    if any(v is None for v in seg):
        return None
    return sum(seg) / n


def pct_change(a, b):
    return (b / a - 1.0) * 100.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--since", default="", help="只看该日期之后的采样点（如 2021-01-01）")
    args = ap.parse_args()

    from kline import kline_store as _kline_store 
    store = _kline_store.load_store() or {}
    recs = []
    codes = list(store.keys())
    for code in codes:
        cl = clean(snaps_of(store, code))
        closes = [x["close"] if x else None for x in cl]
        n = len(cl)
        i = 60
        while i + 20 < n:
            row = cl[i]
            if row is None:
                i += args.step
                continue
            if row["date"] < args.start:
                i += args.step
                continue
            m5, m10, m20, m60 = (ma(closes, i, 5), ma(closes, i, 10),
                                 ma(closes, i, 20), ma(closes, i, 60))
            if None in (m5, m10, m20, m60):
                i += args.step
                continue
            c = row["close"]
            hi = max(x["high"] for x in cl[i - 59:i + 1] if x)
            lo = min(x["low"] for x in cl[i - 59:i + 1] if x)
            pos60 = (c - lo) / (hi - lo) if hi > lo else 0.5
            f = {}
            ok = True
            for k in (5, 10, 20):
                tgt = cl[i + k] if i + k < n else None
                if tgt is None:
                    ok = False
                    break
                f[str(k)] = pct_change(c, tgt["close"])
            if not ok:
                i += args.step
                continue
            recs.append({
                "code": code, "date": row["date"],
                "stack": (m5 > m10 and m10 > m20 and m20 > m60),
                "above60": c > m60,
                "pos60": round(pos60, 3),
                "f5": f["5"], "f10": f["10"], "f20": f["20"],
            })
            i += args.step

    if args.since:
        recs = [r for r in recs if r["date"] >= args.since]

    def agg(rows, label):
        if not rows:
            return None
        o = {"label": label, "n": len(rows)}
        for k in ("f5", "f10", "f20"):
            vals = [r[k] for r in rows]
            ups = [v for v in vals if v > 0]
            dns = [v for v in vals if v <= 0]
            o[k + "_mean"] = round(statistics.fmean(vals), 3)
            o[k + "_win"] = round(len(ups) * 100.0 / len(vals), 1)
            o[k + "_pl"] = round(statistics.fmean(ups) / abs(statistics.fmean(dns)), 2) if ups and dns else 0.0
        return o

    def bucket(rows, key_fn, name):
        groups = {}
        for r in rows:
            groups.setdefault(key_fn(r), []).append(r)
        rowsout = [agg(v, name + ":" + str(k)) for k, v in sorted(groups.items(), key=lambda x: str(x[0]))]
        return [x for x in rowsout if x]

    res = {
        "meta": {"codes": len(codes), "samples": len(recs), "step": args.step,
                 "start": args.start, "since": args.since},
        "all": agg(recs, "全样本"),
        "stack": bucket(recs, lambda r: "多头排列" if r["stack"] else "非多头", "排列"),
        "above60": bucket(recs, lambda r: "站上MA60" if r["above60"] else "破MA60", "MA60"),
        "pos60_band": bucket(recs, lambda r: f"pos{int(r['pos60'] * 4) / 4:.2f}", "pos60档"),
        "stack_x_pos": bucket(
            recs,
            lambda r: ("多头" if r["stack"] else "非多头") + "/" +
                      ("低位" if r["pos60"] <= 0.3 else ("高位" if r["pos60"] >= 0.7 else "中位")),
            "排列x位置"),
        "by_year": bucket(recs, lambda r: r["date"][:4], "年份"),
        "by_year_stack": bucket(recs, lambda r: r["date"][:4] + ("多" if r["stack"] else "空"), "年份x排列"),
        # 2026-11-14 追加：年 x 排列 x 位置 —— 回答「今年抄底（低位非多头）到底行不行」
        "by_year_stack_pos": bucket(
            recs,
            lambda r: r["date"][:4] + ("多" if r["stack"] else "空") +
                      ("低" if r["pos60"] <= 0.3 else ("高" if r["pos60"] >= 0.7 else "中")),
            "年x排列x位置"),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(res, fp, ensure_ascii=False, indent=1)

    print(f"样本 {len(recs)} 点 / {len(codes)} 只 / step={args.step}")
    for k in ("all",):
        a = res[k]
        print(f"  {a['label']}: n={a['n']} f5 {a['f5_mean']}{PCT} 胜{a['f5_win']}{PCT} | "
              f"f10 {a['f10_mean']}{PCT} 胜{a['f10_win']}{PCT} | f20 {a['f20_mean']}{PCT} 胜{a['f20_win']}{PCT}")
    for section in ("stack", "stack_x_pos"):
        print(f"[{section}]")
        for a in res[section]:
            print(f"  {a['label']}: n={a['n']} f5 {a['f5_mean']}{PCT} 胜{a['f5_win']}{PCT} "
                  f"| f10 {a['f10_mean']}{PCT} | f20 {a['f20_mean']}{PCT} 胜{a['f20_win']}{PCT}")
    print("已写", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
