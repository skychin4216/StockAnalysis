# -*- coding: utf-8 -*-
import os
import numpy as np
import pandas as pd
import pytest

from autoquant.holding_evaluator import (
    HoldingEvaluator, HoldingInput, load_holdings, summarize,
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


def holding(symbol="TEST", cost=100.0, qty=100, buy_date="2026-01-01"):
    return HoldingInput(symbol=symbol, name="测试股", quantity=qty,
                        avg_cost=cost, buy_date=buy_date)


class TestLoadHoldings:
    def test_load_csv(self, tmp_path):
        p = tmp_path / "holdings.csv"
        p.write_text(
            "symbol,name,quantity,avg_cost,buy_date,sector\n"
            "600519.SH,贵州茅台,100,1780.00,2026-07-01,白酒\n"
            "300750.SZ,宁德时代,200,250.00,2026-06-15,新能源\n",
            encoding="utf-8")
        holdings = load_holdings(str(p))
        assert len(holdings) == 2
        assert holdings[0].symbol == "600519.SH"
        assert holdings[0].quantity == 100
        assert holdings[1].sector == "新能源"


class TestScores:
    def setup_method(self):
        self.ev = HoldingEvaluator(period="short")

    def test_healthy_uptrend(self):
        df = make_df(np.linspace(100, 105, 60))   # +5% 盈利（低于短线 8% 止盈首档）
        e = self.ev._evaluate_one(holding(cost=100.0, buy_date="2026-02-21"), df, None)
        assert e.profit_pct == pytest.approx(5.0, rel=1e-2)
        assert e.health_score >= 55
        assert "持有" in e.advice

    def test_eight_pct_triggers_tier1_reduce(self):
        # 短线阶梯止盈改版：+8% 即触发首档减仓 1/3（原为 +10%）
        df = make_df(np.linspace(100, 108, 60))
        e = self.ev._evaluate_one(holding(cost=100.0, buy_date="2026-02-21"), df, None)
        assert e.sell_signal.action == "REDUCE"
        assert e.sell_signal.rule == "阶梯止盈"
        assert e.sell_signal.ratio == pytest.approx(0.33)
        assert "建议减仓" in e.advice

    def test_big_profit_triggers_partial_take(self):
        df = make_df(np.linspace(100, 130, 60))   # +30% 触发阶梯止盈
        e = self.ev._evaluate_one(holding(cost=100.0, buy_date="2026-02-21"), df, None)
        assert e.sell_signal.action == "REDUCE"
        assert e.sell_signal.rule == "阶梯止盈"

    def test_crashing_triggers_sell(self):
        df = make_df(np.linspace(100, 80, 60))    # -20% 亏损
        e = self.ev._evaluate_one(holding(cost=100.0), df, None)
        assert e.profit_pct < -8
        assert e.sell_signal.action == "SELL"
        assert "清仓" in e.advice or "减仓" in e.advice
        assert any("止损" in w for w in e.warnings)

    def test_insufficient_data(self):
        df = make_df([100.0] * 10)
        e = self.ev._evaluate_one(holding(), df, None)
        assert e.advice == "数据不足，无法评估"

    def test_score_ranges(self):
        df = make_df(np.linspace(100, 130, 60))
        assert 0 <= self.ev._tech_score(df) <= 100
        assert 0 <= self.ev._risk_score(df, 30.0) <= 100
        assert 0 <= self.ev._fund_score(df) <= 100


class TestSummarize:
    def test_summary_text(self):
        ev = HoldingEvaluator(period="short")
        df = make_df(np.linspace(100, 110, 60))
        evaluations = ev.evaluate([holding(cost=100.0)], {"TEST": df})
        text = summarize(evaluations)
        assert "TEST" in text
        assert "盈亏" in text


class TestPortfolioWarnings:
    def test_too_many_positions(self):
        ev = HoldingEvaluator()
        evals = []
        for i in range(7):
            e = HoldingInput(symbol=f"S{i}", quantity=100, avg_cost=10)
            from autoquant.holding_evaluator import HoldingEvaluation
            evals.append(HoldingEvaluation(symbol=f"S{i}", market_value=1000.0))
        warns = ev.portfolio_warnings(evals)
        assert any("集中" in w for w in warns)
