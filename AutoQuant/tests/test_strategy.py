import numpy as np
import pandas as pd

from autoquant.strategy import (
    CrossoverStrategy,
    MACDStrategy,
    RSIStrategy,
    SignalType,
    StrategyEngine,
)


def make_data(days=120):
    # float64：本机装有 TA-Lib 时其 MACD/EMA/RSI 要求 double 数组，
    # int64 会抛 "input array type is not double"；无 TA-Lib 的 pandas 兜底不受影响
    idx = np.arange(1, days + 1, dtype=float)
    return pd.DataFrame({
        'date': pd.date_range('2024-01-01', periods=days),
        'open': idx,
        'high': idx + 1,
        'low': idx - 1,
        'close': idx,
        'volume': [1000.0] * days,
        'symbol': ['TEST'] * days,
    })


def test_strategy_engine_lists_and_creates_builtin_strategies():
    engine = StrategyEngine()

    assert {'sma', 'macd', 'rsi', 'bollinger', 'crossover', 'multifactor'} <= set(engine.get_available_strategies())
    assert engine.create_strategy('macd').name == 'MACDStrategy'


def test_indicator_strategies_work_without_talib():
    data = make_data()

    for strategy in [MACDStrategy(), RSIStrategy(), CrossoverStrategy()]:
        signal = strategy.generate_signal(data)
        assert signal in {SignalType.LONG, SignalType.SHORT, SignalType.HOLD}
