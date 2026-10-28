# -*- coding: utf-8 -*-
"""低位埋伏识别：首根放量大阳线 + 板块共振 → 后续上涨概率（2026-10-25 新增）

回答问题（用户 2026-10-25）：
    「热门行情（行业/概念/指数/龙头）+ K线趋势轮动/趋势图/热力图 结合起来，
      能不能分辨出低位埋伏准备启动的主力？某只股票/板块突然一根大阳线、
      业绩好/有题材/有政策，后期继续上升的概率是多少？」

## 口径（无未来函数）
- 数据：`data/kline_store.json`（714 只日线）+ `data/board_index.json`（industry 概念映射）
  + `data/_etf_kline.json`（ETF 日线，作板块代理）
- 个股事件 = 当日 `close/prev_close-1 >= 7%` 的阳线（`close>open`、`high>low`，剔除一字板），
  再按 量比 `vol/MA5(vol)` 分 放量(>=1.8) / 缩量
- 位置 `pos60 = close/max(high[-60:]) - 1`：低位 <=-15% / 中位 (-15%,-5%] / 高位 >-5%
- **板块共振** = 事件当日该股所属 industry 内，涨幅 >=5% 的成分股占比 >=25%
- 板块位置 = 用行业等权指数（成分股日均涨幅累乘）算 `ipos60`，<=-10% 记为「板块也在低位」
- 大盘状态 = `_full_cycle_backtest.market_state`（BULLISH/OSCILLATION/BEARISH，CRASH 归 BEARISH）
- 前向：`f1/f3/f5/f10/f20` = 未来 N 个交易日收盘收益%；`max10` = 未来 10 日最高价相对当日收盘
- **业绩/题材/政策维度不可回溯**：全库没有历史基本面序列（只有当日快照 PE/PB/净利增速），
  所以本脚本只给「技术 + 板块」维度概率，业绩只能做**事后过滤**（见文档结论）。

## 用法
    python smalltools/_big_yang_low_pos.py            # 跑全样本（2015 起），落 data/_big_yang_low_pos.json
    python smalltools/_big_yang_low_pos.py --start 2019-01-01
    python smalltools/_big_yang_low_pos.py --etf      # 追加 ETF(板块代理) 层统计
"""
import argparse
import io
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

OUT_JSON = os.path.join(ROOT, "data", "_big_yang_low_pos.json")
BOARD_JSON = os.path.join(ROOT, "data", "board_index.json")
ETF_KL = os.path.join(ROOT, "data", "_etf_kline.json")

BIG_YANG = 0.07        # 大阳线阈值（个股）
BIG_YANG_ETF = 0.04    # 大阳线阈值（ETF，波动更小）
VOL_BIG = 1.8          # 放量倍数
RESO_PCT = 0.25        # 板块内 >=5% 成分占比阈值


# ─────────────────────────── 基础 ───────────────────────────
def pct_list(snaps):
    out = [0.0]
    for a, b in zip(snaps[:-1], snaps[1:]):
        out.append((b["close"] / a["close"] - 1) * 100 if a["close"] else 0.0)
    return out


def market_states(cache, all_dates, date_to_idx):
    """每个交易日的大盘三态（CRASH 归 BEARISH）。"""
    from _full_cycle_backtest import market_state
    idx = {s: cache.get(s, {}).get("snaps", []) for s in
           ("sh000001", "sz399001", "sz399006", "sh000688")}
    idx = {k: v for k, v in idx.items() if v}
    out = {}
    for d in all_dates:
        try:
            st = market_state(idx, d, all_dates, date_to_idx)
        except Exception:
            st = "OSCILLATION"
        out[d] = "BEARISH" if st in ("CRASH", "CRSH") else st
    return out


def industry_index(cache, mapping):
    """行业等权指数：{industry: {date: 累计涨幅}} + 每日 >=5% 成分占比。"""
    idx = {}                                     # ind -> date -> cum ret(%)
    reso = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))   # (ind,date)->[sum_pct,cnt]
    hot = defaultdict(lambda: defaultdict(lambda: [0, 0]))      # (ind,date)->[ge5,cnt]
    for ind, codes in mapping.items():
        per_date_sum = defaultdict(float)
        per_date_cnt = defaultdict(int)
        per_date_ge5 = defaultdict(int)
        for code in codes:
            ent = cache.get(code)
            if not ent:
                continue
            snaps = ent.get("snaps") or []
            prev = None
            for s in snaps:
                if prev is not None and prev > 0:
                    p = (s["close"] / prev - 1) * 100
                    per_date_sum[s["date"]] += p
                    per_date_cnt[s["date"]] += 1
                    if p >= 5.0:
                        per_date_ge5[s["date"]] += 1
                prev = s["close"]
        dates = sorted(per_date_cnt.keys())
        if not dates:
            continue
        cum, series = 0.0, {}
        for d in dates:
            n = per_date_cnt[d]
            if n >= 3:
                avg = per_date_sum[d] / n
                cum += avg
                series[d] = cum
                reso[ind][d] = [per_date_sum[d], n]
                hot[ind][d] = [per_date_ge5[d], n]
        idx[ind] = series
    return idx, hot


def pos_of(series, dates, i, win):
    """序列第 i 点相对前 win 个点的位置（距高点回撤 %，负值）。"""
    j = max(0, i - win + 1)
    hi = max(series[j:i + 1]) if series else 0.0
    if hi <= 0:
        return None
    return (series[i] / hi - 1) * 100


def fwd_of(snaps, i, horizons, maxwin=10):
    close = snaps[i]["close"]
    out = {}
    n = len(snaps)
    for h in horizons:
        j = i + h
        out["f%d" % h] = round((snaps[j]["close"] / close - 1) * 100, 2) if j < n else None
    hs = [s["high"] for s in snaps[i + 1:i + 1 + maxwin]]
    out["max10"] = round((max(hs) / close - 1) * 100, 2) if hs else None
    return out


# ─────────────────────────── 聚合 ───────────────────────────
def agg(rows, keyf=None):
    """rows: [{f1..f20,max10}] → 指标字典。"""
    if not rows:
        return dict(n=0)

    def m(k):
        v = [r[k] for r in rows if r.get(k) is not None]
        return sum(v) / len(v) if v else None

    def win(k):
        v = [r[k] for r in rows if r.get(k) is not None]
        return (sum(1 for x in v if x > 0) / len(v) * 100) if v else None

    def big(k, thr):
        v = [r[k] for r in rows if r.get(k) is not None]
        return (sum(1 for x in v if x >= thr) / len(v) * 100) if v else None

    f5 = [r["f5"] for r in rows if r.get("f5") is not None]
    gains = sum(x for x in f5 if x > 0)
    losses = abs(sum(x for x in f5 if x <= 0))
    return dict(
        n=len(rows),
        win1=win("f1"), win3=win("f3"), win5=win("f5"), win10=win("f10"), win20=win("f20"),
        m1=m("f1"), m3=m("f3"), m5=m("f5"), m10=m("f10"), m20=m("f20"),
        p5=big("max10", 5.0), p10=big("max10", 10.0),
        mmax=m("max10"),
        pf5=(round(gains / losses, 2) if losses > 0 else None),
    )


def _f(x, pat="%.1f%%"):
    return "—" if x is None else pat % x


def show(title, d):
    if not d or not d.get("n"):
        print("  %-30s 无样本" % title)
        return
    print("  %-30s n=%-6d 涨率 f1 %5s f5 %5s f10 %5s | 均 f5 %6s f10 %6s "
          "| 10日内≥5%% %5s | 盈亏比 %s"
          % (title, d["n"],
             _f(d.get("win1")), _f(d.get("win5")), _f(d.get("win10")),
             _f(d.get("m5"), "%+.2f%%"), _f(d.get("m10"), "%+.2f%%"),
             _f(d.get("p5")),
             ("∞" if d.get("pf5") is None else "%.2f" % d["pf5"])))


# ─────────────────────────── 主流程 ───────────────────────────
def scan_stocks(cache, start, st_map, ind_of, ind_idx, ind_hot, dates_all_to_i):
    from _full_cycle_backtest import limit_pct
    rows = []
    for code, ent in cache.items():
        if code.startswith("sh000") or code.startswith("sz399"):
            continue
        snaps = ent.get("snaps") or []
        if len(snaps) < 130:
            continue
        name = ent.get("name") or code
        lim = limit_pct(code, name)
        pc = pct_list(snaps)
        vols = [s.get("volume") or 0 for s in snaps]
        highs = [s["high"] for s in snaps]
        for i in range(60, len(snaps) - 1):
            d = snaps[i]["date"]
            if d < start:
                continue
            if pc[i] < BIG_YANG * 100:
                continue
            s = snaps[i]
            if not (s["close"] > s["open"] and s["high"] > s["low"]):
                continue
            prev_close = snaps[i - 1]["close"]
            ma5 = sum(vols[max(0, i - 5):i]) / max(1, len(vols[max(0, i - 5):i]))
            vr = (vols[i] / ma5) if ma5 > 0 else 0.0
            hi60 = max(highs[max(0, i - 59):i + 1])
            pos60 = (s["close"] / hi60 - 1) * 100 if hi60 > 0 else 0.0
            ind = (ind_of.get(code) or [None])[0]
            reso = None
            ipos = None
            if ind:
                h = ind_hot.get(ind, {}).get(d)
                if h and h[1] >= 3:
                    reso = h[0] / h[1]
                series = ind_idx.get(ind) or {}
                dts = sorted(series.keys())
                if d in series:
                    k = dts.index(d)
                    ipos = pos_of([series[x] for x in dts], dts, k, 60)
            f = fwd_of(snaps, i, (1, 3, 5, 10, 20))
            if f.get("f5") is None:
                continue
            prev_up = pc[i - 1] >= lim - 0.6
            rows.append(dict(
                code=code, name=name, date=d, pct=pc[i], vr=vr, pos60=pos60,
                ind=ind, reso=reso, ipos=ipos, mkt=st_map.get(d, "OSCILLATION"),
                limit=(pc[i] >= lim - 0.6), first_board=(pc[i] >= lim - 0.6 and not prev_up),
                **f))
    return rows


def scan_etf(etf_cache, start, st_map):
    rows = []
    for code, ent in etf_cache.items():
        snaps = ent.get("snaps") or []
        if len(snaps) < 130:
            continue
        pc = pct_list(snaps)
        vols = [s.get("volume") or 0 for s in snaps]
        highs = [s["high"] for s in snaps]
        for i in range(60, len(snaps) - 1):
            d = snaps[i]["date"]
            if d < start or pc[i] < BIG_YANG_ETF * 100:
                continue
            s = snaps[i]
            if not (s["close"] > s["open"]):
                continue
            ma5 = sum(vols[max(0, i - 5):i]) / max(1, len(vols[max(0, i - 5):i]))
            vr = (vols[i] / ma5) if ma5 > 0 else 0.0
            hi60 = max(highs[max(0, i - 59):i + 1])
            hi250 = max(highs[max(0, i - 249):i + 1])
            f = fwd_of(snaps, i, (1, 3, 5, 10, 20), maxwin=20)
            if f.get("f10") is None:
                continue
            rows.append(dict(code=code, date=d, pct=pc[i], vr=vr,
                             pos60=(s["close"] / hi60 - 1) * 100 if hi60 > 0 else 0.0,
                             dd250=(s["close"] / hi250 - 1) * 100 if hi250 > 0 else 0.0,
                             mkt=st_map.get(d, "OSCILLATION"), **f))
    return rows


def scan_today(cache, asof, min_pct=7.0, max_pos=-15.0, max_vr=1.8):
    """当日扫描（2026-10-26 新增）：挑出「低位 + 温和量 + 非涨停大阳线」。

    这是 13.2 节里胜率最高的一档（深跌+缩量+非涨停 60.6%、盈亏比 1.79），
    把统计结论直接变成可执行的候选清单。
    """
    from _full_cycle_backtest import limit_pct
    rows = []
    for code, ent in cache.items():
        if code.startswith("sh000") or code.startswith("sz399"):
            continue
        snaps = [s for s in (ent.get("snaps") or []) if s["date"] <= asof]
        if len(snaps) < 61 or snaps[-1]["date"] != asof:
            continue
        s = snaps[-1]
        pc = pct_list(snaps)
        p = pc[-1]
        if p < min_pct:
            continue
        if not (s["close"] > s["open"] and s["high"] > s["low"]):
            continue
        vols = [x.get("volume") or 0 for x in snaps]
        ma5 = sum(vols[-6:-1]) / 5 if len(vols) >= 6 else 0
        vr = (vols[-1] / ma5) if ma5 else 0.0
        if max_vr and vr >= max_vr:
            continue
        hi60 = max(x["high"] for x in snaps[-60:])
        hi250 = max(x["high"] for x in snaps[-250:])
        pos60 = (s["close"] / hi60 - 1) * 100 if hi60 else 0.0
        if max_pos is not None and pos60 > max_pos:
            continue
        nm = ent.get("name") or code
        lim = limit_pct(code, nm)
        rows.append(dict(
            code=code, name=nm, pct=round(p, 2), vr=round(vr, 2),
            pos60=round(pos60, 2),
            dd250=round((s["close"] / hi250 - 1) * 100, 2) if hi250 else None,
            limit=bool(p >= lim - 0.6), close=s["close"],
            amp=round((s["high"] - s["low"]) / s["close"] * 100, 2),
        ))
    rows.sort(key=lambda r: (r["pos60"]))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--etf", action="store_true", help="追加 ETF(板块代理) 层")
    ap.add_argument("--scan", action="store_true", help="当日扫描：低位+温和量+非涨停大阳线")
    ap.add_argument("--asof", default=None, help="扫描锚点（默认=最新交易日）")
    ap.add_argument("--min-pct", type=float, default=7.0)
    ap.add_argument("--max-pos", type=float, default=-15.0, help="pos60 上限（越低越严格）")
    ap.add_argument("--max-vr", type=float, default=1.8, help="量比上限（温和量）")
    args = ap.parse_args()

    if args.scan:
        from _kline_store import load_store
        cache = load_store()
        all_dates = sorted({s["date"] for e in cache.values() for s in e.get("snaps", [])})
        asof = args.asof or all_dates[-1]
        rows = scan_today(cache, asof, args.min_pct, args.max_pos, args.max_vr)
        print("低位+温和量大阳线扫描 @ %s（涨≥%.0f%%、量比<%.1f、pos60≤%.0f%%）→ %d 只"
              % (asof, args.min_pct, args.max_vr, args.max_pos, len(rows)))
        print("%-10s %-8s %7s %6s %8s %8s %6s" % ("代码", "名称", "涨幅", "量比", "距60高",
                                                 "距250高", "振幅"))
        for r in rows:
            print("%-10s %-8s %6.2f%% %6.2f %7.1f%% %7.1f%% %5.2f%%"
                  % (r["code"], r["name"], r["pct"], r["vr"], r["pos60"],
                     r["dd250"] or 0, r["amp"]))
        print("\n参考胜率（历史 47144 事件）：深跌(≤-30%)+缩量+非涨停 f5 涨率 60.6%/盈亏比 1.79；"
              "低位(≤-15%)+缩量+非涨停 57.8%。放量(量比≥1.8)反而掉到 49%。")
        out = os.path.join(ROOT, "data", "_big_yang_scan.json")
        with io.open(out, "w", encoding="utf-8") as f:
            json.dump({"asof": asof, "params": vars(args), "rows": rows},
                      f, ensure_ascii=False, indent=1)
        print("已写 %s" % out)
        return

    from _kline_store import load_store
    cache = load_store()
    all_dates = sorted({s["date"] for e in cache.values() for s in e.get("snaps", [])})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    print("池 %d 只 | 交易日 %s~%s" % (len(cache), all_dates[0], all_dates[-1]), flush=True)

    st_map = market_states(cache, all_dates, date_to_idx)
    board = json.load(io.open(BOARD_JSON, encoding="utf-8"))
    mapping = board.get("industry") or {}
    ind_of = {}
    for ind, codes in mapping.items():
        for c in codes:
            ind_of.setdefault(c, []).append(ind)
    print("行业映射 %d 个（覆盖 %d 只）" % (len(mapping), len(ind_of)), flush=True)
    ind_idx, ind_hot = industry_index(cache, mapping)
    print("行业等权指数 %d 个" % len(ind_idx), flush=True)

    rows = scan_stocks(cache, args.start, st_map, ind_of, ind_idx, ind_hot, date_to_idx)
    print("\n个股大阳线事件 %d 个（>=7%% 阳线，%s 起）" % (len(rows), args.start), flush=True)

    def bucket(f):
        return [r for r in rows if f(r)]

    pos_l = lambda r: r["pos60"] <= -15
    pos_m = lambda r: -15 < r["pos60"] <= -5
    pos_h = lambda r: r["pos60"] > -5
    volb = lambda r: r["vr"] >= VOL_BIG
    reso = lambda r: (r["reso"] or 0) >= RESO_PCT
    ilow = lambda r: r["ipos"] is not None and r["ipos"] <= -10

    print("\n" + "=" * 112)
    print("① 位置 × 量能（全部大阳线）")
    print("=" * 112)
    show("低位 + 放量", agg(bucket(lambda r: pos_l(r) and volb(r))))
    show("低位 + 缩量", agg(bucket(lambda r: pos_l(r) and not volb(r))))
    show("中位 + 放量", agg(bucket(lambda r: pos_m(r) and volb(r))))
    show("高位 + 放量", agg(bucket(lambda r: pos_h(r) and volb(r))))
    show("高位 + 缩量", agg(bucket(lambda r: pos_h(r) and not volb(r))))
    show("全部大阳线(基准)", agg(rows))

    print("\n" + "=" * 112)
    print("② 低位 + 放量 再叠加 板块共振 / 板块低位 / 个股首板")
    print("=" * 112)
    base = lambda r: pos_l(r) and volb(r)
    show("低位+放量+板块共振(≥25%)", agg(bucket(lambda r: base(r) and reso(r))))
    show("低位+放量+板块不共振", agg(bucket(lambda r: base(r) and not reso(r))))
    show("低位+放量+板块也在低位", agg(bucket(lambda r: base(r) and ilow(r))))
    show("低位+放量+板块非低位", agg(bucket(lambda r: base(r) and not ilow(r))))
    show("低位+放量+共振+板块低位", agg(bucket(lambda r: base(r) and reso(r) and ilow(r))))
    show("低位+放量+首板", agg(bucket(lambda r: base(r) and r["first_board"])))
    show("低位+放量+非涨停大阳", agg(bucket(lambda r: base(r) and not r["limit"])))

    print("\n" + "=" * 112)
    print("②-b ★核心：低位大阳线按「量比」分档（量比 = 当日量 / 前5日均量）")
    print("=" * 112)
    vol_bands = [(0.0, 1.0), (1.0, 1.8), (1.8, 3.0), (3.0, 6.0), (6.0, 999.0)]
    for lo, hi in vol_bands:
        show("低位 量比 %.1f~%.1f" % (lo, min(hi, 9.9)),
             agg(bucket(lambda r, lo=lo, hi=hi: pos_l(r) and lo <= r["vr"] < hi)))

    print("\n" + "=" * 112)
    print("②-c 低位 × 量能 × 涨停/非涨停（缩量涨停=锁筹，放量涨停=分歧）")
    print("=" * 112)
    show("低位+缩量+涨停", agg(bucket(lambda r: pos_l(r) and not volb(r) and r["limit"])))
    show("低位+缩量+非涨停", agg(bucket(lambda r: pos_l(r) and not volb(r) and not r["limit"])))
    show("低位+放量+涨停(首板)", agg(bucket(lambda r: pos_l(r) and volb(r) and r["first_board"])))
    show("低位+放量+涨停(连板)", agg(bucket(lambda r: pos_l(r) and volb(r) and r["limit"]
                                            and not r["first_board"])))
    show("低位+放量+非涨停", agg(bucket(lambda r: pos_l(r) and volb(r) and not r["limit"])))

    print("\n" + "=" * 112)
    print("②-d 深跌档（pos60<=-30%）—— 越深越强？")
    print("=" * 112)
    deep = lambda r: r["pos60"] <= -30
    show("深跌+缩量+涨停", agg(bucket(lambda r: deep(r) and not volb(r) and r["limit"])))
    show("深跌+缩量+非涨停", agg(bucket(lambda r: deep(r) and not volb(r) and not r["limit"])))
    show("深跌+放量+涨停", agg(bucket(lambda r: deep(r) and volb(r) and r["limit"])))
    show("深跌+放量+非涨停", agg(bucket(lambda r: deep(r) and volb(r) and not r["limit"])))

    print("\n" + "=" * 112)
    print("③ 大盘状态分层（低位+放量+板块共振）")
    print("=" * 112)
    for st in ("BULLISH", "OSCILLATION", "BEARISH"):
        show("共振组合 · 大盘%s" % st,
             agg(bucket(lambda r, st=st: base(r) and reso(r) and r["mkt"] == st)))

    print("\n" + "=" * 112)
    print("④ 反例：高位追高 / 缩量大阳")
    print("=" * 112)
    show("高位+放量+板块共振", agg(bucket(lambda r: pos_h(r) and volb(r) and reso(r))))
    show("缩量大阳(任意位置)", agg(bucket(lambda r: not volb(r))))

    out = dict(meta=dict(start=args.start, events=len(rows), pool=len(cache),
                         big_yang=BIG_YANG, vol_big=VOL_BIG, reso_pct=RESO_PCT,
                         note="业绩/题材/政策维度不可回溯（无历史基本面序列）"),
               groups=dict(
                   low_vol=agg(bucket(lambda r: pos_l(r) and volb(r))),
                   low_novol=agg(bucket(lambda r: pos_l(r) and not volb(r))),
                   mid_vol=agg(bucket(lambda r: pos_m(r) and volb(r))),
                   high_vol=agg(bucket(lambda r: pos_h(r) and volb(r))),
                   high_novol=agg(bucket(lambda r: pos_h(r) and not volb(r))),
                   all=agg(rows),
                   low_vol_reso=agg(bucket(lambda r: base(r) and reso(r))),
                   low_vol_noreso=agg(bucket(lambda r: base(r) and not reso(r))),
                   low_vol_indlow=agg(bucket(lambda r: base(r) and ilow(r))),
                   low_vol_reso_indlow=agg(bucket(lambda r: base(r) and reso(r) and ilow(r))),
                   low_vol_first_board=agg(bucket(lambda r: base(r) and r["first_board"])),
                   high_vol_reso=agg(bucket(lambda r: pos_h(r) and volb(r) and reso(r))),
                   low_vol_band_lt1=agg(bucket(lambda r: pos_l(r) and r["vr"] < 1.0)),
                   low_vol_band_1_18=agg(bucket(lambda r: pos_l(r) and 1.0 <= r["vr"] < 1.8)),
                   low_vol_band_18_3=agg(bucket(lambda r: pos_l(r) and 1.8 <= r["vr"] < 3.0)),
                   low_vol_band_3_6=agg(bucket(lambda r: pos_l(r) and 3.0 <= r["vr"] < 6.0)),
                   low_vol_band_gt6=agg(bucket(lambda r: pos_l(r) and r["vr"] >= 6.0)),
                   low_shrink_limit=agg(bucket(lambda r: pos_l(r) and not volb(r) and r["limit"])),
                   low_shrink_nonlimit=agg(bucket(lambda r: pos_l(r) and not volb(r)
                                                  and not r["limit"])),
                   deep_shrink_limit=agg(bucket(lambda r: r["pos60"] <= -30 and not volb(r)
                                                and r["limit"])),
                   deep_shrink_nonlimit=agg(bucket(lambda r: r["pos60"] <= -30 and not volb(r)
                                                   and not r["limit"])),
                   deep_expand_limit=agg(bucket(lambda r: r["pos60"] <= -30 and volb(r)
                                                and r["limit"])),
                   deep_expand_nonlimit=agg(bucket(lambda r: r["pos60"] <= -30 and volb(r)
                                                   and not r["limit"])),
               ))
    # 逐事件落盘（供二次分析/换维度）
    out["events"] = [
        {k: r[k] for k in ("code", "name", "date", "pct", "vr", "pos60", "ind", "reso",
                           "ipos", "mkt", "limit", "first_board", "f1", "f3", "f5",
                           "f10", "f20", "max10")}
        for r in rows
    ]

    if args.etf and os.path.exists(ETF_KL):
        etf = json.load(io.open(ETF_KL, encoding="utf-8"))
        erows = scan_etf(etf, args.start, st_map)
        print("\n" + "=" * 112)
        print("⑤ ETF（板块代理）大阳线：%d 个事件（>=%.0f%%）" % (len(erows), BIG_YANG_ETF * 100))
        print("=" * 112)
        ebase = lambda r: r["vr"] >= VOL_BIG
        elow = lambda r: r["dd250"] <= -30 or r["pos60"] <= -15
        show("ETF 低位 + 放量", agg([r for r in erows if elow(r) and ebase(r)]))
        show("ETF 非低位 + 放量", agg([r for r in erows if (not elow(r)) and ebase(r)]))
        show("ETF 全部大阳线", agg(erows))
        out["groups"]["etf_low_vol"] = agg([r for r in erows if elow(r) and ebase(r)])
        out["groups"]["etf_high_vol"] = agg([r for r in erows if (not elow(r)) and ebase(r)])
        out["groups"]["etf_all"] = agg(erows)
        out["etf_events"] = len(erows)

    with io.open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("\n已写 %s（事件明细 %d 条）" % (OUT_JSON, len(rows)))


if __name__ == "__main__":
    main()
