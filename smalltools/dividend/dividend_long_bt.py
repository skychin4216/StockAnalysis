#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""高股息「长久布局」回测：持有 1 年（及 3 月/半年/2 年）能不能盈利（2026-11-07）。

背景：§50 发现高息埋伏 D+1~D+5 的 +3% 命中只有 35.2%（全池基准 52.6%），
用户指出「高股息我们需要做长久布局，至少一年周期」——短窗口用小止盈考核
高息票本来就不公平。本脚本改按**季度/半年/1年/2年**持有期评估。

口径（无未来函数）：
  · 池 = `_dividend_watch.POOL_GROUPS`（约 110 只高息/强周期代表票）
  · 入场信号 = TTM 股息率 ≥5%（用**除权日 ≤ 当日**的历史分红算，无未来函数）
    + pos60 ≤35（低位埋伏）+ 同票 60 交易日冷却
  · 买入 = 信号当日收盘；卖出 = 第 H 个交易日收盘（H = 20/60/120/250/500）
  · 主口径 `price` = kline_store 收盘价收益（该库为前复权/加法复权，**已含分红回补**）
  · 参考上界 `plus_div` = price + 持有期内现金分红/买入价（若价格已复权会重复计，
    故只作上界，不作为结论）
  · 基准 = 同期上证 sh000001 + 同日全池等权（抽样 120 只）
  · 数据卫生：剔除 close≤0、单日 |涨跌|>21%、|持有期收益|>200% 的复权坏点

⚠ 数据限制：kline_store 有 53 只高分红票 2016 年前「加法复权」产生负收盘，
故主窗口取 **2021-01-01 起**；`data/cache/_dividend_cache.json` 仅含近约 1500 天分红
记录，更早的 TTM 股息率会被低估（信号数偏少，不影响已产生信号的收益计算）。

用法：
  python smalltools/dividend/dividend_long_bt.py
  python smalltools/dividend/dividend_long_bt.py --start 2019-01-01 --min-yield 4.0
  python smalltools/dividend/dividend_long_bt.py --sector-mode cyclical   # 只做周期高息
"""
from __future__ import annotations

import argparse
import bisect
import datetime as dt
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict
from statistics import median

ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from pick import pick_grade as G 
from pick import pick_hit_rate as HR 
from kline import kline_store as K 

OUT = os.path.join(ROOT, "data", "stats", "dividend_long_bt.json")
HORIZONS = (20, 60, 120, 250, 500)      # 约 1月 / 3月 / 半年 / 1年 / 2年
H_LABEL = {20: "约1月", 60: "约3月", 120: "约半年", 250: "★1年", 500: "约2年"}


def build_div(px, cache_path):
    """{6位裸码: [(除权日, 每股分红)]}，按日期排序。"""
    try:
        data = (json.load(open(cache_path, encoding="utf-8")) or {}).get("data") or {}
    except Exception:
        return {}
    out = {}
    for bare, recs in data.items():
        rows = sorted((str(x.get("date") or "")[:10], float(x.get("dps") or 0))
                      for x in (recs or []) if x.get("date"))
        if rows:
            out[str(bare)[-6:]] = (rows, [r[0] for r in rows])
    return out


def fwd(px, code, date, h):
    """→ (毛涨幅%, 实际入场日, 实际出场日, 区间最低/买入%)，数据不足返回 None。"""
    e = px.get(code)
    if not e:
        return None
    rows, dates = e
    i = bisect.bisect_right(dates, date) - 1
    if i < 0 or i + h >= len(rows):
        return None
    c0, c1 = rows[i][4], rows[i + h][4]
    if c0 <= 0 or c1 <= 0:
        return None
    r = (c1 / c0 - 1) * 100
    if abs(r) > 200:
        return None
    lows = [x[3] for x in rows[i + 1:i + h + 1] if x[3] > 0]
    mdd = (min(lows) / c0 - 1) * 100 if lows else 0.0
    return r, dates[i], dates[i + h], mdd


def div_cash(divs, bare, d0, d1, c0):
    """持有期内的现金分红 / 买入价 ×100（参考上界）。"""
    e = divs.get(bare)
    if not e or c0 <= 0:
        return 0.0
    rows, ds = e
    lo = bisect.bisect_right(ds, d0)
    hi = bisect.bisect_right(ds, d1)
    return sum(x[1] for x in rows[lo:hi]) / c0 * 100


def summarize(rows, key):
    """按档汇总一组记录。"""
    vals = [r[key] for r in rows if r.get(key) is not None]
    if not vals:
        return {"n": 0}
    n = len(vals)
    gains = [v for v in vals if v > 0]
    losses = [v for v in vals if v <= 0]
    return {
        "n": n,
        "mean": round(sum(vals) / n, 2),
        "median": round(median(vals), 2),
        "profit%": round(len(gains) * 100.0 / n, 1),
        "ge_5%": round(sum(1 for v in vals if v >= 5) * 100.0 / n, 1),
        "ge_10%": round(sum(1 for v in vals if v >= 10) * 100.0 / n, 1),
        "ge_20%": round(sum(1 for v in vals if v >= 20) * 100.0 / n, 1),
        "pl": (round((sum(gains) / len(gains)) / abs(sum(losses) / len(losses)), 2)
               if gains and losses and abs(sum(losses)) > 1e-9 else None),
        "mean_mdd%": round(sum(r.get("mdd", 0) for r in rows
                               if r.get(key) is not None) / n, 2),
        "mean_bench%": round(sum(r.get("bench", 0) for r in rows
                                 if r.get(key) is not None) / n, 2),
        "mean_universe%": round(sum(r.get("univ", 0) for r in rows
                                    if r.get(key) is not None) / n, 2),
        "grade": G.grade_dist(vals),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--end", default=dt.date.today().isoformat())
    ap.add_argument("--min-yield", type=float, default=5.0)
    ap.add_argument("--max-pos", type=float, default=35.0)
    ap.add_argument("--cooldown", type=int, default=60)
    ap.add_argument("--sector-mode", default="all",
                    choices=["all", "cyclical", "noncyclical", "defensive"],
                    help="行业分组：cyclical=煤炭/石油/钢铁/有色/化工资源/建材；"
                         "defensive=银行/电力/高速/港口/铁路/水务燃气/通信运营")
    ap.add_argument("--min-div-years", type=int, default=0,
                    help="分红连续性下限（信号日前有分红的年份数），0=不过滤；"
                         "作为『基本面不恶化/不ST』的离线代理")
    ap.add_argument("--exclude-sectors", default="",
                    help="逗号分隔的行业名，从分组结果中再剔除（如 建材,白酒）")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()

    print("⏳ 载入 kline_store …", flush=True)
    store = K.load_store()
    px = HR.build_px(store)
    print("   池 %d 只" % len(px), flush=True)

    divs = build_div(px, os.path.join(ROOT, "data", "cache", "_dividend_cache.json"))
    signals = HR.signals_dividend(px, a.start, a.end, min_yield=a.min_yield,
                                  max_pos=a.max_pos, cooldown=a.cooldown)
    print("   高息埋伏信号 %d 条（%s ~ %s）" %
          (len(signals), a.start, a.end), flush=True)

    # 全池等权基准：固定抽样，避免每个信号扫 725 只
    universe = sorted(c for c in px if not c.startswith(("sh000", "sz399", "sh880")))[::6][:120]
    from dividend import dividend_watch as DW 
    sector_of = {}
    for sec, names in DW.POOL_GROUPS.items():
        for bare in str(names).split():
            sector_of[bare[-6:]] = sec

    # 2026-11-29：长线口径「高息 + 周期性」分组 A/B。 Cyclical 与 _review_nodes
    # 的 CYCLICAL_INDUSTRIES 对齐，按本项目高息池的行业粒度归并。
    CYC_SECTORS = {"煤炭", "石油", "钢铁", "有色", "化工资源", "建材"}
    DEF_SECTORS = {"银行", "电力", "高速", "港口", "铁路", "水务燃气", "通信运营"}
    if a.sector_mode == "cyclical":
        keep = CYC_SECTORS
    elif a.sector_mode == "defensive":
        keep = DEF_SECTORS
    elif a.sector_mode == "noncyclical":
        keep = set(DW.POOL_GROUPS) - CYC_SECTORS
    else:
        keep = None
    if keep is not None:
        before = len(signals)
        signals = [s for s in signals
                   if sector_of.get(str(s.get("code") or "")[-6:], "其它") in keep]
        print("   行业分组 %s：信号 %d -> %d" % (a.sector_mode, before, len(signals)),
              flush=True)
    excl = {x.strip() for x in a.exclude_sectors.split(",") if x.strip()}
    if excl:
        before = len(signals)
        signals = [s for s in signals
                   if sector_of.get(str(s.get("code") or "")[-6:], "其它") not in excl]
        print("   剔除行业 %s：信号 %d -> %d"
              % ("/".join(sorted(excl)), before, len(signals)), flush=True)
    if a.min_div_years > 0:
        before = len(signals)
        def _years(sig):
            bare = str(sig.get("code") or "")[-6:]
            e = divs.get(bare)
            if not e:
                return 0
            rows, _ds = e
            return len({d[:4] for d, _v in rows if d <= sig["date"]})
        signals = [s for s in signals if _years(s) >= a.min_div_years]
        print("   分红连续性 >=%d 年：信号 %d -> %d"
              % (a.min_div_years, before, len(signals)), flush=True)

    recs = []
    for it in signals:
        date, code = it["date"], it["code"]
        bare = code[-6:]
        e = px.get(code)
        if not e:
            continue
        rows, dates = e
        i = bisect.bisect_right(dates, date) - 1
        if i < 0:
            continue
        c0 = rows[i][4]
        rec = {"date": date, "code": bare, "sector": sector_of.get(bare, "其它"),
               "year": date[:4]}
        for h in HORIZONS:
            f = fwd(px, code, date, h)
            if not f:
                continue
            r, d0, d1, mdd = f
            b = fwd(px, "sh000001", date, h)
            uv = [fwd(px, c, date, h) for c in universe]
            uv = [x[0] for x in uv if x]
            rec["h%d" % h] = {
                "r": r, "mdd": mdd,
                "plus_div": r + div_cash(divs, bare, d0, d1, c0),
                "bench": b[0] if b else 0.0,
                "univ": (sum(uv) / len(uv)) if uv else 0.0,
                "excess": r - (b[0] if b else 0.0),
            }
        if any("h%d" % h in rec for h in HORIZONS):
            recs.append(rec)

    # 汇总：按持有期 / 年份 / 行业 / 分档
    by_h = {}
    for h in HORIZONS:
        sub = []
        for r in recs:
            d = r.get("h%d" % h)
            if not d:
                continue
            sub.append({"date": r["date"], "sector": r["sector"], "year": r["year"],
                        "r": d["r"], "plus_div": d["plus_div"], "excess": d["excess"],
                        "mdd": d["mdd"], "bench": d["bench"], "univ": d["univ"]})
        if not sub:
            continue
        s = summarize(sub, "r")
        s["label"] = H_LABEL[h]
        s["plus_div"] = summarize(sub, "plus_div")
        s["excess"] = summarize(sub, "excess")
        s["by_year"] = {y: summarize([x for x in sub if x["year"] == y], "r")
                        for y in sorted({x["year"] for x in sub})}
        s["by_sector"] = {k: summarize([x for x in sub if x["sector"] == k], "r")
                          for k in sorted({x["sector"] for x in sub})
                          if sum(1 for x in sub if x["sector"] == k) >= 3}
        by_h["H%d" % h] = s

    main_h = by_h.get("H250", {})
    concl = []
    concl.append(
        "万1免五保本 = 卖出价/买入价 ≈ %.6f 倍（+%0.3f%%），实盘取整 1.001 倍（+0.1%%）；"
        "四档 = 亏损<0.1%% / 合格 0.1~1%% / 良好 1~3%% / 优秀≥3%%。"
        % (G.BREAKEVEN_RATIO_EXACT, G.BREAKEVEN_PCT_EXACT))
    if main_h.get("n"):
        concl.append(
            "持有 1 年（250 交易日）高息埋伏 n=%d：价格收益均值 %+.2f%%、中位 %+.2f%%、"
            "盈利概率 %.1f%%、≥5%% 占比 %.1f%%、≥10%% 占比 %.1f%%、盈亏比 %s；"
            "同期上证均值 %+.2f%%、全池等权 %+.2f%%，超额 %+.2f%%（见 excess.mean）。"
            % (main_h["n"], main_h["mean"], main_h["median"], main_h["profit%"],
               main_h["ge_5%"], main_h["ge_10%"], main_h["pl"],
               main_h["mean_bench%"], main_h["mean_universe%"],
               main_h["excess"]["mean"]))
        concl.append(
            "按用户四档（1 年持有）：优秀 %.1f%% / 良好 %.1f%% / 合格 %.1f%% / 亏损 %.1f%%；"
            "扣成本后均值 %+.2f%%。"
            % (main_h["grade"]["pct"]["优秀"], main_h["grade"]["pct"]["良好"],
               main_h["grade"]["pct"]["合格"], main_h["grade"]["pct"]["亏损"],
               main_h["grade"]["mean_net"]))
    concl.append(
        "结论方向：高股息的价值在「长期持有 + 分红」而非 5 日内小止盈；"
        "若 1 年盈利概率与超额为正，应把高息段从短线命中率考核中移出，"
        "改按「年度盈利概率 / 相对上证超额」单独考核。")

    out = {
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "高股息长久布局回测（1年为主）",
        "cmd": "python smalltools/dividend/dividend_long_bt.py --start %s --end %s --min-yield %s --sector-mode %s --min-div-years %d --exclude-sectors %s"
               % (a.start, a.end, a.min_yield, a.sector_mode, a.min_div_years,
                  a.exclude_sectors),
        "window": {"start": a.start, "end": a.end},
        "n": len(recs), "n_signals": len(signals),
        "horizons": {str(h): H_LABEL[h] for h in HORIZONS},
        "caliber": {
            "entry": "TTM股息率>=%.1f%% + pos60<=%.0f + 同票%d日冷却 + 行业分组=%s + 分红年份>=%d，信号当日收盘买入"
                     % (a.min_yield, a.max_pos, a.cooldown, a.sector_mode, a.min_div_years),
            "exit": "第 H 个交易日收盘卖出（H=20/60/120/250/500）",
            "price": "kline_store 前复权（加法复权）收盘价收益，已含分红回补",
            "plus_div": "price + 持有期现金分红/买入价，仅作上界（可能重复计分红）",
            "benchmark": "同期 sh000001 + 全池等权抽样120只",
            "hygiene": "剔除 close<=0、单日|涨跌|>21%、|持有期收益|>200% 坏点",
        },
        "grade_source": {
            "module": "smalltools/pick/pick_grade.py",
            "fee": G.fee_breakdown(),
            "breakeven_ratio_exact": round(G.BREAKEVEN_RATIO_EXACT, 7),
            "breakeven_ratio_used": G.BREAKEVEN_RATIO,
            "grades": [{"name": n, "lo": None if lo == float("-inf") else lo,
                        "hi": None if hi == float("inf") else hi} for n, lo, hi in G.GRADES],
        },
        "by_horizon": by_h,
        "rows": recs[:400],
        "conclusion": concl,
        "caveat": [
            "kline_store 是前复权/加法复权，53 只高分红票 2016 年前有负收盘，主窗口取 2021 起。",
            "分红缓存 data/cache/_dividend_cache.json 仅近约 1500 天，更早 TTM 股息率偏低会少出信号。",
            "信号与推送实盘不同（离线重放、60日冷却），不能直接当实盘净值。",
            "1 年样本存在重叠窗口（相邻信号共享行情段），显著性有限，需看分年一致性。",
        ],
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print("\n%-10s %6s %9s %9s %9s %9s %9s %9s" %
          ("持有", "n", "均值%", "中位%", "盈利%", "≥5%", "≥10%", "盈亏比"), flush=True)
    print("-" * 82, flush=True)
    for h in HORIZONS:
        s = by_h.get("H%d" % h)
        if not s or not s.get("n"):
            continue
        print("%-10s %6d %+9.2f %+9.2f %9.1f %9.1f %9.1f %9s"
              % (s["label"], s["n"], s["mean"], s["median"], s["profit%"],
                 s["ge_5%"], s["ge_10%"], s["pl"]), flush=True)
    print("-" * 82, flush=True)
    if main_h.get("n"):
        print("★1年 vs 上证 %+.2f%% / 全池 %+.2f%% / 超额 %+.2f%%"
              % (main_h["mean_bench%"], main_h["mean_universe%"],
                 main_h["excess"]["mean"]), flush=True)
        print("★1年四档", main_h["grade"]["pct"], flush=True)
    for c in concl:
        print("  -", c, flush=True)
    print("→ %s" % a.out, flush=True)


if __name__ == "__main__":
    main()
