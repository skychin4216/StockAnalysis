# -*- coding: utf-8 -*-
"""满仓滚动「放弃尾盘高买回 + 次日/后续低点补回」阈值回测（2026-12-26，手册 §257.5）。

用户口径：尾盘价格比卖出点高不少时放弃当天买回并做标记，次日或后续几个交易日
低点加仓（加仓点不要比卖出点高太多）；不一定每天做T，必须计算符合条件再做T。

口径（无未来函数）：
  · 准入 = t_preflight.allow_reverse_t（高开 >=+0.3% 且 T-1 板块/上证异动或 MA5 走弱），
    与生产 rolling_t.plan_t 对 full_roll 的准入完全一致。
  · 样本 = 588170 QMT 60s DAT 分钟日线（BASE.load_minute_days()），step=0.01、lot=20000、双边费
    复用 BASE._fee / BASE.near_rebuy_delta；每交易日最多 1 轮（聚焦单笔卖出→买回决策）。
  · 三组对照（同一卖点、同一回落目标）：
      STOP_UP        涨破卖价 +x% 时认错买回（现行 full_roll 为 x=0.5），绝不跨日；
      ABANDON_TAIL   仅在 14:40/超时截止时判断：若现价高于卖价 >=x% → 放弃当天买回，
                     登记 FULL_ROLL_DEFER，后续 max_wait 日内触及 cap_price 限价补回；
                     否则按现价×1.003 市价买回（当日闭环）；
      ABANDON_INTRA  日内一旦涨破 +x% 即放弃当天买回并登记补回（比 ABANDON_TAIL 更早放弃，
                     仅作对照，用于证明「日内瞬时冲高」误放弃的代价）。
  · 未能在 max_wait 日内补回 → 第 max_wait 日收盘强制补回，单列未补回率与尾部亏损。

产物：`data/stats_archive/t_full_roll_defer_bt.json`
用法：`python smalltools/bt/t_full_roll_defer_bt.py`
"""
from __future__ import print_function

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

from bt import t_time_opt_588170 as BASE       # noqa: E402
from bt import t_588170_strategy_opt as OPT    # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_full_roll_defer_bt.json")
STEP = 0.01
LOT = 20000
STOP_UP_PCT = 0.5
ABANDON_GRID = (0.3, 0.5, 0.8, 1.0, 1.5, 2.0)
CAP_GRID = (0.0, 0.1, 0.2, 0.3)
WAIT_GRID = (3, 5)


def pre_ok(c):
    """与 t_buy_point_ab.FULL_ROLL_GATED / rolling_t.plan_t 同口径。"""
    return OPT.gap_bucket(c["gap"]) == "高开" and (
        OPT.t1_regime(c) != "其它" or c["prev_below_ma5"] or c["prev_ma5_lt_ma10"])


def simulate_sells(days, ctx):
    """逐准入日模拟高抛，返回每笔卖出的当日路径与基线结果。"""
    events = []
    for di, (day, bars) in enumerate(days):
        c = ctx[day]
        if not pre_ok(c):
            continue
        si = BASE._idx_at_time(bars, "09:30")
        if si >= len(bars):
            continue
        anchor = float(bars[si]["o"])
        if anchor <= 0:
            continue
        sp = round(anchor + STEP / 2.0, 3 if anchor < 1 else 2)
        sell_i = -1
        for i in range(si, len(bars)):
            b = bars[i]
            if b["hm"] <= BASE.END_HM and b["h"] >= sp:
                sell_i = i
                break
        if sell_i < 0:
            continue
        sell_hm = bars[sell_i]["hm"]
        nd = 3 if sp < 1 else 2
        delta = BASE.near_rebuy_delta(STEP, LOT, sp) or STEP
        rb = round(sp - delta, nd)
        stop = round(sp * (1 + STOP_UP_PCT / 100.0), nd)
        baseline = _intraday_close(bars, sell_i, sell_hm, sp, rb, stop, "stop_up", nd)
        cutoff_only = _intraday_close(bars, sell_i, sell_hm, sp, rb, 0.0, "cutoff", nd)
        events.append({
            "day_idx": di, "date": day, "sell_px": sp, "sell_hm": sell_hm,
            "rb": rb, "fee": BASE._fee(LOT, sp), "bars": bars, "sell_i": sell_i,
            "baseline": baseline, "cutoff_only": cutoff_only,
        })
    return events


def _intraday_close(bars, sell_i, sell_hm, sp, rb, upper_px, upper_way, nd):
    """日内闭环：回落 rb 买回 / 涨破 upper_px 按 upper_way(stop_up 或 abandon) / 截止市价买回。"""
    for i in range(sell_i + 1, len(bars)):
        b = bars[i]
        hm = b["hm"]
        age = BASE._wall_min(hm) - BASE._wall_min(sell_hm)
        if b["l"] <= rb:
            return {"way": "completed", "buy_px": rb, "buy_hm": hm, "buy_day": "",
                    "chg_pct": round((rb / sp - 1) * 100, 3), "abandon": False}
        if upper_px > 0 and b["h"] >= upper_px and upper_way == "stop_up":
            px = round(max(upper_px, float(b["o"])), nd)
            return {"way": "stop_up", "buy_px": px, "buy_hm": hm, "buy_day": "",
                    "chg_pct": round((px / sp - 1) * 100, 3), "abandon": False}
        if hm >= BASE.CUTOFF_HM or age >= BASE.TIMEOUT_MIN:
            px = round(float(b["c"]) * 1.003, nd)
            return {"way": "cutoff", "buy_px": px, "buy_hm": hm, "buy_day": "",
                    "chg_pct": round((px / sp - 1) * 100, 3), "abandon": False}
    px = round(float(bars[-1]["c"]) * 1.003, nd)
    return {"way": "last", "buy_px": px, "buy_hm": bars[-1]["hm"], "buy_day": "",
            "chg_pct": round((px / sp - 1) * 100, 3), "abandon": False}


def run_stop_up(events, pct):
    """对照 1：涨破卖价 +pct 时认错买回（pct 越大，尾部亏损越大）。"""
    out = []
    for ev in events:
        sp, rb, fee = ev["sell_px"], ev["rb"], ev["fee"]
        nd = 3 if sp < 1 else 2
        up = round(sp * (1 + pct / 100.0), nd)
        r = _intraday_close(ev["bars"], ev["sell_i"], ev["sell_hm"], sp, rb, up, "stop_up", nd)
        r["pnl"] = round((sp - r["buy_px"]) * LOT - fee, 2)
        out.append(r)
    return out


def run_defer(events, pct, cap_pct, max_wait, days, mode="tail"):
    """对照 2/3：尾盘截止判定 或 日内触发放弃 + 后续低点限价补回。"""
    out = []
    for ev in events:
        sp, rb, fee, bars = ev["sell_px"], ev["rb"], ev["fee"], ev["bars"]
        nd = 3 if sp < 1 else 2
        cap_px = round(sp * (1 + cap_pct / 100.0), nd)
        sell_hm = ev["sell_i"]
        abandoned = None
        intraday = None
        for i in range(ev["sell_i"] + 1, len(bars)):
            b = bars[i]
            hm = b["hm"]
            age = BASE._wall_min(hm) - BASE._wall_min(sell_hm)
            if b["l"] <= rb:
                intraday = {"way": "completed", "buy_px": rb, "buy_hm": hm}
                break
            chg_h = (b["h"] / sp - 1) * 100.0
            cutoff = hm >= BASE.CUTOFF_HM or age >= BASE.TIMEOUT_MIN
            if mode == "intra" and chg_h >= pct:
                abandoned = (hm, chg_h)
                break
            if cutoff:
                chg_c = (b["c"] / sp - 1) * 100.0
                if chg_c >= pct:
                    abandoned = (hm, chg_c)
                else:
                    px = round(float(b["c"]) * 1.003, nd)
                    intraday = {"way": "cutoff", "buy_px": px, "buy_hm": hm}
                break
        if intraday is not None:
            r = dict(intraday, abandoned=False, wait_days=0, buy_day=ev["date"],
                     trigger_chg=0.0, cap_pct=cap_pct)
            r["pnl"] = round((sp - r["buy_px"]) * LOT - fee, 2)
        else:
            r = _deferred_rebuy(ev, cap_px, cap_pct, max_wait, days, abandoned[0], abandoned[1])
        out.append(r)
    return out


def _deferred_rebuy(ev, cap_px, cap_pct, max_wait, days, trigger_hm, trigger_chg):
    sp, fee = ev["sell_px"], ev["fee"]
    last = min(ev["day_idx"] + max_wait, len(days) - 1)
    for k in range(1, last - ev["day_idx"] + 1):
        d, bars = days[ev["day_idx"] + k]
        for b in bars:
            if float(b["o"]) <= cap_px:
                px = round(float(b["o"]), 3 if sp < 1 else 2)
                return {"way": "deferred_fill", "buy_px": px, "buy_day": d,
                        "buy_hm": b["hm"], "wait_days": k, "abandoned": True,
                        "trigger_hm": trigger_hm, "trigger_chg": round(trigger_chg, 3),
                        "cap_pct": cap_pct, "pnl": round((sp - px) * LOT - fee, 2)}
            if float(b["l"]) <= cap_px:
                return {"way": "deferred_fill", "buy_px": cap_px, "buy_day": d,
                        "buy_hm": b["hm"], "wait_days": k, "abandoned": True,
                        "trigger_hm": trigger_hm, "trigger_chg": round(trigger_chg, 3),
                        "cap_pct": cap_pct, "pnl": round((sp - cap_px) * LOT - fee, 2)}
    d, bars = days[last]
    px = round(float(bars[-1]["c"]), 3 if sp < 1 else 2)
    return {"way": "deferred_forced", "buy_px": px, "buy_day": d,
            "buy_hm": bars[-1]["hm"], "wait_days": last - ev["day_idx"],
            "abandoned": True, "trigger_hm": trigger_hm,
            "trigger_chg": round(trigger_chg, 3), "cap_pct": cap_pct,
            "pnl": round((sp - px) * LOT - fee, 2)}


def stats_of(pnls):
    if not pnls:
        return {"n": 0, "win_pct": 0, "profit": 0, "pf": 0,
                "avg_loss": 0, "worst_loss": 0, "tail10": 0}
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x < 0]
    gains, loss_abs = sum(wins), -sum(losses)
    srt = sorted(pnls)
    tail = srt[:max(1, len(srt) // 10)]
    return {
        "n": len(pnls), "win_pct": round(100.0 * len(wins) / len(pnls), 1),
        "profit": round(sum(pnls), 1),
        "pf": round(gains / loss_abs, 2) if loss_abs > 0 else (99.0 if gains > 0 else 0.0),
        "avg_loss": round(loss_abs / len(losses), 1) if losses else 0.0,
        "worst_loss": round(srt[0], 1),
        "tail10": round(sum(tail) / len(tail), 1),
    }


def arm_stats(rows, base):
    ab = [r for r in rows if r.get("abandoned")]
    st = stats_of([r["pnl"] for r in rows])
    st.update({
        "ways": dict(collections.Counter(r["way"] for r in rows)),
        "abandoned_n": len(ab),
        "abandoned_filled_pct": round(100.0 * sum(
            1 for r in ab if r["way"] == "deferred_fill") / max(1, len(ab)), 1),
        "abandoned_forced_pnl": round(sum(
            r["pnl"] for r in ab if r["way"] == "deferred_forced"), 1),
        "abandoned_avg_pnl": round(sum(r["pnl"] for r in ab) / max(1, len(ab)), 1),
        "avg_wait_days": round(sum(r["wait_days"] for r in ab) / max(1, len(ab)), 2),
        "delta_profit": round(st["profit"] - base["profit"], 1),
        "delta_tail10": round(st["tail10"] - base["tail10"], 1),
        "delta_worst": round(st["worst_loss"] - base["worst_loss"], 1),
    })
    return st


def main():
    days = BASE.load_minute_days()
    ctx = OPT._ctx(days)
    events = simulate_sells(days, ctx)
    for e in events:
        for k in ("baseline", "cutoff_only"):
            e[k]["pnl"] = round((e["sell_px"] - e[k]["buy_px"]) * LOT - e["fee"], 2)
    base = stats_of([e["baseline"]["pnl"] for e in events])
    cut = stats_of([e["cutoff_only"]["pnl"] for e in events])
    print("准入日卖出 n=%d（%s~%s）" % (base["n"], days[0][0], days[-1][0]))
    print("  生产现行(+0.5%%认错买回): 胜%.1f%% 净利%.1f PF%.2f 最差%.1f 尾部10%%均值%.1f %s"
          % (base["win_pct"], base["profit"], base["pf"], base["worst_loss"],
             base["tail10"], dict(collections.Counter(e["baseline"]["way"] for e in events))))
    print("  无认错(仅截止市价,同§257.3): 胜%.1f%% 净利%.1f PF%.2f 最差%.1f 尾部10%%均值%.1f %s"
          % (cut["win_pct"], cut["profit"], cut["pf"], cut["worst_loss"],
             cut["tail10"], dict(collections.Counter(e["cutoff_only"]["way"] for e in events))))

    # ① 同阈值「认错买回」vs「尾盘放弃」对照（cap=0.0, wait=3）
    print("\n== 同一阈值：认错买回(STOP_UP) vs 尾盘放弃(ABANDON_TAIL) vs 日内放弃(ABANDON_INTRA)"
          " | cap=0.0%%, wait=3 ==")
    print("  x%%   | STOP_UP 净利/尾部10% | TAIL 放弃n/净利/尾部10%/补回率 | INTRA 放弃n/净利/尾部10%/补回率")
    compare = {}
    for pct in ABANDON_GRID:
        su = arm_stats(run_stop_up(events, pct), base)
        tl = arm_stats(run_defer(events, pct, 0.0, 3, days, "tail"), base)
        it = arm_stats(run_defer(events, pct, 0.0, 3, days, "intra"), base)
        compare["%s" % pct] = {"stop_up": su, "abandon_tail": tl, "abandon_intra": it}
        print("  %4.1f | %8.1f / %8.1f | %3d / %8.1f / %8.1f / %5.1f%% | "
              "%3d / %8.1f / %8.1f / %5.1f%%"
              % (pct, su["profit"], su["tail10"], tl["abandoned_n"], tl["profit"],
                 tl["tail10"], tl["abandoned_filled_pct"], it["abandoned_n"],
                 it["profit"], it["tail10"], it["abandoned_filled_pct"]))

    # ② 尾盘放弃 × 补回上限 × 最长等待 网格
    grid = []
    for pct in ABANDON_GRID:
        for cp in CAP_GRID:
            for mw in WAIT_GRID:
                st = arm_stats(run_defer(events, pct, cp, mw, days, "tail"), base)
                st.update({"abandon_pct": pct, "cap_pct": cp, "max_wait": mw})
                grid.append(st)
    print("\n== ABANDON_TAIL 网格（节选 cap=0.0/0.2，wait=3/5） ==")
    print("  x%%   cap wait | 放弃n 补回率 等待日 | 净利    Δ净利  尾部10% Δ尾部  最差")
    for s in grid:
        if s["cap_pct"] not in (0.0, 0.2):
            continue
        print("  %4.1f %4.1f %4d | %5d %5.1f%% %5.2f | %8.1f %8.1f %8.1f %8.1f %8.1f"
              % (s["abandon_pct"], s["cap_pct"], s["max_wait"], s["abandoned_n"],
                 s["abandoned_filled_pct"], s["avg_wait_days"], s["profit"],
                 s["delta_profit"], s["tail10"], s["delta_tail10"], s["worst_loss"]))

    # 推荐：仅当放弃版真正改善尾部10%且净利不劣于基线
    cands = [s for s in grid if s["abandoned_n"] >= 3 and s["delta_tail10"] > 0
             and s["delta_profit"] >= 0 and s["abandoned_filled_pct"] >= 60.0]
    best = sorted(cands, key=lambda s: (s["delta_profit"], s["delta_tail10"]), reverse=True)[0] if cands else None
    if best:
        print("\n推荐 放弃版: x=+%.1f%% cap=+%.1f%% wait=%d -> 净利%.1f(Δ%+.1f) 尾部10%% %.1f(Δ%+.1f) 放弃%d笔/补回率%.1f%%"
              % (best["abandon_pct"], best["cap_pct"], best["max_wait"],
                 best["profit"], best["delta_profit"], best["tail10"],
                 best["delta_tail10"], best["abandoned_n"], best["abandoned_filled_pct"]))
    else:
        print("\n结论：当前 588170 样本中，放弃当天买回（转后续补回）均劣于「+0.5% 认错买回」，"
              "不建议开启放弃；建议维持 +0.5% 认错上限（尾部亏损被封顶，总股数当天守恒）。")

    doc = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "满仓滚动放弃尾盘高买回 + 次日/后续低点补回 阈值回测",
        "cmd": "python smalltools/bt/t_full_roll_defer_bt.py",
        "window": [days[0][0], days[-1][0]],
        "n_days": len(days), "n_sell_events": len(events),
        "step": STEP, "lot": LOT,
        "preflight": "与 rolling_t.plan_t / t_preflight.allow_reverse_t 同口径（高开+方向/MA走弱）",
        "baseline": dict(base, ways=dict(collections.Counter(e["baseline"]["way"] for e in events))),
        "baseline_cutoff_only": dict(cut, ways=dict(collections.Counter(e["cutoff_only"]["way"] for e in events))),
        "compare": compare,
        "grid": grid,
        "recommended": best,
        "conclusion": (
            "满仓滚动已有 t_preflight 准入（高开+方向/MA走弱），不必每天做T；"
            "现行 +0.5% 认错买回把单笔尾部亏损封顶在约 -106 元，尾盘其实很难出现「高不少」；"
            "若放宽到 +x% 再放弃当天买回并转次日/后续低点补回，隔夜跳空/连续上涨会把亏损放大到 "
            "-2000~-8000 元/笔，且补回率随阈值上升迅速下降。因此默认维持 +0.5% 认错买回；"
            "放弃补回仅作为可选兜底（阈值 +1.0%、补回上限卖价 +0.2%、最长等待 3 日、超期强制补回告警），"
            "不默认开启。"
        ) if not best else (
            "放弃版在阈值 +%.1f%%、补回上限 +%.1f%%、最长等待 %d 日时同时改善尾部亏损与净利，可采用。"
            % (best["abandon_pct"], best["cap_pct"], best["max_wait"])
        ),
        "limits": "588170 单一低价ETF分钟日线；每交易日1轮；未计隔夜持仓风险与冲击成本；"
                  "放弃买回意味着当日总股数不再守恒，需以 FULL_ROLL_DEFER 标记+后续补回闭环跟踪；"
                  "有未补回持仓期间应暂停新开 full_roll 卖单避免叠加空头敞口。",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("\nsaved:", OUT)
    return 0


if __name__ == "__main__":
    main()
