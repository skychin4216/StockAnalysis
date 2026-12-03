# -*- coding: utf-8 -*-
"""算法级 A/B：同一批走势样本，分别跑 持有 / 趋势跟随 / 倒金字塔减仓 / 只做T / 恐慌反弹 / 路由 / 空仓（2026-11-14）。

目的：校验 `_strategy_router.route()` 的「走势 → 算法」映射是不是真的选对（不是凭理论拍），
    并把每一格的**实测期望收益**补回路由表。

口径（与生产同源，避免漂移；脚本启动自检 stage 分档漂移数必须为 0）：
  · 走势档    = `_t_position.slope_stage` 同一套阈值（直接 import 常量）
  · 板块三态  = `_market_env.state3`（跌透/中线/强势），与 `_t_position.board_state` 同函数
  · 路由决策  = `_strategy_router.pick_algo`（从 route() 抽出的纯函数，改它=改生产）

分组：走势档 × 所属板块指数三态。入场 = 样本日收盘，全部扣 0.16% 双边成本（按暴露摊销）。

算法臂（表1/表2）：
  1. HOLD5      买入持有 5 日收盘卖（100% 暴露，基准）
  2. TREND      趋势跟随/海龟：收盘 < MA20 或满 10 日先到先出（跟踪止损）
  3. SCALE_OUT  倒金字塔减仓：当日卖 7 成，留 3 成跟 5 日 = 0.3 × f5（暴露 30%）
  4. T25        只做日内T（底仓不动 = f5 + T增益，按捕获 25% 日振幅的乐观假设）
  5. T10        同上但捕获 10%（保守假设）；做T平衡点见「需捕获多少 % 振幅才付清成本」
  6. PANIC_T1   恐慌反弹：当日收盘买、次日收盘卖（**1 日口径**，MAE 天然小，勿与 5 日臂直接比 ratio）
  7. ROUTER     路由当前会选的那套（按 keep 缩放收益与风险），用于直接和最优比较
  8. CASH       空仓

表4 是**条件规则专测**：只在路由真正触发的样本子集上，比较「路由给的动作」与「同子集的其他选择」，
    并给 `日均收益 = mean / 持有天数`，让 1 日口径（隔日卖）与 5 日口径可比。

指标：mean（本金收益率%）、win（胜率%）、mae（|持有期最大不利回撤|%）、
      ratio = mean / |mae|（单位风险收益，跨暴露可比；CASH=0）。
      表2 `*` = 全算法 ratio 最优（含带假设的 T 臂），`†` = 实测臂最优（HOLD5/TREND/SCALE_OUT）。

产出：data/_stats/algo_ab_bt.json
用法：python smalltools/bt/algo_ab_bt.py [--start 2018-01-01] [--step 3]
"""
import argparse
import io
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data", "_stats", "algo_ab_bt.json")

from t import t_position as TP # noqa: E402
from market import market_env as ME # noqa: E402
from screen.strategy_router import pick_algo  # noqa: E402

IDX = {"sh000001": "上证", "sh000688": "科创50", "sz399006": "创业板"}
COST = 0.16          # 双边成本 %
T_FRAC = 0.30        # 做T仓位占比
T_CAP_HI = 0.25      # 乐观捕获率
T_CAP_LO = 0.10      # 保守捕获率
T_CAP_ROUTER = 0.10  # ROUTER 臂里的 T 增益用保守值（不给路由送分）
MAX_HOLD_TREND = 10
MAE_FLOOR = 0.3      # ratio 分母下限，避免极小 MAE 把 ratio 放大
MIN_N = 200

ORDER = ["HOLD5", "TREND", "SCALE_OUT", "T25", "T10", "PANIC_T1", "ROUTER", "CASH"]
MEASURED = ["HOLD5", "TREND", "SCALE_OUT"]   # 同为 5 日口径，可直接比 ratio


def _ma(xs, i, n):
    if i + 1 < n:
        return None
    w = xs[i + 1 - n:i + 1]
    if any(v <= 0 for v in w):
        return None
    return sum(w) / float(n)


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def stage_at(closes, i):
    """与 `_t_position.slope_stage(closes[:i+1], price=closes[i])` 同式（启动时自检）。"""
    ma20 = _ma(closes, i, 20)
    ma20p = _ma(closes, i - 5, 20)
    ma20pp = _ma(closes, i - 10, 20)
    if not ma20 or not ma20p or not ma20pp:
        return None
    c = closes[i]
    sl = (ma20 / ma20p - 1.0) * 100.0
    prev = (ma20p / ma20pp - 1.0) * 100.0
    if c < ma20 and sl < TP.SLOPE_DOWN:
        return "破位"
    if sl > TP.SLOPE_UP:
        return "上涨加速" if (prev <= 0 or sl >= prev * TP.SLOPE_DECAY_RATIO) else "走平前兆"
    if sl < TP.SLOPE_DOWN:
        return "下行"
    return "走平"


def board_of(code):
    """与 `_t_position.board_index` 同映射。"""
    c = "".join(ch for ch in code if ch.isdigit())[-6:]
    if c[:3] in ("688", "689"):
        return "科创50"
    if c[:3] in ("300", "301"):
        return "创业板"
    return "上证"


def idx_state3_map(store, start):
    """各指数逐日三态（跌透/中线/强势），与生产 `board_state` 同一函数。"""
    out = {}
    for code, name in IDX.items():
        e = store.get(code)
        if not isinstance(e, dict):
            continue
        snaps = e.get("snaps") or []
        if len(snaps) < 70:
            continue
        m = {}
        for i in range(60, len(snaps)):
            d = snaps[i].get("date", "")
            if d < start:
                continue
            try:
                m[d] = (ME.state3(snaps[max(0, i - 74):i + 1]) or {}).get("label") or "中线"
            except Exception:  # noqa: BLE001
                continue
        out[name] = m
    return out


def _selfcheck(store):
    """自检：本脚本的 stage_at / board_of 与生产函数逐样本一致（防口径漂移）。"""
    import random
    bad = 0
    for code, e in list(store.items())[:40]:
        if not isinstance(e, dict) or code in IDX:
            continue
        snaps = e.get("snaps") or []
        if len(snaps) < 90:
            continue
        closes = [float(s.get("close") or 0) for s in snaps]
        for _ in range(4):
            i = random.randrange(70, len(closes) - 12)
            mine = stage_at(closes, i)
            try:
                prod = TP.slope_stage(snaps[:i + 1], price=closes[i]).get("stage")
            except Exception:  # noqa: BLE001
                prod = None
            if mine != prod:
                bad += 1
        if board_of(code) != TP.board_index(code)[1]:
            bad += 1
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2018-01-01")
    ap.add_argument("--step", type=int, default=3)
    a = ap.parse_args()

    from kline import kline_store as _kline_store 
    store = _kline_store.load_store() or {}
    drift = _selfcheck(store)
    states = idx_state3_map(store, a.start)

    buckets = {}   # (stage, idx_label, algo) -> [(ret, mae)]
    amps = {}      # (stage, idx_label) -> [amp]
    rcnt = {}      # (stage, idx_label) -> {router_algo: n}
    rules = {}     # rule -> arm -> [(ret, mae, days)]
    codes = 0
    for code, e in store.items():
        if not isinstance(e, dict) or code in IDX:
            continue
        snaps = e.get("snaps") or []
        if len(snaps) < 90:
            continue
        dates = [s.get("date", "") for s in snaps]
        closes = [float(s.get("close") or 0) for s in snaps]
        highs = [float(s.get("high") or 0) for s in snaps]
        lows = [float(s.get("low") or 0) for s in snaps]
        vols = [float(s.get("volume") or 0) for s in snaps]
        if closes[0] <= 0:
            continue
        codes += 1
        idx_name = board_of(code)
        smap = states.get(idx_name) or {}
        for i in range(70, len(closes) - 12, a.step):
            if dates[i] < a.start or closes[i] <= 0:
                continue
            stage = stage_at(closes, i)
            if not stage:
                continue
            ist = smap.get(dates[i]) or "未知"
            entry = closes[i]
            f5 = (closes[i + 5] / entry - 1.0) * 100.0
            f1 = (closes[i + 1] / entry - 1.0) * 100.0
            mae5 = (min(closes[i + 1:i + 6]) / entry - 1.0) * 100.0
            mae1 = (min(closes[i + 1:i + 2]) / entry - 1.0) * 100.0
            amp = _mean([(highs[j] - lows[j]) / closes[j] * 100.0
                         for j in range(i + 1, i + 6) if closes[j] > 0])

            # 趋势跟随：收盘 < MA20 或满 10 日，先到先出
            trend_ret, exit_j = None, min(i + MAX_HOLD_TREND, len(closes) - 1)
            for k in range(1, MAX_HOLD_TREND + 1):
                j = i + k
                if j >= len(closes):
                    break
                m = _ma(closes, j, 20)
                if m and closes[j] < m:
                    trend_ret, exit_j = (closes[j] / entry - 1.0) * 100.0, j
                    break
            if trend_ret is None:
                trend_ret = (closes[exit_j] / entry - 1.0) * 100.0
            mae_t = (min(closes[i + 1:exit_j + 1]) / entry - 1.0) * 100.0
            t_days = max(1, exit_j - i)

            # 做T增益：5 日 × 仓位 × 捕获率 × 日均振幅 − 成本
            t_hi = 5 * T_FRAC * T_CAP_HI * amp - 5 * COST * T_FRAC
            t_lo = 5 * T_FRAC * T_CAP_LO * amp - 5 * COST * T_FRAC
            t_rt = 5 * T_FRAC * T_CAP_ROUTER * amp - 5 * COST * T_FRAC

            # 路由会选什么（纯函数，与生产同源）
            ma20_i = _ma(closes, i, 20)
            ma60_i = _ma(closes, i, 60)
            pos60 = 0.5
            if len(closes) >= 60:
                w = closes[i - 59:i + 1]
                lo, hi = min(w), max(w)
                if hi > lo:
                    pos60 = (closes[i] - lo) / (hi - lo)
            above60 = bool(ma60_i and closes[i] >= ma60_i * TP.BREAK_MA60)
            vr = 0.0
            if i >= 5 and all(v > 0 for v in vols[i - 5:i + 1]):
                base_v = sum(vols[i - 5:i]) / 5.0
                vr = (vols[i] / base_v) if base_v > 0 else 0.0
            r_algo, r_keep = pick_algo(stage, ist, vr,
                                       pos60 if ma20_i else None, above60)[:2]

            def put(algo, ret, exposure, mae_pct):
                buckets.setdefault((stage, ist, algo), []).append(
                    (ret - COST * exposure, mae_pct * exposure))

            put("HOLD5", f5, 1.0, mae5)
            put("TREND", trend_ret, 1.0, mae_t)
            put("SCALE_OUT", 0.3 * f5, 0.3, mae5)
            put("T25", f5 + t_hi, 1.0, mae5)
            put("T10", f5 + t_lo, 1.0, mae5)
            put("PANIC_T1", f1, 1.0, mae1)
            put("CASH", 0.0, 0.0, 0.0)

            if r_algo in ("TREND_FOLLOW",):
                b_ret, b_mae, b_days = trend_ret, mae_t, t_days
            elif r_algo == "PANIC_REBOUND":
                b_ret, b_mae, b_days = f1, mae1, 1
            elif r_algo == "INTRA_T":
                b_ret, b_mae, b_days = f5 + t_rt, mae5, 5
            else:  # SCALE_OUT / LEFT_DIP_WAIT / STAND_ASIDE
                b_ret, b_mae, b_days = f5, mae5, 5
            put("ROUTER", r_keep * b_ret, r_keep, b_mae)

            amps.setdefault((stage, ist), []).append(amp)
            d = rcnt.setdefault((stage, ist), {})
            d[r_algo] = d.get(r_algo, 0) + 1

            # ── 条件规则专测（只在路由真正触发的子集上比）──
            heavy = vr >= TP.HEAVY_VOL

            def rput(rule, arm, ret, exposure, mae_pct, days):
                rules.setdefault(rule, {}).setdefault(arm, []).append(
                    (ret - COST * exposure, mae_pct * exposure, days))

            if stage == "破位":
                rule = "破位+放量" if heavy else "破位+未放量"
                rput(rule, "HOLD5", f5, 1.0, mae5, 5)
                rput(rule, "TREND", trend_ret, 1.0, mae_t, t_days)
                rput(rule, "CASH", 0.0, 0.0, 0.0, 0)
                if heavy:
                    rput(rule, "REBOUND_T1", f1, 1.0, mae1, 1)
                else:
                    rput(rule, "KEEP_6", 0.6 * f5, 0.6, mae5, 5)
            if above60 and ist == "跌透" and heavy and pos60 >= 0.6:
                rput("最危险格(MA60上方+跌透+放量滞涨)", "HOLD5", f5, 1.0, mae5, 5)
                rput("最危险格(MA60上方+跌透+放量滞涨)", "KEEP_1", 0.1 * f5, 0.1, mae5, 5)
                rput("最危险格(MA60上方+跌透+放量滞涨)", "CASH", 0.0, 0.0, 0.0, 0)
            if stage == "走平前兆":
                rput("走平前兆", "HOLD5", f5, 1.0, mae5, 5)
                rput("走平前兆", "SCALE_OUT", 0.3 * f5, 0.3, mae5, 5)
                rput("走平前兆", "TREND", trend_ret, 1.0, mae_t, t_days)
                rput("走平前兆", "CASH", 0.0, 0.0, 0.0, 0)
            if stage == "走平" and ist == "跌透":
                rput("走平+跌透", "HOLD5", f5, 1.0, mae5, 5)
                rput("走平+跌透", "SCALE_OUT", 0.3 * f5, 0.3, mae5, 5)
                rput("走平+跌透", "CASH", 0.0, 0.0, 0.0, 0)

    rows = []
    for (stage, ist, algo), v in buckets.items():
        if len(v) < MIN_N:
            continue
        rets = [x[0] for x in v]
        maes = [x[1] for x in v]
        m = _mean(rets)
        mm = abs(_mean(maes))
        rows.append({
            "stage": stage, "idx": ist, "algo": algo, "n": len(v),
            "mean": round(m, 3),
            "win": round(sum(1 for x in rets if x > 0) * 100.0 / len(rets), 1),
            "mae": round(mm, 3),
            "ratio": round(m / max(mm, MAE_FLOOR), 3),
        })
    cells = sorted({(r["stage"], r["idx"]) for r in rows})

    summary = []
    for stage, ist in cells:
        sub = {r["algo"]: r for r in rows if r["stage"] == stage and r["idx"] == ist}
        n = max((r["n"] for r in sub.values()), default=0)
        pool = {k: v for k, v in sub.items() if k != "CASH"}
        best = max(pool.values(), key=lambda r: r["ratio"]) if pool else None
        if best is None or best["ratio"] <= 0:
            best = sub.get("CASH")
        meas = [sub[k] for k in MEASURED if k in sub and sub[k]["mean"] > 0]
        best_m = max(meas, key=lambda r: r["ratio"]) if meas else sub.get("CASH")
        rt = sub.get("ROUTER")
        amp_m = _mean(amps.get((stage, ist)) or [0.0])
        breakeven = round(COST / amp_m * 100, 1) if amp_m > 0 else None
        cnt = rcnt.get((stage, ist)) or {}
        top_route = max(cnt.items(), key=lambda kv: kv[1])[0] if cnt else "—"
        summary.append({
            "stage": stage, "idx": ist, "n": n,
            "best": (best or {}).get("algo"), "best_mean": (best or {}).get("mean"),
            "best_ratio": (best or {}).get("ratio"),
            "best_measured": (best_m or {}).get("algo"),
            "best_measured_ratio": (best_m or {}).get("ratio"),
            "router_mean": (rt or {}).get("mean"), "router_ratio": (rt or {}).get("ratio"),
            "router_top_algo": top_route,
            "router_gap": round(((rt or {}).get("ratio") or 0.0)
                                - ((best_m or {}).get("ratio") or 0.0), 3),
            "amp": round(amp_m, 2), "t_breakeven": breakeven,
        })

    rule_rows = []
    for rule, arms in rules.items():
        line = {"rule": rule, "arms": {}}
        for arm, v in arms.items():
            if len(v) < MIN_N:
                continue
            rets = [x[0] for x in v]
            maes = [x[1] for x in v]
            days = _mean([x[2] for x in v])
            m = _mean(rets)
            mm = abs(_mean(maes))
            line["arms"][arm] = {
                "n": len(v), "mean": round(m, 3),
                "win": round(sum(1 for x in rets if x > 0) * 100.0 / len(rets), 1),
                "mae": round(mm, 3), "ratio": round(m / max(mm, MAE_FLOOR), 3),
                "days": round(days, 1),
                "daily": round(m / days, 3) if days > 0 else 0.0,
            }
        if line["arms"]:
            rule_rows.append(line)

    payload = {
        "meta": {"codes": codes, "start": a.start, "step": a.step, "cost": COST,
                 "t_frac": T_FRAC, "t_cap_hi": T_CAP_HI, "t_cap_lo": T_CAP_LO,
                 "t_cap_router": T_CAP_ROUTER, "max_hold_trend": MAX_HOLD_TREND,
                 "stage_drift": drift},
        "rows": rows, "summary": summary, "rules": rule_rows,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False, indent=1))

    # ── 控制台 ──────────────────────────────────────────────
    print("股票 %d 只 | %s 起 | 每 %d 日采样 | 成本 %.2f%%/笔 | 口径自检漂移 %d"
          % (codes, a.start, a.step, COST, drift))
    print("\n【表1】本金收益率 mean%（暴露已按仓位缩放，成本已摊销）")
    print("%-10s %-6s %7s %s" % ("走势档", "指数", "n",
                                 " ".join("%9s" % x for x in ORDER)))
    for stage, ist in cells:
        sub = {r["algo"]: r for r in rows if r["stage"] == stage and r["idx"] == ist}
        n = max((r["n"] for r in sub.values()), default=0)
        print("%-10s %-6s %7d %s" % (stage, ist, n, " ".join(
            "%9s" % (("%+.2f" % sub[k]["mean"]) if k in sub else "—") for k in ORDER)))

    print("\n【表2】单位风险收益 ratio = mean/|MAE|（同 5 日口径，>0 才值得承担风险）")
    print("%-10s %-6s %7s %s   %-14s %-14s %s" % (
        "走势档", "指数", "n", " ".join("%8s" % x for x in ORDER),
        "实测最优(†)", "全算法最优(*)", "做T平衡点"))
    for s in summary:
        stage, ist = s["stage"], s["idx"]
        sub = {r["algo"]: r for r in rows if r["stage"] == stage and r["idx"] == ist}
        pool = {k: v for k, v in sub.items() if k != "CASH"}
        best = max(pool.values(), key=lambda r: r["ratio"]) if pool else None
        if best is None or best["ratio"] <= 0:
            best = sub.get("CASH")
        meas = [sub[k] for k in MEASURED if k in sub and sub[k]["mean"] > 0]
        best_m = max(meas, key=lambda r: r["ratio"]) if meas else sub.get("CASH")
        line = []
        for k in ORDER:
            r = sub.get(k)
            if not r:
                line.append("%8s" % "—")
                continue
            mark = "*" if best and r["algo"] == best["algo"] else (
                "†" if best_m and r["algo"] == best_m["algo"] else " ")
            line.append("%8s" % ("%s%.2f" % (mark, r["ratio"])))
        print("%-10s %-6s %7d %s   %-14s %-14s %s%%" % (
            stage, ist, s["n"], " ".join(line),
            "%s %.2f" % ((best_m or {}).get("algo", "—"), (best_m or {}).get("ratio") or 0.0),
            "%s %.2f" % ((best or {}).get("algo", "—"), (best or {}).get("ratio") or 0.0),
            s["t_breakeven"] if s["t_breakeven"] is not None else "—"))

    print("\n【表3】路由 vs 实测最优（gap = 路由 ratio − 实测最优 ratio，负=路由选差）")
    print("%-10s %-6s %-14s %8s %8s %8s  %s" % (
        "走势档", "指数", "路由主选", "路由mean", "路由ratio", "最优ratio", "结论"))
    for s in summary:
        gap = s["router_gap"] or 0.0
        if not s["best_measured"]:
            verdict = "—"
        elif gap <= -0.05:
            verdict = "⚠ 路由偏弱，建议改走 %s" % (s["best_measured"])
        elif gap >= -0.001:
            verdict = "✓ 路由已是最优/持平"
        else:
            verdict = "· 略差 %.3f" % gap
        print("%-10s %-6s %-14s %+8.2f %8.2f %8.2f  %s" % (
            s["stage"], s["idx"], s["router_top_algo"], s["router_mean"] or 0.0,
            s["router_ratio"] or 0.0, s["best_measured_ratio"] or 0.0, verdict))

    print("\n【表4】条件规则专测（只在该规则真正触发的样本子集上比；日均=mean/持有天数，可跨 1日/5日 口径比）")
    for line in rule_rows:
        arms = line["arms"]
        n = max(v["n"] for v in arms.values())
        print("\n▸ %s  n=%d" % (line["rule"], n))
        print("   %-12s %8s %8s %8s %8s %8s" % ("动作", "mean%", "win%", "|MAE|%", "ratio", "日均%"))
        for arm in sorted(arms, key=lambda k: -arms[k]["mean"]):
            v = arms[arm]
            print("   %-12s %+8.2f %8.1f %8.2f %8.2f %+8.3f"
                  % (arm, v["mean"], v["win"], v["mae"], v["ratio"], v["daily"]))

    print("\n说明：* = 全算法 ratio 最优（T 臂含捕获率假设）；† = 实测臂最优（HOLD5/TREND/SCALE_OUT）；")
    print("      PANIC_T1 为 1 日口径，|MAE| 天然小，其 ratio 不与 5 日臂横比，请看表4的日均收益。")
    print("      做T平衡点 = 只需捕获该比例 % 的日均振幅就能付清成本（越低越容易做T）。")
    print("落盘 " + OUT)


if __name__ == "__main__":
    main()
