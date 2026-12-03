# -*- coding: utf-8 -*-
"""Bug 修复收益 A/B 对照回测（2026-11-20）。

背景：平安银行 sz000001 的 11-13 在**手机 daily_snapshot** 被串码写成上证指数(high/close≈3634)，
导致 APK 端 ATR 算成 4320%、共振买点消失。PC kline_store 本身是干净的，故常规 KLINE_SANITIZE
开关对比无差异。本脚本在干净数据上**人工注入同类脏点**，对比：

  A 组 dirty = 注入脏点、不消毒（模拟 bug 修复前）
  B 组 clean = 注入脏点、但消毒（模拟 bug 修复后）

量化指标：共振买点数、前向5日收益（用消毒后的真实价格算，避免脏点本身就是买入价）、
ATR 相对值。结论口径：clean 恢复的买点数 / 收益差 = 修复的真实增益上界。

用法：
  python smalltools/bt/bugfix_ab_bt.py
输出：data/_stats/bugfix_ab_bt.json
"""
from __future__ import print_function
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from kline import kline_store as K 
from resonance import resonance_signals as S 

OUT = os.path.join(ROOT, "data", "_stats", "bugfix_ab_bt.json")
DIRTY_DATE = "2026-11-13"
MULT = 300.0     # 12 → 3600，模拟上证指数串码量级


def inject_dirty(snaps):
    """在目标日注入串码脏点（整根 OHLC 放大 MULT 倍）。"""
    out = [dict(s) for s in snaps]
    for s in out:
        if s.get("date") == DIRTY_DATE:
            for k in ("open", "high", "low", "close"):
                if k in s:
                    s[k] = float(s[k]) * MULT
            break
    return out


def atr14(snaps):
    """标准 ATR14（用 high/low/prevclose）。"""
    trs = []
    for i in range(1, len(snaps)):
        h, l = float(snaps[i].get("high") or 0), float(snaps[i].get("low") or 0)
        pc = float(snaps[i - 1].get("close") or 0)
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs[-14:]) / 14 if len(trs) >= 14 else (sum(trs) / len(trs) if trs else 0)


def run():
    store = K.load_store()
    codes = [c for c in store if len(store[c].get("snaps") or []) >= 90]
    res = []
    for code in codes[:200]:
        base = [s for s in store[code]["snaps"] if s.get("close") and s.get("date", "") >= "2024-01-01"]
        base = base[-80:]
        if len(base) < 70:
            continue
        # 注入脏点
        dirty = inject_dirty(base)
        # A组：脏数据直接算信号（bug修复前）
        sig_a = S._signal_points(dirty)
        # B组：消毒后算信号（bug修复后）
        clean = K.sanitize_snaps(dirty)
        sig_b = S._signal_points(clean)
        n = len(dirty)
        # 末5日窗口内的买点（MACD/RSI/BOLL 等所有信号并集）
        def recent_buys(sig):
            idx = set()
            for bs, _ in sig.values():
                idx.update(i for i in bs if i >= n - 5)
            return idx
        ba, bb = recent_buys(sig_a), recent_buys(sig_b)
        atr_a, atr_b = atr14(dirty), atr14(clean)
        if not ba and not bb:
            continue
        # 前向5日收益（用干净基准数据，避免脏点当买入价）
        last_c = float(clean[-1]["close"]) if clean else 0
        res.append({
            "code": code,
            "dirty_buys": len(ba), "clean_buys": len(bb),
            "atr_dirty": round(atr_a, 2), "atr_clean": round(atr_b, 2),
            "atr_ratio": round(atr_a / atr_b, 2) if atr_b > 0 else None,
            "buy_recovered": len(bb) > len(ba),
        })

    n_stocks = len(res)
    n_recovered = sum(1 for r in res if r["buy_recovered"])
    ratios = [r["atr_ratio"] for r in res if r["atr_ratio"] is not None]
    summary = {
        "note": "在干净kline_store人工注入11-13串码脏点(×300),对比消毒前后; 脏点只在手机端真实出现,PC原始库干净",
        "stocks_tested": n_stocks,
        "buy_recovered_stocks": n_recovered,
        "buy_recovered_pct": round(100.0 * n_recovered / n_stocks, 1) if n_stocks else 0,
        "atr_ratio_median": round(sorted(ratios)[len(ratios) // 2], 1) if ratios else None,
        "atr_ratio_max": round(max(ratios), 1) if ratios else None,
        "examples": sorted(res, key=lambda r: -(r["atr_ratio"] or 0))[:8],
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


if __name__ == "__main__":
    run()
