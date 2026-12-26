# -*- coding: utf-8 -*-
"""588170 做T微观结构：5/10日线、板块×上证共振、开盘缺口、高频 step、时段统计（2026-12-26）。

回答用户三问：
  1) 做T是否参考 5/10 日线？板块(科创50/创业板)涨但上证跌是否当天/次日易回落？
  2) 588170 step 0.005 提高频率能否提高胜率？
  3) 高开/低开/平开情绪、昨日振幅预测今日范围、日内上涨/下跌主要时段。

数据：QMT 60s `588170.DAT`（243 日）+ `000001.DAT`(上证) + `000688.DAT`(科创50) 分钟；
      kline_store 日线：sh000001/sh000688/sz399006/sh588170（长期样本）。
产物：`data/stats_archive/t_micro_588170.json`
用法：`python smalltools/bt/t_micro_588170.py`
"""
from __future__ import print_function

import collections
import json
import math
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for p in (TOOLS, ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from bt import t_time_opt_588170 as BASE          # noqa: E402
from bt import t_588170_param_lab as LAB          # noqa: E402
from resonance import resonance_time_gate as RTG  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_micro_588170.json")
BUCKETS30 = [("09:30-10:00", 930, 1000), ("10:00-10:30", 1000, 1030),
             ("10:30-11:00", 1030, 1100), ("11:00-11:30", 1100, 1131),
             ("13:00-13:30", 1300, 1330), ("13:30-14:00", 1330, 1400),
             ("14:00-14:30", 1400, 1430), ("14:30-15:00", 1430, 1501)]


def _wr(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0}
    wins = [x for x in xs if x > 0]
    losses = [x for x in xs if x <= 0]
    aw = statistics.mean(wins) if wins else 0.0
    al = statistics.mean(losses) if losses else 0.0
    return {"n": len(xs), "win_pct": round(len(wins) / len(xs) * 100.0, 1),
            "avg": round(statistics.mean(xs), 3), "median": round(statistics.median(xs), 3),
            "payoff": round(aw / abs(al), 2) if al < 0 else 0.0}


def _stats_full(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0}
    wins = [x for x in xs if x > 0]
    losses = [x for x in xs if x <= 0]
    gw, gl = sum(wins), -sum(losses)
    return {"n": len(xs), "win_pct": round(len(wins) / len(xs) * 100.0, 1),
            "avg_pct": round(statistics.mean(xs), 3),
            "median_pct": round(statistics.median(xs), 3),
            "payoff_ratio": round((statistics.mean(wins) if wins else 0) /
                                  abs(statistics.mean(losses) if losses else 0), 2) if losses and statistics.mean(losses) < 0 else 0.0,
            "profit_factor": round(gw / gl, 2) if gl > 0 else (99.0 if gw > 0 else 0.0)}


def minute_days_of(code, market):
    """用 time_gate 的 QMT DAT 读取器返回按日分组。"""
    bars = RTG.load_minute_series(code, market, bar_min=1)
    by_day = collections.defaultdict(list)
    for b in bars:
        by_day[b["date"]].append(b)
    out = []
    for d in sorted(by_day):
        bs = sorted(by_day[d], key=lambda x: x["minute"])
        if len(bs) >= 200:
            out.append((d, bs))
    return out


def daily_from_minute(days):
    out = {}
    for d, bs in days:
        out[d] = {"o": bs[0]["o"], "h": max(b["h"] for b in bs),
                  "l": min(b["l"] for b in bs), "c": bs[-1]["c"]}
    return out


# ═══════════════ 1) 日线长样本：板块×上证 背离 vs 同步 ═══════════════
def index_alignment():
    from kline import kline_store as K
    st = K.load_store()
    def series(code):
        sn = ((st.get(code) or {}).get("snaps")) or []
        return [(str(s.get("date"))[:10], float(s["close"])) for s in sn if s.get("close")]
    sh, kc, cy, etf = series("sh000001"), series("sh000688"), series("sz399006"), series("sh588170")
    def map_ret(rows):
        d = {}
        for i in range(1, len(rows)):
            d[rows[i][0]] = (rows[i][1] / rows[i - 1][1] - 1.0) * 100.0
        return d
    r_sh, r_kc, r_cy = map_ret(sh), map_ret(kc), map_ret(cy)
    def fwd(rows, idx):
        d0, c0 = rows[idx]
        if idx + 1 >= len(rows):
            return None
        d1, c1 = rows[idx + 1]
        nxt = rows[idx + 1]
        out = {"next_ret": (c1 / c0 - 1.0) * 100.0}
        if idx + 2 < len(rows):
            out["fwd2"] = (rows[idx + 2][1] / c0 - 1.0) * 100.0
        # 次日盘中最高/最低相对前收
        out["next_high"] = (nxt[1] / c0 - 1.0) * 100.0   # close only fallback
        return out
    res = {}
    for name, board, rb_map in (("科创50", kc, r_kc), ("创业板", cy, r_cy)):
        b_dates = [d for d, _ in board]
        b_pos = {d: i for i, d in enumerate(b_dates)}
        groups = collections.defaultdict(lambda: {"next": [], "fwd2": [], "up_next": []})
        for i, d in enumerate(b_dates):
            if i + 1 >= len(b_dates):
                continue
            rb, rs = rb_map.get(d), r_sh.get(d)
            if rb is None or rs is None:
                continue
            if rb > 0.3 and rs > 0.3:
                g = "齐涨(板块>+0.3% 上证>+0.3%)"
            elif rb > 0.3 and rs < -0.3:
                g = "板块涨上证跌(>+0.3% vs <-0.3%)"
            elif rb < -0.3 and rs < -0.3:
                g = "齐跌"
            elif rb < -0.3 and rs > 0.3:
                g = "板块跌上证涨"
            else:
                g = "其它/震荡"
            nr = (board[i + 1][1] / board[i][1] - 1.0) * 100.0
            f2 = (board[i + 2][1] / board[i][1] - 1.0) * 100.0 if i + 2 < len(b_dates) else None
            groups[g]["next"].append(nr)
            groups[g]["fwd2"].append(f2)
            groups[g]["up_next"].append(nr)
        res[name] = {}
        for g, v in groups.items():
            res[name][g] = {
                "days": len(v["next"]),
                "next": _stats_full(v["next"]),
                "fwd2": _stats_full(v["fwd2"]),
                "next_down_pct": round(100.0 - len([x for x in v["next"] if x > 0]) / max(1, len(v["next"])) * 100.0, 1),
            }
    # 588170 自身：用科创50 与上证背离日，看次日 588170
    e_dates = [d for d, _ in etf]
    e_ret = {e_dates[i]: (etf[i][1] / etf[i - 1][1] - 1.0) * 100.0 for i in range(1, len(etf))}
    etf_groups = collections.defaultdict(list)
    for i, d in enumerate(e_dates):
        if i + 1 >= len(e_dates):
            continue
        rb, rs = r_kc.get(d), r_sh.get(d)
        if rb is None or rs is None:
            continue
        if rb > 0.3 and rs < -0.3:
            g = "科创涨上证跌"
        elif rb > 0.3 and rs > 0.3:
            g = "科创上证齐涨"
        elif rb < -0.3 and rs < -0.3:
            g = "齐跌"
        else:
            continue
        nr = (etf[i + 1][1] / etf[i][1] - 1.0) * 100.0
        etf_groups[g].append(nr)
    res["588170_按科创上证对齐的次日"] = {g: _stats_full(v) for g, v in etf_groups.items()}
    return res


# ═══════════════ 2) 588170 分钟：缺口/范围/时段/step/MA 过滤 ═══════════════
def _idx_daily_chg():
    """kline_store 日线指数涨跌%（上证 / 科创50）——比 QMT 分钟 DAT 覆盖完整。"""
    from kline import kline_store as K
    st = K.load_store()
    out = {}
    for code, key in (("sh000001", "sh_chg"), ("sh000688", "kc_chg")):
        sn = ((st.get(code) or {}).get("snaps")) or []
        rows = [(str(s.get("date"))[:10], float(s["close"])) for s in sn if s.get("close")]
        m = {}
        for i in range(1, len(rows)):
            m[rows[i][0]] = (rows[i][1] / rows[i - 1][1] - 1.0) * 100.0
        out[key] = m
    return out


def _day_ctx(days):
    """构造每日预处理上下文：日线 MA5/MA10、前收、缺口、上证/科创50 日涨跌。"""
    daily = daily_from_minute(days)
    dates = [d for d, _ in days]
    closes = [daily[d]["c"] for d in dates]
    ctx = {}
    for i, d in enumerate(dates):
        o = daily[d]["o"]
        pc = daily[dates[i - 1]]["c"] if i > 0 else o
        ma5 = sum(closes[max(0, i - 4):i + 1]) / max(1, min(5, i + 1))
        ma10 = sum(closes[max(0, i - 9):i + 1]) / max(1, min(10, i + 1))
        ma5_prev = sum(closes[max(0, i - 5):i]) / max(1, min(5, i)) if i > 0 else ma5
        ma10_prev = sum(closes[max(0, i - 10):i]) / max(1, min(10, i)) if i > 0 else ma10
        ctx[d] = {
            "o": o, "pc": pc, "gap": (o / pc - 1.0) * 100.0,
            "ma5": ma5, "ma10": ma10, "ma5_up": ma5 > ma5_prev, "ma10_up": ma10 > ma10_prev,
            "prev_ma5": sum(closes[max(0, i - 5):i]) / max(1, min(5, i)) if i > 0 else ma5,
            "prev_ma10": sum(closes[max(0, i - 10):i]) / max(1, min(10, i)) if i > 0 else ma10,
            "prev_close": pc,
            "prev_range": ((daily[dates[i - 1]]["h"] - daily[dates[i - 1]]["l"]) /
                           daily[dates[i - 1]]["c"] * 100.0) if i > 0 else 0.0,
            "today_range": (daily[d]["h"] - daily[d]["l"]) / daily[d]["c"] * 100.0,
        }
    # 上证 / 科创50 日涨跌（kline_store 完整日线）
    idx_chg = _idx_daily_chg()
    for d in dates:
        ctx[d]["sh_chg"] = float(idx_chg["sh_chg"].get(d) or 0.0)
        ctx[d]["kc_chg"] = float(idx_chg["kc_chg"].get(d) or 0.0)
    return ctx


def gap_analysis(days, ctx):
    rows = collections.defaultdict(list)
    for d, bs in days:
        c = ctx[d]
        g = c["gap"]
        if g >= 0.3:
            b = "高开(>=+0.3%)"
        elif g <= -0.3:
            b = "低开(<=-0.3%)"
        else:
            b = "平开(-0.3%~+0.3%)"
        hi = max(x["h"] for x in bs)
        lo = min(x["l"] for x in bs)
        cl = bs[-1]["c"]
        rows[b].append({
            "gap": g, "range": (hi - lo) / c["pc"] * 100.0,
            "close_vs_open": (cl / c["o"] - 1.0) * 100.0,
            "max_rise": (hi / c["o"] - 1.0) * 100.0,
            "max_drop": (lo / c["o"] - 1.0) * 100.0,
            "hit005_up": hi >= c["o"] + 0.005,
            "hit005_dn": lo <= c["o"] - 0.005,
        })
    out = {}
    for b, xs in rows.items():
        out[b] = {
            "days": len(xs),
            "avg_gap": round(statistics.mean(x["gap"] for x in xs), 2),
            "avg_range_pct": round(statistics.mean(x["range"] for x in xs), 2),
            "median_range_pct": round(statistics.median(x["range"] for x in xs), 2),
            "close_gt_open_pct": round(sum(1 for x in xs if x["close_vs_open"] > 0) / len(xs) * 100, 1),
            "avg_close_vs_open": round(statistics.mean(x["close_vs_open"] for x in xs), 2),
            "avg_max_rise": round(statistics.mean(x["max_rise"] for x in xs), 2),
            "avg_max_drop": round(statistics.mean(x["max_drop"] for x in xs), 2),
            "p_touch_open_plus_005": round(sum(1 for x in xs if x["hit005_up"]) / len(xs) * 100, 1),
            "p_touch_open_minus_005": round(sum(1 for x in xs if x["hit005_dn"]) / len(xs) * 100, 1),
        }
    return out


def range_predict(days, ctx):
    """昨日振幅 → 今日范围：相关性/中位覆盖；简单线性预测 vs 中位数基准。"""
    rows = []
    for d, bs in days:
        c = ctx[d]
        if c["prev_range"] <= 0:
            continue
        rows.append((c["prev_range"], c["gap"], c["today_range"]))
    if not rows:
        return {}
    xs = [r[0] for r in rows]
    ys = [r[2] for r in rows]
    mx, my = statistics.mean(xs), statistics.mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    corr = num / den if den else 0.0
    # 按昨日振幅分档看今日振幅
    sx = sorted(xs)
    q1, q3 = sx[len(sx) // 4], sx[3 * len(sx) // 4]
    by_q = collections.defaultdict(list)
    for prev, gap, today in rows:
        q = "昨日振幅<%.2f%%" % q1 if prev <= q1 else (
            "昨日振幅>%.2f%%" % q3 if prev >= q3 else "中间")
        by_q[q].append(today)
    return {
        "corr_prev_range_today_range": round(corr, 3),
        "prev_range_median": round(statistics.median(xs), 2),
        "today_range_median": round(statistics.median(ys), 2),
        "by_prev_range": {k: {"days": len(v), "avg_today_range": round(statistics.mean(v), 2),
                              "median_today_range": round(statistics.median(v), 2)}
                          for k, v in by_q.items()},
        "note": "用昨日振幅线性预测今日振幅相关性≈%.2f（弱），只能当范围基准，需按开盘缺口/实时波动修正" % corr,
    }


def time_profile(days, ctx):
    """30min 时段：相对日开盘的累计涨幅、桶内增量、上升桶概率、最高/最低点占比；按上证当日方向分组。"""
    out = {"all": {}, "by_sh": {}}
    def one(sel_days, target):
        agg = {name: {"cum": [], "inc": [], "up": 0, "n": 0,
                      "hi": 0, "lo": 0} for name, _, _ in BUCKETS30}
        total_hi = total_lo = 0
        for d, bs in sel_days:
            o = bs[0]["o"]
            if o <= 0:
                continue
            hi_bar = max(bs, key=lambda x: x["h"])
            lo_bar = min(bs, key=lambda x: x["l"])
            hi_b = next((nm for nm, a, b in BUCKETS30 if a <= hi_bar["hm"] < b), None)
            lo_b = next((nm for nm, a, b in BUCKETS30 if a <= lo_bar["hm"] < b), None)
            if hi_b:
                agg[hi_b]["hi"] += 1
                total_hi += 1
            if lo_b:
                agg[lo_b]["lo"] += 1
                total_lo += 1
            for nm, a, b in BUCKETS30:
                seg = [x for x in bs if a <= x["hm"] < b]
                if not seg:
                    continue
                inc = (seg[-1]["c"] / seg[0]["o"] - 1.0) * 100.0
                cum = (seg[-1]["c"] / o - 1.0) * 100.0
                agg[nm]["inc"].append(inc)
                agg[nm]["cum"].append(cum)
                agg[nm]["n"] += 1
                if seg[-1]["c"] > seg[0]["o"]:
                    agg[nm]["up"] += 1
        rows = []
        for nm, _, _ in BUCKETS30:
            a = agg[nm]
            if not a["n"]:
                continue
            rows.append({
                "bucket": nm, "n": a["n"],
                "avg_cum_vs_open": round(statistics.mean(a["cum"]), 3),
                "avg_inc": round(statistics.mean(a["inc"]), 3),
                "up_prob": round(a["up"] / a["n"] * 100, 1),
                "high_days_pct": round(a["hi"] / max(1, total_hi) * 100, 1),
                "low_days_pct": round(a["lo"] / max(1, total_lo) * 100, 1),
            })
        return rows
    all_days = [(d, bs) for d, bs in days if ctx[d]["sh_chg"] >= 0.2]
    dn_days = [(d, bs) for d, bs in days if ctx[d]["sh_chg"] <= -0.2]
    flat = [(d, bs) for d, bs in days if -0.2 < ctx[d]["sh_chg"] < 0.2]
    out["all"] = one(days, "all")
    out["by_sh"] = {"上证涨(>=+0.2%)": one(all_days, "up"),
                    "上证跌(<=-0.2%)": one(dn_days, "dn"),
                    "上证平": one(flat, "flat")}
    return out


def sim_filtered(days, ctx, start="09:30", step=0.01, lot=20000, max_rounds=2,
                 buyback="cutoff", stop_up_pct=0.005, day_pred=None):
    """带日级过滤的 588170 反T模拟（复制 lab 逻辑 + allow 回调）。"""
    tr_all = []
    for d, bars in days:
        if day_pred is not None and not day_pred(d, ctx[d]):
            continue
        si = BASE._idx_at_time(bars, start)
        tr, _ = LAB.sim_day(bars, si, step, lot, max_rounds, buyback, stop_up_pct)
        tr_all.extend(tr)
    st = LAB.BASE.stats_of(tr_all)
    st["days"] = len(days)
    return st


def run(out_path=OUT, quiet=False):
    days = BASE.load_minute_days()
    if not days:
        raise RuntimeError("588170 分钟 DAT 不存在")
    ctx = _day_ctx(days)
    res = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "days": len(days),
           "window": [days[0][0], days[-1][0]]}
    print("1) 指数对齐（长历史）…", flush=True)
    res["index_alignment"] = index_alignment()
    print("2) 缺口/范围/时段 …", flush=True)
    res["gap"] = gap_analysis(days, ctx)
    res["range_predict"] = range_predict(days, ctx)
    res["time_profile"] = time_profile(days, ctx)
    print("3) step 频率 × 完成/胜率 …", flush=True)
    res["step_grid"] = []
    for stp in (0.005, 0.008, 0.01, 0.015, 0.02):
        r = LAB.eval_cfg(days, start="09:30", step=stp, lot=20000, max_rounds=2,
                         buyback="cutoff")
        res["step_grid"].append(dict(step=stp, **r["summary"]))
    res["step_grid_stopup"] = []
    for stp in (0.005, 0.008, 0.01, 0.015, 0.02):
        r = LAB.eval_cfg(days, start="09:30", step=stp, lot=20000, max_rounds=2,
                         buyback="stop_up", stop_up_pct=0.005)
        res["step_grid_stopup"].append(dict(step=stp, **r["summary"]))
    print("4) 5/10日线与大盘对齐过滤 …", flush=True)
    base = sim_filtered(days, ctx)
    def rows():
        return []
    filters = {
        "全部基准": lambda d, c: True,
        "昨收>MA5": lambda d, c: c["pc"] > c["prev_ma5"],
        "昨收<MA5": lambda d, c: c["pc"] < c["prev_ma5"],
        "MA5>MA10(多头排列)": lambda d, c: c["prev_ma5"] > c["prev_ma10"],
        "MA5<MA10(空头排列)": lambda d, c: c["prev_ma5"] < c["prev_ma10"],
        "上证涨&科创涨(双共振)": lambda d, c: c["sh_chg"] >= 0 and c["kc_chg"] >= 0,
        "上证跌&科创涨(背离)": lambda d, c: c["sh_chg"] < 0 and c["kc_chg"] > 0,
        "上证跌&科创跌": lambda d, c: c["sh_chg"] < 0 and c["kc_chg"] < 0,
        "高开": lambda d, c: c["gap"] >= 0.3,
        "低开": lambda d, c: c["gap"] <= -0.3,
        "平开": lambda d, c: -0.3 < c["gap"] < 0.3,
    }
    res["filters"] = {}
    for name, pred in filters.items():
        st = sim_filtered(days, ctx, day_pred=pred)
        res["filters"][name] = st
    # 按上证涨跌分组看 T 结果（只对触发日统计）
    res["filters_by_sh"] = {
        "上证涨": sim_filtered(days, ctx, day_pred=lambda d, c: c["sh_chg"] >= 0.2),
        "上证跌": sim_filtered(days, ctx, day_pred=lambda d, c: c["sh_chg"] <= -0.2),
        "上证平": sim_filtered(days, ctx, day_pred=lambda d, c: -0.2 < c["sh_chg"] < 0.2),
    }
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)

    if not quiet:
        print("\n=== 1) 指数对齐：板块次日涨跌（长历史） ===")
        for board, groups in res["index_alignment"].items():
            print("--", board)
            for g, v in groups.items():
                if "days" in v:
                    nx = v.get("next") or {}
                    print("  %-30s 日=%-4d 次日胜%5.1f%% 均%+6.2f%% 中位%+6.2f%% 盈亏比%4.2f 次日跌%5.1f%% fwd2均%s"
                          % (g, v["days"], nx.get("win_pct", 0), nx.get("avg_pct", 0),
                             nx.get("median_pct", 0), nx.get("payoff_ratio", 0),
                             v.get("next_down_pct", 0),
                             (v.get("fwd2") or {}).get("avg_pct", 0)))
                else:
                    print("  %-30s n=%-4d 胜%5.1f%% 均%+6.2f%% 中位%+6.2f%% 盈亏比%4.2f PF%4.2f"
                          % (g, v.get("n", 0), v.get("win_pct", 0), v.get("avg_pct", 0),
                             v.get("median_pct", 0), v.get("payoff_ratio", 0),
                             v.get("profit_factor", 0)))
        print("\n=== 2) 588170 开盘缺口情绪 ===")
        for g, v in res["gap"].items():
            print("  %-16s 日=%-3d 均缺口%+5.2f%% 均振幅%5.2f%% 收阳率%5.1f%% 收均%+5.2f%% 最高%+5.2f%% 最低%+5.2f%% 触+0.005 %5.1f%% 触-0.005 %5.1f%%"
                  % (g, v["days"], v["avg_gap"], v["avg_range_pct"], v["close_gt_open_pct"],
                     v["avg_close_vs_open"], v["avg_max_rise"], v["avg_max_drop"],
                     v["p_touch_open_plus_005"], v["p_touch_open_minus_005"]))
        print("  昨振幅预测:", json.dumps(res["range_predict"], ensure_ascii=False))
        print("\n=== 3) 时段特征（全部/按上证日涨跌） ===")
        for key, rows_ in [("all", res["time_profile"]["all"])] + list(res["time_profile"]["by_sh"].items()):
            print("--", key)
            for r in rows_:
                print("  %-12s 累计%+6.3f%% 桶内%+6.3f%% 上升概率%5.1f%% 高点%4.1f%% 低点%4.1f%%"
                      % (r["bucket"], r["avg_cum_vs_open"], r["avg_inc"], r["up_prob"],
                         r["high_days_pct"], r["low_days_pct"]))
        print("\n=== 4) step 频率 × 完成/胜率/盈亏比 ===")
        for r in res["step_grid"]:
            print("  cutoff step=%.3f 触发%3d 完成%5.1f%% 胜%5.1f%% 净利%8.1f PF%4.2f 盈亏比%4.2f"
                  % (r["step"], r["triggers"], r["completion_pct"], r["win_pct"], r["profit"],
                     r["profit_factor"], r["payoff_ratio"]))
        for r in res["step_grid_stopup"]:
            print("  stopup step=%.3f 触发%3d 完成%5.1f%% 胜%5.1f%% 净利%8.1f PF%4.2f"
                  % (r["step"], r["triggers"], r["completion_pct"], r["win_pct"], r["profit"],
                     r["profit_factor"]))
        print("\n=== 5) 5/10日线与大盘过滤（step0.01×20000×2轮） ===")
        for name, st in res["filters"].items():
            print("  %-18s 触发%3d 完成%5.1f%% 胜%5.1f%% 净利%8.1f PF%4.2f"
                  % (name, st["triggers"], st["completion_pct"], st["win_pct"], st["profit"],
                     st["profit_factor"]))
        for name, st in res["filters_by_sh"].items():
            print("  [上证%s] 触发%3d 完成%5.1f%% 胜%5.1f%% 净利%8.1f PF%4.2f"
                  % (name, st["triggers"], st["completion_pct"], st["win_pct"], st["profit"],
                     st["profit_factor"]))
        print("saved:", out_path)
    return res


if __name__ == "__main__":
    run()
