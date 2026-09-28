# -*- coding: utf-8 -*-
import numpy as np
import pandas as pd
import pytest

from autoquant.period_selector import (
    PeriodSelector, get_period_params, build_adaptive_profile,
    analyze_market, convergence_pct, swing_high,
    BULLISH, BEARISH, OSCILLATION, PRESET_PARAMS,
)


def make_df(closes, volumes=None, lows=None, highs=None, symbol="TEST"):
    n = len(closes)
    closes = np.asarray(closes, dtype=float)
    opens = np.concatenate([[closes[0]], closes[:-1]])
    highs = np.asarray(highs, dtype=float) if highs is not None else closes * 1.01
    lows = np.asarray(lows, dtype=float) if lows is not None else closes * 0.99
    volumes = np.asarray(volumes, dtype=float) if volumes is not None else np.full(n, 1000.0)
    dates = pd.date_range("2026-01-01", periods=n, freq="D")
    return pd.DataFrame({
        "date": dates, "open": opens, "high": highs, "low": lows,
        "close": closes, "volume": volumes, "symbol": symbol,
    })


def make_flat_then_breakout(n_flat=20, symbol="TEST"):
    """先冲高到150，回落到100平台，最后一日放量突破。"""
    up = np.linspace(100, 150, 20)          # 冲高段
    down = np.linspace(150, 100, 20)        # 回落段
    flat = np.full(n_flat, 100.0)           # 平台段
    closes = np.concatenate([up, down, flat, [104.0]])
    vols = np.concatenate([
        np.full(20, 1500.0), np.full(20, 1500.0),
        np.full(n_flat, 1000.0), [3000.0],   # 末日放量
    ])
    lows = np.concatenate([
        up * 0.99, down * 0.99, np.full(n_flat, 99.0), [99.5],
    ])
    highs = np.concatenate([
        up * 1.01, down * 1.01, np.full(n_flat, 101.0), [104.5],
    ])
    return make_df(closes, vols, lows, highs, symbol)


# ---------------------------------------------------------------------------
class TestPeriodParams:
    def test_preset_fields(self):
        ultra = PRESET_PARAMS["ultra_short"]
        assert ultra.min_pass_count == 4      # 仅统计 setup 项
        assert ultra.block_in_bear is False
        assert ultra.use_ma60 is False
        assert PRESET_PARAMS["short"].min_pass_count == 5
        assert PRESET_PARAMS["mid"].min_pass_count == 5
        long_ = PRESET_PARAMS["long"]
        assert long_.min_pass_count == 6
        assert long_.use_ma250 is True
        assert long_.volume_mode == "dryup"
        assert long_.block_in_bear is True

    def test_invalid_period_raises(self):
        with pytest.raises(ValueError):
            get_period_params("nonexistent")


class TestAdaptiveProfile:
    def test_bearish_strong(self):
        p = build_adaptive_profile(BEARISH, 60)
        assert p.max_stock_count == 2
        assert p.stop_loss == -0.03
        assert p.lookback_mult == 1.5

    def test_bullish(self):
        p = build_adaptive_profile(BULLISH, 70)
        assert p.max_stock_count == 4
        assert p.stop_loss == -0.08
        assert p.lookback_mult == 0.7

    def test_oscillation(self):
        p = build_adaptive_profile(OSCILLATION, 50)
        assert p.max_stock_count == 3
        assert p.stop_loss == -0.05


class TestMarketAnalyzer:
    def test_uptrend(self):
        closes = np.linspace(100, 160, 40)
        df = make_df(closes)
        state = analyze_market(df)
        assert state.available
        assert state.direction == BULLISH

    def test_downtrend(self):
        closes = np.linspace(160, 100, 40)
        df = make_df(closes)
        state = analyze_market(df)
        assert state.available
        assert state.direction == BEARISH

    def test_insufficient(self):
        state = analyze_market(make_df([100.0] * 10))
        assert state.available is False


class TestHelpers:
    def test_convergence_pct(self):
        assert convergence_pct([100.0, 101.0, 102.0]) == pytest.approx(2.0, rel=1e-6)
        assert convergence_pct([100.0, 100.0]) == pytest.approx(0.0)

    def test_swing_high_fallback(self):
        df = make_df([100, 102, 101, 103, 100, 104])
        sh = swing_high(df, lookback=6, left=5, right=2)
        assert sh == pytest.approx(104 * 1.01, rel=1e-6)  # 无摆动点回退最高价


class TestCheckStock:
    @pytest.mark.parametrize("period,expected", [
        ("ultra_short", 5), ("short", 6), ("mid", 8), ("long", 9),
    ])
    def test_total_checks(self, period, expected):
        df = make_df(np.linspace(100, 130, 300) + np.random.RandomState(0).randn(300))
        params = get_period_params(period)
        profile = build_adaptive_profile(OSCILLATION, 50)
        sel = PeriodSelector()
        r = sel.check_stock("TEST", df, params, profile)
        assert r.total_checks == expected
        assert 0 <= r.pass_count <= r.total_checks

    def test_breakout_passes_volume_and_no_new_low(self):
        df = make_flat_then_breakout()
        params = get_period_params("short")
        profile = build_adaptive_profile(OSCILLATION, 50)
        sel = PeriodSelector()
        r = sel.check_stock("TEST", df, params, profile)
        assert r.total_checks == 6
        assert "量能" in r.passed_checks
        assert "三日不新低" in r.passed_checks
        assert "距高点回撤" in r.passed_checks


class TestBearBlocking:
    def _bear_index(self):
        return make_df(np.linspace(160, 100, 40), symbol="INDEX")

    def test_mid_blocked_in_bear(self):
        uni = {"S1": make_flat_then_breakout()}
        sel = PeriodSelector(index_df=self._bear_index())
        report = sel.select("mid", universe=uni)
        assert report.blocked is True

    def test_ultra_not_blocked_in_bear(self):
        uni = {"S1": make_flat_then_breakout()}
        sel = PeriodSelector(index_df=self._bear_index())
        report = sel.select("ultra_short", universe=uni)
        assert report.blocked is False
