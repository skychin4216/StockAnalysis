# -*- coding: utf-8 -*-
"""选股核心算法门面（core.algorithms.selection，薄 re-export）。

现有实现分散在 `core/algorithms/{quant_pick,auto_trader,herding,short_term_factors,
boll_signal}.py` 与 `smalltools/screen/ambush_rank.py`；选股链（三态/四相）由
`app/src/main/assets/usecases/*.xml` 定义。本层统一入口，零行为变化。
"""
from __future__ import annotations

import importlib
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SMALLTOOLS = os.path.join(_ROOT, "smalltools")


def _rel(name: str):
    return importlib.import_module(name, __package__)


def _small(name: str):
    if _SMALLTOOLS not in sys.path:
        sys.path.insert(0, _SMALLTOOLS)
    return importlib.import_module(name)


# ── 选股核心 ──────────────────────────────────────────────────────
def quant_pick(*a, **kw):
    """量化精选（六层闸门）。"""
    return _rel(".quant_pick").pick(*a, **kw)


def auto_trader(*a, **kw):
    """自动选股买卖引擎。"""
    return _rel(".auto_trader").run(*a, **kw)


def auto_trade_candidates(*a, **kw):
    """自动交易候选池。"""
    return _rel(".auto_trader").load_candidates(*a, **kw)


def herding(*a, **kw):
    """主力抱团判别 + 超跌弹性。"""
    return _rel(".herding").analyze(*a, **kw)


def herding_batch(*a, **kw):
    """批量主力抱团。"""
    return _rel(".herding").batch(*a, **kw)


def short_term_score(*a, **kw):
    """短线多因子打分（环境+动量+资金流+事件催化）。"""
    return _rel(".short_term_factors").short_term_score(*a, **kw)


def boll_security_scan(*a, **kw):
    """BOLL 信号扫描。"""
    return _rel(".boll_signal").security_scan(*a, **kw)


def backtest_precompute(*a, **kw):
    """量化精选回测预处理。"""
    return _rel(".quant_backtest").precompute(*a, **kw)


def backtest_evaluate(*a, **kw):
    """量化精选回测评估。"""
    return _rel(".quant_backtest").evaluate(*a, **kw)


# ── 雷达 / 备选池聚合 ─────────────────────────────────────────────
def ambush_rank(*a, **kw):
    """雷达 TOP10 聚合打分（展示层，不影响选股 DAG）。"""
    return _small("screen.ambush_rank").rank(*a, **kw)


def ambush_build(*a, **kw):
    """雷达名单落盘。"""
    return _small("screen.ambush_rank").build(*a, **kw)


def usecases_dir():
    """双端共享的选股链 XML 目录。"""
    return os.path.join(_ROOT, "app", "src", "main", "assets", "usecases")


__all__ = [
    "quant_pick", "auto_trader", "auto_trade_candidates", "herding",
    "herding_batch", "short_term_score", "boll_security_scan",
    "backtest_precompute", "backtest_evaluate", "ambush_rank",
    "ambush_build", "usecases_dir",
]
