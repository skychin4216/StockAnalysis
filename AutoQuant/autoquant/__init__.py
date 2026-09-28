# -*- coding: utf-8 -*-
"""AutoQuant 包入口（v2: 全懒加载）。

旧版在 import autoquant 时链式导入 data/strategy/backtest/analyzer/
dragon_filter/period_selector...（连带 pandas/matplotlib/akshare/yfinance），
实测冷启动 12~86 秒，是 exe 启动慢的头号原因。
现改为 PEP 562 __getattr__ 按需导入：import autoquant 本身 < 0.1 秒，
首次访问具体类时才付出对应模块的导入成本。
"""

__version__ = '1.0.0'

# 名称 → 子模块映射（属性名与子模块内导出名一致）
_LAZY_MAP = {
    'DataFeed': '.data',
    'StrategyEngine': '.strategy',
    'BaseStrategy': '.strategy',
    'BackTestEngine': '.backtest',
    'RiskEngine': '.risk',
    'PerformanceAnalyzer': '.analyzer',
    'DragonStockFilter': '.dragon_filter',
    'StockFilterConfig': '.dragon_filter',
    'FinancialData': '.dragon_filter',
    'IndustryMomentumAnalyzer': '.dragon_filter',
    'create_dragon_filter': '.dragon_filter',
    'PeriodSelector': '.period_selector',
    'PeriodParams': '.period_selector',
    'PRESET_PARAMS': '.period_selector',
    'AutoSellEngine': '.sell_engine',
    'SellDecision': '.sell_engine',
    'PositionSnapshot': '.sell_engine',
    'HoldingEvaluator': '.holding_evaluator',
    'HoldingInput': '.holding_evaluator',
    'load_holdings': '.holding_evaluator',
    'build_position_plan': '.position_planner',
    'plan_to_holdings_rows': '.position_planner',
    'AddPositionEngine': '.add_position_engine',
    'compute_add_quantity': '.add_position_engine',
    'plan_add_positions': '.add_position_engine',
    'TTradeEngine': '.t_trade_engine',
    'generate_t_signals': '.t_trade_engine',
    'high_elasticity_check': '.t_trade_engine',
    'TradingAgent': '.autonomous_agent',
    'AgentConfig': '.autonomous_agent',
    'DailyReport': '.autonomous_agent',
    'Action': '.autonomous_agent',
    'render_report': '.autonomous_agent',
    'MarketGuard': '.market_guard',
    'LeaderStockPool': '.leader_stock_pool',
    'SectorHotRanker': '.SectorHotRanker',
    # 可选集成（缺依赖时返回 None，与旧行为一致）
    'VnpyTrader': '.vnpy_integration',
    'VnpyConfig': '.vnpy_integration',
    'VnpyCTAStrategy': '.vnpy_integration',
    'run_vnpy_gui': '.vnpy_integration',
    'QlibResearch': '.qlib_integration',
    'RDAGentResearch': '.qlib_integration',
    'download_qlib_data': '.qlib_integration',
}

# 集成可用性标志（模块自身内部也有同名标志）
# 注意：不在此处预置 VnpyTrader=None 等，否则会短路 __getattr__ 懒加载
VNPY_AVAILABLE = False
QLIB_AVAILABLE = False


def _import_vnpy():
    """兼容旧接口：触发 vnpy 集成导入。"""
    global VNPY_AVAILABLE, VnpyTrader, VnpyConfig, VnpyCTAStrategy, run_vnpy_gui
    try:
        from .vnpy_integration import (VnpyTrader as _a, VnpyConfig as _b,
                                       VnpyCTAStrategy as _c, run_vnpy_gui as _d)
        VnpyTrader, VnpyConfig = _a, _b
        VnpyCTAStrategy, run_vnpy_gui = _c, _d
        VNPY_AVAILABLE = True
    except ImportError:
        VNPY_AVAILABLE = False


def _import_qlib():
    """兼容旧接口：触发 qlib 集成导入。"""
    global QLIB_AVAILABLE, QlibResearch, RDAGentResearch, download_qlib_data
    try:
        from .qlib_integration import (QlibResearch as _a, RDAGentResearch as _b,
                                       download_qlib_data as _c)
        QlibResearch, RDAGentResearch = _a, _b
        download_qlib_data = _c
        QLIB_AVAILABLE = True
    except ImportError:
        QLIB_AVAILABLE = False


def __getattr__(name):
    sub = _LAZY_MAP.get(name)
    if sub is None:
        raise AttributeError(f"module 'autoquant' has no attribute {name!r}")
    from importlib import import_module
    try:
        mod = import_module(sub, __name__)
    except ImportError:
        # 与旧版 try/except 行为一致：可选依赖缺失时返回 None
        globals()[name] = None
        return None
    value = getattr(mod, name)
    globals()[name] = value   # 缓存，后续访问零开销
    return value


def __dir__():
    return sorted(set(globals()) | set(_LAZY_MAP))


__all__ = list(_LAZY_MAP) + ['VNPY_AVAILABLE', 'QLIB_AVAILABLE',
                             '_import_vnpy', '_import_qlib', '__version__']
