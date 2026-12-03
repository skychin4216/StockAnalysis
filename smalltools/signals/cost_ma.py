# -*- coding: utf-8 -*-
"""主力成本算法对比：现有筹码分布(_chip_dist) vs 用户提出的「20日线=主力成本」MA 法。

用户原话（2026-10-20）：股票上蹿下跳但不跌破20日线 → 20日线即主力成本；
拉升时在5日线价格卖出（保守但可能更准确）。前段时间光迅科技算~170，两周跌40，很惨。

本脚本对给定标的输出：
  1) 现有算法成本(_chip_dist.main_cost / avg_cost)
  2) 20日线(MA20) 作为「主力成本」参考（仅当价格维持 MA20 上方时有效）
  3) 5日线(MA5) 作为「反弹卖出」参考
  4) 验证 MA20 支撑假设：近120日收盘≥MA20 占比、最近一次跌破日、当前是否在 regime
  5) 回合回测：回踩 MA20 买入 / 反弹至 MA5 卖出 / 跌破 MA20 止损

用法：
  python cost_ma.py 601001 600188 002281
"""
import os, sys, json, argparse, statistics
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, HERE)
from kline.kline_store import load_store
from signals import chip_dist as _chip_dist 

STORE = load_store()


def full_code(code):
    c = (code or "").strip()
    if c.startswith(("sh", "sz", "bj")):
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "56" else ("bj" if c[0] in "48" else "sz")) + c
    return c


def ma_series(closes, n):
    out = []
    for i in range(len(closes)):
        out.append(sum(closes[max(0, i - n + 1):i + 1]) / min(i + 1, n))
    return out


def analyze(code):
    ent = STORE.get(code)
    if not ent:
        return {"code": code, "error": "不在 store"}
    snaps = ent.get("snaps") or []
    # 清洗损坏快照（kline_store 个别票含 close/high/low ≤0 的伪像，会污染均线）
    snaps = [s for s in snaps
             if (float(s.get("close") or 0) > 0
                 and float(s.get("high") or 0) > 0
                 and float(s.get("low") or 0) > 0)]
    name = ent.get("name") or code
    closes = [float(s["close"]) for s in snaps]
    dates = [s["date"] for s in snaps]
    chip = _chip_dist.summary(code, store=STORE, window=120)
    ma20 = ma_series(closes, 20)
    ma5 = ma_series(closes, 5)
    last = len(closes) - 1
    close = closes[last]
    m20 = ma20[last]
    m5 = ma5[last]

    # regime：近120日收盘≥MA20 占比 + 最近跌破日
    N = 120
    sub_c = closes[-N:]
    sub_m = ma20[-N:]
    above = sum(1 for c, m in zip(sub_c, sub_m) if c >= m)
    above_pct = above / len(sub_m)
    last_break = None
    for i in range(len(closes) - 1, max(0, len(closes) - 250), -1):
        if closes[i] < ma20[i]:
            last_break = dates[i]
            break

    # 回合回测：回踩 MA20 买入（支撑有效）/ 拉升后回踩 MA5 卖出（保守了结）/ 跌破 MA20 止损
    # 注：上升中价格>MA5>MA20，"在5日线价格卖出"=行情回踩到 MA5 时了结，非追高卖。
    trades = []          # (entry_price, exit_price)
    entry = None
    for i in range(20, len(closes)):
        c = closes[i]
        lo = float(snaps[i]["low"])
        m_curr = ma20[i]
        m5_curr = ma5[i]
        if entry is None:
            if lo <= m_curr <= c and closes[i - 1] >= ma20[i - 1]:
                entry = m_curr
        else:
            if c <= m5_curr:                       # 拉升后回踩到 5 日线 → 保守卖出
                trades.append((entry, m5_curr))
                entry = None
            elif c < m_curr:                      # 跌破 20 日线支撑 → 止损
                trades.append((entry, c))
                entry = None
    if entry is not None:
        trades.append((entry, close))
        entry = None
    trades = [x / e - 1 for e, x in trades]
    wr = (sum(1 for t in trades if t > 0) / len(trades)) if trades else 0
    mean = statistics.mean(trades) if trades else 0
    return {
        "code": code, "name": name, "close": round(close, 2),
        "chip_main_cost": chip.get("main_cost"), "chip_avg_cost": chip.get("avg_cost"),
        "chip_main_vs_now": chip.get("main_vs_now"),
        "ma20_cost": round(m20, 2) if m20 else None,
        "ma5_sell": round(m5, 2) if m5 else None,
        "in_regime(价>MA20)": close >= m20,
        "above_ma20_pct120": round(above_pct * 100, 1),
        "last_break_below_ma20": last_break,
        "bt_n": len(trades), "bt_win%": round(wr * 100, 1), "bt_mean%": round(mean * 100, 2),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="+")
    args = ap.parse_args()
    for code in args.codes:
        r = analyze(full_code(code))
        print("=" * 64)
        if "error" in r:
            print(r["code"], r["error"])
            continue
        print("%s %s  现价 %.2f" % (r["name"], r["code"], r["close"]))
        print("  [现有筹码算法] 主力成本 %.2f (相对现价 %+.1f%%) / 加权平均 %.2f"
              % (r["chip_main_cost"], (r["chip_main_vs_now"] or 0) * 100, r["chip_avg_cost"]))
        print("  [MA法] 20日线(成本参考) %.2f / 5日线(反弹卖点) %.2f"
              % (r["ma20_cost"], r["ma5_sell"]))
        print("  [MA20支撑验证] 当前在regime=%s | 近120日收盘≥MA20占比 %.1f%% | 最近跌破=%s"
              % (r["in_regime(价>MA20)"], r["above_ma20_pct120"], r["last_break_below_ma20"]))
        print("  [回合回测 回踩MA20买/反弹MA5卖/破MA20止损] n=%d 胜率%.1f%% 均值%+.2f%%"
              % (r["bt_n"], r["bt_win%"], r["bt_mean%"]))


if __name__ == "__main__":
    main()
