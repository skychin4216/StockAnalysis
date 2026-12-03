# -*- coding: utf-8 -*-
"""强势股「追涨/打板」规则骨架（2026-12-01，PC 单一事实源；APK 待同式镜像）。

## 定位：与低吸型首板闸 `first_limit.first_limit_gate.py` 并列，不混用
首板三闸是**冷期二次启动 + 不追高开**的低吸口径；本模块面向**板块热点 + 龙头强势**
的差异化挂单（用户口径：国产算力这类热点行情，高开也可以考虑挂单，但要讲规则）。

## 规则分层（日K可判部分先落地；日内竞价/封单项留接口参数，待分时数据回测）
前置（必要，缺一 reject）：
  - 大盘非 CRASH；
  - 板块主力净流入 > 0 且板块站上 MA20；
个股否决（任一命中 reject）：
  - 连板 ≥3（三板及以上不接力）；
  - 位置过热：%b>0.90 或 J>100 或 RSI6>80（追涨口径比低吸闸更宽，仍留过热否决）；
  - MA20 下行；
  - 放量长上影：上影 > 实体 2 倍 且 量 > 1.8×20 日均量。
分档：
  - auction 竞价强势：开盘溢价 ∈ [2%,5%]，回踩开盘价/分时均线不破再接（不扫开盘，日内确认）；
  - limit 打板：连板 1~2 板回封、封单比达标、龙头（封单比/龙头标记为日内参数）。
风控：试错仓 ≤10%；止损 Entry−2ATR 或破分时均线；≥3 板不接力。

⚠ 工程铁律：本模块**默认 off**，未接 DAG / build_candidates。竞价回踩、封单比需要
日内分时/盘口数据，本地日K回测无法复现；待补日内数据并 A/B 验证有提升后再落生产。
source 必须与低吸链分开记账（如 `auto_local_chase`），不污染低吸胜率台账。
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from t.t_position_gate import evaluate as _pos_evaluate  # noqa: E402

# 阈值集中一处，双端镜像时同步
MAX_CONSEC_LIMIT = 2            # ≥3 板不接力
PCTB_CHASE_REJECT = 0.90
J_CHASE_REJECT = 100.0
RSI6_CHASE_REJECT = 80.0
AUCTION_PREM_MIN, AUCTION_PREM_MAX = 2.0, 5.0
SEAL_RATIO_MIN = 1.0           # 封单/流通盘（日内参数，待回测定标）
VOL_SURGE = 1.8
SHADOW_BODY_RATIO = 2.0
MAX_POSITION_PCT = 10.0         # 试错仓上限 %
STOP_ATR_MULT = 2.0

CHASE_GATE = os.environ.get("CHASE_GATE", "off").lower()


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _ma20_down(cl):
    """MA20 是否下行：最新收盘 < MA20 且 MA20 近 3 日斜率向下。数据不足返回 None（不判）。"""
    if len(cl) < 23:
        return None
    ma = [sum(cl[i - 19:i + 1]) / 20 for i in range(19, len(cl))]
    if len(ma) < 3:
        return None
    return cl[-1] < ma[-1] and ma[-1] < ma[-3]


def _long_upper_shadow(hi, lo, cl, op, vol, vol_avg):
    """放量长上影：上影 > 实体×2 且 量 > 1.8×20 日均量。数据不足返回 False。"""
    if None in (hi, lo, cl, op) or not vol or vol_avg is None or vol_avg <= 0:
        return False
    body = abs(cl - op)
    upper = hi - max(cl, op)
    return body > 0 and upper > body * SHADOW_BODY_RATIO and vol > vol_avg * VOL_SURGE


def evaluate(snaps, sector_flow=None, sector_above_ma=None, market_regime=None,
             consecutive_limits=0, open_premium=None, seal_ratio=None, is_leader=None):
    """→ dict(tier, allowed, reasons, readings)。

    参数：
      sector_flow: 板块主力净流入（>0 为正）；sector_above_ma: 板块站上 MA20；
      market_regime: BULLISH/OSCILLATION/BEARISH/CRASH；
      consecutive_limits: 截至今日连板数；open_premium: 开盘溢价 %；
      seal_ratio: 封单比（日内，可空）；is_leader: 是否板块龙头（可空）。
    """
    reasons = []
    readings = _pos_evaluate(snaps) or {}

    # ── 前置闸 ──
    if market_regime == "CRASH":
        reasons.append("大盘 CRASH，追涨禁止")
        return {"tier": "reject", "allowed": False, "reasons": reasons, "readings": readings}
    sector_bad = (sector_flow is not None and sector_flow <= 0) or (sector_above_ma is False)
    if sector_flow is not None and sector_flow <= 0:
        reasons.append("板块资金净流入为负")
    if sector_above_ma is False:
        reasons.append("板块未站上 MA20")
    if sector_bad:
        return {"tier": "reject", "allowed": False, "reasons": reasons, "readings": readings}

    # ── 个股否决 ──
    cl = [_f(s.get("close")) for s in snaps or []]
    cl = [x for x in cl if x is not None]
    if consecutive_limits >= MAX_CONSEC_LIMIT + 1:
        reasons.append("连板≥%d，不接力" % (MAX_CONSEC_LIMIT + 1))
    if readings.get("percentB") is not None and readings["percentB"] > PCTB_CHASE_REJECT:
        reasons.append("%%b=%.2f 过热" % readings["percentB"])
    if readings.get("j") is not None and readings["j"] > J_CHASE_REJECT:
        reasons.append("J=%.0f 超买" % readings["j"])
    if readings.get("rsi6") is not None and readings["rsi6"] > RSI6_CHASE_REJECT:
        reasons.append("RSI6=%.0f 超买" % readings["rsi6"])
    if _ma20_down(cl):
        reasons.append("MA20 下行")

    # 放量长上影（最新一根）
    ss = [s for s in (snaps or []) if _f(s.get("close")) and _f(s["close"]) > 0]
    if len(ss) >= 21:
        last = ss[-1]
        hi, lo, op, clx, vol = (_f(last.get("high")), _f(last.get("low")),
                                _f(last.get("open")), _f(last.get("close")),
                                _f(last.get("volume")))
        vol_avg = sum(_f(s.get("volume")) or 0 for s in ss[-21:-1]) / 20.0
        if _long_upper_shadow(hi, lo, clx, op, vol, vol_avg):
            reasons.append("放量长上影")

    if reasons:
        return {"tier": "reject", "allowed": False, "reasons": reasons, "readings": readings}

    # ── 分档 ──
    tier = None
    if consecutive_limits in (1, 2):
        if seal_ratio is not None and seal_ratio >= SEAL_RATIO_MIN and (is_leader is not False):
            tier = "limit"
            reasons.append("%d板回封打板（封单比 %.2f）" % (consecutive_limits, seal_ratio))
    if tier is None and open_premium is not None:
        if AUCTION_PREM_MIN <= open_premium <= AUCTION_PREM_MAX:
            tier = "auction"
            reasons.append("竞价强势 +%.1f%%，回踩开盘价/分时均线不破再接（不扫开盘）" % open_premium)
        elif open_premium > AUCTION_PREM_MAX:
            reasons.append("高开 %.1f%% 超 5%%，不追" % open_premium)

    if tier is None:
        reasons.append("未达追涨/打板条件")
        return {"tier": "reject", "allowed": False, "reasons": reasons, "readings": readings}

    reasons.append("风控：试错仓≤%.0f%%，止损 Entry−%dATR 或破分时均线"
                   % (MAX_POSITION_PCT, STOP_ATR_MULT))
    return {"tier": tier, "allowed": True, "reasons": reasons, "readings": readings}
