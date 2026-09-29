# -*- coding: utf-8 -*-
"""大盘「节日窗口」与「顶/底背离」统计（2026-09-29）。

产出两类实证数据，供 docs/大盘环境与节日统计手册.md 引用：
  ① 节日窗口：春节/国庆/五一/元旦/中秋/清明 前后 N 日的大盘涨跌与胜率
  ② 顶背离/底背离：按 _market_env.divergence(A/D 背离) 判定后，fwd3/5/10 的收益与胜率

数据源：
  · 上证(sh000001)  ← data/kline_store.json（4555 根，2008→今，多年份节日统计够用）
  · 沪深300 / 科创50 ← data/_index_market.json（四指数缓存，与大盘4指数图同源）
    ⚠️ 该缓存约 425 根（近 1.7 年），故沪深300/科创50 的**节日样本很少**，
       背离统计样本也少于上证 —— 使用结论时须看 n。

用法：
  python smalltools/_market_regime_stats.py            # 全部
  python smalltools/_market_regime_stats.py --holiday  # 只看节日
  python smalltools/_market_regime_stats.py --div      # 只看背离
"""
import argparse
import datetime
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.normpath(os.path.join(_HERE, ".."))
sys.path.insert(0, _HERE)

import _market_env as ME  # noqa: E402

# 节日起始日（农历节按年硬编码；国庆/五一/元旦/清明为固定公历）
HOLIDAYS = {
    "国庆": [(y, 10, 1) for y in range(2008, 2027)],
    "五一": [(y, 5, 1) for y in range(2008, 2027)],
    "元旦": [(y, 1, 1) for y in range(2008, 2027)],
    "清明": [(y, 4, 5) for y in range(2008, 2027)],
    "春节": [(2008, 2, 7), (2009, 1, 26), (2010, 2, 14), (2011, 2, 3), (2012, 1, 23),
             (2013, 2, 10), (2014, 1, 31), (2015, 2, 19), (2016, 2, 8), (2017, 1, 28),
             (2018, 2, 16), (2019, 2, 5), (2020, 1, 25), (2021, 2, 12), (2022, 2, 1),
             (2023, 1, 22), (2024, 2, 10), (2025, 1, 29), (2026, 2, 17)],
    "中秋": [(2020, 10, 1), (2021, 9, 21), (2022, 9, 10), (2023, 9, 29),
             (2024, 9, 17), (2025, 10, 6), (2026, 9, 25)],
}
DURATION = {"国庆": 7, "春节": 7, "五一": 3, "元旦": 3, "中秋": 3, "清明": 3}


def _snaps(code):
    """取**更长**的那份序列：
      · 上证 sh000001 在 kline_store 有 4555 根（2008→今，节日统计需多年份样本）
      · 沪深300/科创50 只在 _index_market.json（约 425 根）
      2026-09-29 踩坑：原实现无条件优先 _index_market.json → 上证也只剩 425 根，
      节日样本退化到 n=1，结论不可用。改为按长度择优。"""
    best = []
    try:
        import _index_market_chart as imc
        c = (imc._load_cache() or {}).get("codes") or {}
        sn = (c.get(code) or {}).get("snaps") or []
        if sn:
            best = sorted(sn, key=lambda s: s["date"])
    except Exception:  # noqa: BLE001
        pass
    try:
        from _kline_store import load_store
        sn = load_store().get(code, {}).get("snaps") or []
        if sn and len(sn) > len(best):
            best = sorted(sn, key=lambda s: s["date"])
    except Exception:  # noqa: BLE001
        pass
    return best


def _agg(vals):
    if not vals:
        return None
    n = len(vals)
    win = sum(1 for v in vals if v > 0) / n * 100
    return dict(n=n, mean=round(sum(vals) / n * 100, 2), win=round(win, 1))


def stat_holiday(codes=("sh000001", "sh000300", "sh000688"), pre=(5, 3, 1), post=(1, 3, 5)):
    """节日前后窗口统计。返回 {节日: {code: {"pre5":..,"post5":..}}}"""
    out = {}
    series = {}
    for code in codes:
        sn = _snaps(code)
        if sn:
            series[code] = ([s["date"] for s in sn], [float(s["close"]) for s in sn])
    if not series:
        return out
    for name, days in HOLIDAYS.items():
        dur = DURATION.get(name, 3)
        out[name] = {}
        for code, (dates, closes) in series.items():
            buckets = {}
            for (y, m, d) in days:
                try:
                    start = datetime.date(y, m, d)
                except ValueError:
                    continue
                # 节前最后交易日
                t0 = None
                for i, dt in enumerate(dates):
                    dd = datetime.date(*[int(x) for x in dt.split("-")])
                    if dd < start:
                        t0 = i
                    else:
                        break
                if t0 is None or t0 < max(pre) + 1:
                    continue
                # 节后首个交易日的下标（跳过假期）
                end = start + datetime.timedelta(days=dur)
                p = None
                for i in range(t0 + 1, len(dates)):
                    dd = datetime.date(*[int(x) for x in dates[i].split("-")])
                    if dd > end:
                        p = i
                        break
                if p is None:
                    continue
                for n in pre:
                    if t0 - n >= 0:
                        buckets.setdefault("pre%d" % n, []).append(
                            closes[t0] / closes[t0 - n] - 1.0)
                for n in post:
                    if p + n - 1 < len(closes):
                        buckets.setdefault("post%d" % n, []).append(
                            closes[p + n - 1] / closes[t0] - 1.0)
            out[name][code] = {k: _agg(v) for k, v in sorted(buckets.items())}
    return out


def stat_divergence(codes=("sh000001", "sh000300", "sh000688"), horizons=(3, 5, 10), win=20):
    """顶/底背离后的前向收益。返回 {code: {"TOP":{h:agg},"BOTTOM":..,"NONE":..}}"""
    out = {}
    for code in codes:
        sn = _snaps(code)
        if len(sn) < 80:
            continue
        closes = [float(s["close"]) for s in sn]
        buckets = {}
        for t in range(65, len(sn)):
            d = ME.divergence(sn[:t + 1], win)
            for h in horizons:
                if t + h >= len(closes):
                    continue
                buckets.setdefault(d, {}).setdefault(h, []).append(
                    closes[t + h] / closes[t] - 1.0)
        out[code] = {k: {h: _agg(v) for h, v in sorted(hv.items())}
                     for k, hv in sorted(buckets.items())}
    return out


def main():
    ap = argparse.ArgumentParser(description="大盘节日窗口 / 顶底背离统计")
    ap.add_argument("--holiday", action="store_true")
    ap.add_argument("--div", action="store_true")
    args = ap.parse_args()
    do_all = not (args.holiday or args.div)

    if do_all or args.holiday:
        print("=" * 76)
        print("【节日窗口】大盘在节日前后 N 日的平均涨跌 / 胜率")
        print("=" * 76)
        h = stat_holiday()
        for name, per in h.items():
            print("\n── %s ──" % name)
            for code, b in per.items():
                if not b:
                    continue
                parts = ["%s %+.2f%%(胜%.0f%%,n=%d)" % (k, v["mean"], v["win"], v["n"])
                         for k, v in b.items() if v]
                if parts:
                    print("  %-10s %s" % (code, "  ".join(parts)))

    if do_all or args.div:
        print("\n" + "=" * 76)
        print("【顶/底背离】判定后 fwd3/5/10 的平均涨跌 / 胜率（_market_env.divergence A/D 口径）")
        print("=" * 76)
        d = stat_divergence()
        for code, per in d.items():
            print("\n── %s ──" % code)
            for kind, hv in per.items():
                parts = ["fwd%d %+.2f%%(胜%.0f%%,n=%d)" % (h, v["mean"], v["win"], v["n"])
                         for h, v in hv.items() if v]
                if parts:
                    print("  %-8s %s" % (kind, "  ".join(parts)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
