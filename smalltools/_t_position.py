# -*- coding: utf-8 -*-
"""做T「仓位建议」层（2026-11-02 新建，用户需求①②）。

背景（用户原话）：
  「做T的指导也要根据个股走势 + 大盘走势做不同应对。比如兖矿能源涨一段时间就会跌，
   那么在高点的时候就大胆卖多一点；大盘下跌它也跟跌、或者准备到它下跌趋势，
   可以考虑卖出多点，比如 7 成或者 9 成，然后低位买入，高位卖出做日T；
   下跌趋势不长期持有，除非我们确定它是上涨的，则持有多一点，防止踏空。」

所以这一层不预测价格（价格仍由 _t_range.predict_range / live_levels 给），
只回答一个问题：**这只票今天该卖几成 / 该留几成 / 该不该低吸买回**。

判据三件事（都可从日 K 现算，无未来函数）：
  ① 个股趋势：MA5/10/20/60 排列 + MA20 斜率 → 上升 / 震荡 / 下跌
  ② 个股位置：60 日区间位置 pos60、距 60 日高、20 日涨幅 → 高位 / 中位 / 低位
  ③ 大盘状态：跌透 / 中线 / 强势（_market_env.state3）

输出 action ∈ {HOLD(尽量拿住), T(常规做T), SELL(减仓), SELL_MORE(大胆卖), BUY_BACK(低吸回补)}
+ sell_pct（该卖几成，0~0.9）+ keep_pct。

用法：
    from _t_position import advice
    a = advice(snaps, price=12.34, label="跌透")
    print(a["line"])      # ⚖ 卖9成 ← 下跌趋势+大盘跌透，不长期持有
"""
from __future__ import annotations

# 卖出比例档位（成）
P_HOLD = 0.2        # 确定上涨：只卖 2 成，防踏空
P_T = 0.5           # 常规做T
P_SELL = 0.7        # 减仓
P_SELL_MORE = 0.9   # 大胆卖（高位/下跌趋势跟随大盘）
P_SELL_ALL = 1.0    # 清仓（趋势彻底坏 / 涨太多转弱）

HIGH_POS = 0.80     # 60 日位置 ≥80% 视为高位
LOW_POS = 0.30      # ≤30% 视为低位
STRONG_CHG20 = 12.0  # 20 日涨幅 ≥12% 视为"涨了一波"
HOT_CHG20 = 25.0     # ≥25% 视为涨太多（一旦转弱就允许清）
WEAK_MKT5 = -1.5    # 大盘近 5 日 ≤-1.5% 视为走弱
BREAK_MA60 = 0.98   # 收盘 < MA60*0.98 视为趋势破位


def _ma(xs, n):
    if len(xs) < n or n <= 0:
        return None
    return sum(xs[-n:]) / float(n)


def trend_of(snaps):
    """个股趋势（用收盘价，窗口 ≥70 根才有意义）。"""
    closes = []
    for s in snaps or []:
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            c = 0.0
        if c > 0:
            closes.append(c)
    if len(closes) < 25:
        return {"trend": "未知", "ma5": None, "ma10": None, "ma20": None, "ma60": None,
                "ma20_slope": None, "chg5": None, "chg20": None, "pos60": None,
                "from_high": None}
    px = closes[-1]
    ma5, ma10, ma20 = _ma(closes, 5), _ma(closes, 10), _ma(closes, 20)
    ma60 = _ma(closes, 60) if len(closes) >= 60 else None
    ma20_prev = _ma(closes[:-5], 20)
    slope = ((ma20 / ma20_prev - 1.0) * 100.0) if (ma20 and ma20_prev) else None
    win = closes[-60:] if len(closes) >= 60 else closes
    hi, lo = max(win), min(win)
    pos60 = ((px - lo) / (hi - lo)) if hi > lo else 0.5
    chg5 = (px / closes[-6] - 1.0) * 100.0 if len(closes) > 6 else None
    chg20 = (px / closes[-21] - 1.0) * 100.0 if len(closes) > 21 else None
    from_high = (px / hi - 1.0) * 100.0 if hi else None

    up = ma20 and ma20_prev and px > ma20 and ma20 > ma20_prev
    down = ma20 and ma20_prev and px < ma20 and ma20 < ma20_prev
    if ma60 and up and px > ma60:
        trend = "上升"
    elif down and (ma60 is None or px < ma60):
        trend = "下跌"
    else:
        trend = "震荡"
    return {"trend": trend, "ma5": ma5, "ma10": ma10, "ma20": ma20, "ma60": ma60,
            "ma20_slope": slope, "chg5": chg5, "chg20": chg20,
            "pos60": round(pos60, 3), "from_high": from_high, "price": px}


def market_chg5(snaps=None):
    """大盘（或任意指数）近 5 日涨跌幅，用于判断"大盘在跌"。"""
    if not snaps:
        return None
    closes = []
    for s in snaps:
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            c = 0.0
        if c > 0:
            closes.append(c)
    if len(closes) < 6:
        return None
    return (closes[-1] / closes[-6] - 1.0) * 100.0


def advice(snaps, price=None, label="中线", bench=None, mkt5=None):
    """给出今天的仓位建议。

    snaps : 个股日 K（升序，最后一根=最新）
    price : 实时价（None 用最后一根收盘）
    label : 大盘三态 跌透/中线/强势
    bench : 大盘日 K（可选，用来算大盘近 5 日）
    mkt5  : 大盘近 5 日涨跌幅（可选，优先于 bench 现算）
    """
    t = trend_of(snaps)
    if t["trend"] == "未知":
        return {"ok": False, "reason": "K线不足", "action": "T", "sell_pct": P_T,
                "keep_pct": 1 - P_T, "line": "⚖ 仓位建议：数据不足，按常规 5 成做T", **t}
    try:
        px = float(price) if price else t["price"]
    except (TypeError, ValueError):
        px = t["price"]
    if mkt5 is None and bench:
        mkt5 = market_chg5(bench)
    weak_mkt = (label == "跌透") or (mkt5 is not None and mkt5 <= WEAK_MKT5)
    strong_mkt = (label == "强势")

    pos = t["pos60"] if t["pos60"] is not None else 0.5
    chg20 = t["chg20"] or 0.0
    chg5 = t["chg5"] or 0.0
    high = pos >= HIGH_POS or (t["from_high"] is not None and t["from_high"] > -3.0)
    low = pos <= LOW_POS

    action, pct, reasons = "T", P_T, []
    # 破位：收盘跌破 MA60 2% 以上（趋势彻底坏，反弹都是逃命）
    ma60 = t.get("ma60")
    broken = bool(ma60 and px < ma60 * BREAK_MA60)

    # 已跌透（位置极低 + 20 日深跌）：不砍在最低点，留底仓等反弹再减
    deep = (pos <= 0.25 and chg20 <= -20.0)
    if t["trend"] == "下跌" and weak_mkt and broken and not deep:
        action, pct = "SELL_ALL", P_SELL_ALL
        reasons.append("破 MA60+下跌趋势+大盘弱，反弹即清（不长期持有）")
    elif t["trend"] == "下跌" and weak_mkt and broken:
        action, pct = "SELL", P_SELL
        reasons.append("破位但已跌透(%+.0f%%)，反弹到 MA20 再减，不砍最低点" % chg20)
    elif t["trend"] == "下跌" and weak_mkt:
        action, pct = "SELL_MORE", P_SELL_MORE
        reasons.append("个股下跌趋势+大盘走弱，不长期持有")
    elif high and chg20 >= HOT_CHG20 and chg5 <= 0:
        action, pct = "SELL_ALL", P_SELL_ALL
        reasons.append("涨过头(%+.0f%%)且已转弱，先清再等低吸" % chg20)
    elif t["trend"] == "下跌":
        action, pct = "SELL", P_SELL
        reasons.append("个股跌破 MA20 且 MA20 下行")
    elif high and chg20 >= STRONG_CHG20:
        if weak_mkt or chg5 <= 0:
            action, pct = "SELL_MORE", P_SELL_MORE
            reasons.append("高位滞涨/大盘弱，涨过一波先多卖")
        else:
            action, pct = "SELL_MORE", P_SELL
            reasons.append("高位仍在冲，大胆卖但留底仓防踏空")
    elif high:
        action, pct = "SELL", P_SELL
        reasons.append("接近 60 日高位")
    elif t["trend"] == "上升" and not weak_mkt:
        action, pct = "HOLD", P_HOLD
        reasons.append("确定上涨，持有为主防踏空（只在高抛档卖 2 成）")
    elif low and weak_mkt:
        action, pct = "BUY_BACK", P_T
        reasons.append("低位+大盘跌透，低吸回补为主（高抛只做小比例）")
    elif low:
        action, pct = "BUY_BACK", 0.4
        reasons.append("60 日低位，等低吸档买回")
    else:
        reasons.append("震荡区，常规做T")

    keep = round(1.0 - pct, 2)
    act_cn = {"HOLD": "拿住（卖2成）", "T": "常规做T", "SELL": "减仓",
              "SELL_MORE": "大胆多卖", "SELL_ALL": "清仓（反弹即卖）",
              "BUY_BACK": "低吸回补"}.get(action, action)
    pos_s = "卖满10成（清仓）" if pct >= 0.999 else ("卖%d成/留%d成" % (round(pct * 10),
                                                                round(keep * 10)))
    line = "⚖ 仓位建议：%s  %s ← %s" % (act_cn, pos_s, "；".join(reasons))
    return {"ok": True, "action": action, "sell_pct": round(pct, 2), "keep_pct": keep,
            "action_cn": act_cn, "reasons": reasons, "line": line,
            "label": label, "mkt5": round(mkt5, 2) if mkt5 is not None else None,
            "weak_mkt": weak_mkt, "price": px, **t}


def _fmt(x):
    try:
        return "%.2f" % float(x)
    except (TypeError, ValueError):
        return "-"


if __name__ == "__main__":
    import argparse
    import os
    import sys

    HERE = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, HERE)
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*")
    ap.add_argument("--label", default="中线")
    a = ap.parse_args()
    import _t_range as TR
    import _market_env as ME
    import _kline_store as KS
    codes = a.codes or [h.get("code") for h in
                        (TR.batch.__globals__.get("load_holdings")() if False else [])]
    if not codes:
        from _t_range import holdings_paths
        import json
        for p in holdings_paths():
            try:
                with open(p, encoding="utf-8") as f:
                    codes += [h.get("code") for h in (json.load(f) or []) if h.get("code")]
            except Exception:
                pass
    store = KS.load_store() or {}
    bench = (store.get("sh000001") or {}).get("snaps") or []
    label = a.label or ME.state3(bench).get("label") or "中线"
    for c in dict.fromkeys(codes):
        snaps = (store.get(TR.full_code(c)) or {}).get("snaps") or []
        if not snaps:
            print("%-8s 无K线" % c)
            continue
        r = advice(snaps, label=label, bench=bench)
        print("%-8s %s  趋势%s 位置%.0f%% 20日%+.1f%%  | %s"
              % (c, _fmt(r["price"]), r["trend"], (r["pos60"] or 0) * 100,
                 r["chg20"] or 0, r["line"]))
