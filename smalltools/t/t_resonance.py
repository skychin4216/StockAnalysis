# -*- coding: utf-8 -*-
"""做T 强共振闸（区分 买共振 / 卖共振）—— 回答用户「强共振才触发做T」需求（2026-11-15）。

设计（见 APK TechSignalEngine 7 信号 + 用户 Q3）：
- 7 信号：趋势类 = MACD/OBV/BOLL；买卖点类 = WR/RSI/SKDJ/BIAS。
- 把「买点」「卖点」分别统计近 WIN 日内**有多少个不同信号**出了同向点 →
  buy_count / sell_count（与 APK 详情页「信号共振」卡同源：≥3 同向=强共振🔥）。
- 强共振买🔥 = 信号日当天 买>=MIN 且 当天卖点=0（同日出现卖点→买点失效）；
  次日若出现卖点且收盘下跌（次日收盘<信号日收盘）→ 前一日买点失效；
- 强共振卖🔥 = 信号日当天 卖>=MIN 且 当天买点=0；次日出现买点且收盘上涨→前一日失效；
- 只看信号日当天及次日失效判定，信号日之后不做「无卖共振」后视过滤。
- 做T 方向必须与共振方向一致，否则降级为 HOLD（既降频、又提正确率）。

复用 smalltools/_resonance_engine_bt.signal_points（忠实移植 APK 的 7 信号买卖点）。
用法：
    from t.t_resonance import apply_gate, resonance_gate
    decide(..., snaps=snaps)          # _t_decision 内部已接；或
    apply_gate(decision_dict, snaps)   # 手动对已有 decision 施加闸
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, TOOLS)

from resonance.resonance_engine_bt import signal_points  # noqa: E402

WIN = 3          # 统计窗口（交易日）
MIN_STRONG = 3   # 强共振阈值：≥3（想更严改 4，见 _t_decision.decide 的 resonance_min）


def _ok(s):
    try:
        c = s.get("close"); h = s.get("high"); l = s.get("low")
        return c is not None and h is not None and l is not None and c > 0 and h > 0 and l > 0
    except Exception:
        return False


def _valid_bars(snaps, max_bars=260):
    return [s for s in (snaps or []) if _ok(s)][-max_bars:]


def recent_resonance(buys, sells, n, win=WIN):
    """近 win 日内出同向点的「不同信号」个数（买/卖分别计）。"""
    buy_count = sum(1 for pts in buys.values() if any(n - win < i <= n for i in pts))
    sell_count = sum(1 for pts in sells.values() if any(n - win < i <= n for i in pts))
    return buy_count, sell_count


def _day_counts(buys, sells, n):
    """逐日「不同信号」原始买/卖计数（当日、不扩散）。"""
    bc = [0] * (n + 1)
    sc = [0] * (n + 1)
    for pts in buys.values():
        for i in pts:
            if 0 <= i <= n:
                bc[i] += 1
    for pts in sells.values():
        for i in pts:
            if 0 <= i <= n:
                sc[i] += 1
    return bc, sc


def resonance_gate(snaps, win=WIN, min_strong=MIN_STRONG, bar=None):
    """对 bar（默认末根）计算信号日买/卖共振计数与强共振判定。

    2026-12-26 细化口径：
      买：当天 卖=0 且 买>=min_strong；次日若出现卖点且收盘下跌 → 前一日买点失效。
      卖：当天 买=0 且 卖>=min_strong；次日若出现买点且收盘上涨 → 前一日卖点失效。
    返回 dict：buy_count/sell_count/strong_buy/strong_sell/bar/n/ok。
    ok=False 表示数据不足，调用方应视为「不构成强共振」（保守降级）。
    """
    ss = _valid_bars(snaps)
    if len(ss) < 35:
        return {"buy_count": 0, "sell_count": 0, "strong_buy": False,
                "strong_sell": False, "bar": None, "n": len(ss), "ok": False}
    hi = [float(s["high"]) for s in ss]
    lo = [float(s["low"]) for s in ss]
    cl = [float(s["close"]) for s in ss]
    vo = [float(s.get("volume") or 0) for s in ss]
    buys, sells = signal_points(hi, lo, cl, vo)
    last = len(ss) - 1
    n = last if bar is None else max(0, min(int(bar), last))
    bc, sc = _day_counts(buys, sells, last)
    b_now, s_now = bc[n], sc[n]
    # 信号日当天：卖=0 且 买>=min（卖侧对称）
    buy_ok = (s_now == 0 and b_now >= min_strong)
    sell_ok = (b_now == 0 and s_now >= min_strong)
    # 次日失效：买点→次日卖点且收盘下跌；卖点→次日买点且收盘上涨
    if n + 1 <= last:
        c0, c1 = cl[n], cl[n + 1]
        if c0 > 0 and c1 > 0:
            if buy_ok and sc[n + 1] > 0 and c1 < c0:
                buy_ok = False
            if sell_ok and bc[n + 1] > 0 and c1 > c0:
                sell_ok = False
    return {
        "buy_count": b_now, "sell_count": s_now,
        "strong_buy": buy_ok,
        "strong_sell": sell_ok,
        "bar": n, "n": len(ss), "ok": True,
    }


def apply_gate(decision, snaps, min_strong=MIN_STRONG, win=WIN):
    """原地修正 decision：做T 动作若不与强共振方向一致，降级为 HOLD。返回 decision。

    非强共振买 → T_BUY 降级 HOLD；非强共振卖 → RT_SELL 降级 HOLD；
    买/卖共振同时 ≥MIN（方向打架）也降级观察。
    """
    act = decision.get("action")
    if act not in ("T_BUY", "RT_SELL") or not snaps:
        decision.setdefault("resonance", None)
        return decision
    try:
        g = resonance_gate(snaps, win=win, min_strong=min_strong)
    except Exception:
        decision["resonance"] = None
        return decision
    decision["resonance"] = g
    conf = decision.get("confidence", 0.0)
    if act == "T_BUY" and not g["strong_buy"]:
        decision["action"] = "HOLD"
        decision["note"] = (decision.get("note", "") +
            "；⚠ 非强共振买(近%d日买%d/卖%d,需≥%d且无反向)→观察"
            % (win, g["buy_count"], g["sell_count"], min_strong))
        decision["confidence"] = round(conf * 0.5, 2)
    elif act == "RT_SELL" and not g["strong_sell"]:
        decision["action"] = "HOLD"
        decision["note"] = (decision.get("note", "") +
            "；⚠ 非强共振卖(近%d日卖%d/买%d,需≥%d且无反向)→观察"
            % (win, g["sell_count"], g["buy_count"], min_strong))
        decision["confidence"] = round(conf * 0.5, 2)
    return decision


def demo():
    """自检：打印某只票近况（需 kline_store）。"""
    import json
    from kline import kline_store as KS 
    store = KS.load_store()
    for code in list(store.keys())[:5]:
        item = store[code]
        snaps = item.get("snaps") if isinstance(item, dict) else item
        if not snaps or len(snaps) < 60:
            continue
        g = resonance_gate(snaps)
        print("%s 买%d 卖%d 强买=%s 强卖=%s" % (
            code, g["buy_count"], g["sell_count"], g["strong_buy"], g["strong_sell"]))


if __name__ == "__main__":
    demo()
