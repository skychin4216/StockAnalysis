# -*- coding: utf-8 -*-
"""卖出引擎：移植自 StockAnalysis 的 AutoSellEngine。

10 条卖出规则按紧急度短路判定，支持四周期参数差异（豆包完全交易系统风控 2026-08）：
- 超短（1-3日）：止损 -5% / 止盈 3-7% 分批，到期强制清仓
- 短波（3-15日）：止损 -6.5%（豆包6-7%）/ 止盈 8-15% 分批
- 中线（1-6月）：兜底止损 -10%（跌破60周均线清仓）/ 止盈新高分批
- 长线（6月-3年）：兜底 -25%，仅突发利空才卖
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Set

import numpy as np
import pandas as pd

# 全局常量（对齐 AutoSellEngine L46–65）
HARD_STOP_LOSS_PCT = -8.0          # 硬止损 %（被分周期豆包值覆盖）
SHORT_STOP_PCT = -6.5              # 短线止损 6-7%（豆包）
MID_STOP_PCT = -10.0               # 中线兜底止损（豆包：跌破60周均线清仓兜底）
ULTRA_STOP_PCT = -5.0              # 超短止损（豆包5%）
MAX_DRAWDOWN_PCT = -12.0           # 高点回撤止损 %
TIME_FORCE_CLOSE_DAYS = 10         # 持仓超过 N 天且无进展
CHANDELIER_ATR_MULT = 3.0          # 吊灯 ATR 倍数
TRAIL_ACTIVATE_PCT = 8.0           # 移动止盈启动盈利 %
TRAIL_RETRACE_RATIO = 0.5          # 回撤占盈利比例
VOLUME_SURGE_MULT = 2.0            # 放量倍数
VOLUME_CLIMAX_PRICE_PCT = 1.0      # 滞涨涨幅上限 %
RSI_OVERBOUGHT = 75.0
RSI_DECLINE_DAYS = 2
SECTOR_WEAKNESS_PCT = -2.0         # 板块弱势跌幅 %
TP_TIERS = ((10.0, 0.33), (15.0, 0.33), (20.0, 1.0))  # 阶梯止盈


@dataclass
class SellDecision:
    action: str = "HOLD"           # HOLD / SELL / REDUCE
    ratio: float = 0.0             # 卖出比例 0-1
    rule: str = ""
    reason: str = ""
    urgency: int = 0


@dataclass
class PositionSnapshot:
    """评估所需的持仓快照。"""
    symbol: str
    avg_cost: float
    quantity: int = 0
    holding_days: int = 0
    tp_tiers_done: Set[int] = field(default_factory=set)  # 已执行的止盈档位索引


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.rolling(period, min_periods=period).mean()
    avg_loss = loss.rolling(period, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    return (100.0 - 100.0 / (1.0 + rs)).fillna(50.0)


class AutoSellEngine:
    """按周期配置的卖出引擎。"""

    def __init__(self, period: str = "short",
                 adaptive_stop_loss: Optional[float] = None):
        """
        Args:
            period: ultra_short / short / mid / long
            adaptive_stop_loss: 大盘自适应硬止损（小数，如 -0.05）；None 用默认。
        """
        self.period = period
        if period == "long":
            self.hard_stop_pct = -25.0
        elif period == "ultra_short":
            self.hard_stop_pct = ULTRA_STOP_PCT
            self.take_profit_pct = 3.0          # 豆包止盈 3-7% 分批（见 _tp_tiers）
        elif period == "mid":
            self.hard_stop_pct = MID_STOP_PCT
        elif period == "short":
            self.hard_stop_pct = SHORT_STOP_PCT
        else:
            self.hard_stop_pct = HARD_STOP_LOSS_PCT
        # 大盘自适应硬止损：显式传入时覆盖周期默认值（对齐 Kotlin AutoSellConfig.hardStopLossPct）
        if adaptive_stop_loss is not None:
            self.hard_stop_pct = adaptive_stop_loss * 100.0

    # ------------------------------------------------------------------
    def evaluate(self, pos: PositionSnapshot, df: pd.DataFrame,
                 sector_change_pct: Optional[float] = None) -> SellDecision:
        """按紧急度顺序短路评估。df 需含 open/high/low/close/volume。"""
        if df is None or len(df) < 30:
            return SellDecision("HOLD", 0, "", "数据不足", 0)

        last_close = float(df["close"].iloc[-1])
        if pos.avg_cost <= 0:
            return SellDecision("HOLD", 0, "", "成本无效", 0)
        profit_pct = (last_close / pos.avg_cost - 1.0) * 100.0
        # 峰值窗口：从入场日起算（持仓天数+1 根，上限30）。
        # 若用固定 tail(30)，买入回调股当日就会因"入场前已存在的回撤"触发峰值类止损。
        peak_n = min(max(pos.holding_days + 1, 1), 30)

        # 超短线 T+1：到期强制清仓；止损-5%/止盈3-7%分批（豆包）
        if self.period == "ultra_short":
            if pos.holding_days >= 1:
                return SellDecision("SELL", 1.0, "T+1到期",
                                    "超短线T+1到期，次日集合竞价强制清仓", 10)
            if profit_pct <= self.hard_stop_pct:
                return SellDecision("SELL", 1.0, "硬止损",
                                    f"亏损{profit_pct:.1f}%≤{self.hard_stop_pct}%", 10)
            if profit_pct >= 7.0:
                return SellDecision("SELL", 1.0, "止盈",
                                    f"盈利{profit_pct:.1f}%≥7%，清仓", 9)
            if profit_pct >= self.take_profit_pct:
                return SellDecision("REDUCE", 0.5, "止盈",
                                    f"盈利{profit_pct:.1f}%∈[3%,7%)，减半仓", 9)
            return SellDecision("HOLD", 0, "", "超短线持有中", 0)

        # 长线：只在突发利空才卖（3日累计需持仓≥3天，避免入场前跌幅误杀）
        if self.period == "long":
            day_chg = (float(df["close"].iloc[-1]) / float(df["close"].iloc[-2]) - 1) * 100
            cum3 = (float(df["close"].iloc[-1]) / float(df["close"].iloc[-4]) - 1) * 100 \
                if len(df) >= 4 else 0.0
            if day_chg < -7.0 or (pos.holding_days >= 3 and cum3 < -15.0):
                return SellDecision("SELL", 1.0, "突发利空",
                                    f"单日{day_chg:.1f}%/3日{cum3:.1f}%，长线保护性卖出", 10)
            if profit_pct <= self.hard_stop_pct:
                return SellDecision("SELL", 1.0, "硬止损",
                                    f"亏损{profit_pct:.1f}%≤{self.hard_stop_pct}%", 10)
            return SellDecision("HOLD", 0, "", "长线常规信号过滤", 0)

        checks = [
            (10, self._hard_stop, (profit_pct,)),
            (9, self._max_drawdown, (df, last_close, peak_n)),
            (8, self._chandelier, (df, last_close, peak_n)),
            (7, self._time_stall, (df, pos.holding_days)),
            (7, self._ma_death_cross, (df,)),
            (6, self._trailing_profit, (df, last_close, profit_pct, peak_n)),
            (6, self._volume_climax, (df, profit_pct)),
            (5, self._tp_tiers, (profit_pct, pos)),
            (5, self._rsi_reversal, (df,)),
            (5, self._sector_weakness, (sector_change_pct,)),
        ]
        for urgency, fn, args in checks:
            decision = fn(*args)
            if decision is not None:
                decision.urgency = urgency
                return decision
        return SellDecision("HOLD", 0, "", "无卖出信号", 0)

    # ---------------- 各规则 ----------------
    def _hard_stop(self, profit_pct: float) -> Optional[SellDecision]:
        if profit_pct <= self.hard_stop_pct:
            return SellDecision("SELL", 1.0, "硬止损",
                                f"亏损{profit_pct:.1f}%≤{self.hard_stop_pct}%", 10)
        return None

    def _max_drawdown(self, df: pd.DataFrame, last_close: float,
                      peak_n: int = 30) -> Optional[SellDecision]:
        peak = float(df["close"].tail(peak_n).max())
        if peak > 0:
            dd = (last_close - peak) / peak * 100.0
            if dd <= MAX_DRAWDOWN_PCT:
                return SellDecision("SELL", 1.0, "最大回撤",
                                    f"距持仓期高点回撤{dd:.1f}%≤{MAX_DRAWDOWN_PCT}%", 9)
        return None

    def _chandelier(self, df: pd.DataFrame, last_close: float,
                    peak_n: int = 30) -> Optional[SellDecision]:
        closes = df["close"].to_numpy()
        if len(closes) < 15:
            return None
        atr = float(np.abs(np.diff(closes[-15:])).mean())
        peak = float(df["close"].tail(peak_n).max())
        if atr > 0 and last_close <= peak - CHANDELIER_ATR_MULT * atr:
            return SellDecision("SELL", 1.0, "吊灯止损",
                                f"现价跌破持仓期高点-{CHANDELIER_ATR_MULT}×ATR", 8)
        return None

    def _time_stall(self, df: pd.DataFrame, holding_days: int) -> Optional[SellDecision]:
        if holding_days >= TIME_FORCE_CLOSE_DAYS and len(df) >= 4:
            closes = df["close"].to_numpy()[-4:]
            momentum = (closes[-1] - closes[0]) / closes[0] * 100.0
            if momentum < 1.0:
                return SellDecision("SELL", 1.0, "时间无进展",
                                    f"持仓{holding_days}天且近3日动量{momentum:.1f}%<1%", 7)
        return None

    def _ma_death_cross(self, df: pd.DataFrame) -> Optional[SellDecision]:
        close = df["close"]
        if len(close) < 21:
            return None
        ma5 = close.rolling(5).mean()
        ma20 = close.rolling(20).mean()
        if math.isnan(ma5.iloc[-2]) or math.isnan(ma20.iloc[-2]):
            return None
        if ma5.iloc[-2] > ma20.iloc[-2] and ma5.iloc[-1] < ma20.iloc[-1]:
            return SellDecision("SELL", 1.0, "MA死叉",
                                "MA5下穿MA20", 7)
        return None

    def _trailing_profit(self, df: pd.DataFrame, last_close: float,
                         profit_pct: float, peak_n: int = 30) -> Optional[SellDecision]:
        if profit_pct >= TRAIL_ACTIVATE_PCT:
            peak = float(df["close"].tail(peak_n).max())
            if peak > 0:
                retrace = (peak - last_close) / peak * 100.0
                if profit_pct > 0 and retrace / profit_pct >= TRAIL_RETRACE_RATIO:
                    return SellDecision("SELL", 1.0, "移动止盈",
                                        f"盈利{profit_pct:.1f}%后回撤占盈利{retrace / profit_pct:.0%}", 6)
        return None

    def _volume_climax(self, df: pd.DataFrame, profit_pct: float) -> Optional[SellDecision]:
        vols = df["volume"].astype(float)
        if len(vols) < 6:
            return None
        avg_vol = float(vols.iloc[-6:-1].mean())
        day_chg = (float(df["close"].iloc[-1]) / float(df["close"].iloc[-2]) - 1) * 100
        if avg_vol > 0 and vols.iloc[-1] / avg_vol >= VOLUME_SURGE_MULT \
                and day_chg < VOLUME_CLIMAX_PRICE_PCT and profit_pct > -1.0:
            return SellDecision("SELL", 1.0, "放量滞涨",
                                f"量能放大{vols.iloc[-1] / avg_vol:.1f}倍但涨幅仅{day_chg:.1f}%", 6)
        return None

    def _tp_tiers(self, profit_pct: float, pos: PositionSnapshot) -> Optional[SellDecision]:
        # 豆包体系分周期阶梯止盈：短线 8-15% 分批；中线新高分批（≤20%）。
        tiers = TP_TIERS
        if self.period == "short":
            tiers = ((8.0, 0.33), (12.0, 0.33), (15.0, 1.0))
        elif self.period == "mid":
            tiers = ((15.0, 0.33), (20.0, 1.0))
        for i, (threshold, ratio) in enumerate(tiers):
            if profit_pct >= threshold and i not in pos.tp_tiers_done:
                return SellDecision("REDUCE" if ratio < 1.0 else "SELL", ratio,
                                    "阶梯止盈",
                                    f"[TP_TIER_{i + 1}]盈利{profit_pct:.1f}%≥{threshold}%，卖出{ratio:.0%}", 5)
        return None

    def _rsi_reversal(self, df: pd.DataFrame) -> Optional[SellDecision]:
        rsi = _rsi(df["close"], 14)
        if len(rsi) < RSI_DECLINE_DAYS + 1:
            return None
        recent = rsi.iloc[-(RSI_DECLINE_DAYS + 1):].to_numpy()
        if rsi.iloc[-1] >= RSI_OVERBOUGHT and \
                all(recent[i] > recent[i + 1] for i in range(len(recent) - 1)):
            return SellDecision("SELL", 1.0, "RSI超买反转",
                                f"RSI={rsi.iloc[-1]:.0f}≥{RSI_OVERBOUGHT}且连降{RSI_DECLINE_DAYS}日", 5)
        return None

    def _sector_weakness(self, sector_change_pct: Optional[float]) -> Optional[SellDecision]:
        if sector_change_pct is not None and sector_change_pct <= SECTOR_WEAKNESS_PCT:
            return SellDecision("SELL", 1.0, "板块弱势",
                                f"所属板块当日跌幅{sector_change_pct:.1f}%", 5)
        return None
