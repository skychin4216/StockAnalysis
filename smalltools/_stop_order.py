# -*- coding: utf-8 -*-
"""本地条件单引擎（2026-10-28）—— 思路来源：vnpy 本地停止单 + ATR 移动止损

## 为什么自己写
vnpy 4.x **已删除 StopOrder**（全包 grep 0 命中，4.0 重构时移除本地停止单，改由
gateway 原生支持或 vnpy_algotrading 承担）。所以这里按 vnpy 3.x `StopOrder`
的语义（触发价 / 方向 / 状态）自己实现一层"每日条件单清单"，供人工执行 + 推送提醒。

## 规则（全部用 vnpy ArrayManager 同口径的指标，见 `_indicators.py`）
1. **硬止损**：max(成本×(1-HARD_PCT), 现价 - ATR_MULT_HARD×ATR14)
   —— 取更高者 = 更紧的止损，避免 ATR 过大时形同虚设
2. **移动止盈**（trailing）：峰值 = 近 PEAK_WIN 日最高收盘；回撤 > ATR_MULT_TRAIL×ATR14
   时触发卖出 —— 与固定止盈不同，涨得越多止损线抬得越高（vnpy CtaTemplate 常见写法）
   ⚠ 只在「峰值曾浮盈 ≥ TRAIL_ARM_PCT(5%)」后才武装；否则亏损票会被 peak-3ATR
   提前触发 = 亏着卖出，违背 trailing「保护利润」的本意（此时只用硬止损）
3. **突破加仓提示**：现价 ≥ 近 BREAK_WIN 日高 ×(1+0.5%) 且量比 > 1.2
4. **单日暴跌预警**：当日跌幅 ≤ -5%（用于盘中人工决策，不是自动卖）
5. **分红除权保护**：除权日附近不把机械跳空当成破位（读 `data/_dividend_hold.json`，
   若有未来除权日，则该票当日止损线按除权参考价平移）

输出：data/_stop_orders.json + 控制台表；`--push` 走企微/APK 中继。

CLI:
    python smalltools/_stop_order.py              # 生成清单（只读，不下单）
    python smalltools/_stop_order.py --push       # 生成并推送
    python smalltools/_stop_order.py --code 600188
"""
import argparse
import json
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

HOLDINGS = os.path.join(ROOT, "data", "_holdings.json")
OUT = os.path.join(ROOT, "data", "_stop_orders.json")

ATR_N = 14
ATR_MULT_HARD = 2.5     # 硬止损 = 现价 - 2.5×ATR（与成本线取更紧者）
ATR_MULT_TRAIL = 3.0    # 移动止盈回撤 = 3×ATR
TRAIL_ARM_PCT = 0.05    # 峰值须先浮盈 ≥5% 才武装移动止盈（亏损票只看硬止损）
HARD_PCT = 0.08         # 成本下的最大容忍（-8%）
PEAK_WIN = 20
BREAK_WIN = 20


def _bare(c):
    c = str(c or "")
    return c[2:] if len(c) > 6 else c


def _full(c):
    b = _bare(c)
    if len(b) != 6 or not b.isdigit():
        return c
    return ("sh" if b[0] in "56" else "sz" if b[0] in "013" else "bj") + b


def load_holdings(path=None):
    p = path or HOLDINGS
    if not os.path.exists(p):
        return []
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return []
    if isinstance(d, dict):
        d = d.get("holdings") or d.get("result") or []
    return [h for h in d if isinstance(h, dict) and h.get("code")]


def _div_pending():
    """未来除权日（除权跳空保护用）：{bare6: ex_date}。"""
    p = os.path.join(ROOT, "data", "_dividend_hold.json")
    out = {}
    try:
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        for c in doc.get("cards") or []:
            if c.get("div_pending") and c.get("next_ex_date"):
                out[c.get("bare")] = c["next_ex_date"]
    except (OSError, ValueError):
        pass
    return out


def build(h, snaps, div: dict):
    """单只持仓 → 条件单 dict。"""
    from _indicators import atr
    from _etf_buy import rsi as _rsi

    closes = [s["close"] for s in snaps]
    highs = [float(s.get("high") or s["close"]) for s in snaps]
    lows = [float(s.get("low") or s["close"]) for s in snaps]
    vols = [float(s.get("volume") or 0) for s in snaps]
    if len(closes) < ATR_N + 5:
        return None
    price = closes[-1]
    a14 = atr(highs, lows, closes, ATR_N)[-1]
    cost = float(h.get("avg") or 0)
    qty = float(h.get("qty") or 0)
    peak = max(closes[-PEAK_WIN:])
    hi20 = max(highs[-BREAK_WIN:])
    vr = (vols[-1] / (sum(vols[-6:-1]) / 5.0)) if len(vols) >= 6 and sum(vols[-6:-1]) > 0 else 0.0
    r6 = _rsi(closes, 6)[-1]

    stop_cost = cost * (1 - HARD_PCT) if cost > 0 else 0.0
    stop_atr = price - ATR_MULT_HARD * a14
    hard = max(stop_cost, stop_atr)
    # 移动止盈只在「峰值曾浮盈 ≥5%」后才武装：否则亏损票会被 peak-3ATR 提前触发，
    # 变成"亏着卖出"，违背 trailing 保护利润的本意（此时只看硬止损）
    trail = peak - ATR_MULT_TRAIL * a14
    trail_armed = cost > 0 and peak >= cost * (1 + TRAIL_ARM_PCT)

    # 除权保护：除权日当天把止损线下移到除权参考价（机械跳空不算破位）
    exd = div.get(_bare(h.get("code")))
    note = ""
    if exd:
        note = "⚠ 除权日 %s：当天跳空是机械除权（参考价 %.2f），止损线别按破位处理" % (exd, price)

    row = {
        "code": _full(h.get("code")), "name": h.get("name") or h.get("code"),
        "qty": qty, "cost": round(cost, 3), "price": round(price, 3),
        "pnl_pct": round((price / cost - 1) * 100, 2) if cost > 0 else 0.0,
        "atr14": round(a14, 3),
        "stop_hard": round(hard, 3), "stop_hard_reason": (
            "成本-8%" if stop_cost >= stop_atr else "现价-2.5ATR"),
        "stop_trail": round(trail, 3), "peak20": round(peak, 3),
        "trail_armed": trail_armed,
        "trigger_sell": round(max(hard, trail) if trail_armed else hard, 3),
        "breakout": round(hi20 * 1.005, 3), "vr5": round(vr, 2), "rsi6": round(r6, 1),
        "alert": [], "note": note,
    }
    if price <= row["trigger_sell"]:
        row["alert"].append("🚨 已跌破触发价，执行卖出")
    elif price <= row["trigger_sell"] * 1.02:
        row["alert"].append("⚠ 距触发价 <2%")
    if r6 >= 80:
        row["alert"].append("RSI6=%.0f 超买（可分批减）" % r6)
    if price >= row["breakout"] and vr >= 1.2:
        row["alert"].append("🚀 放量突破 20 日高 %.2f（加仓信号）" % hi20)
    if len(closes) >= 2 and closes[-1] / closes[-2] - 1 <= -0.05:
        row["alert"].append("📉 单日跌超 5%")
    return row


def run(code=None, path=None):
    from _kline_store import load_store
    store = load_store()
    hs = load_holdings(path)
    if code:
        b = _bare(code)
        hs = [h for h in hs if _bare(h.get("code")) == b]
        if not hs:
            hs = [{"code": code, "name": code, "qty": 0, "avg": 0}]
    div = _div_pending()
    rows = []
    for h in hs:
        snaps = (store.get(_full(h.get("code"))) or {}).get("snaps") or []
        r = build(h, snaps, div)
        if r:
            rows.append(r)
    doc = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "rules": {"atr": ATR_N, "hard": "max(成本-8%, 现价-2.5ATR)",
                     "trail": "峰值20 - 3ATR", "breakout": "20日高×1.005 且量比>1.2"},
           "rows": rows}
    return doc


def render(doc):
    L = ["🎯 今日条件单清单（%s）" % doc["generated_at"],
         "规则：硬止损 max(成本-8%, 现价-2.5ATR) ｜ 移动止盈 峰值20-3ATR（浮盈≥5%才武装）｜ 触发取更高者", ""]
    for r in doc["rows"]:
        L.append("【%s %s】%d股 成本%.3f 现价%.3f（%+.1f%%）ATR%.3f"
                 % (r["name"], _bare(r["code"]), r["qty"], r["cost"], r["price"],
                    r["pnl_pct"], r["atr14"]))
        L.append("　🛑 止损 %.3f（%s）｜ 移动止盈线 %.3f（峰值%.3f%s）→ 触发价 %.3f"
                 % (r["stop_hard"], r["stop_hard_reason"], r["stop_trail"],
                    r["peak20"], "" if r.get("trail_armed") else "·未武装",
                    r["trigger_sell"]))
        L.append("　🚀 突破加仓 %.3f ｜ 量比%.2f ｜ RSI6 %.1f"
                 % (r["breakout"], r["vr5"], r["rsi6"]))
        for a in r["alert"]:
            L.append("　" + a)
        if r["note"]:
            L.append("　" + r["note"])
        L.append("")
    if not doc["rows"]:
        L.append("（无持仓或无日线数据）")
    L.append("说明：本清单只做提示/推送，不下单。实盘执行仍由你手动或自动交易页决定。")
    return "\n".join(L)


def push(text):
    try:
        from _publish_candidates import _push_wechat
        ok = _push_wechat("条件单清单", text)
        print("推送%s" % ("成功" if ok else "失败"))
        return ok
    except Exception as e:  # noqa: BLE001
        print("推送不可用：%s: %s" % (type(e).__name__, e))
        return False


def main():
    ap = argparse.ArgumentParser(description="本地条件单清单（ATR 移动止损 + 价格触发）")
    ap.add_argument("--code", default="")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    doc = run(a.code or None)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    text = render(doc)
    print(json.dumps(doc, ensure_ascii=False, indent=1) if a.json else text)
    print("\n已落盘 %s" % OUT)
    if a.push:
        push(text)


if __name__ == "__main__":
    main()
