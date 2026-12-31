# -*- coding: utf-8 -*-
"""早盘 09:30~10:00「拉起 + 低位放量承接 / 低开近 BOLL 浮动下沿」正T豁免确认。

依据 `bt/t_sector_gate_early_bt.py`（588170 248 日 1m 因果回测）：
  板块/趋势下行日（前一日 MA20 斜率<0）共触发 43 次：
    盘中最高>入场 100%、≥+0.5% 97.7%；保守 +0.5%止盈/-0.5%止损/14:45 了结
    胜率 69.8%、均 +0.198%、PF 2.31（非下行日 88.4% / +0.384% / PF 7.60）。
  故板块 down 不再一刀切禁正T低吸：须有本模块分时承接确认，且仍过全部风控闸。

两条因果条件（只用当日 09:30~10:00 已走完的 1m bar，绝不取未来最低点当买价）：
  A 快速拉起+低位放量承接：早窗低点后 ≤10 根内自低点拉升 ≥0.4%，且低点后 3 根
    均量 ≥ 低点前 20 根中位量 ×1.5；
  B 低开近 BOLL 浮动下沿：开盘 ≤ 昨收−0.3%，且早窗最低 ≤ 昨 BOLL下沿+0.2×带宽。
确认后入场参考价 = 确认后**下一根 1m 收盘**（由下单闸按现价低吸/不追高约束）。
"""
from __future__ import annotations

import os
import statistics
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _minute_bars(c6):
    try:
        from t import t_auto_params as AP
        return AP._qmt_minute_bars(c6)
    except Exception:  # noqa: BLE001
        return []


def _boll_prev(c6):
    """前一日 BOLL(20,2) 下沿与带宽（严格 as-of 上一交易日）。"""
    try:
        from kline import kline_store as KS
        snaps = ((KS.load_store_for([("sh" if c6[0] in "569" else "sz") + c6], bars=60) or {})
                 .get(("sh" if c6[0] in "569" else "sz") + c6) or {}).get("snaps") or []
        prev = [float(s.get("close") or 0) for s in snaps[:-1] if float(s.get("close") or 0) > 0][-20:]
        if len(prev) < 20:
            return None, 0.0, None
        ma = sum(prev) / 20
        sd = statistics.pstdev(prev)
        return ma - 2 * sd, 4 * sd, snaps[-2].get("close") if len(snaps) >= 2 else None
    except Exception:  # noqa: BLE001
        return None, 0.0, None


def boll_regime_band(c6, idx_chg=None, sector_trend=None):
    """按大盘/板块行情给出 BB(20,2) 上下沿动态预测（文档三区间：下跌收紧/震荡中性/上涨放宽）。

    网格回测（bt/early_absorb_grid_bt.py）显示 588170 上静态昨 BOLL 下沿略优于动态，
    故生产默认仍用 static；本函数供高抛上沿参考与后续按需切换 boll_mode=dynamic。
    """
    lower, width, prev_close = _boll_prev(c6)
    if not lower or width <= 0:
        return {"ok": False}
    trend = (sector_trend or "").lower()
    if (idx_chg is not None and idx_chg <= -0.5) or trend == "down":
        k, regime = 0.1, "下跌/板块down→收紧下沿(0.1w)"
    elif (idx_chg is not None and idx_chg > 0.5) and trend != "down":
        k, regime = 0.3, "上涨→放宽下沿(0.3w)"
    else:
        k, regime = 0.2, "震荡→中性(0.2w)"
    return {"ok": True, "regime": regime, "k": k,
            "boll_lower": round(lower, 3), "boll_upper": round(lower + width, 3),
            "buy_edge": round(lower + k * width, 3),
            "sell_edge": round(lower + width - k * width, 3)}


def confirm(c6, bars=None, hms=None, now_hms=None):
    """返回 {ok, cond, reason, entry_ref, ...}；只在 09:30~10:00 可能成立。"""
    c6 = str(c6 or "")[-6:]
    hms = hms or now_hms or time.strftime("%H%M")
    from t import t_mode_config as _CFG
    cfg = _CFG.effective(c6)
    if not ("0930" <= hms <= "1000"):
        return {"ok": False, "reason": "非早盘承接窗(09:30~10:00)"}
    try:
        from t import combo_t_engine as CE
        _idx = CE._index_day_chg()
        if _idx is not None and _idx <= float(cfg["idx_weak_pct"]):
            return {"ok": False, "idx_chg_pct": round(_idx, 2),
                    "reason": "上证当日%+.2f%%≤%.1f%%弱势 → 早盘承接豁免不启用（不接飞刀）" % (
                        _idx, float(cfg["idx_weak_pct"]))}
    except Exception:  # noqa: BLE001
        _idx = None
    bars = bars if bars is not None else _minute_bars(c6)
    early = [b for b in (bars or []) if "0930" <= str(b.get("t") or "")[8:12] <= "1000"]
    if len(early) < 15:
        return {"ok": False, "reason": "早盘1m不足，不放行"}
    lows = [(i, float(b.get("l") or 0)) for i, b in enumerate(early) if float(b.get("l") or 0) > 0]
    if not lows:
        return {"ok": False, "reason": "早盘无有效低点"}
    li, low = min(lows, key=lambda x: x[1])
    if li + 1 >= len(early):
        return {"ok": False, "reason": "低点后无确认bar"}
    pre = [float(b.get("v") or 0) for b in early[max(0, li - 20):li]]
    if len(pre) < 5:
        pre = [float(b.get("v") or 0) for b in early[:max(5, li + 1)]]
    med = (statistics.median(pre) if pre else 0) or 1
    post = early[li + 1: li + 4]
    vr = (sum(float(b.get("v") or 0) for b in post) / len(post) / med) if post else 0
    hi_after = max((float(b.get("h") or 0) for b in early[li + 1: li + 11]), default=low)
    rally = (hi_after / low - 1.0) if low > 0 else 0.0
    cond_a = rally >= float(cfg["early_a_rally_min_pct"]) / 100.0 and vr >= float(cfg["early_a_vol_min"])
    lower, width, prev_close = _boll_prev(c6)
    op = float(early[0].get("o") or early[0].get("c") or 0)
    gap = (op / prev_close - 1.0) if (prev_close and op > 0) else 0.0
    # 2026-12-31 网格寻优（bt/early_absorb_grid_bt.py）：B 也加量能门槛、止盈/止损参数化
    cond_b = bool(lower and width > 0 and gap <= -0.003
                  and low <= lower + float(cfg["early_b_boll_k"]) * width
                  and vr >= float(cfg["early_b_vol_min"]))
    if not (cond_a or cond_b):
        return {"ok": False, "reason": "早盘无放量拉起承接/低开近BOLL下沿",
                "rally_pct": round(rally * 100, 2), "vol_ratio": round(vr, 2),
                "gap_pct": round(gap * 100, 2)}
    entry_ref = float(early[li + 1].get("c") or 0)
    tag = "A 低位放量承接+快速拉起" if cond_a else "B 低开近BOLL浮动下沿"
    return {"ok": True, "cond": "A" if cond_a else "B",
            "reason": "早盘分时承接确认(%s：拉起%+.2f%%/量比%.2f/缺口%+.2f%%) → 板块down豁免正T低吸" % (
                tag, rally * 100, vr, gap * 100),
            "entry_ref": round(entry_ref, 3), "low": round(low, 3),
            "rally_pct": round(rally * 100, 2), "vol_ratio": round(vr, 2),
            "gap_pct": round(gap * 100, 2), "both": bool(cond_a and cond_b),
            "take_profit_pct": float(cfg["early_take_profit_pct"]),
            "stop_pct": float(cfg["early_stop_pct"])}


if __name__ == "__main__":
    import json
    print(json.dumps(confirm("588170"), ensure_ascii=False, indent=1))
