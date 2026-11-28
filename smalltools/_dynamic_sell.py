# -*- coding: utf-8 -*-
"""动态卖出价引擎（用户 2026-09-24 ②）
把静态 -3% 止损 升级为：时间段 × 大盘/板块状态 × 仓位分档 的「动态卖出计划」。

设计原则（用户口述 + 统计结论）：
- 容忍窗口 = 最多 5 个交易日（day 0..4），第 4 日收盘「强制清仓」（不再扛）。
- 首日 T+0 无重大利空 → 不设置过低止损线：低开往往 9:40 后回升，
  故 09:40-10:30 设「反弹了结」档（回本 +0.5%~1% 出 1/N 仓），硬止损仅兜底。
- 大盘 / 板块突发变差 → 收紧止损、提前出仓（severe 模式）。
- 多手仓位 → 分档挂不同价格 / 不同时段（摊薄冲击、留子弹），每档 qty_frac=1/N。

统计依据（见 _sl_tune.py 2026-09-24）：
- 短线（5 日近随机池）应紧止损 -3~-5；
- 中线/长线（已精选 walk-forward 池，胜率 75%+）应松止损 -12，紧止损反而砍赢家。
→ 短线硬止损：优先 ATR×3 波动率止损（_atr_stop_backtest 实证优于固定-3），夹在[-15%,-2%]；
  中线/长线给 -12 兜底 + 高位了结。

用法：
  python _dynamic_sell.py plan --entry 10.0 --period 短线 --day 0 --lots 3 \
        --mkt -1.2 --sector -2.5
  python _dynamic_sell.py demo
"""
import argparse
import json

# ── 阈值常量（可调） ────────────────────────────────────────────────────────
MAJOR_BAD_MARKET = -1.5    # 大盘开盘涨跌 ≤ 此值 = 明显走弱
MAJOR_BAD_SECTOR = -2.0   # 板块开盘涨跌 ≤ 此值 = 板块变差
SLOTS = ["09:30-09:40", "09:40-10:30", "10:30-14:30", "14:30-15:00"]

PERIOD_MAP = {
    "短线": "SHORT", "中线": "MID", "长线": "LONG",
    "SHORT": "SHORT", "MID": "MID", "LONG": "LONG",
}
# 各周期「硬止损」基线（%）
BASE_STOP = {"SHORT": -3.0, "MID": -12.0, "LONG": -12.0}

# 持有日 → (硬止损%, 反弹了结低%, 反弹了结高%)  ；窗口越后越紧
DAY_TABLE_SHORT = {0: (-3.0, 0.5, 1.0), 1: (-1.5, 0.5, 1.5),
                   2: (-2.0, 1.0, 2.0), 3: (-2.5, 1.0, 2.5), 4: (-3.0, 1.5, 3.0)}
DAY_TABLE_LONG = {0: (-12.0, 3.0, 6.0), 1: (-8.0, 3.0, 6.0),
                  2: (-9.0, 4.0, 8.0), 3: (-10.0, 4.0, 8.0), 4: (-11.0, 5.0, 10.0)}

# ATR 波动率止损（2026-09-24 ③，来自 _atr_stop_backtest 实证）：
#   短线（5日近随机池）固定-3% 胜率仅41%、累计+158950%；
#   ATR×k 越长越好（让赢家跑），ATR×3 累计+359592%、胜率51.3%、均值+6.92% 最优。
#   → 硬止损改用 -ATR_MULT×ATR%（波动越大止损越宽，避免切赢家），并夹在 [MIN,MAX]。
ATR_MULT = 3.0
ATR_STOP_MIN = -15.0     # 波动止损下限（最负，防高波动票过松，仍可控）
ATR_STOP_MAX = -2.0      # 波动止损上限（最紧，防低波动票被切太狠）
# 夹紧公式：atr_stop = max(ATR_STOP_MIN, min(ATR_STOP_MAX, -ATR_MULT*atr))


def atr14(snaps, idx):
    """入场前 ATR(14)，返回 ATR 绝对值（与原 close 同量纲）；idx<14 返回 None。"""
    if idx is None or idx < 14:
        return None
    trs = []
    for j in range(idx - 13, idx + 1):
        h, l, c = snaps[j]["high"], snaps[j]["low"], snaps[j]["close"]
        pc = snaps[j - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / len(trs)


def _day_params(period, day, severe, atr=None):
    """返回 (硬止损%, 反弹低%, 反弹高%, severe)。atr=入场 ATR（绝对值）时短线用波动率止损。"""
    d = min(int(day), 4)
    if period == "SHORT":
        stop, tp_lo, tp_hi = DAY_TABLE_SHORT[d]
        if atr is not None and atr > 0:
            atr_stop = max(ATR_STOP_MIN, min(ATR_STOP_MAX, -ATR_MULT * atr))
            stop = atr_stop
    else:
        stop, tp_lo, tp_hi = DAY_TABLE_LONG[d]
    if severe:                       # 重大利空 / 大盘+板块双杀 → 收紧
        stop = max(stop, -2.0)      # 不允许亏更多（向 -2.0 收）
        tp_lo, tp_hi = tp_lo * 0.4, tp_hi * 0.4
    return stop, tp_lo, tp_hi


def _ladder(period, day, stop, tp_lo, tp_hi, severe, last_day, stop_note=None):
    """返回当日价格阶梯（按时间→价格排序的档位列表，不含 qty_frac）。

    stop_note：止损档的说明覆盖（2026-10-30 §26：贴前低买入时改用「破前低」口径）。
    """
    if period == "SHORT":
        if severe:
            lad = [
                ("09:30-09:40", stop, "硬止损兜底（急跌才出，不恐慌）"),
                ("09:40-10:30", -2.0, "大盘/板块双杀：跌-2%% 减仓"),
                ("10:30-14:30", tp_lo, "弱反弹+%.1f%% 即了结" % tp_lo),
                ("14:30-15:00", -1.5, "尾盘轻止损防隔夜缺口"),
            ]
        else:
            lad = [
                ("09:30-09:40", stop, "低开观察：仅硬止损触发才出，不杀跌"),
                ("09:40-10:30", tp_lo, "9:40后回升回本+%.1f%% 出了结" % tp_lo),
                ("09:40-10:30", -2.0, "同窗跌-2%% 减仓"),
                ("10:30-14:30", tp_hi, "走强至+%.1f%% 再出1档" % tp_hi),
                ("14:30-15:00", -1.5, "尾盘轻止损防隔夜缺口（未了结部分）"),
            ]
    else:  # 中长线：宽松，主要 -12 兜底 + 高位了结
        lad = [
            ("09:30-09:40", stop, "中长线硬止损%.0f%%兜底" % stop),
            ("10:30-14:30", tp_hi, "走强至+%.1f%% 了结1档" % tp_hi),
            ("14:30-15:00", stop, "尾盘硬止损兜底"),
        ]
    if stop_note and lad:
        slot0, pct0, _old = lad[0]
        lad[0] = (slot0, pct0, stop_note)
    if last_day:
        # 第 4 日：收盘强制清仓（5 日容忍到期），覆盖最后一档
        lad[-1] = ("14:30-15:00", 0.0, "5日容忍到期：收盘强制清仓")
    return lad


def build_plan(entry, period="SHORT", day=0, lots=1,
               mkt_open_chg=0.0, sector_open_chg=None, bad_news=False, atr=None,
               prev_low=None, bear_rebound=False, peak=None, trailing_pct=3.0):
    """核心：生成动态卖出计划。

    entry         买入价（计划入场价）
    period        周期中文或英文
    day           持有第几个交易日（0..4）
    lots          分档手数（N 手 → N 档不同价格）
    mkt_open_chg  大盘开盘涨跌%（代理：用上证昨收vs今收；实盘用次日开盘）
    sector_open_chg 板块开盘涨跌%（None=未知，按正常处理）
    bad_news      重大利空（大盘或板块级）标志
    bear_rebound  True=熊市超跌反弹票，强制「弹了就跑」档（峰值止盈 +0.5~1% + 紧止损 -3%，固定、不用波动率止损）
    peak          §112③ 持仓期间最高价（有值时追加「回落止盈」档：从峰值回撤 trailing_pct% 即走）
    trailing_pct  回落止盈回撤阈值（默认3%）
    返回 dict: {period, day, severe, lots, tiers:[{slot,kind,pct,price,qty_frac,note}]}
    """
    if bear_rebound:
        # 2026-11-03 用户口径：熊市超跌反弹票「弹了就跑」——短跌长涨，死拿会被 fwd5 阴跌吞掉，
        # 必须快进快出（`_bear_rebound_bt`/`_bear_sector_bt`：深跌超跌峰值口径 94%、fwd5 常仍阴跌）。
        # 固定「峰值止盈 +0.5~1% + 紧止损 -3%」，不用 ATR 波动率止损（确定性优先），不管周期档位。
        period = "SHORT"
        atr = None
        day = 0
    period = PERIOD_MAP.get(period, "SHORT")
    mkt_bad = mkt_open_chg <= MAJOR_BAD_MARKET
    sec_bad = (sector_open_chg is not None) and (sector_open_chg <= MAJOR_BAD_SECTOR)
    severe = bool(bad_news) or (mkt_bad and sec_bad)
    stop, tp_lo, tp_hi = _day_params(period, day, severe, atr)
    last_day = (int(day) >= 4)
    # 2026-10-30 §26：贴前低买入的票，收盘跌破前低 -1% 才是真正失效 → 优先于固定百分比止损
    break_note = None
    break_stop = None
    if prev_low and entry and prev_low > 0:
        pl_pct = round((prev_low * 0.99 / entry - 1) * 100, 2)
        break_stop = round(prev_low * 0.99, 2)
        if stop < pl_pct < 0:
            stop = pl_pct
            break_note = ("破前低 %.2f（-1%%）止损：§26 实测 58%% 会继续破低，"
                          "破位后不补仓不摊薄" % prev_low)
    lad = _ladder(period, day, stop, tp_lo, tp_hi, severe, last_day, stop_note=break_note)

    n = max(1, int(lots))
    m = len(lad)
    first_tp = next((i for i, (_, pct, _) in enumerate(lad) if pct > 0), None)
    if n <= m:
        if n == 1:
            idxs = [first_tp if first_tp is not None else m // 2]
        else:
            idxs = [int(round(i * (m - 1) / (n - 1))) for i in range(n)]
            # 保证含至少一个反弹了结(tp)档：把中间档换成首个 tp（用户最在意的 +0.5~1%）
            if first_tp is not None and first_tp not in idxs:
                idxs[len(idxs) // 2] = first_tp
        tiers_raw = [lad[i] for i in sorted(set(idxs))]
        frac = round(1.0 / n, 4)
    else:
        tiers_raw = list(lad)
        frac = round(1.0 / n, 4)

    tiers = []
    for (slot, pct, note) in tiers_raw:
        kind = "force" if pct == 0.0 else ("tp" if pct > 0 else "stop")
        tiers.append({
            "slot": slot, "kind": kind, "pct": round(pct, 2),
            "price": round(entry * (1 + pct / 100.0), 2),
            "qty_frac": frac, "note": note,
        })
    if n > m:   # 手数多于档位：补一档「收盘强制清仓」吸收余量
        rem = round(1.0 - sum(t["qty_frac"] for t in tiers), 4)
        if rem > 0:
            tiers.append({"slot": "14:30-15:00", "kind": "force", "pct": 0.0,
                          "price": round(entry, 2), "qty_frac": rem,
                          "note": "余量收盘强制清仓"})

    # §112③ 三轨止盈之「回落止盈」：peak 存在时，从峰值回撤 trailing_pct% 立即兑现，
    # 防止浮盈全部回吐（v2.0 文档 B7：不达目标永不止盈是危险漏洞）。
    trail_stop = None
    if peak and float(peak) > float(entry):
        trail_price = float(peak) * (1 - trailing_pct / 100.0)
        trail_pct = round((trail_price / entry - 1) * 100, 2)
        if trail_pct > 0:   # 回落止盈价仍高于成本才有意义
            trail_stop = round(trail_price, 2)
            # P1修：原档位 qty_frac 之和=1.0，追加前先缩放到 0.5，保持总量守恒（selfcheck 不变量）
            for t in tiers:
                t["qty_frac"] = round(float(t.get("qty_frac") or 0) * 0.5, 4)
            tiers.append({"slot": "回落止盈", "kind": "trail_tp", "pct": trail_pct,
                          "price": trail_stop, "qty_frac": 0.5,
                          "note": "从峰值%.2f回撤%.1f%%即兑现50%%（防浮盈回吐）"
                                  % (float(peak), trailing_pct)})
    return {"period": period, "day": int(day), "severe": severe,
            "lots": n, "entry": round(entry, 2), "tiers": tiers,
            "prev_low": prev_low, "break_stop": break_stop,
            "trail_stop": trail_stop,
            "no_add_after_break": bool(break_note)}


def _fmt_plan(plan):
    lines = ["周期=%s 持有日=%d 手数=%d severe=%s 入场=%.2f"
             % (plan["period"], plan["day"], plan["lots"], plan["severe"], plan["entry"])]
    lines.append("%-14s %-5s %8s %7s %8s  %s" %
                 ("时段", "类型", "价格", "幅度%", "仓位比", "说明"))
    for t in plan["tiers"]:
        lines.append("%-14s %-5s %8.2f %7.2f %8.2f  %s" %
                     (t["slot"], t["kind"], t["price"], t["pct"], t["qty_frac"], t["note"]))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="动态卖出价引擎")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("plan")
    p.add_argument("--entry", type=float, required=True)
    p.add_argument("--period", default="短线")
    p.add_argument("--day", type=int, default=0)
    p.add_argument("--lots", type=int, default=1)
    p.add_argument("--mkt", type=float, default=0.0)
    p.add_argument("--sector", type=float, default=None)
    p.add_argument("--bad", action="store_true")
    p.add_argument("--atr", type=float, default=None,
                   help="入场 ATR(14) 绝对值；提供则短线硬止损改用 -ATR_MULT×ATR%（波动率止损）")
    p.add_argument("--json", action="store_true")
    d = sub.add_parser("demo")
    args = ap.parse_args()
    if args.cmd == "plan":
        plan = build_plan(args.entry, args.period, args.day, args.lots,
                          args.mkt, args.sector, args.bad, args.atr)
        print(json.dumps(plan, ensure_ascii=False) if args.json else _fmt_plan(plan))
    elif args.cmd == "demo":
        scenarios = [
            ("正常（大盘平、板块未知）", 10.0, "短线", 0, 3, 0.0, None, False),
            ("大盘弱+板块杀（双杀）", 10.0, "短线", 0, 3, -1.8, -2.6, False),
            ("重大利空", 10.0, 0, 2, -0.5, -1.0, True),
            ("第4日末日强制清仓", 10.0, "短线", 4, 3, 0.3, None, False),
            ("中线（松止损-12）", 10.0, "中线", 1, 1, -0.8, None, False),
        ]
        for title, *a in scenarios:
            print("\n=== %s ===" % title)
            print(_fmt_plan(build_plan(*a)))
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
