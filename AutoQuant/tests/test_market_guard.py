# -*- coding: utf-8 -*-
import numpy as np
import pandas as pd

from autoquant.market_guard import (
    MarketGuard, GuardParams, index_for_symbol,
    NORMAL, WEAKENING, CRISIS, STATE_NAMES,
)


def make_index_df(closes, start="2026-01-01"):
    n = len(closes)
    dates = pd.bdate_range(start, periods=n)
    closes = np.asarray(closes, dtype=float)
    return pd.DataFrame({
        "date": dates, "open": closes, "high": closes * 1.01,
        "low": closes * 0.99, "close": closes,
        "volume": np.full(n, 1e6), "symbol": "IDX",
    })


def series_states(closes):
    df = make_index_df(closes)
    states = MarketGuard().compute_states(df)
    return [states[d] for d in df["date"]]


class TestIndexMapping:
    def test_star_maps_kc50(self):
        assert index_for_symbol("688123.SH") == "KC50"
        assert index_for_symbol("689009.SH") == "KC50"

    def test_chinext_maps_cyb(self):
        assert index_for_symbol("300750.SZ") == "CYB"
        assert index_for_symbol("301236.SZ") == "CYB"

    def test_others_map_sh(self):
        assert index_for_symbol("600519.SH") == "SH"
        assert index_for_symbol("002378.SZ") == "SH"


class TestStateTransitions:
    def test_crash_day_triggers_crisis_same_day(self):
        """单日大跌(<=-2%)当天即恶化——第一天收手离场。"""
        closes = list(np.linspace(100, 110, 20)) + [107.5]  # 末日约-2.3%
        states = series_states(closes)
        assert states[-1] == CRISIS

    def test_crash_priority_over_recovery(self):
        """大跌日即使收盘>MA5且MA5拐头也不允许恢复为正常。"""
        up = list(np.linspace(100, 120, 15))
        crash = [110.0]                     # 大跌
        rebound = [118.0]                   # 强反弹回到MA5上方
        closes = up + crash + rebound
        states = series_states(closes)
        assert states[-2] == CRISIS         # 大跌当日必须恶化

    def test_four_consecutive_down_days_crisis(self):
        closes = list(np.linspace(100, 110, 20)) + [109, 108, 107, 106]
        states = series_states(closes)
        assert states[-1] == CRISIS

    def test_recovery_requires_ma5_turn(self):
        """恢复需要收盘站回MA5且MA5拐头，不能单日反抽就解除。"""
        up = list(np.linspace(100, 120, 20))
        crash = [112.0, 109.0]
        closes = up + crash + [111.0]       # 弱反弹(仍在MA5下方)
        states = series_states(closes)
        assert states[-2] == CRISIS
        assert states[-1] in (WEAKENING, CRISIS)  # 不允许立刻回到NORMAL


class TestEntryExitPolicy:
    def setup_method(self):
        self.g = MarketGuard()

    def test_crisis_blocks_all_entries(self):
        for period in ("ultra_short", "short", "mid", "long"):
            assert self.g.allows_new_entry(CRISIS, period) is False

    def test_weakening_only_allows_ultra(self):
        assert self.g.allows_new_entry(WEAKENING, "ultra_short") is True
        assert self.g.allows_new_entry(WEAKENING, "short") is False
        assert self.g.allows_new_entry(WEAKENING, "long") is False

    def test_force_exit_short_mid_not_long(self):
        """恶化强平短/中；长线豁免(产业逻辑)；超短T+1自行了结。"""
        assert self.g.force_exit(CRISIS, "short") is True
        assert self.g.force_exit(CRISIS, "mid") is True
        assert self.g.force_exit(CRISIS, "long") is False
        assert self.g.force_exit(CRISIS, "ultra_short") is False
        assert self.g.force_exit(WEAKENING, "short") is False


class TestPanel:
    def test_state_for_missing_index_is_normal(self):
        g = MarketGuard()
        panel = {}
        assert g.state_for(panel, "600519.SH", pd.Timestamp("2026-07-02")) == NORMAL

    def test_build_panel_and_lookup(self):
        df = make_index_df(list(np.linspace(100, 110, 20)) + [107.0])
        g = MarketGuard()
        panel = g.build_panel({"SH": df})
        d = df["date"].iloc[-1]
        assert g.state_for(panel, "600519.SH", d) == CRISIS
        assert g.state_for(panel, "688123.SH", d) == NORMAL  # 688走KC50,无数据→NORMAL
