# -*- coding: utf-8 -*-
"""做T 日内时间分布统计：某票「大概什么时间被拉低 / 多久被拉高 / 高点和低点在哪个时间区域」。

目的：把做T / 反T 从"凭感觉"变成"看时段概率"。
  - 统计每个交易日的最低点、最高点发生在哪个 30 分钟时段；
  - 统计从当日最低点拉起、恢复到「跌前价位」平均要多久（回收时长分布）；
  - 据此给出做T 时段建议（哪个时段容易出低点 -> 逢低正T；哪个时段容易出高点 -> 逢高反T/减仓）。

数据源：复用 smalltools/_intraday.py 的 fetch_m5（新浪 5 分钟主源 + 腾讯 proxy 备源，约 300 根 ≈ 7 交易日）。
  说明：免费源只能拿到近 ~7 个交易日的 5 分钟 K（2008 年至今的分钟K 不可能免费拿到），
  所以本工具是「近一周日内节奏」统计，用来摸一只票的主力日内操作习惯，而非长年规律。
  若要更长样本，可加 --n 到上限 ~1023（≈21 交易日）；更长只能走日K 近似。

用法：
    python smalltools/t/_t_intraday_stats.py sh603236
    python smalltools/t/_t_intraday_stats.py sh603236 --bucket 30 --recover 0.5
    python smalltools/t/_t_intraday_stats.py sz300750 --n 600
    python smalltools/t/_t_intraday_stats.py sh603236 --market   # 叠加大盘(上证/科创50/创业板)看高低点时段关联
"""
import os
import sys
import argparse

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

import _intraday as I  # noqa: E402

# 30 分钟分桶（上午 4 段 + 下午 4 段）
BUCKET_LABELS = [
    "09:30-10:00", "10:00-10:30", "10:30-11:00", "11:00-11:30",
    "13:00-13:30", "13:30-14:00", "14:00-14:30", "14:30-15:00",
]


def _bucket_of(h, m):
    """(h,m) -> 分桶下标 0..7，越界返回 -1。"""
    if (h, m) < (9, 30) or (h, m) > (15, 0):
        return -1
    if (h, m) <= (11, 30):
        # 上午 09:30-11:30 → 0..3（11:30 归入第 3 段）
        mins = (h - 9) * 60 + m - 30
        return min(mins // 30, 3)
    # 下午 13:00-15:00 → 4..7（15:00 收盘归入第 7 段，避免越界到 8）
    mins = (h - 13) * 60 + m
    return min(4 + mins // 30, 7)


def _hm(s):
    t = s.split(" ")[1]
    h, m, _ = t.split(":")
    return int(h), int(m)


def _group_days(bars):
    days = {}
    for b in bars:
        d = b["day"].split(" ")[0]
        days.setdefault(d, []).append(b)
    return days


def _analyze_day(bars, recover):
    """返回 dict：low_bucket/high_bucket/rec_min（回收分钟, None=当日未回收）/recovered(bool)。"""
    n = len(bars)
    low_idx = 0
    for i in range(1, n):
        if bars[i]["low"] < bars[low_idx]["low"]:
            low_idx = i
    high_idx = 0
    for i in range(1, n):
        if bars[i]["high"] > bars[high_idx]["high"]:
            high_idx = i
    lh, lm = _hm(bars[low_idx]["day"])
    hh, hm = _hm(bars[high_idx]["day"])
    low_bucket = _bucket_of(lh, lm)
    high_bucket = _bucket_of(hh, hm)

    prior_high = max(b["high"] for b in bars[: low_idx + 1])
    target = bars[low_idx]["low"] + recover * (prior_high - bars[low_idx]["low"])
    rec_min = None
    for j in range(low_idx + 1, n):
        if bars[j]["close"] >= target:
            rec_min = (j - low_idx) * 5
            break
    recovered = rec_min is not None
    return {
        "low_bucket": low_bucket,
        "high_bucket": high_bucket,
        "rec_min": rec_min,
        "recovered": recovered,
        "close": bars[-1]["close"],
        "low": bars[low_idx]["low"],
    }


def _fmt_hist(counts, total):
    out = []
    for i, c in enumerate(counts):
        pct = (c * 100.0 / total) if total else 0
        out.append("%s: %2d (%4.1f%%)" % (BUCKET_LABELS[i], c, pct))
    return "\n".join(out)


def run(code, n=300, recover=0.5):
    bars = I.fetch_m5(code, n=n)
    if not bars:
        print("❌ 取不到 %s 的 5 分钟 K（网络或接口不可用），无法统计。" % code)
        return
    days = _group_days(bars)
    low_c = [0] * 8
    high_c = [0] * 8
    recs = []
    rec_days = 0
    tail_down = 0  # 尾盘(14:30-15:00)低点且当日未回收
    for d, dbars in sorted(days.items()):
        r = _analyze_day(dbars, recover)
        if r["low_bucket"] >= 0:
            low_c[r["low_bucket"]] += 1
        if r["high_bucket"] >= 0:
            high_c[r["high_bucket"]] += 1
        if r["rec_min"] is not None:
            recs.append(r["rec_min"])
            rec_days += 1
        if r["low_bucket"] == 7 and not r["recovered"]:
            tail_down += 1
    total = len(days)
    avg_rec = (sum(recs) / len(recs)) if recs else None
    max_low = max(range(8), key=lambda i: low_c[i])
    max_high = max(range(8), key=lambda i: high_c[i])

    print("=== %s 日内时间分布统计 ===" % code)
    print("样本：%s ~ %s（%d 个交易日，5 分钟 K）" % (
        sorted(days)[0], sorted(days)[-1], total))
    print("回收定义：从当日最低点拉起，收回「跌前高点到低点的 %.0f%%」视为回收\n" % (recover * 100))
    print("【每日低点 时段分布】")
    print(_fmt_hist(low_c, total))
    print("\n【每日高点 时段分布】")
    print(_fmt_hist(high_c, total))
    print("\n【低点回收】")
    if avg_rec is not None:
        print("  同日内回收率：%d/%d = %.0f%%" % (rec_days, total, rec_days * 100.0 / total))
        print("  平均回收时长：%.0f 分钟（中位 %.0f）" % (
            avg_rec, sorted(recs)[len(recs) // 2]))
    else:
        print("  样本内无一日在收盘前收回（全部尾盘/盘中新低）")
    if tail_down:
        print("  ⚠ 尾盘(14:30-15:00)出低点且当日未回收：%d/%d 天" % (tail_down, total))

    # ── 做T / 反T 时段建议 ──
    print("\n【做T 时段建议（统计推断，仅供参考）】")
    ll = BUCKET_LABELS[max_low]
    hl = BUCKET_LABELS[max_high]
    if low_c[max_low] >= max(2, total * 0.3):
        print("  · 低点最集中在 %s（%d/%d 天）→ 该时段附近逢低「正T」买入胜率更高" % (
            ll, low_c[max_low], total))
    if high_c[max_high] >= max(2, total * 0.3):
        print("  · 高点最集中在 %s（%d/%d 天）→ 该时段附近逢高「反T」卖出/减仓，尾盘再接回" % (
            hl, high_c[max_high], total))
    if avg_rec is not None and avg_rec <= 60:
        print("  · 低点后平均 %.0f 分钟即收回 → 适合「日内正T」（低点买、同日内高点卖）" % avg_rec)
    elif avg_rec is not None:
        print("  · 低点后平均 %.0f 分钟才收回 → 偏「隔日/尾盘」节奏，正T 不宜日内恋战" % avg_rec)
    if tail_down >= max(2, total * 0.3):
        print("  · 该票常「尾盘跳水」→ 尾盘避免追高，可在 14:30 后找低点接回")
    print("\n（注：样本仅近 ~%d 交易日，规律可能随主力切换而变，建议结合日K 趋势一起看）" % total)


def _index_buckets(bars, recover=0.0):
    """指数当日分钟序列 → (low_bucket, high_bucket, day_ret%)。无数据返回 (-1,-1,0)。"""
    if not bars:
        return -1, -1, 0.0
    r = _analyze_day(bars, recover)
    o = bars[0].get("open") or 0
    c = bars[-1].get("close") or 0
    day_ret = (c / o - 1) * 100 if o else 0.0
    return r["low_bucket"], r["high_bucket"], day_ret


def run_with_market(code, n=300, recover=0.5, indices=None):
    """在 run() 单票日内分布基础上，叠加 大盘(上证/科创50/创业板)同分钟口径，
    回答「个股高低点时段是否跟大盘波动有关」，并给出条件化的「可交易时间区域」。

    数据：复用 _intraday.fetch_m5（新浪5分，上限~21交易日）。指数与个股同接口。
    外部信息(新闻/宏观)可后续叠加 _daily_intel / _offhour_watch 做更准的推送时机。
    """
    if indices is None:
        indices = [("上证", "sh000001"), ("科创50", "sh000688"), ("创业板", "sz399006")]
    # 先打单票分布（复用 run）
    run(code, n=n, recover=recover)
    sbars = I.fetch_m5(code, n=n)
    if not sbars:
        return
    sdays = _group_days(sbars)
    idx_days = {}
    for name, ic in indices:
        idx_days[name] = _group_days(I.fetch_m5(ic, n=n))

    cond_low = {b: [0] * 8 for b in ("DOWN", "UP", "FLAT")}
    cond_high = {b: [0] * 8 for b in ("DOWN", "UP", "FLAT")}
    cond_n = {"DOWN": 0, "UP": 0, "FLAT": 0}
    coincide = 0
    coin_days = 0
    for d in sorted(sdays):
        sr = _analyze_day(sdays[d], recover)
        if sr["low_bucket"] < 0:
            continue
        sh = idx_days.get("上证", {}).get(d)
        if not sh:
            continue
        sh_low, _, sh_ret = _index_buckets(sh, recover)
        band = "DOWN" if sh_ret <= -0.3 else ("UP" if sh_ret >= 0.3 else "FLAT")
        cond_n[band] += 1
        cond_low[band][sr["low_bucket"]] += 1
        cond_high[band][sr["high_bucket"]] += 1
        if sh_ret < 0 and sh_low == sr["low_bucket"]:
            coincide += 1
        coin_days += 1

    print("\n═══ 日内时段 × 大盘方向（上证判定）═══")
    if coin_days == 0:
        print("⚠ 无与上证重叠的交易日（指数分钟数据拉取失败或日期不匹配），仅看上方单票分布。")
        return
    for band in ("DOWN", "UP", "FLAT"):
        t = cond_n[band]
        if t == 0:
            continue
        print("\n【大盘%s 日（%d 天）】个股低点/高点 时段分布" % (band, t))
        print("  低点: " + _fmt_hist(cond_low[band], t))
        print("  高点: " + _fmt_hist(cond_high[band], t))
    if coin_days:
        print("\n【大盘驱动急跌】上证收低且低点同桶 %d/%d 天（%.0f%%）：低点是大盘带下来的，" %
              (coincide, coin_days, coincide * 100.0 / coin_days) +
              "宜等大盘企稳后同区接回；个股自身低点的天数不计入此列。")
    print("\n【可交易时间区域（条件化建议）】")
    for band, label in (("DOWN", "大盘下跌日"), ("UP", "大盘上涨日")):
        lc, hc, t = cond_low[band], cond_high[band], cond_n[band]
        if t < 2:
            continue
        ml = max(range(8), key=lambda i: lc[i])
        mh = max(range(8), key=lambda i: hc[i])
        if lc[ml] >= 2:
            print("  · %s：个股低点集中在 %s → 等大盘企稳后该时段逢低正T/接回" %
                  (label, BUCKET_LABELS[ml]))
        if hc[mh] >= 2:
            print("  · %s：个股高点集中在 %s → 该时段逢高反T/减仓，尾盘再看" %
                  (label, BUCKET_LABELS[mh]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("code", help="股票代码，如 sh603236 / 603236 / sz300750")
    ap.add_argument("--n", type=int, default=300, help="5 分钟根数（上限 ~1023）")
    ap.add_argument("--recover", type=float, default=0.5, help="回收定义：收回跌前到低点跌幅的比例")
    ap.add_argument("--market", action="store_true",
                    help="叠加大盘(上证/科创50/创业板)分钟，分析高低点时段与大盘波动的关系")
    args = ap.parse_args()
    if args.market:
        run_with_market(args.code, n=args.n, recover=args.recover)
    else:
        run(args.code, n=args.n, recover=args.recover)


if __name__ == "__main__":
    main()
