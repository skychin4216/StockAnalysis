# -*- coding: utf-8 -*-
"""autoquant.gui.stock_tab 正式回归测试（由 _smoke_stocktab.py 转正）。

覆盖「股票 Tab / K线趋势」核心逻辑：
- classify_trend      MA5/10/20 多空排列 → 上升/下降/震荡/数据不足
- detect_candle_patterns  日K形态识别（吞没/红三兵/放量长阳等）
- market_breadth      候选池宽度聚合
- scan_pool           本地池扫描（数据集成测试，无本地数据时自动跳过）
"""
import os

import numpy as np
import pandas as pd
import pytest

from autoquant.gui.stock_tab import (
    classify_trend, detect_candle_patterns, market_breadth, scan_pool,
)


# ── classify_trend ──────────────────────────────────────────────────
def _trend_series(closes):
    return np.asarray(closes, dtype=float)


def test_classify_trend_rising():
    # 持续上行 60 日：MA5 > MA10 > MA20 且收盘站上 MA5 → 上升趋势
    c = np.linspace(10.0, 20.0, 60)
    c[-1] = c[-5:].mean() * 1.01  # 保证 last >= ma5
    assert classify_trend(c) == "上升趋势"


def test_classify_trend_falling():
    c = np.linspace(20.0, 10.0, 60)
    c[-1] = c[-5:].mean() * 0.99  # 保证 last <= ma5
    assert classify_trend(c) == "下降趋势"


def test_classify_trend_oscillation():
    # MA 整体仍保持下行排列，但最后一根明显反抽站上 MA5：
    # 下行标签需 last<=ma5（不满足），上行标签需 ma5>ma10（不满足）→ 震荡
    c = np.linspace(20.0, 10.0, 60)
    c[-1] = c[-6:-1].mean() * 1.03
    assert classify_trend(c) == "震荡"


def test_classify_trend_insufficient_data():
    assert classify_trend(np.linspace(10, 11, 29)) == "数据不足"


# ── detect_candle_patterns ──────────────────────────────────────────
def test_detect_three_white_soldiers():
    o = np.array([10.0, 10.0, 10.05, 10.15, 10.10])
    h = np.array([10.4, 10.3, 10.4, 10.6, 10.4])
    l = np.array([9.9, 9.9, 10.0, 10.1, 10.0])
    c = np.array([10.0, 10.1, 10.2, 10.35, 10.0])
    v = np.array([100, 100, 100, 100, 100])
    hits = detect_candle_patterns(o, h, l, c, v)
    assert any(i == 3 and p == "红三兵" for i, p in hits)


def test_detect_bullish_engulfing():
    # 前一根阴线小实体，后一根阳线完全吞没
    o = np.array([10.0, 10.0, 9.55])
    h = np.array([10.3, 10.2, 10.3])
    l = np.array([9.9, 9.5, 9.45])
    c = np.array([10.0, 9.6, 10.2])
    v = np.array([100, 100, 100])
    hits = detect_candle_patterns(o, h, l, c, v)
    assert any(i == 2 and p == "看涨吞没" for i, p in hits)


def test_detect_volume_surge_big_yang():
    # 放量 2 倍 + 长阳实体 >= 半根振幅 → 放量长阳
    o = np.array([10.0, 10.0, 10.0])
    h = np.array([10.3, 10.2, 11.0])
    l = np.array([9.9, 9.8, 10.0])
    c = np.array([10.0, 9.9, 10.7])  # 实体 0.7 >= 0.5*1.0
    v = np.array([100, 100, 200])
    hits = detect_candle_patterns(o, h, l, c, v)
    assert any(i == 2 and p == "放量长阳" for i, p in hits)


def test_detect_no_pattern_on_flat_series():
    # 实体 >= 半振幅、无明显影线结构 → 不产生任何形态
    o = np.array([10.0, 10.2, 10.0])
    h = np.array([10.3, 10.5, 10.6])
    l = np.array([9.7, 9.9, 9.4])
    c = np.array([10.0, 10.1, 9.5])
    v = np.array([100, 100, 100])
    assert detect_candle_patterns(o, h, l, c, v) == []


def test_detect_hits_inside_last_90_bars():
    n = 150
    o = np.full(n, 10.0)
    h = np.full(n, 10.6)
    l = np.full(n, 9.4)
    c = np.linspace(9.0, 10.0, n)
    v = np.full(n, 100)
    hits = detect_candle_patterns(o, h, l, c, v)
    # 仅检查：返回的下标都在 [n-90, n) 内（老数据不参与形态）
    for i, _p in hits:
        assert n - 90 <= i < n


# ── market_breadth（合成数据，不依赖本地文件） ──────────────────────
def _mk_kline(dates, closes):
    return pd.DataFrame({"date": [str(d) for d in dates], "close": [float(x) for x in closes]})


def test_market_breadth_synthetic_up_market():
    # 注意：breadth 按 dropna(thresh>=3) 要求池内至少 3 只有效列，这里放 4 只
    dates = ["2025-01-%02d" % d for d in range(1, 13)]  # 12 个交易日
    items = [
        ("AAA.SH", "甲", _mk_kline(dates, [10.0 + i for i in range(12)]), "p1"),
        ("BBB.SZ", "乙", _mk_kline(dates, [20.0 + i for i in range(12)]), "p2"),
        ("CCC.SH", "丙", _mk_kline(dates, [30.0 + i for i in range(12)]), "p3"),
        ("DDD.SZ", "丁", _mk_kline(dates, [40.0 + i for i in range(12)]), "p4"),
    ]
    adv, dec, strong, out_dates = market_breadth(items, lookback=60)
    assert out_dates is not None and len(out_dates) == 12
    # 全部逐日上涨：d2..d12 每天 4 涨 0 跌，强势占比 1.0
    assert (adv.iloc[1:] == 4).all()
    assert (dec.iloc[1:] == 0).all()
    assert (strong.iloc[1:] == 1.0).all()


def test_market_breadth_too_few_items():
    dates = ["2025-01-%02d" % d for d in range(1, 13)]
    items = [("AAA.SH", "甲", _mk_kline(dates, list(range(12))), "p1")]
    adv, dec, strong, out_dates = market_breadth(items, lookback=60)
    # 仅 1 只：无"涨/跌家数"对比意义 → 返回 None（与实现约定一致）
    assert adv is None and dec is None and strong is None and out_dates is None


# ── scan_pool（真实本地数据集成测试；无数据自动跳过） ────────────────
def test_scan_pool_local_data():
    items = scan_pool()
    if not items:
        pytest.skip("本地池无数据（AutoQuant/data/cache 与 data/*.csv 均为空）")
    syms = set()
    for sym, _name, df, _p in items:
        assert len(df) >= 30          # 过滤掉 <30 根K线的文件
        assert sym not in syms        # cache 与 data/ 兜底之间不重复
        syms.add(sym)
        for col in ("date", "open", "high", "low", "close", "volume"):
            assert col in df.columns
    # 对真实池跑一次宽度聚合（至少不抛异常；数据不足返回 None 合法）
    adv, dec, strong, dates = market_breadth(items, 60)
    if adv is not None:
        assert len(adv) == len(dec) == len(strong) == len(dates)
