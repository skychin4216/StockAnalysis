# -*- coding: utf-8 -*-
"""PC 端「我的工作台」统一回测台（mirror APK 我的工作台 回测能力）。

对四大策略做历史回测：
  · 选股  —— 委托生产级回测 _bt_2020.py（中线/长线 walk-forward）
  · 做T  —— 被守护底线法：回踩底线买 / 跌破底线跑，留筹码降本（可叠 _dynamic_sell 纪律分档）
  · 解套  —— 被守护底线法：破底线全跑 / 企稳回买，相对持有的超额收益
  · 抄底  —— 实质性模块：连跌≥N / 超跌(RSI+距前高) 触发，持有 hold_days（mirror 直播「连跌≥8/超跌」+ 市场底买 60日+17%）

数据：data/kline_store.json（个股 2008+）；板块轮动见 _sector_momentum_backtest.py / _rotation_engine.py。
所有模型均「无未来函数」：信号只用 t 及之前数据。

用法：
  python _workbench.py --strategy dip --start 2015-06-01 --end 2016-12-31
  python _workbench.py --strategy trade --start 2020-01-01 --end 2026-01-01
  python _workbench.py --strategy unwind --start 2020-01-01 --end 2026-01-01
  python _workbench.py --strategy selection            # 委托 _bt_2020.py
"""
import os, sys, json, argparse, subprocess, math
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, HERE)
from _kline_store import load_store

STORE = load_store()
D = os.path.join(ROOT, "data")


def snaps_of(code):
    e = STORE.get(code)
    if not e:
        return []
    return e.get("snaps") or []


def in_window(snaps, start, end):
    return [s for s in snaps if start <= s["date"] <= end]


def close_at(snaps, date):
    for s in snaps:
        if s["date"] == date:
            return float(s.get("close") or 0)
    return None


# ============================================================
# 抄底回测（实质性）
# ============================================================
def backtest_dip(start, end, min_streak=8, drop_z=0.25, hold_days=40, min_bars=120):
    """连跌≥min_streak 或 超跌(距20日高≥drop_z 且 RSI14<30) 触发，持有 hold_days 交易日。"""
    import statistics
    recs = []
    for code, e in STORE.items():
        snaps = in_window(e.get("snaps") or [], start, end)
        if len(snaps) < min_bars:
            continue
        # 预计算 RSI14 与 20日高
        for i in range(20, len(snaps)):
            s = snaps[i]
            closes = [float(x["close"]) for x in snaps[i-19:i+1]]
            # 连跌
            streak = 0
            for j in range(i, max(0, i-30), -1):
                if float(snaps[j]["close"]) < float(snaps[j-1]["close"]):
                    streak += 1
                else:
                    break
            high20 = max(closes)
            drop = (high20 - float(s["close"])) / high20 if high20 else 0
            # RSI14
            gains = []; losses = []
            for j in range(i-13, i+1):
                d = float(snaps[j]["close"]) - float(snaps[j-1]["close"])
                (gains if d > 0 else losses).append(abs(d))
            rsi = 100 - 100/(1 + (sum(gains)/14)/(sum(losses)/14 + 1e-9)) if gains or losses else 50
            signal = (streak >= min_streak) or (drop >= drop_z and rsi < 30)
            if not signal:
                continue
            # 入场后 hold_days
            if i + hold_days >= len(snaps):
                continue
            ent = float(s["close"])
            ex = float(snaps[i + hold_days]["close"])
            if ent < 2.0 or ex < 2.0:
                continue
            recs.append((code, e.get("name"), s["date"], streak, round(drop*100, 1), ent, ex, ex/ent - 1))

    if not recs:
        return {"strategy": "dip", "n": 0, "note": "窗口内无信号"}
    rets = [r[7] for r in recs]
    # 缩尾：个别拆细/复权伪像仍可能让单笔畸高，统计用 ±100% 封顶
    rc = [min(max(x, -0.5), 1.0) for x in rets]
    wins = [r for r in rc if r > 0]
    mean = statistics.mean(rc)
    med = statistics.median(rc)
    pf = (sum(r for r in rc if r > 0) / len(wins)) / (abs(sum(r for r in rc if r < 0)) / (len(rc)-len(wins))) if wins and len(rc)-len(wins) else float('nan')
    print("\n===== 抄底回测 dip (连跌≥%d / 超跌≥%.0f%%&RSI<30, 持有%d日) =====" % (min_streak, drop_z*100, hold_days))
    print("区间 %s~%s  信号数 n=%d" % (start, end, len(recs)))
    print("胜率 %.1f%%  均值 %+.1f%%  中位数 %+.1f%%  盈亏比 %.2f" % (
        len(wins)/len(rets)*100, mean*100, med*100, pf))
    top = sorted(recs, key=lambda r: r[7], reverse=True)[:8]
    print("  最佳样例:")
    for r in top:
        print("   %s %s @%s 连跌%d 超跌%.0f%% 入场%.2f→%.2f %+.1f%%" % (r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]*100))
    return {"strategy": "dip", "n": len(recs), "win": len(wins)/len(rets), "mean": mean, "median": med, "pf": pf}


# ============================================================
# 做T / 解套 回测（被守护底线法：回踩底线买 / 跌破底线跑）
# 来源：smalltools/_cost_floor.stepping_floor（阶梯式底线，无未来函数）
# ============================================================
TOL = 0.015     # 底线容差
T_K = 5         # 底线至少连守 T_K 日才视为"有效支撑"
T_TAKE = 0.05    # 做T 止盈 +5%
T_STOP = 0.03    # 做T 破底线止损 3%

import statistics
from _cost_floor import stepping_floor
from _dynamic_sell import build_plan, atr14


def _ma20(closes):
    n = len(closes)
    ma = []
    for i in range(n):
        s = min(i + 1, 20)
        ma.append(sum(closes[max(0, i - 19 + j)] for j in range(s)) / s)
    return ma


def _overlap_features(snaps, i, win=10):
    """跨日成交带质量（无未来函数，仅用 [0..i] 前视窗口）。
    用户 2026-10-21 思路：做T 要好做，需「最低点 + 未来2日最高点」构成的区间有重叠，
    且重叠区成交量大；否则（下跌趋势、低越来越低、重叠小）不宜留部分做T。
    实现：用「3 日窗口带」(回溯 3 日近似用户的前视 2 日，避免未来函数) 代替相邻单日带——
    单日带几乎总重叠，多日共同带才会随「底部逐日下移」而萎缩，才能区分有无可交易区间。
    返回 (avg_overlap_ratio, vol_in_overlap_ratio, band_declining)：
      · avg_overlap_ratio 相邻 3 日带交集占日均振幅比（高=有稳定交易带；低=带在台阶式下移）
      · vol_in_overlap_ratio 重叠区累计成交量占比（高=重叠区有流动性；低=重叠区薄）
      · band_declining 窗口内 3 日带中枢是否逐段下移（低越来越低）
    """
    lo = [float(s["low"]) for s in snaps]
    hi = [float(s["high"]) for s in snaps]
    vo = [float(s.get("volume") or 0) for s in snaps]
    a = max(0, i - win + 1)

    def band(k):
        lo_ = lo[max(0, k - 2):k + 1]
        hi_ = hi[max(0, k - 2):k + 1]
        return min(lo_), max(hi_)

    ratios = []
    vol_in = 0.0
    tot_vol = 0.0
    for j in range(a, i):
        Lj, Hj = band(j)
        Ln, Hn = band(j + 1)
        b = max(Lj, Ln)
        t = min(Hj, Hn)
        if t <= b:
            continue
        rng = ((Hj - Lj) + (Hn - Ln)) / 2.0
        if rng <= 0:
            continue
        frac = (t - b) / rng
        ratios.append(frac)
        vol_in += (vo[j] + vo[j + 1]) * frac
        tot_vol += vo[j] + vo[j + 1]
    avg_ratio = statistics.mean(ratios) if ratios else 0.0
    vol_ratio = (vol_in / tot_vol) if tot_vol > 0 else 0.0
    centers = [(lo[k] + hi[k]) / 2.0 for k in range(a, i + 1)]
    # 带中枢相对窗口起点的跌幅（捕捉"低越来越低"的可持续下跌，而非小幅波动误判）
    c0 = centers[0] or 1.0
    band_declining = (centers[-1] - c0) / c0 < -0.03
    return avg_ratio, vol_ratio, band_declining


def _sim_floor_t(snaps, base_cost, use_dynamic=False, use_overlap=False):
    """做T（被守护底线法）：尽量留一点筹码。
    回踩底线(low<=floor*1.01)且底线已连守≥T_K日 + 上升段(收盘>MA20) → 低吸；
    反弹 +take% 或 跌破底线(low<entry_floor*(1-stop)) → 了结；做T 期间保留底仓。
    use_dynamic=True：仅用 _dynamic_sell 收紧「硬止损」(波动率 ATR 止损) + 第4日强制清仓，
    止盈目标仍用 T_TAKE（纪律分档改进的是「止损/持仓时长」，不是压低止盈）。
    返回 dict: {t_ret 做T总收益/初始市值, win T胜率, trips T次数}。
    注：假设在底线低吸、+take% 了结的「理想执行」，为上限估计。"""
    lows = [float(s["low"]) for s in snaps]
    closes = [float(s["close"]) for s in snaps]
    highs = [float(s["high"]) for s in snaps]
    n = len(snaps)
    f, ep, _ = stepping_floor(lows, TOL)
    ma20 = _ma20(closes)
    cash = 0.0; t_shares = 0.0; COST = 0.001; trips = 0; wins = 0
    entry = 0.0; entry_floor = 0.0; held = 0
    for i in range(20, n):
        c = closes[i]; lo = lows[i]; hi = highs[i]
        up = c > ma20[i]
        if t_shares > 0:
            take = T_TAKE; stop = T_STOP
            if use_dynamic:
                plan = build_plan(entry, "短线", min(held, 4), 1, atr=atr14(snaps, i))
                st = next((t for t in plan["tiers"] if t["kind"] == "stop"), None)
                if st:
                    stop = max(st["pct"] / 100.0, -0.15)   # 纪律分档仅收紧止损(波动率)
            exit_p = None
            if c >= entry * (1 + take):
                exit_p = entry * (1 + take)
            elif lo < entry_floor * (1 - stop):
                exit_p = entry_floor * (1 - stop)
            elif use_dynamic and held >= 4:
                exit_p = c
            if exit_p is not None:
                proceeds = exit_p * (1 - COST) * 20
                pnl = proceeds - entry * (1 + COST) * 20
                cash += proceeds; trips += 1; wins += (1 if pnl > 0 else 0)
                t_shares = 0.0
            else:
                held += 1
            continue
        if not up:
            continue
        if use_overlap:
            r, v, dec = _overlap_features(snaps, i)
            # 带中枢下移（低越来越低、未缩量企稳）→ 不建议留部分做T（用户 2026-10-21）
            if dec:
                continue
        if ep[i] >= T_K and lo <= f[i] * 1.01:
            entry = f[i]; entry_floor = f[i]; held = 0
            t_shares = 20.0; cash -= entry * 20 * (1 + COST)
    if t_shares > 0:
        exit_p = closes[-1]
        proceeds = exit_p * (1 - COST) * 20
        pnl = proceeds - entry * (1 + COST) * 20
        cash += proceeds; trips += 1; wins += (1 if pnl > 0 else 0)
    base_val = base_cost * 100
    t_ret = cash / base_val if base_val else 0.0
    return {"t_ret": t_ret, "win": (wins / trips if trips else 0.0), "trips": trips}


def _sim_floor_unwind(snaps, base_cost, use_overlap=False):
    """解套（被守护底线法）：不等被套，跌破底线就全跑，企稳后再回买。
    与做T 的关键区别（用户 2026-10-21）：解套可先全部卖出（尤其下跌趋势），等
    新底线守住 + 站上 MA20 再买回。度量=相对「一直持有」的超额收益（正=成功逃顶/降本）。"""
    lows = [float(s["low"]) for s in snaps]
    closes = [float(s["close"]) for s in snaps]
    n = len(snaps)
    f, ep, downs = stepping_floor(lows, TOL)
    down_set = set(downs)
    ma20 = _ma20(closes)
    pos = 1.0          # 1=持100股, 0=空仓
    cash = 0.0
    for i in range(20, n):
        c = closes[i]; lo = lows[i]
        if pos > 0.5:
            if use_overlap and i not in down_set:
                r, v, dec = _overlap_features(snaps, i)
                # 带中枢下移（一直跌、底部越来越低）→ 提前清仓（不等破底线，用户 2026-10-21）
                if dec:
                    cash += 100.0 * c; pos = 0.0
                    continue
            if i in down_set:                      # 跌破底线 → 全跑（不等套牢）
                cash += 100.0 * c; pos = 0.0
        else:
            if ep[i] >= T_K and lo <= f[i] * 1.01 and c > ma20[i]:
                cash -= 100.0 * c; pos = 1.0        # 企稳回买
    value = pos * 100.0 * closes[-1] + cash
    hold = 100.0 * closes[-1]
    return min(max((value - hold) / hold, -0.8), 1.0)


def backtest_trade(start, end, use_dynamic=False, min_bars=250, downtrend=False, use_overlap=False):
    """做T（被守护底线法）：回踩底线买、跌破底线跑，留筹码。报告 T 回合统计（准确率=胜率）。
    downtrend=True：仅保留窗口内真正下跌段（末值较起点跌≥5%）的票——做T 在下跌段本就难做，
    用于对照「震荡/上升段做T、震荡下行解套」的 regime 区分（呼应 2026-10-21 用户口径）。"""
    import statistics
    rets = []; wins = []; trips = []
    for code, e in STORE.items():
        snaps = in_window(e.get("snaps") or [], start, end)
        snaps = [s for s in snaps if all(float(s.get(k) or 0) > 0 for k in ("close", "high", "low"))]
        if len(snaps) < min_bars:
            continue
        base = float(snaps[0]["close"])
        if base <= 0:
            continue
        if downtrend:
            cl = [float(s["close"]) for s in snaps]
            if cl[-1] >= cl[0] * 0.95:
                continue
        r = _sim_floor_t(snaps, base, use_dynamic, use_overlap)
        rets.append(r["t_ret"]); wins.append(r["win"]); trips.append(r["trips"])
    if not rets:
        return {"strategy": "trade", "n": 0}
    tag = "被守护底线法" + (" + _dynamic_sell 纪律分档" if use_dynamic else "") + ("·下跌段" if downtrend else "") + ("·overlap" if use_overlap else "")
    yrs = max(1.0, (len(snaps) - 20) / 252.0) if snaps else 1.0
    print("\n===== 做T回测 trade (%s: 回踩底线买/跌破底线跑, 留筹码) =====" % tag)
    print("股票数 n=%d  平均T胜率 %.1f%%  平均单次T收益 %+.2f%%  年化T收益 %+.2f%%  均T次数 %.0f"
          % (len(rets), statistics.mean(wins) * 100,
             statistics.mean([x * 100 for x in rets]) / max(1, statistics.mean(trips)),
             statistics.mean(rets) * 100 / yrs, statistics.mean(trips)))
    return {"strategy": "trade", "n": len(rets)}


# ============================================================
# 解套回测（被守护底线法：破底线全跑 / 企稳回买，相对持有的超额收益）
# ============================================================
def backtest_unwind(start, end, min_bars=250, downtrend=False, use_overlap=False):
    """解套核心=跌破底线就跑（不等套牢），企稳后回买。度量相对「一直持有」的超额收益。"""
    import statistics
    reds = []
    for code, e in STORE.items():
        snaps = in_window(e.get("snaps") or [], start, end)
        snaps = [s for s in snaps if all(float(s.get(k) or 0) > 0 for k in ("close", "high", "low"))]
        if len(snaps) < min_bars:
            continue
        base = float(snaps[0]["close"])
        if base <= 0:
            continue
        if downtrend:
            cl = [float(s["close"]) for s in snaps]
            if cl[-1] >= cl[0] * 0.95:   # 仅留下跌段（窗口末较起点跌≥5%）
                continue
        reds.append(_sim_floor_unwind(snaps, base, use_overlap))
    if not reds:
        return {"strategy": "unwind", "n": 0}
    tag = "被守护底线法(破底线全跑/企稳回买)" + ("·下跌段" if downtrend else "") + ("·overlap" if use_overlap else "")
    print("\n===== 解套回测 unwind (%s) =====" % tag)
    print("股票数 n=%d  平均超额收益 %+.2f%%  超额>0 占比 %.1f%%" % (
        len(reds), statistics.mean(reds) * 100,
        (sum(1 for x in reds if x > 0) / len(reds)) * 100))
    return {"strategy": "unwind", "n": len(reds), "mean_red": statistics.mean(reds)}


# ============================================================
# 选股回测（委托生产级 _bt_2020.py）
# ============================================================
def backtest_selection():
    print("\n===== 选股回测 selection（委托 _bt_2020.py 中线/长线 walk-forward）=====")
    cmd = [sys.executable, os.path.join(HERE, "_bt_2020.py"),
           "--types", "中线,长线", "--months", "81", "--sample", "4", "--per-signal"]
    try:
        subprocess.run(cmd, cwd=ROOT, check=True)
    except Exception as ex:
        print("调用 _bt_2020.py 失败：", ex)
    return {"strategy": "selection", "delegated": "_bt_2020.py"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", required=True, choices=["dip", "trade", "unwind", "selection"])
    ap.add_argument("--start", default="2015-06-01")
    ap.add_argument("--end", default="2016-12-31")
    ap.add_argument("--hold", type=int, default=40)
    ap.add_argument("--dynamic", action="store_true",
                    help="做T 叠加 _dynamic_sell 纪律分档（波动率止损+第4日强制清仓）")
    ap.add_argument("--downtrend", action="store_true",
                    help="仅保留窗口内下跌段（末值较起点跌≥5%）的票：做T 看难做程度 / 解套看逃顶价值")
    ap.add_argument("--overlap", action="store_true",
                    help="做T/解套叠加 overlap 成交带质量门控（用户 2026-10-21：下跌趋势无稳定成交带则不做T/提前清仓）")
    args = ap.parse_args()
    if args.strategy == "dip":
        backtest_dip(args.start, args.end, hold_days=args.hold)
    elif args.strategy == "trade":
        backtest_trade(args.start, args.end, use_dynamic=args.dynamic,
                       downtrend=args.downtrend, use_overlap=args.overlap)
    elif args.strategy == "unwind":
        backtest_unwind(args.start, args.end, downtrend=args.downtrend, use_overlap=args.overlap)
    elif args.strategy == "selection":
        backtest_selection()


if __name__ == "__main__":
    main()
