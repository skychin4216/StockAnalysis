# -*- coding: utf-8 -*-
"""大盘离场保护（MarketGuard）。

解决两个问题：
1. 趋势跟随缺少"大盘转弱离场"保护 —— 大盘连续下跌时应提前止损离场，
   等趋势修复后再入场（状态机 NORMAL -> WEAKENING -> CRISIS，含恢复逻辑）。
2. 科创板严重偏离上证指数 —— 按个股所属板块分别跟随对应指数判定：
   688/689 跟科创50，300/301 跟创业板指，其余跟上证指数。

状态语义（只用截至当日收盘的数据，无未来函数）::

    NORMAL     正常，允许开仓
    WEAKENING  转弱，停止短/中/长新开仓（超短线仍可抢反弹）
    CRISIS     恶化，全部周期停止开仓，并强平短线/中线持仓（次日开盘执行）

用法::

    guard = MarketGuard()
    states = guard.compute_states(index_df)       # {date: GuardState}
    states[as_of_date]                             # 某信号日的大盘状态
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

# 状态常量（数值越大越危险）
NORMAL = 0
WEAKENING = 1
CRISIS = 2

STATE_NAMES = {NORMAL: "正常", WEAKENING: "转弱", CRISIS: "恶化"}


def index_for_symbol(symbol: str) -> str:
    """按代码前缀返回应跟随的指数代号。"""
    code = symbol.split(".")[0]
    if code.startswith(("688", "689")):
        return "KC50"        # 科创50
    if code.startswith(("300", "301")):
        return "CYB"         # 创业板指
    return "SH"              # 上证指数


@dataclass
class GuardParams:
    """大盘离场判定阈值（百分比为负数跌幅）。"""
    crisis_daily_chg: float = -2.0      # 单日跌幅 ≤ 该值 -> CRISIS（大跌第一天收手）
    crisis_streak_days: int = 4         # 连续下跌天数 ≥ 该值 -> CRISIS
    weaken_cum3: float = -3.0           # 3日累计跌幅 ≤ 该值 -> WEAKENING
    weaken_streak_days: int = 3         # 连续下跌 ≥3 天且累计 ≤ weaken_streak_cum -> WEAKENING
    weaken_streak_cum: float = -2.0
    crisis_persist_days: int = 3        # WEAKENING 级压力持续 ≥ 该天数 -> 升级 CRISIS


class MarketGuard:
    """多指数大盘离场状态机。"""

    def __init__(self, params: Optional[GuardParams] = None):
        self.params = params or GuardParams()

    # ------------------------------------------------------------------
    def compute_states(self, df: pd.DataFrame) -> Dict[pd.Timestamp, int]:
        """对单条指数日线序列逐日计算 guard 状态。

        Args:
            df: 含 date/close 的指数日线（升序）。
        Returns:
            {date: state} 映射。
        """
        p = self.params
        if df is None or len(df) < 12:
            return {}
        data = df[["date", "close"]].copy()
        data["date"] = pd.to_datetime(data["date"])
        data = data.sort_values("date").reset_index(drop=True)
        close = data["close"].astype(float)

        ma5 = close.rolling(5).mean()
        ma10 = close.rolling(10).mean()
        day_chg = close.pct_change() * 100.0
        cum3 = close.pct_change(3) * 100.0

        states: Dict[pd.Timestamp, int] = {}
        state = NORMAL
        stress = 0          # 连续处于 WEAKENING 及以上原始触发的天数
        down_streak = 0     # 连续下跌天数

        for i in range(len(data)):
            chg = float(day_chg.iloc[i]) if not np.isnan(day_chg.iloc[i]) else 0.0
            c3 = float(cum3.iloc[i]) if not np.isnan(cum3.iloc[i]) else 0.0
            c = float(close.iloc[i])
            m5 = float(ma5.iloc[i]) if not np.isnan(ma5.iloc[i]) else None
            m10 = float(ma10.iloc[i]) if not np.isnan(ma10.iloc[i]) else None
            m5_prev = float(ma5.iloc[i - 1]) if i >= 1 and not np.isnan(ma5.iloc[i - 1]) else None

            # 连续下跌天数
            if chg < 0:
                down_streak += 1
            else:
                down_streak = 0

            # 原始触发级别
            raw = NORMAL
            weaken_hit = (
                c3 <= p.weaken_cum3
                or (down_streak >= p.weaken_streak_days and c3 <= p.weaken_streak_cum)
                or (m10 is not None and m5 is not None and c < m10 and m5 < m10)
            )
            crisis_hit = (
                chg <= p.crisis_daily_chg
                or down_streak >= p.crisis_streak_days
            )
            if crisis_hit:
                raw = CRISIS
            elif weaken_hit:
                raw = WEAKENING

            if raw >= WEAKENING:
                stress += 1
            else:
                stress = 0

            # 恢复条件：站回 MA5 且 MA5 拐头向上
            recovered = (m5 is not None and m5_prev is not None
                         and c > m5 and m5 > m5_prev)

            if raw == CRISIS:
                # 大跌日优先级最高：即使 MA5 拐头也不允许当日恢复为正常
                state = CRISIS
            elif recovered:
                state = NORMAL
                stress = 0
            elif stress >= p.crisis_persist_days:
                state = CRISIS
            elif raw == WEAKENING:
                state = WEAKENING
            # else: 保持既有状态（sticky），等待恢复

            states[data["date"].iloc[i]] = state

        return states

    # ------------------------------------------------------------------
    def build_panel(self, index_map: Dict[str, pd.DataFrame]) -> Dict[str, Dict[pd.Timestamp, int]]:
        """对 {'SH': df, 'KC50': df, 'CYB': df} 批量计算状态面板。"""
        return {key: self.compute_states(df) for key, df in index_map.items() if df is not None}

    def state_for(self, panel: Dict[str, Dict[pd.Timestamp, int]],
                  symbol: str, as_of: pd.Timestamp) -> int:
        """查询某只股票在 as_of 日应跟随的大盘状态（缺数据返回 NORMAL）。"""
        key = index_for_symbol(symbol)
        states = panel.get(key, {})
        return states.get(pd.Timestamp(as_of), NORMAL)

    def allows_new_entry(self, state: int, period: str) -> bool:
        """该状态下某周期是否允许新开仓。

        WEAKENING：超短线可抢反弹，其余停；CRISIS：全部停。
        """
        if state == CRISIS:
            return False
        if state == WEAKENING:
            return period == "ultra_short"
        return True

    def force_exit(self, state: int, period: str) -> bool:
        """该状态下某周期持仓是否应被强平（长线产业逻辑豁免，超短 T+1 自然离场）。"""
        return state == CRISIS and period in ("short", "mid")
