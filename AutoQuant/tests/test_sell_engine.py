# -*- coding: utf-8 -*-
import numpy as np
import pandas as pd
import pytest

from autoquant.sell_engine import (
    AutoSellEngine, PositionSnapshot, TP_TIERS,
)


def make_df(closes, volumes=None, symbol="TEST"):
    n = len(closes)
    closes = np.asarray(closes, dtype=float)
    opens = np.concatenate([[closes[0]], closes[:-1]])
    highs = closes * 1.01
    lows = closes * 0.99
    volumes = np.asarray(volumes, dtype=float) if volumes is not None else np.full(n, 1000.0)
    dates = pd.date_range("2026-01-01", periods=n, freq="D")
    return pd.DataFrame({
        "date": dates, "open": opens, "high": highs, "low": lows,
        "close": closes, "volume": volumes, "symbol": symbol,
    })


def flat_series(n=40, price=100.0):
    return make_df(np.full(n, price))


def pos(cost=100.0, days=3):
    return PositionSnapshot(symbol="TEST", avg_cost=cost, quantity=100,
                            holding_days=days)


class TestHardStop:
    def test_hard_stop_triggers(self):
        engine = AutoSellEngine("short")
        df = flat_series(price=90.0)
        d = engine.evaluate(pos(cost=100.0), df)
        assert d.action == "SELL"
        assert d.rule == "硬止损"
        assert d.ratio == 1.0

    def test_adaptive_stop_loss(self):
        # 大盘自适应硬止损 -5% 覆盖短线默认 -6.5%，-6% 亏损触发
        engine = AutoSellEngine("short", adaptive_stop_loss=-0.05)
        df = flat_series(price=94.0)
        d = engine.evaluate(pos(cost=100.0), df)
        assert d.action == "SELL"
        assert d.rule == "硬止损"


class TestTpTiers:
    def test_first_tier(self):
        engine = AutoSellEngine("short")
        df = flat_series(price=111.0)
        d = engine.evaluate(pos(cost=100.0), df)
        assert d.rule == "阶梯止盈"
        assert d.ratio == pytest.approx(0.33)
        assert "TP_TIER_1" in d.reason

    def test_skip_done_tier(self):
        engine = AutoSellEngine("short")
        df = flat_series(price=116.0)
        p = pos(cost=100.0)
        p.tp_tiers_done = {0}
        d = engine.evaluate(p, df)
        assert d.rule == "阶梯止盈"
        assert "TP_TIER_2" in d.reason


class TestLongPeriod:
    def test_normal_loss_filtered(self):
        engine = AutoSellEngine("long")
        df = flat_series(price=90.0)
        d = engine.evaluate(pos(cost=100.0), df)
        assert d.action == "HOLD"

    def test_crash_day_sells(self):
        engine = AutoSellEngine("long")
        closes = np.full(40, 100.0)
        closes[-1] = 92.0   # 单日 -8%
        df = make_df(closes)
        d = engine.evaluate(pos(cost=100.0), df)
        assert d.action == "SELL"
        assert d.rule == "突发利空"


class TestUltraShort:
    def test_t1_force_close(self):
        engine = AutoSellEngine("ultra_short")
        df = flat_series(price=101.0)
        d = engine.evaluate(pos(cost=100.0, days=1), df)
        assert d.rule == "T+1到期"

    def test_take_profit_3pct(self):
        engine = AutoSellEngine("ultra_short")
        df = flat_series(price=103.5)
        d = engine.evaluate(pos(cost=100.0, days=0), df)
        assert d.rule == "止盈"

    def test_stop_loss_5pct(self):
        # 超短止损改版后为 -5%（豆包），-5% 边界触发清仓
        engine = AutoSellEngine("ultra_short")
        df = flat_series(price=95.0)
        d = engine.evaluate(pos(cost=100.0, days=0), df)
        assert d.action == "SELL"
        assert d.rule == "硬止损"

    def test_small_loss_not_triggered(self):
        # -2.5% 未达 -5% 止损线 → 持有
        engine = AutoSellEngine("ultra_short")
        df = flat_series(price=97.5)
        d = engine.evaluate(pos(cost=100.0, days=0), df)
        assert d.action == "HOLD"


class TestHoldCase:
    def test_no_signal(self):
        engine = AutoSellEngine("short")
        closes = np.linspace(100, 104, 40)   # 温和上涨，无触发
        df = make_df(closes)
        d = engine.evaluate(pos(cost=100.0), df)
        assert d.action == "HOLD"

    def test_insufficient_data(self):
        engine = AutoSellEngine("short")
        d = engine.evaluate(pos(), make_df([100.0] * 10))
        assert d.action == "HOLD"


class TestSectorWeakness:
    def test_sector_drop(self):
        engine = AutoSellEngine("short")
        df = flat_series(price=101.0)
        d = engine.evaluate(pos(cost=100.0), df, sector_change_pct=-2.5)
        assert d.action == "SELL"
        assert d.rule == "板块弱势"
