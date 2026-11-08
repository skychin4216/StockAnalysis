# -*- coding: utf-8 -*-
"""
我的工作台 · 统一动作/周期/参数模型（PC 与 APK 共享语义基线）。
对应 APK QuantWorkbenchFragment.kt 的 QuantWorkbenchState / PeriodTabAdapter。
所有"选股/持仓/做T/解套/回测/同步/刷新"与"短/中/长/基金"的周期语义，两端必须与此一致。
"""
from enum import Enum
from dataclasses import dataclass


class Action(str, Enum):
    SELECT = "select"      # 选股
    HOLDINGS = "holdings"   # 持仓
    T_TRADE = "ttrade"      # 做T
    UNWIND = "unwind"       # 解套
    BACKTEST = "backtest"   # 回测
    SYNC = "sync"           # 同步
    REFRESH = "refresh"     # 刷新


class Period(str, Enum):
    SHORT = "short"   # 短线
    MID = "mid"       # 中线
    LONG = "long"     # 长线
    FUND = "fund"     # 基金(ETF五条件)


# 与 APK PeriodTabAdapter.createFragment 一一对应的选股 usecase 集合
PERIOD_USECASE = {
    Period.SHORT: "short_term_period",
    Period.MID: "mid_term_period",
    Period.LONG: "phase_long_oscillation",
    Period.FUND: "etf_five_condition",
}

PERIOD_LABEL = {
    Period.SHORT: "短线",
    Period.MID: "中线",
    Period.LONG: "长线",
    Period.FUND: "基金",
}

# 顶部圆形动作钮（与 APK 配色对齐，供 PC QSS 复用）
ACTION_META = {
    Action.SELECT:   ("选股", "#E65100"),
    Action.HOLDINGS: ("持仓", "#EF6C00"),
    Action.T_TRADE:  ("做T", "#C62828"),
    Action.UNWIND:   ("解套", "#C62828"),
    Action.BACKTEST: ("回测", "#2E7D32"),
    Action.SYNC:     ("同步", "#00897B"),
    Action.REFRESH:  ("刷新", "#1565C0"),
}


@dataclass
class WorkbenchState:
    trade_date: str = ""          # 交易日
    main_board_only: bool = False # 仅主板
    position_cap: float = 1.0     # 保险层权益仓位上限(0~1)，对应 fund-investment-plan 多因子择时
    period: Period = Period.SHORT # 当前选股周期
    action: Action = Action.SELECT  # 当前动作

    def usecase_for(self, period: Period) -> str:
        return PERIOD_USECASE[period]
