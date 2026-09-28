import numpy as np
import pandas as pd
import pytest

from autoquant.analyzer import PerformanceAnalyzer, StrategyComparator
from autoquant.risk import MaxPositionRule, RiskEngine


def make_results(days=40):
    return pd.DataFrame({
        'date': pd.date_range('2024-01-01', periods=days),
        'cash': np.linspace(100000, 105000, days),
        'total_assets': np.linspace(100000, 110000, days),
        'total_profit': np.linspace(0, 10000, days),
        'total_profit_pct': np.linspace(0, 0.1, days),
    })


def test_performance_analyzer_returns_core_metrics():
    analyzer = PerformanceAnalyzer(make_results())
    metrics = analyzer.get_metrics()

    assert metrics['total_return'] > 0
    assert 'sharpe_ratio' in metrics
    assert metrics['max_drawdown'] <= 0


def test_strategy_comparator_compares_metrics_without_plotly():
    results = {
        'a': make_results(),
        'b': make_results(),
    }

    comparison = StrategyComparator(results).compare_metrics()

    assert list(comparison.index) == ['a', 'b']
    assert {'total_return', 'annualized_return', 'sharpe_ratio', 'max_drawdown', 'win_rate'} <= set(comparison.columns)


def test_risk_engine_reports_rule_violations():
    engine = RiskEngine()
    engine.add_rule(MaxPositionRule(max_position_pct=0.1))
    engine.set_portfolio_value(100000)

    passed, violations = engine.check_trade(trade_value=20000)

    assert passed is False
    assert any('Position exceeds' in item for item in violations)
