# -*- coding: utf-8 -*-
"""科创50「下杀」之后该切哪个板块 —— 事件研究（2026-10-30）。

事件定义（两个口径各跑一遍，互相校验）：
  A. 5 日跌幅 ≤ -6%（急杀）
  B. 距 20 日最高 ≤ -10%（阴跌回撤）
  同一口径内事件间隔 < 20 个交易日只保留第一个，避免重复计数。

度量：
  事件日 t 收盘 → t+5 / t+10 / t+20 / t+60 收盘，按 kline_store 里的 industry 字段
  把 450 只带行业标签的票等权聚成「行业」，算各行业前向收益；同时给宽基对照。

输出：
  data/reports/kc_dump_sector_YYYYMMDD.md
  data/_stats/kc_dump_sector.json

用法： python smalltools/_kc_dump_sector.py [--thr -6] [--dd 10] [--gap 20]
"""
import os
import sys
import json
import argparse
from datetime import date
from collections import defaultdict

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "smalltools"))
TODAY = date.today().strftime("%Y%m%d")
KC = "sh000688"
BENCH = [("上证50", "sh000016"), ("沪深300", "sh000300"), ("中证500", "sh000905"),
         ("创业板", "sz399006"), ("上证指数", "sh000001"), ("科创50", KC)]
HORIZONS = (5, 10, 20, 60)


def load():
    from _kline_store import load_store
    return load_store()


def series_of(rec):
    return [(s["date"], float(s["close"])) for s in sorted(rec["snaps"], key=lambda x: x["date"])
            if s.get("close")]


def find_events(closes, mode="drop", thr=-6.0, dd=10.0, gap=20):
    """closes: [(date, close)] → [(idx, date)]"""
    n = len(closes)
    out = []
    last = -10 ** 9
    for i in range(21, n):
        if mode == "drop":
            ref = closes[i - 5][1]
            hit = (closes[i][1] / ref - 1) * 100 <= thr
        else:
            hi = max(c for _, c in closes[i - 20:i + 1])
            hit = (closes[i][1] / hi - 1) * 100 <= -dd
        if hit and i - last >= gap:
            out.append(i)
            last = i
    return out


def fwd(series, date_i, h):
    """按日历索引取前向收益（用该票自己的日期对齐，避免停牌错位）。"""
    if date_i + h >= len(series):
        return None
    a, b = series[date_i][1], series[date_i + h][1]
    if not a:
        return None
    return (b / a - 1) * 100


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--thr", type=float, default=-6.0)
    ap.add_argument("--dd", type=float, default=10.0)
    ap.add_argument("--gap", type=int, default=20)
    a = ap.parse_args()

    store = load()
    kc = series_of(store[KC])
    cal = [d for d, _ in kc]

    print("科创50 数据区间 %s ~ %s（%d 根）" % (cal[0], cal[-1], len(kc)))
    ev_drop = find_events(kc, "drop", thr=a.thr, gap=a.gap)
    ev_dd = find_events(kc, "dd", dd=a.dd, gap=a.gap)
    print("事件A(5日≤%.0f%%) %d 次：%s" % (a.thr, len(ev_drop), [cal[i] for i in ev_drop]))
    print("事件B(距20日高≤-%.0f%%) %d 次" % (a.dd, len(ev_dd)))

    # 行业聚合
    ind_codes = defaultdict(list)
    for code, rec in store.items():
        ind = (rec.get("industry") or "").strip()
        if ind:
            ind_codes[ind].append(code)
    ind_codes = {k: v for k, v in ind_codes.items() if len(v) >= 4}

    # 每只票建 date→自己序列索引（科创日历日期在这只票里可能缺失）
    cache = {}
    for code in set(sum(ind_codes.values(), [])):
        s = series_of(store[code])
        idx = {}
        for i, (d, _) in enumerate(s):
            idx[d] = i
        cache[(code, "s")] = s
        cache[(code, "i")] = idx

    def sector_fwd(ev_date, h):
        """返回 {industry: 等权前向收益}，以及命中样本数。"""
        res, cnt = {}, {}
        for ind, codes in ind_codes.items():
            vals = []
            for code in codes:
                d = kc_date_to_stock(ev_date, code)
                if d is None:
                    continue
                s = cache[(code, "s")]
                j = cache[(code, "i")][d]
                v = fwd(s, j, h)
                if v is not None:
                    vals.append(v)
            if len(vals) >= 3:
                res[ind] = sum(vals) / len(vals)
                cnt[ind] = len(vals)
        return res, cnt

    def kc_date_to_stock(d, code):
        """事件日若停牌，向前找最近的交易日（最多回退 5 天）。"""
        idx = cache[(code, "i")]
        if d in idx:
            return d
        i = cal.index(d)
        for back in range(1, 6):
            if i - back >= 0 and cal[i - back] in idx:
                return cal[i - back]
        return None

    def run(events, tag):
        per = {h: defaultdict(list) for h in HORIZONS}       # 原始前向收益
        ex = {h: defaultdict(list) for h in HORIZONS}        # 超额（减同一事件日的横截面行业均值）
        ranks = {h: defaultdict(list) for h in HORIZONS}
        bench = {h: defaultdict(list) for h in HORIZONS}
        for ei in events:
            d = cal[ei]
            for h in HORIZONS:
                res, _ = sector_fwd(d, h)
                if not res:
                    continue
                xs = sum(res.values()) / len(res)     # 当天全行业等权均值：把"普涨"剔掉
                order = sorted(res.items(), key=lambda kv: -kv[1])
                for rk, (ind, v) in enumerate(order):
                    per[h][ind].append(v)
                    ex[h][ind].append(v - xs)
                    ranks[h][ind].append(rk + 1)
                for nm, code in BENCH:
                    s = cache_b(code)
                    if s is None or d not in cache[(code, "i")]:
                        continue
                    v = fwd(s, cache[(code, "i")][d], h)
                    if v is not None:
                        bench[h][nm].append(v)
        return per, ex, ranks, bench

    def cache_b(code):
        if (code, "s") not in cache:
            s = series_of(store[code])
            cache[(code, "s")] = s
            cache[(code, "i")] = {d: i for i, (d, _) in enumerate(s)}
        return cache[(code, "s")]

    out = {}
    lines = ["# 科创50 下杀之后切哪个板块（%s）\n" % TODAY,
             "数据：kline_store 全池（450 只有行业标签，聚成 %d 个行业）；科创50 %s~%s。\n"
             % (len(ind_codes), cal[0], cal[-1])]

    for events, tag, desc in ((ev_drop, "A 急杀5日≤%.0f%%" % a.thr, "5日跌幅"),
                              (ev_dd, "B 距20日高≤-%.0f%%" % a.dd, "20日回撤")):
        per, ex, ranks, bench = run(events, tag)
        lines.append("\n## %s（%d 次事件）\n" % (tag, len(events)))
        lines.append("事件日：" + "、".join(cal[i] for i in events) + "\n")
        lines.append("\n### 宽基前向收益（均值 %）\n")
        hdr = "| 标的 | " + " | ".join("T+%d" % h for h in HORIZONS) + " |"
        lines.append(hdr)
        lines.append("|" + "---|" * (len(HORIZONS) + 1))
        for nm, _ in BENCH:
            cells = []
            for h in HORIZONS:
                v = bench[h].get(nm, [])
                cells.append("%+.1f" % (sum(v) / len(v)) if v else "—")
            lines.append("| %s | %s |" % (nm, " | ".join(cells)))
        out[tag] = dict(events=[cal[i] for i in events],
                        bench={nm: {("t%d" % h): (sum(bench[h].get(nm, [])) / len(bench[h][nm])
                                                  if bench[h].get(nm) else None) for h in HORIZONS}
                               for nm, _ in BENCH},
                        industries={})
        for h in (5, 20, 60):
            lines.append("\n### 行业 T+%d 超额排序（超额＝行业均值−当日全行业等权均值，样本≥3 次事件）\n" % h)
            lines.append("| 行业 | 样本 | T+%d 原始%% | 超额pp | 超额胜率 | 平均名次 |" % h)
            lines.append("|---|---|---|---|---|---|")
            rows = []
            for ind, vals in per[h].items():
                if len(vals) < 3:
                    continue
                ev = ex[h][ind]
                win = sum(1 for v in ev if v > 0) / len(ev) * 100
                rk = ranks[h][ind]
                rows.append((sum(ev) / len(ev), ind, len(vals), sum(vals) / len(vals), win,
                             sum(rk) / len(rk)))
            rows.sort(reverse=True)
            for e, ind, n, mean, win, rk in rows:
                lines.append("| %s | %d | %+.2f | %+.2f | %.0f%% | %.1f |" % (ind, n, mean, e, win, rk))
                if h == 20:
                    out[tag]["industries"][ind] = dict(n=n, mean=mean, excess=e, win=win, avg_rank=rk)
    md = os.path.join(ROOT, "data", "reports", "kc_dump_sector_%s.md" % TODAY)
    os.makedirs(os.path.dirname(md), exist_ok=True)
    open(md, "w", encoding="utf-8").write("\n".join(lines))
    print("\n".join(lines[:40]))
    print("...\n报告:", md)

    os.makedirs(os.path.join(ROOT, "data", "_stats"), exist_ok=True)
    open(os.path.join(ROOT, "data", "_stats", "kc_dump_sector.json"), "w", encoding="utf-8").write(
        json.dumps(dict(ts=TODAY, cmd="python smalltools/_kc_dump_sector.py", kc_range=[cal[0], cal[-1]],
                        n_industry=len(ind_codes), result=out), ensure_ascii=False, indent=1, default=float))
    print("stats json: data/_stats/kc_dump_sector.json")


if __name__ == "__main__":
    main()
