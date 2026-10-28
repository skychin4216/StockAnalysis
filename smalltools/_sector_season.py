# -*- coding: utf-8 -*-
"""周期股季节性 + 分红频率统计（2026-10-28）

回答两个实操问题：
1. **高股息票一年派几次息？**（用户：「若按本次派息再持一年：约 1040 元 —— 一年只派一次息么？」）
   → 按 (代码, 年度) 统计除权次数分布：一次/两次各占多少，哪些票一年两次（银行多为一次，部分中报+年报）。
2. **周期股哪个月最容易出低点/高点？**（用户：「从历史经验看，大概几月份煤炭价格最低？」）
   → 按板块 × 月份统计历史月度收益均值/胜率，并统计「年内最低价出现在各月的频率」。
   这直接指导：埋伏时点（低点月前建仓）、除权后填权窗口、以及做T的季节性偏好。

CLI:
    python smalltools/_sector_season.py            # 板块季节性（默认近 10 年）
    python smalltools/_sector_season.py --div      # 顺带统计分红频率
    python smalltools/_sector_season.py --doc      # 结论追加到统计手册
"""
import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

OUT = os.path.join(ROOT, "data", "_sector_season.json")
DOC = os.path.join(ROOT, "docs", "大盘环境与节日统计手册.md")

# 板块 → 代码池（bare6；与 _dividend_watch.POOL_GROUPS 对齐并补充周期板块）
SECTORS = {
    "煤炭": "601088 601225 600188 601898 600971 600985 601699 000983 600123 601001",
    "石油": "600028 601857 600938 601808 600583 000301",
    "钢铁": "600019 600010 000898 000709 600282 600581",
    "有色": "601899 600362 603993 600547 601600 000807",
    "化工": "600141 600096 000792 600426 600309 002001",
    "电力": "600900 600011 600886 600795 000883 601985",
    "银行": "601398 601939 601288 601988 601328 600036 601166 600000",
    "建材": "600585 600801 000786 002271",
    "券商": "600030 601688 601211 600837 000776",
    "农业": "000998 600598 000876 002714",
    "消费": "000651 000333 600690 600887 603288",
}


def full(c):
    b = str(c).strip()
    return ("sh" if b[0] in "56" else "sz" if b[0] in "013" else "bj") + b


def load_snaps():
    from _kline_store import load_store
    return load_store()


def monthly(store, years=10):
    """板块 × 月 → 月度收益均值/胜率 + 月内最低价出现频率。"""
    today = datetime.now()
    y0 = today.year - years
    out = {}
    for sec, codes in SECTORS.items():
        ret_by_m = defaultdict(list)
        low_by_m = defaultdict(int)
        hi_by_m = defaultdict(int)
        used = 0
        for c in codes.split():
            snaps = (store.get(full(c)) or {}).get("snaps") or []
            if len(snaps) < 300:
                continue
            used += 1
            # 按年月聚合
            ym = {}
            for s in snaps:
                d = s.get("date") or ""
                if len(d) < 10 or int(d[:4]) < y0:
                    continue
                k = (d[:4], d[5:7])
                e = ym.setdefault(k, {"open": s["close"], "close": s["close"],
                                      "low": s.get("low") or s["close"],
                                      "high": s.get("high") or s["close"]})
                e["close"] = s["close"]
                e["low"] = min(e["low"], s.get("low") or s["close"])
                e["high"] = max(e["high"], s.get("high") or s["close"])
            if not ym:
                continue
            keys = sorted(ym)
            for i, k in enumerate(keys):
                prev = ym[keys[i - 1]]["close"] if i > 0 else ym[k]["open"]
                if prev <= 0:
                    continue
                m = int(k[1])
                r = (ym[k]["close"] / prev - 1) * 100
                # 2026-10-28：单月 ±40% 以上基本是复权/停牌/次新毛刺，直接剔除
                # （否则煤炭 5 月 +159%、建材 7 月 +68% 这种会把均值带飞）
                if abs(r) <= 40:
                    ret_by_m[m].append(r)
            # 年内最低价/最高价落在哪个月
            by_year = defaultdict(list)
            for k in keys:
                by_year[k[0]].append(k)
            for y, ks in by_year.items():
                if len(ks) < 10:
                    continue
                lo = min(ks, key=lambda k: ym[k]["low"])
                hi = max(ks, key=lambda k: ym[k]["high"])
                low_by_m[int(lo[1])] += 1
                hi_by_m[int(hi[1])] += 1

        if used == 0:
            continue
        rows = []
        for m in range(1, 13):
            v = ret_by_m.get(m) or []
            if not v:
                continue
            rows.append({"month": m, "n": len(v),
                         "mean": round(sum(v) / len(v), 2),
                         "win": round(sum(1 for x in v if x > 0) * 100.0 / len(v), 1)})
        if not rows:
            continue
        rows = [r for r in rows if r["n"] >= 8]      # 月份样本太少的月不参与排名
        if len(rows) < 6:
            continue
        best = max(rows, key=lambda r: r["mean"])
        worst = min(rows, key=lambda r: r["mean"])
        low_top = sorted(low_by_m.items(), key=lambda x: -x[1])[:3]
        out[sec] = {"n_codes": used, "months": rows,
                    "best_month": best, "worst_month": worst,
                    "low_month_top3": [{"month": m, "cnt": n} for m, n in low_top],
                    "hi_month_top3": [{"month": m, "cnt": n}
                                      for m, n in sorted(hi_by_m.items(), key=lambda x: -x[1])[:3]]}
    return out


def div_freq(pool_codes):
    """分红频率：(代码,年度) 的除权次数分布。"""
    from _dividend_watch import fetch_dividends
    divs = fetch_dividends([full(c) for c in pool_codes])
    dist = defaultdict(int)     # 每年次数 → 出现次数
    two_a_year = []
    per_stock = {}
    for code, recs in divs.items():
        years = defaultdict(int)
        for r in recs:
            d = r.get("date") or ""
            if len(d) >= 4:
                years[d[:4]] += 1
        if not years:
            continue
        counts = [n for n in years.values()]
        for n in counts:
            dist[min(n, 3)] += 1
        if sum(1 for n in counts if n >= 2) >= 2:
            two_a_year.append(code)
        per_stock[code] = {y: n for y, n in sorted(years.items())}
    tot = sum(dist.values()) or 1
    return {
        "n_codes": len(per_stock),
        "dist": {("1次" if k == 1 else "2次" if k == 2 else "≥3次"): v
                 for k, v in sorted(dist.items())},
        "pct_1": round(dist.get(1, 0) * 100.0 / tot, 1),
        "pct_2plus": round((dist.get(2, 0) + dist.get(3, 0)) * 100.0 / tot, 1),
        "multi_year_stocks": two_a_year[:12],
        "sample": dict(list(per_stock.items())[:6]),
    }


def print_report(season, div):
    if season:
        print("\n=== 周期股季节性（近 10 年，月度收益均值/胜率）===")
        print("%-6s %5s %-22s %-22s %s" % ("板块", "票数", "最强月", "最弱月", "年内低点月Top3"))
        print("-" * 96)
        for sec, r in sorted(season.items()):
            b, w = r["best_month"], r["worst_month"]
            low = "/".join("%d月%d次" % (x["month"], x["cnt"]) for x in r["low_month_top3"])
            print("%-6s %5d %2d月 %+6.2f%% 胜%4.1f%%   %2d月 %+6.2f%% 胜%4.1f%%   %s"
                  % (sec, r["n_codes"], b["month"], b["mean"], b["win"],
                     w["month"], w["mean"], w["win"], low or "-"))
    if div:
        print("\n=== 分红频率（近 4 年除权次数）===")
        print("样本 %d 只；每年 1 次占 %.1f%%、≥2 次占 %.1f%%"
              % (div["n_codes"], div["pct_1"], div["pct_2plus"]))
        print("分布:", div["dist"])
        print("多年出现两次的票:", ",".join(div["multi_year_stocks"]) or "无")


def write_doc(season, div):
    L = ["", "## 周期股季节性 + 分红频率（%s）"
         % datetime.now().strftime("%Y-%m-%d %H:%M"), ""]
    if season:
        L += ["### 板块 × 月份（近 10 年月度收益均值 / 年内低点月分布）", "",
              "| 板块 | 票数 | 最强月 | 最弱月 | 年内低点月Top3 |", "|---|---|---|---|---|"]
        for sec, r in sorted(season.items()):
            b, w = r["best_month"], r["worst_month"]
            low = "/".join("%d月×%d" % (x["month"], x["cnt"]) for x in r["low_month_top3"])
            L.append("| %s | %d | %d月 %+.2f%% | %d月 %+.2f%% | %s |"
                     % (sec, r["n_codes"], b["month"], b["mean"], w["month"], w["mean"], low))
        L.append("")
    if div:
        L += ["### 分红频率", "",
              "- 样本 %d 只：每年 **1 次** 占 %.1f%%、**≥2 次**（中报+年报）占 %.1f%%"
              % (div["n_codes"], div["pct_1"], div["pct_2plus"]),
              "- 分布：%s" % json.dumps(div["dist"], ensure_ascii=False),
              "- 多年出现两次的票：%s" % (",".join(div["multi_year_stocks"]) or "无"), ""]
    L.append("> 复现：`python smalltools/_sector_season.py --div --doc`")
    L.append("")
    try:
        with open(DOC, "a", encoding="utf-8") as f:
            f.write("\n".join(L))
        print("\n已追加 → %s" % DOC)
    except OSError as e:
        print("写文档失败: %s" % e)


def main():
    ap = argparse.ArgumentParser(description="周期股季节性 + 分红频率")
    ap.add_argument("--years", type=int, default=10)
    ap.add_argument("--div", action="store_true")
    ap.add_argument("--doc", action="store_true")
    a = ap.parse_args()
    store = load_snaps()
    print("kline_store %d 只" % len(store))
    season = monthly(store, a.years)
    div = None
    if a.div:
        pool = []
        for v in SECTORS.values():
            pool += v.split()
        div = div_freq(pool)
    print_report(season, div)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "season": season, "div": div}, f, ensure_ascii=False, indent=1)
    print("\n结果 → %s" % OUT)
    if a.doc:
        write_doc(season, div)


if __name__ == "__main__":
    main()
