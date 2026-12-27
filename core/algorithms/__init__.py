"""选股 / 回测 / 持仓评估算法层（core.algorithms）。

现有实现位置（先收口引用，后迁移）：
  - 选股：AutoQuant/ui/period_selector.py + app/assets/usecases XML DAG
  - 回测：smalltools/bt/regime/full_cycle_backtest.py / walk_forward.py / _backtest_*_*.py
  - 持仓评估：AutoQuant/ui/holding_evaluator.py
本层提供 run_backtest() 便利入口（懒加载，避免无谓 import）。
"""
from __future__ import annotations


def run_backtest(**kw):
    """便捷入口：回测核心收口（委托 smalltools/_full_cycle_backtest）。

    返回核心 callable 字典；具体回放由调用方透传参数，避免本层耦合具体口径。
    """
    import os
    import sys

    _small = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "smalltools")
    if _small not in sys.path:
        sys.path.insert(0, _small)
    from bt.regime.full_cycle_backtest import (  # noqa: E402
        simulate_trade, load_cache, market_state, sell_rule_for)
    return {
        "simulate_trade": simulate_trade,
        "load_cache": load_cache,
        "market_state": market_state,
        "sell_rule_for": sell_rule_for,
    }


def auto_trader():
    """自动选股买卖引擎（委托 core.algorithms.auto_trader）。"""
    from core.algorithms.auto_trader import run, load_candidates, pick_buy_list
    return {"run": run, "load_candidates": load_candidates, "pick_buy_list": pick_buy_list}


def herding():
    """主力抱团判别 + 超跌弹性（委托 core.algorithms.herding）。"""
    from core.algorithms.herding import analyze, batch
    return {"analyze": analyze, "batch": batch}


def short_term_factors():
    """短线多因子（环境+动量+资金流+事件催化，委托 core.algorithms.short_term_factors）。"""
    from core.algorithms.short_term_factors import short_term_score, event_map
    return {"short_term_score": short_term_score, "event_map": event_map}


def t_trading_api():
    """做T / 波段 / 解套算法门面（薄 re-export smalltools/t，零行为变化）。"""
    from core.algorithms import t_trading as _m
    return {k: getattr(_m, k) for k in _m.__all__ if k != "module"}


def selection_api():
    """选股核心算法门面（薄 re-export，含雷达聚合与 XML 选股链目录）。"""
    from core.algorithms import selection as _m
    return {k: getattr(_m, k) for k in _m.__all__}
