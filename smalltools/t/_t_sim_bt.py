# -*- coding: utf-8 -*-
"""持仓做T成本下降回测（2026-10-14 新增）。

针对 data/_holdings.json 的实仓（成本/数量），用 kline_store 历史日K 滚动模拟做T，
直接衡量算法对**持仓均价**的真实下降效果（取代「同日双边界触达率」那种不现实口径）。

执行模型（限价单、无未来函数）：
  · 每日用截至当日的近 ctx 根日K 调 _t_range.predict_range 得到次日 pred_low/pred_high；
  · 正T（默认，持仓份额不变）：挂 pred_low 低吸 → 其后 max_hold 日内最低触及即买入 t_qty；
    再挂 pred_high 高抛 → 其后 max_hold 日内最高触及即卖出，了结本轮；超时收盘平（不裸多）。
  · 反T（--mode auto 且近5日涨>3%）：挂 pred_high 高抛 → 其后买回 pred_low。
  · 每轮收益 P=(卖-买)*t_qty-成本，持仓均价=(旧均价*股数-P)/股数（做T降成本标准算法）。
  · 下跌中禁T闸门(--gate，默认开)：近5日跌>4% 或 当日跳空低开>2% → 取消挂单，已持T股收盘强平。

用法：
  python smalltools/t/_t_sim_bt.py                      # 默认针对全部实仓
  python smalltools/t/_t_sim_bt.py --code 600460       # 单只
  python smalltools/t/_t_sim_bt.py --no-gate           # 关闭下跌禁T闸门作对照
  python smalltools/t/_t_sim_bt.py --entry .008 --tgt .02 --tqr .35 --maxhold 4
"""
import os
import sys
import json
import argparse

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

from _kline_store import load_store


def _snaps_of(code, n=999999):
    st = load_store()
    prefix = "sh" if code.startswith(("6", "9", "5")) else "sz"
    full = prefix + code
    ent = st.get(full) or st.get(code) or {}
    bars = (ent.get("snaps") if isinstance(ent, dict) else ent) or []
    return bars[-n:]


def simulate(code, avg0, qty0, start="2025-01-01", entry=0.01, tgt=0.02,
             tqr=0.3, maxhold=3, cost=0.15, ctx=20, gate=True, mode="正T", tstop=0.01):
    import _t_range as tr
    snaps = _snaps_of(code, 750)
    if len(snaps) < ctx + 5:
        return None
    sel = [b for b in snaps if str(b.get("date") or "")[:10] >= start]
    if len(sel) < ctx + 5:
        return None
    hold_qty = float(qty0)
    avg = float(avg0)
    t_qty = min(max(100.0, float(round(hold_qty * tqr / 100.0) * 100)), hold_qty)

    pbuy = None     # (pl, ph, open_idx) 正T 待低吸
    pshort = None   # (ph, pl, open_idx) 反T 待高抛
    t_long = None   # (buy_px, buy_target, open_idx) 已低吸待高抛
    t_short = None  # (sell_px, buy_target, open_idx) 已高抛待买回
    rounds = wins = 0
    profit_total = 0.0
    placed = filled = 0   # 挂单数 / 实际成交(预测区间被触达)数 → 正确率(预测达成率)

    def settle(P):
        nonlocal avg, profit_total, rounds, wins
        avg = (avg * hold_qty - P) / hold_qty
        profit_total += P
        rounds += 1
        wins += 1 if P > 0 else 0

    for i, b in enumerate(sel):
        o = b.get("open"); h = b.get("high"); l = b.get("low"); c = b.get("close")
        if not (o and h and l and c):
            continue
        # MA20 趋势判定（无未来函数：用截至昨日收盘）
        n20 = min(i, 20)
        ma20 = sum(x.get("close") for x in sel[i - n20:i]) / n20 if n20 else c
        n20p = min(i - 1, 20) if i > 1 else n20
        prev_ma20 = sum(x.get("close") for x in sel[i - 1 - n20p:i - 1]) / n20p if n20p else ma20
        ret20 = (c / ma20 - 1.0) if ma20 else 0.0
        downtrend = (i >= 20) and (ret20 < -0.03)
        closes = [x.get("close") for x in sel[max(0, i - 5):i + 1] if x.get("close")]
        drop5 = (closes[-1] - closes[0]) / closes[0] if len(closes) >= 2 and closes[0] else 0
        prev_c = sel[i - 1].get("close") if i > 0 else o
        gap = (o - prev_c) / prev_c if prev_c else 0
        danger = gate and (drop5 < -0.04 or gap < -0.02)
        if danger:
            if t_long is not None:
                P = (c - t_long[0]) * t_qty - (c + t_long[0]) * t_qty * cost / 100.0
                settle(P); t_long = None
            if t_short is not None:
                P = (t_short[0] - c) * t_qty - (t_short[0] + c) * t_qty * cost / 100.0
                settle(P); t_short = None
            pbuy = pshort = None
            continue

        # 持T股了结（含 T 腿止损）
        if t_long is not None:
            sell_target = max(t_long[1], t_long[0] * (1 + tgt))
            if h >= sell_target:
                P = (sell_target - t_long[0]) * t_qty - (sell_target + t_long[0]) * t_qty * cost / 100.0
                settle(P); t_long = None
            elif c <= t_long[0] * (1 - tstop):
                P = (c - t_long[0]) * t_qty - (c + t_long[0]) * t_qty * cost / 100.0
                settle(P); t_long = None
            elif i - t_long[2] >= maxhold:
                P = (c - t_long[0]) * t_qty - (c + t_long[0]) * t_qty * cost / 100.0
                settle(P); t_long = None
            continue
        if t_short is not None:
            buy_target = min(t_short[1], t_short[0] * (1 - tgt))
            if l <= buy_target:
                P = (t_short[0] - buy_target) * t_qty - (t_short[0] + buy_target) * t_qty * cost / 100.0
                settle(P); t_short = None
            elif c >= t_short[0] * (1 + tstop):
                P = (t_short[0] - c) * t_qty - (t_short[0] + c) * t_qty * cost / 100.0
                settle(P); t_short = None
            elif i - t_short[2] >= maxhold:
                P = (t_short[0] - c) * t_qty - (t_short[0] + c) * t_qty * cost / 100.0
                settle(P); t_short = None
            continue

        # 待成交挂单尝试（次日才成交，杜绝未来函数）
        if pbuy is not None:
            if l <= pbuy[0]:
                t_long = (pbuy[0], max(pbuy[1], pbuy[0] * (1 + tgt)), i)
                filled += 1
                pbuy = None
            elif i - pbuy[2] >= maxhold:
                pbuy = None
        if pshort is not None:
            if h >= pshort[0]:
                t_short = (pshort[0], min(pshort[1], pshort[0] * (1 - tgt)), i)
                filled += 1
                pshort = None
            elif i - pshort[2] >= maxhold:
                pshort = None

        # 无挂单且无持仓：用截至昨日数据预测「今日」区间，按趋势方向开新T
        #   上升段(价在MA20上)→正T(低吸高抛)；下跌段(价在MA20下且MA20走平/下行)→反T(高抛低接)
        if pbuy is None and pshort is None and i >= ctx + 2:
            win = sel[max(0, i - (ctx + 2)):i]
            pr = tr.predict_range(win)
            if not pr or pr.get("amp_pct") is None:
                continue
            pl, ph = pr.get("pred_low"), pr.get("pred_high")
            if not (pl and ph):
                continue
            spread = (ph - pl) / pl if pl else 0
            if spread < entry + tgt:
                continue
            if mode == "正T":
                # 纯正T：始终低吸高抛（震荡/温和市有效；极端趋势会接飞刀，由 gate 兜底）
                if pl >= c:
                    continue
                pbuy = (pl, ph, i)
                placed += 1
            else:  # auto：按 20 日乖离分市场
                # 反T 在上升市是灾难(卖飞后更高买回)，故禁用；
                # 仅「区间震荡/温和上升」(|ret20|<=0.08 且非下跌)做正T，下跌与强涨均持有不动
                if ret20 < -0.03 or ret20 > 0.08:
                    continue
                if pl >= c:
                    continue
                pbuy = (pl, ph, i)
                placed += 1

    base_val = avg0 * hold_qty
    profit_pct = profit_total / base_val * 100.0 if base_val else 0.0
    cost_red = (avg0 - avg) / avg0 * 100.0 if avg0 else 0.0
    fill_rate = round(filled / placed * 100.0, 1) if placed else 0.0
    return dict(code=code, name="", qty=qty0, start_avg=round(avg0, 2),
                final_avg=round(avg, 2), rounds=rounds, wins=wins,
                win_rate=round(wins / rounds * 100.0, 1) if rounds else 0.0,
                profit_pct=round(profit_pct, 2),
                cost_reduction_pct=round(cost_red, 2),
                placed=placed, filled=filled,
                fill_rate=fill_rate)   # 正确率=预测区间被实际触达占比


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default=None)
    ap.add_argument("--start", default="2025-01-01")
    ap.add_argument("--entry", type=float, default=0.01)
    ap.add_argument("--tgt", type=float, default=0.02)
    ap.add_argument("--tqr", type=float, default=0.3)
    ap.add_argument("--maxhold", type=int, default=3)
    ap.add_argument("--cost", type=float, default=0.15)
    ap.add_argument("--ctx", type=int, default=20)
    ap.add_argument("--no-gate", dest="gate", action="store_false")
    ap.add_argument("--mode", default="正T", choices=["正T", "auto"])
    ap.add_argument("--tstop", type=float, default=0.01, help="T腿止损比例(占买入/卖出价)，须<tgt使盈亏比>=2")
    a = ap.parse_args()

    holdings = json.load(open(os.path.join(ROOT, "data", "_holdings.json"), encoding="utf-8"))
    rows = [h for h in holdings if isinstance(h, dict) and h.get("code")]
    if a.code:
        rows = [h for h in rows if h.get("code") == a.code]
    print("持仓做T成本下降回测  start=%s entry=%.4f tgt=%.4f tqr=%.2f maxhold=%d gate=%s mode=%s tstop=%.3f"
          % (a.start, a.entry, a.tgt, a.tqr, a.maxhold, a.gate, a.mode, a.tstop))
    print("")
    print("%-8s %-8s %10s %10s %8s %8s %8s %10s %9s %12s"
          % ("代码", "名称", "起始均", "终均", "轮数", "胜率", "正确率", "降成本%", "收益%", "股数"))
    tot_r = tot_w = tot_p = tot_f = 0
    tot_profit = tot_red = 0.0
    for h in rows:
        r = simulate(h["code"], h["avg"], h["qty"], a.start, a.entry, a.tgt,
                     a.tqr, a.maxhold, a.cost, a.ctx, a.gate, a.mode, a.tstop)
        if not r:
            print("%-8s %s 样本不足" % (h["code"], h.get("name", "")))
            continue
        r["name"] = h.get("name", "")
        tot_r += r["rounds"]; tot_w += r["wins"]; tot_p += r["placed"]; tot_f += r["filled"]
        tot_profit += r["profit_pct"]; tot_red += r["cost_reduction_pct"]
        print("%-8s %-8s %10.2f %10.2f %8d %7.1f%% %7.1f%% %11.2f%% %8.2f%% %12d"
              % (r["code"], r["name"], r["start_avg"], r["final_avg"], r["rounds"],
                 r["win_rate"], r["fill_rate"], r["cost_reduction_pct"], r["profit_pct"], h["qty"]))
    n = len(rows)
    print("")
    print("成功率(胜率)=盈利轮/总轮  正确率=预测区间实际触达占比(挂单成交/挂单数)")
    print("合计：轮数%d 胜率%.1f%% 正确率%.1f%% 平均降成本%.2f%% 平均收益%.2f%%"
          % (tot_r, tot_w / tot_r * 100.0 if tot_r else 0.0,
             tot_f / tot_p * 100.0 if tot_p else 0.0,
             tot_red / n if n else 0.0, tot_profit / n if n else 0.0))


if __name__ == "__main__":
    main()
