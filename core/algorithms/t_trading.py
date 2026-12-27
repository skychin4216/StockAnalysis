# -*- coding: utf-8 -*-
"""做T / 波段 / 解套算法门面（core.algorithms.t_trading，薄 re-export）。

单一事实源仍在 `smalltools/t/*.py`（与 exe / APK Kotlin 镜像同口径）；本层只做
延迟导入与统一入口，**不重写、不改任何算法参数或判定逻辑**。

用法：
    from core.algorithms import t_trading
    params = t_trading.common_params()
    dec = t_trading.decide_t(...)
    advice = t_trading.position_advice(...)
"""
from __future__ import annotations

import importlib
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SMALLTOOLS = os.path.join(_ROOT, "smalltools")


def module(name: str):
    """按模块名加载 smalltools 下的算法模块（延迟导入，零副作用）。"""
    if _SMALLTOOLS not in sys.path:
        sys.path.insert(0, _SMALLTOOLS)
    return importlib.import_module(name)


# ── 公共参数与画像 ────────────────────────────────────────────────
def common_param_groups(user_cfg=None):
    """5 组 68 项做T公共参数（单一事实源 smalltools/t/t_common.py）。"""
    return module("t.t_common").common_param_groups(user_cfg)


def common_params(user_cfg=None):
    """拍平后的公共参数清单。"""
    return module("t.t_common").common_params(user_cfg)


def stock_profile(code, **kw):
    """单票做T画像（仓位模式 / 步长 / 用户覆盖）。"""
    return module("t.stock_t_profile").profile(code, **kw)


# ── 决策链路 ──────────────────────────────────────────────────────
def decide_t(*a, **kw):
    """做T方向决策（T_BUY / T_SELL / HOLD）。"""
    return module("t.t_decision").decide(*a, **kw)


def preflight(*a, **kw):
    """T-1 预检（缺口 / MA5-10 / 板块）。"""
    return module("t.t_preflight").analyze(*a, **kw)


def direction(*a, **kw):
    """方向闸门（下跌中拒绝正T买回等）。"""
    return module("t.t_direction_gate").direction(*a, **kw)


def resonance_gate(*a, **kw):
    """做T强共振闸。"""
    return module("t.t_resonance").resonance_gate(*a, **kw)


def position_advice(*a, **kw):
    """仓位建议（高位多卖 / 低位低吸）。"""
    return module("t.t_position").advice(*a, **kw)


def position_lot_decide(*a, **kw):
    """动态仓位 / 股数决策。"""
    return module("t.dynamic_position_lot").decide(*a, **kw)


def quadrant_buyback(*a, **kw):
    """量价象限买回软闸。"""
    return module("t.vp_quadrant_gate").check_buyback(*a, **kw)


# ── 计划 / 执行 / 文本 ────────────────────────────────────────────
def plan_t(*a, **kw):
    """滚动T计划（含反T/满仓滚动）。"""
    return module("t.rolling_t").plan_t(*a, **kw)


def plan_forward_t(*a, **kw):
    """低开正T计划。"""
    return module("t.rolling_t").plan_forward_t(*a, **kw)


def forward_t_entry(*a, **kw):
    """低开正T真实桥入场判定。"""
    return module("t.etf_forward_t").decide_entry(*a, **kw)


def run_t_trade(*a, **kw):
    """做T/解套/波段统一 usecase 入口。"""
    return module("t.t_trade_usecase").run_t_trade(*a, **kw)


def run_t_trade_dag(*a, **kw):
    """做T DAG 执行入口。"""
    return module("t.t_trade_usecase").run_t_trade_dag(*a, **kw)


def range_context(*a, **kw):
    """预测区间上下文。"""
    return module("t.t_trade_usecase").range_context(*a, **kw)


def plan_text(*a, **kw):
    """做T计划通知文本（exe / APK 通知格式同源）。"""
    return module("t.t_plan_text").text_for(*a, **kw)


__all__ = [
    "module", "common_param_groups", "common_params", "stock_profile",
    "decide_t", "preflight", "direction", "resonance_gate",
    "position_advice", "position_lot_decide", "quadrant_buyback",
    "plan_t", "plan_forward_t", "forward_t_entry", "run_t_trade",
    "run_t_trade_dag", "range_context", "plan_text",
]
