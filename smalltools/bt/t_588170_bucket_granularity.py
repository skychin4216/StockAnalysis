# -*- coding: utf-8 -*-
"""588170 时段桶粒度 3min / 5min vs 30min + 14:40→14:45 截止 A/B（2026-12-27）。

回答用户两问：
  1) 30min 桶改成 3min / 5min 桶后，日内高低点集中度与上证涨/跌日分布如何变化；
     启动时段网格（每 5 分钟起点）里哪一段亏损收敛/转正。
  2) 反T截止 14:40 → 14:45 对触发笔数、超时笔数、净利的影响。

口径：QMT 60s DAT 243 日 1m，step=0.01 × 20000 份，近价买回 sell-0.005，
      MAX_CHASE=0，90 分钟超时，卖飞按截止分钟收盘盯市；无未来函数。
产物：data/stats_archive/t_588170_bucket_granularity.json
用法：python smalltools/bt/t_588170_bucket_granularity.py
"""
from __future__ import print_function

import json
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

from bt import t_time_opt_588170 as BASE      # noqa: E402
from bt import t_micro_588170 as MICRO        # noqa: E402
from t import t_common as TC                  # noqa: E402  公共制度参数单一事实源

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_bucket_granularity.json")
STEP, LOT = 0.01, 20000


def _hm_add(hm, m):
    return ((hm // 100) * 60 + (hm % 100) + m)


def _hm_fmt(total):
    return "%02d:%02d" % (total // 60, total % 60)


def make_buckets(minutes):
    """生成 09:30~11:30 / 13:00~15:00 的等分桶，末桶上界 1131 / 1501 收口。"""
    out = []
    for start, end in ((9 * 60 + 30, 11 * 60 + 30), (13 * 60, 15 * 60)):
        t = start
        while t < end:
            t2 = min(t + minutes, end)
            lo = t // 60 * 100 + t % 60
            hi = (t2 // 60 * 100 + t2 % 60) + (1 if t2 == end else 0)
            out.append(("%s-%s" % (_hm_fmt(t), _hm_fmt(t2)), lo, hi, t // 60 * 100 + t % 60))
            t = t2
    return out


def profile(days, ctx, buckets, label):
    """与 t_micro_588170.time_profile 同口径的时段画像。"""
    def one(sel):
        agg = {nm: {"cum": [], "inc": [], "up": 0, "n": 0, "hi": 0, "lo": 0}
               for nm, _, _, _ in buckets}
        th = tl = 0
        for d, bs in sel:
            o = bs[0]["o"]
            if o <= 0:
                continue
            hi_bar = max(bs, key=lambda x: x["h"])
            lo_bar = min(bs, key=lambda x: x["l"])
            hb = next((nm for nm, a, b, _ in buckets if a <= hi_bar["hm"] < b), None)
            lb = next((nm for nm, a, b, _ in buckets if a <= lo_bar["hm"] < b), None)
            if hb:
                agg[hb]["hi"] += 1
                th += 1
            if lb:
                agg[lb]["lo"] += 1
                tl += 1
            for nm, a, b, _ in buckets:
                seg = [x for x in bs if a <= x["hm"] < b]
                if not seg:
                    continue
                agg[nm]["inc"].append((seg[-1]["c"] / seg[0]["o"] - 1.0) * 100.0)
                agg[nm]["cum"].append((seg[-1]["c"] / o - 1.0) * 100.0)
                agg[nm]["n"] += 1
                if seg[-1]["c"] > seg[0]["o"]:
                    agg[nm]["up"] += 1
        rows = []
        for nm, _, _, _ in buckets:
            a = agg[nm]
            if not a["n"]:
                continue
            rows.append({
                "bucket": nm, "n": a["n"],
                "avg_cum_vs_open": round(statistics.mean(a["cum"]), 3),
                "avg_inc": round(statistics.mean(a["inc"]), 3),
                "up_prob": round(a["up"] / a["n"] * 100, 1),
                "high_days_pct": round(a["hi"] / max(1, th) * 100, 1),
                "low_days_pct": round(a["lo"] / max(1, tl) * 100, 1),
            })
        return rows
    up = [(d, bs) for d, bs in days if ctx[d]["sh_chg"] >= 0.2]
    dn = [(d, bs) for d, bs in days if ctx[d]["sh_chg"] <= -0.2]
    flat = [(d, bs) for d, bs in days if -0.2 < ctx[d]["sh_chg"] < 0.2]
    return {"minutes": label, "all": one(days),
            "by_sh": {"上证涨(>=+0.2%)": one(up),
                      "上证跌(<=-0.2%)": one(dn), "上证平": one(flat)}}


def start_grid(days, step_min=5, cutoff_hm=1445):
    """每 step_min 分钟一个启动点，跑反T基准（step0.01 × 20000）。"""
    out = []
    times = (list(range(9 * 60 + 30, 11 * 60 + 31, step_min))
             + list(range(13 * 60, 14 * 60 + 31, step_min)))
    for t in times:
        hm = t // 60 * 100 + t % 60
        tr = []
        for d, bs in days:
            si = BASE._idx_at_time(bs, "%02d:%02d" % (hm // 100, hm % 100))
            x, _ = BASE.sim_day(bs, si, STEP, LOT, cutoff_hm=cutoff_hm)
            tr.extend(x)
        st = BASE.stats_of(tr)
        out.append({"start": "%02d:%02d" % (hm // 100, hm % 100),
                    "triggers": st["triggers"], "completed": st["completed"],
                    "completion_pct": st["completion_pct"], "win_pct": st["win_pct"],
                    "profit": st["profit"], "expired_profit": st["expired_profit"],
                    "profit_factor": st["profit_factor"],
                    "profit_per_day": round(st["profit"] / max(1, len(days)), 2)})
    return out


def cutoff_ab(days):
    """14:40 vs 14:45 截止对照（09:30 启动基准 + 10:00 启动对照）。"""
    out = {}
    for start in ("09:30", "10:00", "13:30", "14:00"):
        row = {}
        for cut in (1440, TC.REVERSE_T_CUTOFF_HM):
            tr = []
            for d, bs in days:
                si = BASE._idx_at_time(bs, start)
                x, _ = BASE.sim_day(bs, si, STEP, LOT, cutoff_hm=cut)
                tr.extend(x)
            st = BASE.stats_of(tr)
            row["%02d:%02d" % (cut // 100, cut % 100)] = {
                "triggers": st["triggers"], "completed": st["completed"],
                "expired": st["expired"], "win_pct": st["win_pct"],
                "profit": st["profit"], "expired_profit": st["expired_profit"],
                "profit_factor": st["profit_factor"]}
        out[start] = row
    return out


def main():
    days = BASE.load_minute_days()
    ctx = MICRO._day_ctx(days)
    res = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"),
           "window": [days[0][0], days[-1][0]], "days": len(days),
           "step": STEP, "lot": LOT, "cutoff_default": TC.reverse_t_cutoff_time()}
    res["profiles"] = {str(m) + "min": profile(days, ctx, make_buckets(m), m)
                       for m in TC.BUCKET_MINUTES_CANDIDATES}
    print("profiles done", flush=True)
    res["start_grid_5min_cutoff1445"] = start_grid(days, 5, TC.REVERSE_T_CUTOFF_HM)
    print("start_grid done", flush=True)
    res["cutoff_ab"] = cutoff_ab(days)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    # 统计自动结论落盘（UI 显示/编辑入口读同一份，不再手填最佳时段）
    grid = res["start_grid_5min_cutoff1445"]
    pos = sorted([x for x in grid if x["profit"] > 0], key=lambda x: -x["profit"])
    if pos:
        best = pos[0]
        json.dump({"bucket_min": 5, "best_start_hm": best["start"],
                   "best_profit": best["profit"], "best_pf": best["profit_factor"],
                   "cutoff_hm": TC.REVERSE_T_CUTOFF_HM,
                   "source": OUT},
                  open(TC.TIMING_AUTO, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)

    print("\n== 3min 桶 高低点集中度 Top8（全样本）==")
    for r in sorted(res["profiles"]["3min"]["all"],
                    key=lambda x: -(x["high_days_pct"] + x["low_days_pct"]))[:8]:
        print("  %-14s hi=%5.1f%% lo=%5.1f%% up=%5.1f%% avg_inc=%+.3f%%"
              % (r["bucket"], r["high_days_pct"], r["low_days_pct"],
                 r["up_prob"], r["avg_inc"]))
    print("\n== 5min 桶 高低点集中度 Top8（全样本）==")
    for r in sorted(res["profiles"]["5min"]["all"],
                    key=lambda x: -(x["high_days_pct"] + x["low_days_pct"]))[:8]:
        print("  %-14s hi=%5.1f%% lo=%5.1f%% up=%5.1f%% avg_inc=%+.3f%%"
              % (r["bucket"], r["high_days_pct"], r["low_days_pct"],
                 r["up_prob"], r["avg_inc"]))
    print("\n== 启动时段网格（5min 起点，截止 14:45）净利 Top10 / Bottom8 ==")
    sg = sorted(res["start_grid_5min_cutoff1445"], key=lambda x: -x["profit"])
    for r in sg[:10] + sg[-8:]:
        print("  %s n=%3d 胜%5.1f%% 净%9.1f PF%.2f" %
              (r["start"], r["triggers"], r["win_pct"], r["profit"], r["profit_factor"]))
    print("\n== 14:40 vs 14:45 截止 A/B ==")
    for start, row in res["cutoff_ab"].items():
        a, b = row["14:40"], row["14:45"]
        print("  %s: 14:40 净%9.1f(超时%d) -> 14:45 净%9.1f(超时%d) Δ%+.1f"
              % (start, a["profit"], a["expired"], b["profit"], b["expired"],
                 b["profit"] - a["profit"]))
    print("\n报告 ->", OUT)


if __name__ == "__main__":
    main()
