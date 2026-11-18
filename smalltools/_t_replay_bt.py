# -*- coding: utf-8 -*-
"""做T 决策历史重放回测（2026-11-15）—— 验证 decide 闸 + _t_position 减仓加仓 的精准/盈亏比。

做法 = 事件研究（无未来函数）：
  对全样本宇宙每只票，按交易日步进（默认每 step 个交易日取样），对每一天 t：
    · 用截至 t 的日K（asof，绝不看未来）构造 decide(prev_close, open, state, snaps=asof)
        - 基线 = apply_resonance_gate=False + apply_ma20_gate=False（即「改前」口径）
        - 新   = 两闸都开（即这两天上的闸）
    · 同时用 _t_position.advice(snaps=asof, price=open, label=大盘三态, code, store) 出仓位建议
    · 前向收益：open[t+1] → open[t+H]（H=5/10/20），无未来函数；另记当日 open→close（T+0 口径）
  分桶对比：
    ① 做T 闸的精准度：基线会做T（T_BUY/RT_SELL）但被新闸拦成 HOLD 的天，
       其前向/T+0 收益是否显著更差？→ 「被拦组」收益 < 「放行组」说明闸在提精准。
    ② 减仓加仓的精准度：_t_position 给的 action 分桶（SELL_MORE/SELL/BUY_BACK/HOLD/T…），
       各桶前向收益是否与该动作方向一致（减仓桶偏负、加仓桶偏正）→ 验证「个股+大盘K线 减仓加仓」逻辑。
    ③ 朴素做T 策略盈亏：基线把所有 T 日都做 vs 新逻辑只做放行的，比较每笔 T 的期望盈亏（盈利口径）。

用法：
  python _t_replay_bt.py --step 5 --holds 5,10,20
  python _t_replay_bt.py --max-stocks 30 --step 10      # 快速抽样验证
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from _t_decision import decide, T_BUY, RT_SELL, HOLD, COST_PCT  # noqa: E402
from _t_position import advice as position_advice            # noqa: E402
import _kline_store as KS                                     # noqa: E402

# COST_PCT 在 _t_decision 里是「百分比」单位（0.3 = 0.3%），本脚本 intraday 是小数，
# 做T盈亏必须统一成小数口径，否则每笔会被多扣 ~30%（旧 bug：tpnl=-29%）。
COST = COST_PCT / 100.0


def idx_state(snaps):
    """大盘状态 → decide 的 state（BULLISH/OSCILLATION/BEARISH/CRASH）+ 三态 label。snaps 升序。"""
    closes = [s["close"] for s in snaps if s.get("close", 0) > 0]
    if len(closes) < 25:
        return "OSCILLATION", "中线"
    last = closes[-1]
    ma20 = sum(closes[-20:]) / 20.0
    ma60 = (sum(closes[-60:]) / 60.0) if len(closes) >= 60 else None
    ret5 = closes[-1] / closes[-6] - 1.0
    ret20 = (closes[-1] / closes[-21] - 1.0) if len(closes) > 21 else 0.0
    if ret5 <= -0.04 or (ma60 and last < ma60 and ret20 <= -0.05):
        label = "跌透"
    elif last > ma20 and (ma60 is None or ma20 > ma60) and ret20 >= 0.03:
        label = "强势"
    else:
        label = "中线"
    if ret5 <= -0.05:
        state = "CRASH"
    elif ret20 >= 0.03 and last > ma20 and (ma60 is None or ma20 > ma60):
        state = "BULLISH"
    elif ret20 <= -0.03:
        state = "BEARISH"
    else:
        state = "OSCILLATION"
    return state, label


def norm_bars(snaps):
    """store 的 snaps（多为降序）→ 升序 list[dict]，清洗坏点。

    清洗：kline_store 里高分红/煤炭股在除权日有「前复权加法复权」损坏（单根日涨跌 ±几百%）。
    按项目成熟口径（记忆 42949726）：日涨跌 >21% 视为损坏，丢弃该根；close<=0 丢弃。
    """
    raw = []
    for s in snaps:
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if c <= 0:
            continue
        try:
            o = float(s.get("open") or c)
        except (TypeError, ValueError):
            o = c
        try:
            h = float(s.get("high") or c)
        except (TypeError, ValueError):
            h = c
        try:
            l = float(s.get("low") or c)
        except (TypeError, ValueError):
            l = c
        try:
            v = float(s.get("volume") or 0)
        except (TypeError, ValueError):
            v = 0
        raw.append({"date": s.get("date"), "open": o, "high": h, "low": l,
                    "close": c, "volume": v})
    raw.sort(key=lambda x: (x["date"] is None, x["date"]))
    out = []
    for b in raw:
        # 基本 OHLC 自洽：high>=low>0，且 open/close 都在 [low,high] 内（容忍1%）
        if not (b["high"] >= b["low"] > 0):
            continue
        if not (b["low"] * 0.99 <= b["open"] <= b["high"] * 1.01
                and b["low"] * 0.99 <= b["close"] <= b["high"] * 1.01):
            continue  # 本体自洽破坏 = 加法复权损坏（close/open 不同比例）
        if b["open"] > 0 and abs(b["close"] / b["open"] - 1.0) > 0.21:
            continue  # 单根日内涨跌 >21% 不可能（A股极限约16%）→ 损坏丢弃
        out.append(b)
    return out


def load_universe(store, min_bars=250, max_stocks=0):
    uni = []
    for code, ent in store.items():
        if code.startswith("sh000") or code.startswith("sz399"):
            continue
        snaps = ent.get("snaps") or []
        if len(snaps) < min_bars:
            continue
        name = ent.get("name") or code
        if "ST" in (name or "").upper():
            continue
        uni.append((code, name, norm_bars(snaps)))
    if max_stocks and len(uni) > max_stocks:
        uni.sort(key=lambda x: x[0])
        uni = uni[:max_stocks]
    return uni


def _acc():
    return {"n": 0, "intraday": 0.0, "tpnl": 0.0,
            "fwd": defaultdict(lambda: [0.0, 0, 0])}  # hold -> [sum, n, wins]


def _up(d, intraday, tpnl, fwds):
    d["n"] += 1
    d["intraday"] += intraday
    d["tpnl"] += tpnl
    for h, r in fwds.items():
        if r is None:
            continue
        slot = d["fwd"][h]
        slot[0] += r
        slot[1] += 1
        if r > 0:
            slot[2] += 1


def _fmt_acc(d, holds):
    n = d["n"]
    if n == 0:
        return "n=0"
    parts = ["n=%d 当日T盈亏均值%.3f%%" % (n, 100 * d["tpnl"] / n)]
    for h in holds:
        sl = d["fwd"].get(h)
        if sl and sl[1]:
            parts.append("fwd%d均%.2f%%胜%.0f%%" % (h, 100 * sl[0] / sl[1], 100 * sl[2] / sl[1]))
    return " | ".join(parts)


def main():
    ap = argparse.ArgumentParser(description="做T 决策历史重放回测（decide 闸 + 减仓加仓）")
    ap.add_argument("--step", type=int, default=5, help="每 N 个交易日取样一次（默认 5）")
    ap.add_argument("--holds", default="5,10,20", help="前向收益持有窗口，逗号分隔")
    ap.add_argument("--min-bars", type=int, default=250, help="个股最少日K根数")
    ap.add_argument("--max-stocks", type=int, default=0, help="最多处理几只票（0=全部，抽样验证用）")
    ap.add_argument("--start", default="2020-01-01", help="回测起始日（asof>=该日才评估）")
    a = ap.parse_args()
    holds = [int(x) for x in a.holds.split(",") if x]
    step = max(1, a.step)
    t0 = time.time()

    print("⏳ 加载 kline_store ...")
    store = KS.load_store() or {}
    uni = load_universe(store, a.min_bars, a.max_stocks)
    print("   宇宙 %d 只 | step=%d | holds=%s | 起点%s" % (len(uni), step, holds, a.start))
    start_iso = a.start

    # gate 统计：baseline_action × (filtered/passed)
    gate = defaultdict(_acc)          # key: "buy_filt" / "buy_pass" / "sell_filt" / "sell_pass"
    # 朴素 T 策略盈亏（按是否过闸）
    naive_baseline = _acc()           # 所有基线 T 日都做
    naive_gated = _acc()              # 只做新逻辑放行的 T 日
    # 减仓加仓分桶
    pos = defaultdict(_acc)           # key=advice action

    total_days = 0
    for ci, (code, name, bars) in enumerate(uni):
        n = len(bars)
        # index 集合（用于快速 asof 切分）；bars 已升序
        # 计算大盘 idx_state 需要 sh000001 的 asof slice —— 只取一次
        idx_bars = norm_bars((store.get("sh000001") or {}).get("snaps") or [])
        for i in range(1, n):
            if i % step != 0:
                continue
            if i + 1 + max(holds) >= n:
                continue
            d0 = bars[i]["date"]
            if d0 is None or (start_iso and str(d0) < start_iso):
                continue
            total_days += 1
            # asof snaps（含当天）
            asof = bars[:i + 1]
            prev_close = bars[i - 1]["close"]
            open_t = bars[i]["open"]
            # 大盘 state/label（asof）
            idx_asof = [s for s in idx_bars if s["date"] is not None and s["date"] <= d0]
            if len(idx_asof) >= 20:
                state, label = idx_state(idx_asof)
            else:
                state, label = "OSCILLATION", "中线"
            # 基线 / 新 决策
            base = decide(prev_close, open_t, state, snaps=asof,
                          apply_resonance_gate=False, apply_ma20_gate=False)["action"]
            newa = decide(prev_close, open_t, state, snaps=asof,
                          apply_resonance_gate=True, apply_ma20_gate=True)["action"]
            # 仓位建议
            adv = position_advice(snaps=asof, price=open_t, label=label,
                                  code=code, store=store)
            act_p = adv.get("action")
            # 前向收益
            entry = bars[i + 1]["open"]
            intraday_raw = bars[i]["close"] / open_t - 1.0 if open_t > 0 else 0.0
            intraday = intraday_raw
            if abs(intraday) > 0.21:
                intraday = 0.0   # 残留坏点护栏（单日不可能 >21%）
            fwds = {}
            for h in holds:
                j = i + 1 + h
                if j < n and entry > 0:
                    r = bars[j]["open"] / entry - 1.0
                    fwds[h] = r if abs(r) < 0.5 else None
                else:
                    fwds[h] = None
            # 朴素 T 盈亏：T_BUY 盈利=intraday-cost；RT_SELL 盈利=-intraday-cost
            if base == T_BUY:
                tpnl = intraday - COST
                _up(naive_baseline, intraday, tpnl, fwds)
                grp = "buy_filt" if newa == HOLD else "buy_pass"
                _up(gate[grp], intraday, tpnl, fwds)
                if newa != HOLD:
                    _up(naive_gated, intraday, tpnl, fwds)
            elif base == RT_SELL:
                tpnl = -intraday - COST
                _up(naive_baseline, intraday, tpnl, fwds)
                grp = "sell_filt" if newa == HOLD else "sell_pass"
                _up(gate[grp], intraday, tpnl, fwds)
                if newa != HOLD:
                    _up(naive_gated, intraday, tpnl, fwds)
            # 减仓加仓分桶（所有评估日都记，看建议方向是否对齐后续走势）
            _up(pos[act_p], intraday, 0.0, fwds)

        if (ci + 1) % 50 == 0:
            print("   …已处理 %d/%d 只 | 已评估 %d 天 | 用时 %.1fs"
                  % (ci + 1, len(uni), total_days, time.time() - t0))

    print("\n" + "=" * 78)
    print("做T 决策历史重放回测结果（%s → 共评估 %d 天，无未来函数）" % (a.start, total_days))
    print("=" * 78)
    print("\n【① 做T 闸精准度】基线会做T 但被新闸(共振+MA20)拦下的天，其收益是否被拦对：")
    for tag, grp in (("正T T_BUY", "buy"), ("反T RT_SELL", "sell")):
        f = gate[grp + "_filt"]
        p = gate[grp + "_pass"]
        print("  · %s：被拦 %s" % (tag, _fmt_acc(f, holds)))
        print("          放行 %s" % _fmt_acc(p, holds))
        if f["n"] and p["n"]:
            df = (f["tpnl"] / f["n"] - p["tpnl"] / p["n"]) * 100
            print("          → 闸把每笔T期望盈亏 改 %+.3f%%（负=拦掉了更差的）" % df)

    print("\n【② 朴素做T 策略盈亏】改前(全做) vs 改后(只做放行的)：")
    print("  · 改前(所有基线T日都做)：%s" % _fmt_acc(naive_baseline, holds))
    print("  · 改后(只做新闸放行)：  %s" % _fmt_acc(naive_gated, holds))
    if naive_baseline["n"] and naive_gated["n"]:
        d = (naive_gated["tpnl"] / naive_gated["n"] - naive_baseline["tpnl"] / naive_baseline["n"]) * 100
        print("  → 每笔T期望盈亏 改 %+.3f%%；笔数 %d → %d（减频 %d%%）"
              % (d, naive_baseline["n"], naive_gated["n"],
                 100 * (1 - naive_gated["n"] / naive_baseline["n"])))

    print("\n【③ 减仓加仓精准度】_t_position.advice 各动作桶的前向收益（减仓桶应偏负、加仓桶应偏正）：")
    order = ["SELL_ALL", "SELL_MORE", "SELL", "T", "HOLD", "BUY_BACK"]
    keys = sorted(pos.keys(), key=lambda k: order.index(k) if k in order else 99)
    for k in keys:
        print("  · %-9s %s" % (k, _fmt_acc(pos[k], holds)))

    summary = {
        "total_days": total_days, "holds": holds, "step": step, "start": a.start,
        "gate": {k: {"n": v["n"], "tpnl_mean": (v["tpnl"] / v["n"] if v["n"] else None),
                     "fwd_mean": {h: (v["fwd"][h][0] / v["fwd"][h][1] if v["fwd"][h][1] else None)
                                  for h in holds}} for k, v in gate.items()},
        "naive_baseline": {"n": naive_baseline["n"],
                            "tpnl_mean": naive_baseline["tpnl"] / naive_baseline["n"] if naive_baseline["n"] else None},
        "naive_gated": {"n": naive_gated["n"],
                        "tpnl_mean": naive_gated["tpnl"] / naive_gated["n"] if naive_gated["n"] else None},
        "pos": {k: {"n": v["n"], "fwd_mean": {h: (v["fwd"][h][0] / v["fwd"][h][1] if v["fwd"][h][1] else None)
                                                 for h in holds}} for k, v in pos.items()},
    }
    out = os.path.join(HERE, "_records", "t_replay_bt_summary.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fp:
        json.dump(summary, fp, ensure_ascii=False, indent=1)
    print("\n✅ 汇总已写 %s（用时 %.1fs）" % (out, time.time() - t0))


if __name__ == "__main__":
    main()
