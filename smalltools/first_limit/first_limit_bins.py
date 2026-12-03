# -*- coding: utf-8 -*-
"""首板/大涨 触发后 5 日实绩 · 按触发时间分桶（2026-11-09 用户需求 #2）。

问题：近 3 个交易日 ~ 近半年（~120 交易日），首板（按封板价格统计）或涨幅≥5%，
买入后 5 个交易日内有盈利的概率？至少合格以上？连板概率？

口径：
- 触发两类（同一根 K 线只算一类，首板优先）：
  · 首板(封板价)：当日涨停（主板≥9.8% / 创业科创≥19.8%）且前 10 交易日无涨停，买入=当日收盘（≈封板价）
  · 涨幅≥5%：当日涨幅≥5%（不限首板），买入=当日收盘
- 分桶：按触发距今的交易日数 days_ago 分桶 [0-3] [4-10] [11-20] [21-60] [61-125]。
- 盈利窗口 = 触发后最多 5 个交易日（不足 5 日用已实现部分；n5=完整 5 日样本数）。
  · 5日最高胜 = 区间最高价 ≥ 买价×1.01（冲高有机会）
  · 合格以上 = 区间最高 ≥ 买价×1.001（至少保本，_pick_grade 口径）
  · 良好 ≥1% / 优秀 ≥3%（同样按区间最高）
  · 均/中位收益 = 区间最后已知收盘 vs 买价（仅完整 5 日样本）
  · 连板 = D+1 再涨停（2 板）/ D+1 且 D+2 连续涨停（3 板），用所有有 D+1 的样本
- 样本：kline_store 全池（剔指数/ETF），触发日距今 ≤125 交易日。

用法：python smalltools/first_limit.first_limit_bins.py
"""
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
OUT = os.path.join(os.path.dirname(TOOLS), "data", "_stats", "first_limit_bins.json")
BINS = [(0, 3), (4, 10), (11, 20), (21, 60), (61, 125)]
FWD = 5


def _lu_threshold(code):
    c = code.lower()
    if c.startswith("bj"):
        return 29.8
    if c.startswith(("sz300", "sz301", "sh688", "sh689")):
        return 19.8
    return 9.8


def _pct(cnt, n):
    return round(cnt / n * 100, 1) if n else None


def _bin_stats(trigs):
    """trigs: [(buy, highs, closes, d1lu, d12lu, full)]"""
    full = [t for t in trigs if t[5]]
    with_d1 = [t for t in trigs if len(t[2]) >= 1]
    with_d2 = [t for t in trigs if len(t[2]) >= 2]
    n5 = len(full)
    out = {"n": len(trigs), "n5": n5}
    if n5:
        hi1 = sum(1 for t in full if max(t[1]) >= t[0] * 1.01)
        qual = sum(1 for t in full if max(t[1]) >= t[0] * 1.001)
        good = sum(1 for t in full if max(t[1]) >= t[0] * 1.01)
        exc = sum(1 for t in full if max(t[1]) >= t[0] * 1.03)
        rets = sorted((t[2][-1] / t[0] - 1) * 100 for t in full)
        out.update({
            "hi5_win%": _pct(hi1, n5),
            "qual_win%": _pct(qual, n5),
            "good_win%": _pct(good, n5),
            "exc_win%": _pct(exc, n5),
            "avg%": round(sum(rets) / n5, 2),
            "med%": round(rets[n5 // 2], 2),
        })
    if with_d1:
        out["lian2%"] = _pct(sum(1 for t in with_d1 if t[3]), len(with_d1))
        out["lian3%"] = _pct(sum(1 for t in with_d2 if t[4]), len(with_d2))
    return out


def run():
    from kline import kline_store as KS 
    store = KS.load_store() or {}
    buckets = {}
    for code, b in store.items():
        if code.startswith(("sh00", "sh39", "sz39", "sh51", "sh56", "sh58")):
            continue
        snaps = b.get("snaps") or []
        nd = len(snaps)
        if nd < 40:
            continue
        th = _lu_threshold(code)
        last_i = nd - 1
        for i in range(0, nd - 1):
            s = snaps[i]
            chg = s.get("changePct") or 0
            if chg < 5.0:
                continue
            days_ago = last_i - i
            if days_ago > 125:
                continue
            prev10 = snaps[max(0, i - 10):i]
            is_first = chg >= th and not any((p.get("changePct") or 0) >= th for p in prev10)
            nxt = snaps[i + 1:i + 1 + FWD]
            if not nxt:
                continue
            buy = s["close"]
            highs = [x["high"] for x in nxt]
            closes = [x["close"] for x in nxt]
            d1lu = (nxt[0].get("changePct") or 0) >= th if nxt else False
            d12lu = d1lu and len(nxt) >= 2 and (nxt[1].get("changePct") or 0) >= th
            full = len(nxt) >= FWD
            kind = "first" if is_first else "surge5"
            buckets.setdefault(kind, {}).setdefault(days_ago, []).append(
                (buy, highs, closes, d1lu, d12lu, full))
    out = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "name": "first_limit_bins",
           "cmd": "python smalltools/first_limit.first_limit_bins.py",
           "bins": [list(b) for b in BINS],
           "caliber": "首板=当日涨停且前10日无涨停(买=封板价≈收盘)；涨幅≥5%=当日chg≥5%(买=收盘)；"
                      "盈利窗口=触发后最多5个交易日(不足用已实现,n5=完整样本)；"
                      "合格=区间最高≥买价1.001(至少保本) 良好≥1.01 优秀≥1.03；连板=D+1再板/D+1&+D+2连板",
           "rows": {}}
    for kind, label in (("first", "首板·封板价"), ("surge5", "涨幅≥5%")):
        per = buckets.get(kind) or {}
        rows = []
        for lo, hi in BINS:
            trigs = []
            for da, lst in per.items():
                if lo <= da <= hi:
                    trigs.extend(lst)
            if trigs:
                st = _bin_stats(trigs)
                st["bin"] = "近%d~%d交易日" % (lo, hi)
                rows.append(st)
        out["rows"][label] = rows
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for kind, label in (("first", "首板·封板价"), ("surge5", "涨幅≥5%")):
        print("==", label)
        for r in out["rows"][label]:
            print("  %s n=%d(n5=%d) 5日最高胜=%s 合格=%s 良好=%s 优秀=%s 均=%s 中位=%s 连2板=%s 连3板=%s" % (
                r["bin"], r["n"], r.get("n5", 0), r.get("hi5_win%"), r.get("qual_win%"),
                r.get("good_win%"), r.get("exc_win%"), r.get("avg%"), r.get("med%"),
                r.get("lian2%"), r.get("lian3%")))
    print("written:", OUT)


if __name__ == "__main__":
    run()
