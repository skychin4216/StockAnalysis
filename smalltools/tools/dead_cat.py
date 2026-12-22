# -*- coding: utf-8 -*-
"""
死猫跳（下跌中继）实时检测器。

模式定义（与 streak_rebound_bt.py 回测口径一致）：
  A. 连跌 8 天，且第 9 根（连跌段之后的第一根）缩量(<=vol_shrink*近20日均量)
  B. 连跌 9 天
  之后出现「弱反弹」= 首根阳线(close>prev close) 涨幅 (0, weak_max]。

回测实证（n=552，streak_rebound_bt.py）：
  fwd+10 胜率仅 42.9%、fwd+20 胜率 44.3%，20 日内创反弹价新低比例 90.8%，
  平均最大回撤(20日) -11.18% → 基本是下跌中继/死猫跳，选股应回避 / 重罚。

current_state(): 判断「当前」是否处于该状态
  （弱反弹发生在最近 max_gap 根内 → 视为当下仍在死猫跳，未走出）。
"""
from typing import Any, Dict, List

import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

WEAK_MAX = 0.015      # 弱反弹阈值：首根阳线涨幅 <=1.5%
VOL_SHRINK = 0.7      # 缩量阈值：第9根量 <= 0.7*近20日均量
MAX_GAP = 5           # 弱反弹距今天数上限
LOOKBACK = 16         # 仅检查最近 N 根，避免翻历史旧案


def _down(snaps: List[Dict[str, Any]], j: int) -> bool:
    return snaps[j]["close"] < snaps[j - 1]["close"]


def _avg_vol(snaps: List[Dict[str, Any]], i: int) -> float:
    if i < 20:
        return 0.0
    return sum(snaps[k]["volume"] for k in range(i - 20, i)) / 20.0


def current_state(snaps: List[Dict[str, Any]], weak_max: float = WEAK_MAX,
                  max_gap: int = MAX_GAP, vol_shrink: float = VOL_SHRINK,
                  lookback: int = LOOKBACK) -> Dict[str, Any]:
    """返回当前是否处于死猫跳状态。

    命中返回 {hit:True, case, drop, reb_gain, reb_date, sig_date, gap}；
    未命中返回 {hit:False}。
    snaps: 日K列表（按日期升序，含 date/open/high/low/close/volume）。
    """
    if not snaps or len(snaps) < 30:
        return {"hit": False}
    n = len(snaps)
    start = max(9, n - lookback)
    best = None
    for i in range(n - 1, start - 1, -1):
        # 连跌9天（i-8..i）
        down9 = all(_down(snaps, j) for j in range(i - 8, i + 1))
        if down9:
            case = "B"
        else:
            # 连跌8天（i-8..i-1）+ 第 i 根缩量
            down8 = all(_down(snaps, j) for j in range(i - 8, i))
            if not down8:
                continue
            avg_vol = _avg_vol(snaps, i)
            if avg_vol <= 0 or snaps[i]["volume"] >= vol_shrink * avg_vol:
                continue
            case = "A"
        # 向后找第一根阳线（反弹）
        reb_i = None
        for j in range(i + 1, min(i + 1 + 10, n)):
            if snaps[j]["close"] > snaps[j - 1]["close"]:
                reb_i = j
                break
        if reb_i is None:
            continue
        reb_gain = (snaps[reb_i]["close"] - snaps[reb_i - 1]["close"]) / snaps[reb_i - 1]["close"]
        if not (0 < reb_gain <= weak_max):
            continue
        gap = n - 1 - reb_i
        if gap > max_gap:
            continue
        drop = (snaps[i]["close"] - snaps[max(0, i - 9)]["close"]) / snaps[max(0, i - 9)]["close"]
        best = {
            "hit": True, "case": case, "drop": drop, "reb_gain": reb_gain,
            "reb_date": snaps[reb_i].get("date"), "sig_date": snaps[i].get("date"),
            "gap": gap,
        }
        break
    return best or {"hit": False}


def dead_cat_penalty(snaps: List[Dict[str, Any]], penalty: float = -8.0,
                     weak_max: float = WEAK_MAX, max_gap: int = MAX_GAP,
                     vol_shrink: float = VOL_SHRINK) -> Dict[str, Any]:
    """便捷封装：命中返回 (penalty, tag, info)，未命中返回 (0.0, "", info)。"""
    st = current_state(snaps, weak_max=weak_max, max_gap=max_gap, vol_shrink=vol_shrink)
    if st.get("hit") and penalty != 0.0:
        tag = "死猫跳%s跌%.0f%%%.1f" % (st["case"], st["drop"] * 100, penalty)
        return {"delta": penalty, "tag": tag, "info": st}
    return {"delta": 0.0, "tag": "", "info": st}


if __name__ == "__main__":
    import json
    try:
        from kline.kline_store import load_store
        store = load_store()
    except Exception as e:
        print("load kline_store failed:", e)
        store = None
    if store:
        hits = []
        for code, v in store.items():
            snaps = v.get("snaps") or []
            if len(snaps) < 30:
                continue
            st = current_state(snaps[-1 * 1:] if False else snaps)
            if st.get("hit"):
                hits.append((code, v.get("name", ""), st["case"],
                             round(st["drop"] * 100, 1), st["reb_date"]))
        print("当前死猫跳命中: %d 只" % len(hits))
        for h in hits[:50]:
            print("  %s %s 连跌%s 前跌%.1f%% 弱反弹日%s" % h)
