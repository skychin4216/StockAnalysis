# -*- coding: utf-8 -*-
"""共振买点·动态挂单决策（2026-11-18 用户需求）——两手准备，按实时趋势选低吸/中档。

用户原话：「我们挂单的时候做两手准备，根据股价的实时趋势向上还是向下，
          来决定准备低吸还是直接挂中档，因为很有可能尾盘会接近低吸价格」。
         「之前统计过一只股票的高点和低点大概在哪个时间段」（_t_intraday_stats / _intraday_segment_stats）。

决策树（无未来函数）：
  ① 实时价 <= 低吸档下沿        → 直接买（比挂单还便宜，立即成交）
  ② 趋势向下（MA10下行/收盘<MA10×0.995）：
       挂【低吸档】(区间下沿 tiers[0])——还会更低，且尾盘常给更好价，不急
  ③ 趋势向上（MA10上行且收盘>=MA10）：
       · 若该票历史「低点偏尾盘」(tail_lowbias>=0.6) 且 当前未到14:30
           → 仍挂【低吸档】，等尾盘低点（不追高，用户口径）
       · 否则挂【中档】tiers[1]——怕踏空，趋势向上等不到更低
  ④ 无法判趋势 → 挂【中档】tiers[1]（折中）

输出：{action: BUY_NOW/ORDER_LOW/ORDER_MID, price, tiers, trend, tail_bias, reason}
与 APK `ResonanceTradeAlgo.dynamicOrder()` 镜像，修改必须双端同步。
"""
from __future__ import print_function
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)

from resonance.resonance_range import predict_resonance_range    # noqa: E402

# 尾盘低点偏好统计落盘（若存在则读，无则按 0 处理）
SEG_STAT = os.path.join(ROOT, "data", "stats", "_intraday_segment_backtest.json")


def _tail_low_bias(code):
    """该票低点落在下午/尾盘(段4~7)的比例；无数据返回 None。"""
    try:
        with open(SEG_STAT, "r", encoding="utf-8") as f:
            d = json.load(f)
        rec = (d.get("per_code") or {}).get(code)
        if not rec:
            return None
        cnt = rec.get("low_cnt") or []
        if len(cnt) < 8 or rec.get("n", 0) < 3:
            return None
        return round(sum(cnt[4:8]) / float(sum(cnt) or 1), 2)
    except Exception:  # noqa: BLE001
        return None


def _trend_of(snaps):
    """(label, falling_bool)：MA10 上行/下行 + 收盘相对 MA10。"""
    cl = [float(s["close"]) for s in snaps if s.get("close")]
    if len(cl) < 13:
        return "未知", False
    ma10 = sum(cl[-10:]) / 10.0
    ma10p = sum(cl[-13:-3]) / 10.0
    falling = ma10 < ma10p * 0.999
    if falling or cl[-1] < ma10 * 0.995:
        return "向下", True
    if ma10 > ma10p * 1.001 and cl[-1] >= ma10:
        return "向上", False
    return "平", False


def dynamic_order(snaps, idx=None, live_price=0.0, now_hm=None, strength=3, code="", wave_mode=False):
    """根据实时趋势 + 尾盘低点偏好，决定低吸档/中档挂单。now_hm=(h,m) 或 None。

    wave_mode=True（2026-11-22 §76 端到端回测定案）：不走低吸档死等，
    改「次日走弱市价」——ATR出场净期望+4.07%最优。
    """
    rng = predict_resonance_range(snaps, idx, buy_strength=strength)
    if not rng.get("enough") or rng.get("buy_low") is None:
        return {"action": "SKIP", "price": 0.0, "reason": "低吸区间数据不足/振幅不够"}
    tiers = rng["tiers"]       # 3 档，[0]最低 [2]最高(靠上界)
    lo, hi = rng["buy_low"], rng["buy_high"]
    trend, falling = _trend_of(snaps[: (idx if idx is not None else len(snaps) - 1) + 1])
    tail = _tail_low_bias(code)   # 该票历史低点偏尾盘比例（无统计则 None）
    px = live_price if live_price > 0 else (rng["base"])
    low_bias = tail is not None and tail >= 0.6

    # ⓪ wave模式：次日走弱即市价买（端到端回测最优：次日走弱+ATR分批=+4.07%）
    if wave_mode:
        return {"action": "BUY_WEAK", "price": round(live_price if live_price > 0 else rng["base"], 3),
                "tiers": tiers, "trend": trend, "tail_bias": tail,
                "reason": "wave模式:次日走弱市价买(成交率44%%>死挂33%%,ATR出场净+4.07%%)"}

    # ① 实时价已低于低吸下沿 → 立即买（比挂单便宜）
    if live_price > 0 and live_price <= lo:
        return {"action": "BUY_NOW", "price": round(live_price, 3), "tiers": tiers,
                "trend": trend, "tail_bias": tail,
                "reason": "实时价%.2f≤低吸下沿%.2f：直接买，不挂单等" % (live_price, lo)}

    # ② 趋势向下 → 低吸档
    if trend == "向下":
        return {"action": "ORDER_LOW", "price": tiers[0], "tiers": tiers,
                "trend": trend, "tail_bias": tail,
                "reason": "趋势向下(MA10下行/破位)：挂低吸档%.2f，等更低/尾盘" % tiers[0]}

    # ③ 趋势向上 + 尾盘低点偏好 + 未到14:30 → 低吸档等尾盘
    afternoon_tail = now_hm is not None and now_hm < (14, 30)
    if trend == "向上" and low_bias and afternoon_tail:
        return {"action": "ORDER_LOW", "price": tiers[0], "tiers": tiers,
                "trend": trend, "tail_bias": tail,
                "reason": "趋势向上但该票低点偏尾盘(%.0f%%)且未到14:30：挂低吸档%.2f等尾盘" % (tail * 100, tiers[0])}

    # ④ 尾盘时段（≥14:30）仍未成交 → 上调到最高档抢成交（成交率优先，仍锁均线下方）
    if now_hm is not None and now_hm >= (14, 30):
        return {"action": "ORDER_TAIL", "price": tiers[2], "tiers": tiers,
                "trend": trend, "tail_bias": tail,
                "reason": "尾盘≥14:30未成交：上调最高档%.2f抢成交（仍锁均线下方）" % tiers[2]}

    # ⑤ 趋势向上/平 → 中档（怕踏空）
    return {"action": "ORDER_MID", "price": tiers[1], "tiers": tiers,
            "trend": trend, "tail_bias": tail,
            "reason": "趋势%s：挂中档%.2f（怕踏空，区间%.2f~%.2f）" % (trend, tiers[1], lo, hi)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("code", nargs="?", default="sh600188")
    ap.add_argument("--price", type=float, default=0.0, help="实时价")
    ap.add_argument("--hm", default=None, help="当前时间 HH:MM")
    ap.add_argument("--strength", type=int, default=3)
    a = ap.parse_args()
    from kline.kline_store import load_store
    st = load_store()
    snaps = (st.get(a.code) or {}).get("snaps") or []
    win = [s for s in snaps if s.get("close")][-80:]
    now_hm = None
    if a.hm:
        h, m = a.hm.split(":")
        now_hm = (int(h), int(m))
    r = dynamic_order(win, None, a.price, now_hm, a.strength, a.code)
    print(json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
