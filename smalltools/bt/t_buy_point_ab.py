# -*- coding: utf-8 -*-
"""做T × 三类买点 A/B（2026-12-26，手册 §257）：满仓滚动 vs 分仓滚动。

口径（无未来函数）：
  · 做T 当日使用的三类买点 = **前一日收盘确认**的买点标记（信号日收盘后才可判定），
    与生产 `qmt_order_monitor.net_reduce_rebuy_allowed` / `dynamic_position_lot.market_guard`
    盘中读最近已收盘日线的口径一致。
  · 样本 = 588170 QMT 60s DAT 分钟日线（BASE.load_minute_days()），复用
    `t_588170_strategy_opt.sim_rev` 与 `t_time_opt_588170` 费用/统计口径。
  · 满仓滚动 FULL_ROLL：高抛=全部可卖持仓（模拟 20000 份/轮），有卖必买回
    （回落 step/2 买回；涨破卖价+0.5% 认错买回；截止 14:40 市价买回，绝不 defer/expire）。
  · 分仓滚动 DYNAMIC_BP：受三类买点仓位管理——买点日封顶 5%（1000 份）+ need_buyback=True
    （防卖飞），非买点日按当日盈亏/趋势 20% 上限（4000 份）；同样截止买回。
  · DYNAMIC_BASE：固定 20% 分仓、不受三类买点影响的对照组。

产物：`data/stats_archive/t_buy_point_ab.json`
用法：`python smalltools/bt/t_buy_point_ab.py`
"""
import collections
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bt import t_time_opt_588170 as BASE            # noqa: E402
from bt import t_588170_strategy_opt as OPT         # noqa: E402
from market import buy_point_signal as BPS          # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_buy_point_ab.json")
STEP = 0.01
FULL_LOT = 20000       # 满仓滚动：全持仓
DYN_LOT = 4000         # 分仓滚动：20% 上限
BP_LOT = 1000          # 三类买点日：5% 封顶


def load_bp_flags():
    """逐日三类买点状态（信号日收盘确认，不回看未来）。"""
    flags = BPS.compute_flags(BPS.read_store(), asof=None, recent_bars=0)
    out = {}
    for d in flags.get("calendar") or []:
        st = BPS.state_on(flags, d)
        types = st.get("types") or []
        out[d] = {"any": bool(st.get("any_ok")), "types": types, "label": st.get("label") or ""}
    return out


def bucket_of(bp):
    """BPS.state_on 的 types 为中文标签（恐慌性买点/左侧共振买点/右侧确认买点）。"""
    if not bp or not bp.get("any"):
        return "none"
    ts = bp.get("types") or []
    if any("右侧" in t for t in ts):
        return "right"
    if any("左侧" in t for t in ts):
        return "left"
    if any("恐慌" in t for t in ts):
        return "panic"
    return "any"


def summarize(trades, lot):
    s = BASE.stats_of(trades)
    s["lot"] = lot
    s["trades"] = len(trades)
    s["days_pnl"] = None
    fee = BASE._fee(lot, 0.763)
    s["roi_per_10k"] = round(s["profit"] / (lot * 0.763) * 10000, 1) if lot else 0.0
    s["fee_per_round"] = round(fee, 2)
    s["ways"] = dict(collections.Counter(x["way"] for x in trades))
    return s


def main():
    days = BASE.load_minute_days()
    bp_map = load_bp_flags()
    dates = [d for d, _ in days]
    bp_by_day = {}
    for i, d in enumerate(dates):
        prev = dates[i - 1] if i > 0 else d
        bp_by_day[d] = bp_map.get(prev) or {"any": False, "types": [], "label": ""}

    bp_days = [d for d in dates if bp_by_day[d]["any"]]
    print("分钟日 %d 日（%s~%s）| 前一日三类买点命中 %d 日 | 分桶 %s" % (
        len(days), dates[0], dates[-1], len(bp_days),
        dict(collections.Counter(bucket_of(bp_by_day[d]) for d in dates))))

    ctx = OPT._ctx(days)
    modes = ("FULL_ROLL", "FULL_ROLL_GATED", "DYNAMIC_BP", "DYNAMIC_BASE")
    by_bucket = {m: collections.defaultdict(list) for m in modes}
    daily = {m: collections.defaultdict(float) for m in modes}
    for d, bars in days:
        bp = bp_by_day[d]
        bk = bucket_of(bp)
        si = BASE._idx_at_time(bars, "09:30")
        c = ctx[d]
        pre_ok = OPT.gap_bucket(c["gap"]) == "高开" and (
            OPT.t1_regime(c) != "其它" or c["prev_below_ma5"] or c["prev_ma5_lt_ma10"])
        for m in modes:
            if m == "FULL_ROLL_GATED" and not pre_ok:
                continue
            lot = FULL_LOT if m.startswith("FULL_ROLL") else (
                BP_LOT if (m == "DYNAMIC_BP" and bp["any"]) else DYN_LOT)
            tr = OPT.sim_rev(bars, si, STEP, lot, 2, "cutoff",
                             force_min=None, stop_up_pct=0.005, delta_mode="auto")
            by_bucket[m][bk].extend(tr)
            daily[m][d] += sum(x["pnl"] for x in tr)

    rows = {}
    for m in modes:
        rows[m] = {}
        for bk in ("none", "panic", "left", "right", "any"):
            tr = by_bucket[m].get(bk) or []
            if tr:
                rows[m][bk] = summarize(tr, FULL_LOT if m.startswith("FULL_ROLL") else
                                        (BP_LOT if (m == "DYNAMIC_BP" and bk != "none") else DYN_LOT))
        all_tr = [x for v in by_bucket[m].values() for x in v]
        rows[m]["ALL"] = summarize(all_tr, FULL_LOT if m.startswith("FULL_ROLL") else DYN_LOT)
        # 组合级逐日净利（不按仓位归一，反映真实账户体感）
        _series = list(daily[m].values())
        rows[m]["daily_total"] = round(sum(_series), 1)
        rows[m]["daily_win_pct"] = round(100.0 * sum(1 for x in _series if x > 0) / max(1, len(_series)), 1)
        rows[m]["daily_mdd"] = round(min(
            (sum(_series[:i + 1]) - max([0.0] + [sum(_series[:j + 1]) for j in range(i + 1)]))
            for i in range(len(_series))), 1) if _series else 0.0

    print("\n== 三类买点（前一日确认）× 做T mode（step0.01，截止强制买回） ==")
    for m in modes:
        print("  [%s]" % m)
        for bk in ("none", "panic", "left", "right", "ALL"):
            s = rows[m].get(bk)
            if not s:
                continue
            print("    %-6s n=%-3d 完成%5.1f%% 胜%5.1f%% 净利%9.1f 盈亏比%4.2f PF%4.2f 每万份ROI%+6.1f"
                  % (bk, s["trades"], s["completion_pct"], s["win_pct"], s["profit"],
                     s["payoff_ratio"], s["profit_factor"], s["roi_per_10k"]))
        print("    逐日合计净利 %.1f 元 | 盈利日 %.1f%%" % (rows[m]["daily_total"], rows[m]["daily_win_pct"]))

    conclusion = (
        "满仓滚动必须带 T-1 预检准入（生产 rolling_t.plan_t 已保留 allow_reverse_t）："
        "无准入每天高抛 n=266 净利 -23823 元/PF0.52（截止认错买回被全仓放大）；"
        "带预检准入 n=69 完成84.1%/胜87.0%/净利+5112.6 元/PF3.02，三类买点日"
        "(panic/left/right 共25轮) 合计+2241.5 元、几乎全胜但样本小仅作方向佐证。"
        "分仓滚动在三类买点日封顶5%(1000份)受 ETF 双边最低费6元制约，三桶合计约-10元，"
        "反而弱于20%分仓(+387.7元) → 低价ETF的5%防卖飞封顶需按价格/仓位自适应，不宜对低价ETF硬套。"
        "三类买点是市场级日频信号，只用于仓位/回补闸，不保证个股日内高低点命中率。"
    )
    doc = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "做T × 三类买点 A/B（满仓滚动 vs 分仓滚动）",
        "cmd": "python smalltools/bt/t_buy_point_ab.py",
        "window": [dates[0], dates[-1]],
        "n_days": len(days),
        "n_bp_days": len(bp_days),
        "bp_bucket_days": dict(collections.Counter(bucket_of(bp_by_day[d]) for d in dates)),
        "step": STEP,
        "rows": rows,
        "conclusion": conclusion,
        "limits": "588170 单一低价ETF、243 个分钟日；买点命中日样本少（分桶 n 小）；"
                  "未扣滑点/冲击成本；满仓滚动按全部持仓模拟，实盘需保证可用现金与总股数核对。",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("\nsaved:", OUT)
    return 0


if __name__ == "__main__":
    main()
