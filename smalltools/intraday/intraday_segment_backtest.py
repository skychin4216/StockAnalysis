# -*- coding: utf-8 -*-
"""
日内分时时段 全量回测（历史 1 分钟 → 聚合 30 分钟 → 低点/高点段分布 + 低点回收 + 按控盘标签拆分）。

数据源：腾讯 minute/query?code=CODE&date=YYYY-MM-DD（历史日期循环，已验证可回溯至 2019，
且与当日日K开收一致，非回退）。腾讯 fqkline 的 m30 周期被 WAF 拦截，故改用此路。

流程：
  1) 每只票用腾讯日K（fqkline day，可达）取交易日列表；
  2) 按 --step 每隔 N 个交易日抽样，逐日 fetch minute/query（落盘缓存 data/_intraday_minute/{code}.json）；
  3) 1 分钟 → 8 段 30 分钟 K 线，复用 _intraday_segment_stats 的 analyze_30m/aggregate；
  4) 按 _control_identify.jsonl 的控盘标签分组，输出 每票 / 每标签 / 汇总 分布 + 做T/反T 建议。

用法：
  python smalltools/intraday.intraday_segment_backtest.py --pilot            # 3 票 2 个月快速验证
  python smalltools/intraday.intraday_segment_backtest.py                   # 默认平衡样本(30票) 2025-06 起 step5
  python smalltools/intraday.intraday_segment_backtest.py --codes sh600000,sz000001 --beg 2026-01-01 --end 2026-10-24 --step 3
"""
import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json
import time
import argparse

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from bt.intraday_segment_stats import (  # noqa: E402
    seg_of, analyze_30m, aggregate, advice, SEG_LABELS, print_table)

try:
    import requests
    HAVE_REQUESTS = True
except Exception:  # noqa: BLE001
    HAVE_REQUESTS = False

PX = {"http": None, "https": None}
HDR = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}
CACHE_DIR = os.path.join(ROOT, "data", "_intraday_minute")
LABMAP = {}


def load_label_map():
    global LABMAP
    p = os.path.join(ROOT, "data", "_control_identify.jsonl")
    if not os.path.exists(p):
        return
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            o = json.loads(line)
            LABMAP[o.get("code")] = o.get("label", "未知")
        except Exception:  # noqa: BLE001
            pass


def label_of(code):
    return LABMAP.get(code, "未知")


def fetch_dates(code, beg, end):
    if not HAVE_REQUESTS:
        return []
    try:
        r = requests.get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                         params={"param": f"{code},day,{beg},{end},2000,qfq"},
                         timeout=15, headers=HDR, proxies=PX)
        node = (r.json().get("data") or {}).get(code) or {}
        rows = node.get("qfqday") or node.get("day") or []
        return [x[0] for x in rows if x and x[0]]
    except Exception:  # noqa: BLE001
        return []


def cache_path(code):
    os.makedirs(CACHE_DIR, exist_ok=True)
    return os.path.join(CACHE_DIR, f"{code}.json")


def load_cache(code):
    p = cache_path(code)
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def fetch_minute(code, date):
    """返回 [[hhmm, price], ...] 或 None。带落盘缓存。"""
    cache = load_cache(code)
    if date in cache:
        return cache[date]
    bars = None
    if HAVE_REQUESTS:
        try:
            r = requests.get("https://web.ifzq.gtimg.cn/appstock/app/minute/query",
                             params={"code": code, "date": date},
                             timeout=15, headers=HDR, proxies=PX)
            arr = (r.json().get("data") or {}).get(code, {}).get("data", {}).get("data") or []
            bars = []
            for s in arr:
                parts = s.split()
                if len(parts) < 2:
                    continue
                bars.append([int(parts[0]), float(parts[1])])
        except Exception:  # noqa: BLE001
            bars = None
    cache[date] = bars
    try:
        json.dump(cache, open(cache_path(code), "w", encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    return bars


def to_30m(bars_1min):
    """1 分钟序列 → 8 段 30 分钟 K 线（dict: seg,o,h,l,c）。"""
    buckets = {}
    for hhmm, price in bars_1min:
        seg = seg_of(hhmm)
        b = buckets.setdefault(seg, {"o": price, "h": price, "l": price, "c": price})
        b["h"] = max(b["h"], price)
        b["l"] = min(b["l"], price)
        b["c"] = price
    out = []
    for seg in sorted(buckets):
        b = buckets[seg]
        out.append({"seg": seg, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]})
    return out


def stock_bars(code, dates, step):
    """取该票抽样交易日的 30 分钟段序列（跨多日），返回 analyze_30m 可消费的列表。"""
    bars = []
    done = 0
    for i in range(0, len(dates), step):
        date = dates[i]
        m = fetch_minute(code, date)
        if not m:
            continue
        seg30 = to_30m(m)
        for s in seg30:
            bars.append({"day": date, "seg": s["seg"], "o": s["o"], "h": s["h"], "l": s["l"], "c": s["c"]})
        done += 1
        if done % 15 == 0:
            print(f"  [{code}] 已取 {done} 交易日", flush=True)
    return bars


def label_sample(per_label=6, include_multi=True):
    load_label_map()
    groups = {}
    for code, lab in LABMAP.items():
        groups.setdefault(lab, []).append(code)
    picked = []
    order = ["游资主导", "机构票(多资金分散)", "高控盘(单主力)", "无控盘(分散)", "多主力博弈(非控盘)"]
    for lab in order:
        codes = groups.get(lab, [])
        if not include_multi and lab.startswith("多主力"):
            continue
        picked.extend(codes[:per_label])
    return picked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", default="")
    ap.add_argument("--beg", default="2025-06-01")
    ap.add_argument("--end", default="2026-10-24")
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--per-label", type=int, default=6)
    ap.add_argument("--pilot", action="store_true")
    ap.add_argument("--out", default="data/_intraday_segment_backtest.json")
    args = ap.parse_args()

    load_label_map()
    if args.pilot:
        codes = ["sh600000", "sz000001", "sh601398"]
        args.beg, args.end, args.step = "2026-09-01", "2026-10-24", 2
    elif args.codes:
        codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    else:
        codes = label_sample(per_label=args.per_label)
    print(f"回测样本 {len(codes)} 票，区间 {args.beg}~{args.end}，抽样步长 {args.step}")

    per_code = {}
    by_label = {}
    for code in codes:
        dates = fetch_dates(code, args.beg, args.end)
        if not dates:
            print(f"[skip] {code}: 无交易日")
            continue
        bars = stock_bars(code, dates, args.step)
        if not bars:
            print(f"[skip] {code}: 无分钟数据")
            continue
        daily = analyze_30m(bars)
        agg = aggregate(daily)
        per_code[code] = {"label": label_of(code), "agg": agg}
        by_label.setdefault(label_of(code), []).extend(bars)
        print(f"  {code} [{label_of(code)}] n={agg['n']} 低点样本 {agg['low_n']}")

    # 每票表
    for code, rec in per_code.items():
        print_table(f"{code} ({rec['label']})", rec["agg"])
    # 每标签表
    for lab, bars in by_label.items():
        agg = aggregate(analyze_30m(bars))
        print_table(f"标签汇总: {lab}", agg)
    # 总体
    all_bars = [b for bars in by_label.values() for b in bars]
    if all_bars:
        print_table("总体汇总", aggregate(analyze_30m(all_bars)))

    # 落盘
    out = {"args": vars(args), "codes": len(codes),
           "labels": {lab: len(b) // 8 for lab, b in by_label.items()},
           "per_code": {c: {"label": r["label"], "n": r["agg"]["n"],
                            "low_cnt": r["agg"]["low_cnt"], "high_cnt": r["agg"]["high_cnt"],
                            "rec_avg": r["agg"]["rec_avg"], "rec_ok": r["agg"]["rec_ok"]}
                      for c, r in per_code.items()},
           "by_label": {lab: {"n_days": len(b) // 8, "low_cnt": aggregate(analyze_30m(b))["low_cnt"],
                              "high_cnt": aggregate(analyze_30m(b))["high_cnt"],
                              "rec_avg": aggregate(analyze_30m(b))["rec_avg"],
                              "rec_ok": aggregate(analyze_30m(b))["rec_ok"]}
                       for lab, b in by_label.items()}}
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    json.dump(out, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\n结果已写 {args.out}")


if __name__ == "__main__":
    main()
