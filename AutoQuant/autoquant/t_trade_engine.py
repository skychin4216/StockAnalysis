# -*- coding: utf-8 -*-
"""t_trade_engine.py — 做T引擎（高抛低吸/反T）。

移植自 StockAnalysis TTradeEngine + 弹性识别（v3 增强）:

 - 弹性识别: 20日平均振幅 < min_daily_amplitude 的股票（银行/中字头）
   波动太小无做T差价 → 直接跳过；高弹性(≥high_elasticity_amplitude)
   股票加分（如东山精密/兆易创新）
 - 正T(T_BUY/T_SELL): 回调至支撑位 + RSI 超卖 → 买入底仓，反弹至
   阻力位/RSI 超买 → 卖出配对（持仓筹码不变，赚差价）
 - 反T(RT_SELL/RT_BUY): 反弹至阻力位 + RSI 超买 → 先卖后买
   （当日高位卖，尾盘低吸回补）

设计目标:
 - 实仓高抛低吸，摊薄成本；弹性大的股票优先做T
 - 严格受支撑/阻力与 RSI 纪律约束，避免频繁瞎T
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence


@dataclass
class TTradeParams:
    # 弹性识别
    min_daily_amplitude_pct: float = 2.5   # 低于此振幅不做T
    high_elasticity_amplitude_pct: float = 4.0
    elasticity_conf_bonus: int = 8
    # 基础置信度
    base_confidence: int = 55
    # 支撑/阻力
    support_window: int = 20
    resistance_window: int = 20
    # RSI
    rsi_period: int = 14
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0
    # 信号置信度加成
    near_support_conf: int = 12
    near_resistance_conf: int = 12
    rsi_oversold_conf: int = 15
    rsi_overbought_conf: int = 15
    volume_surge_conf: int = 10
    # 配对幅度
    pair_profit_pct: float = 0.5


@dataclass
class TTradeSignal:
    symbol: str
    name: str
    action: str            # T_BUY / T_SELL / RT_SELL / RT_BUY
    price: float
    confidence: int
    reason: str
    support: float = 0.0
    resistance: float = 0.0
    rsi: float = 50.0
    avg_amplitude_pct: float = 0.0

    @property
    def display(self) -> str:
        action_name = {
            "T_BUY": "做T买入", "T_SELL": "做T卖出",
            "RT_SELL": "反T卖出", "RT_BUY": "反T买入",
        }.get(self.action, self.action)
        return (f"{action_name} {self.name}({self.symbol}) "
                f"@{self.price:.2f} 置信{self.confidence} [{self.reason}]")


def _avg_daily_amplitude_pct(bars: Sequence[dict]) -> float:
    """20日平均振幅 % = mean((high-low)/pre_close*100)。"""
    window = list(bars)[-20:]
    if len(window) < 2:
        return 0.0
    total = 0.0
    n = 0
    for i, b in enumerate(window):
        pre_close = window[i - 1]["close"] if i > 0 else b.get("open", b["close"])
        if pre_close > 0 and b.get("high", 0) >= b.get("low", 0):
            total += (b["high"] - b["low"]) / pre_close * 100
            n += 1
    return total / n if n else 0.0


def _rsi(closes: Sequence[float], period: int = 14) -> float:
    """Wilder RSI。"""
    if len(closes) < period + 1:
        return 50.0
    gains = []
    losses = []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def _min_max(values: Sequence[float]) -> float:
    return min(values) if values else 0.0


def generate_t_signals(
    symbol: str,
    bars: Sequence[dict],
    name: str = "",
    params: Optional[TTradeParams] = None,
) -> List[TTradeSignal]:
    """由日K生成做T信号（需 ≥10 根K线）。

    Args:
        bars: [{"date","open","high","low","close","volume"}...] 时间升序
    Returns:
        TTradeSignal 列表（可能为空）
    """
    p = params or TTradeParams()
    bars = list(bars)
    if len(bars) < 10:
        return []

    # ── 弹性识别: 低波动跳过 ──
    avg_amp = _avg_daily_amplitude_pct(bars)
    if avg_amp < p.min_daily_amplitude_pct:
        return []
    is_high_elasticity = avg_amp >= p.high_elasticity_amplitude_pct

    closes = [b["close"] for b in bars]
    latest = bars[-1]
    price = latest["close"]
    rsi = _rsi(closes, p.rsi_period)

    # 支撑/阻力: 近N日最低/最高
    support = _min_max(b["low"] for b in bars[-p.support_window:])
    resistance = max(b["high"] for b in bars[-p.resistance_window:])

    near_support = price <= support * 1.02 and support > 0
    near_resistance = price >= resistance * 0.98 and resistance > 0

    # 量能放大: 当日量 > 前5日均量 * 1.3
    vols = [b.get("volume", 0) for b in bars]
    avg_vol = sum(vols[-6:-1]) / 5 if len(vols) >= 6 else 0
    volume_surge = avg_vol > 0 and vols[-1] > avg_vol * 1.3

    signals: List[TTradeSignal] = []
    common = {
        "symbol": symbol, "name": name, "price": price,
        "support": round(support, 2), "resistance": round(resistance, 2),
        "rsi": round(rsi, 1), "avg_amplitude_pct": round(avg_amp, 2),
    }

    # ── 正T: 回调至支撑 + 超卖 → 做T买入（低吸）──
    if near_support and rsi < p.rsi_oversold:
        conf = p.base_confidence + p.near_support_conf + p.rsi_oversold_conf
        reasons = [f"回调至支撑{support:.2f}", f"RSI超卖{rsi:.0f}"]
        if volume_surge:
            conf += p.volume_surge_conf
            reasons.append("缩量企稳")
        if is_high_elasticity:
            conf += p.elasticity_conf_bonus
            reasons.append(f"高弹性(振幅{avg_amp:.1f}%)")
        signals.append(TTradeSignal(
            action="T_BUY", confidence=min(conf, 99),
            reason=";".join(reasons), **common,
        ))

    # ── 正T配对: 反弹至阻力 + 超买 → 做T卖出（高抛）──
    if near_resistance and rsi > p.rsi_overbought:
        conf = p.base_confidence + p.near_resistance_conf + p.rsi_overbought_conf
        reasons = [f"反弹至阻力{resistance:.2f}", f"RSI超买{rsi:.0f}"]
        if is_high_elasticity:
            conf += p.elasticity_conf_bonus
            reasons.append(f"高弹性(振幅{avg_amp:.1f}%)")
        signals.append(TTradeSignal(
            action="T_SELL", confidence=min(conf, 99),
            reason=";".join(reasons), **common,
        ))

    # ── 反T: 反弹至阻力 + 超买 → 反T卖出（高位先卖）──
    if near_resistance and rsi > p.rsi_overbought:
        conf = p.base_confidence + p.near_resistance_conf + p.rsi_overbought_conf
        reasons = [f"冲高至阻力{resistance:.2f}", f"RSI超买{rsi:.0f}"]
        if is_high_elasticity:
            conf += p.elasticity_conf_bonus
            reasons.append(f"高弹性(振幅{avg_amp:.1f}%)")
        signals.append(TTradeSignal(
            action="RT_SELL", confidence=min(conf, 99),
            reason=";".join(reasons), **common,
        ))

    # ── 反T配对: 回落至支撑 + 超卖 → 反T买入（尾盘低吸回补）──
    if near_support and rsi < p.rsi_oversold:
        conf = p.base_confidence + p.near_support_conf + p.rsi_oversold_conf
        reasons = [f"回落至支撑{support:.2f}", f"RSI超卖{rsi:.0f}"]
        if is_high_elasticity:
            conf += p.elasticity_conf_bonus
            reasons.append(f"高弹性(振幅{avg_amp:.1f}%)")
        signals.append(TTradeSignal(
            action="RT_BUY", confidence=min(conf, 99),
            reason=";".join(reasons), **common,
        ))

    return signals


def high_elasticity_check(bars: Sequence[dict], threshold: float = 4.0) -> bool:
    """是否为高弹性股票（适合做T）。"""
    return _avg_daily_amplitude_pct(bars) >= threshold
