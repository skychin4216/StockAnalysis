# -*- coding: utf-8 -*-
"""add_position_engine.py — 下跌加仓引擎（金字塔补仓）。

移植自 StockAnalysis QuantTradingPipeline.GenerateOrdersNode 的
computeBuyQty 加仓规则:

 - 只有"已有持仓 + 现价 < 平均成本"才允许加仓（下跌时如有预期 → 做多买入）
 - 现价 ≥ 平均成本 → 不加仓（防追高）
 - 加仓预算受"永远半仓"与"单只上限20%"双重约束
 - 每次加仓量 = 周期半仓剩余预算的 min(半仓预算, 单只上限) 可配比例

设计目标:
 - 将"低吸"从一次性建仓升级为"分批金字塔"，摊薄成本
 - 下跌越多、距成本越远 → 单次加仓越小（金字塔），避免越跌越满仓
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional

LOT = 100
# 默认加仓配置（可被 load 覆盖）
HALF_POSITION_RATIO = 0.5   # 永远半仓: 单周期持仓市值上限 = 周期资金*50%
MAX_SINGLE_RATIO = 0.20     # 单只上限20%


@dataclass
class AddPositionConfig:
    period_capital: float            # 单周期资金池（总投资/周期数）
    half_position_ratio: float = HALF_POSITION_RATIO
    max_single_ratio: float = MAX_SINGLE_RATIO
    # 加仓档位：当前价相对成本每下跌一档触发一次金字塔加仓
    add_tiers: tuple = (0.0, -0.05, -0.10, -0.15)   # 0=首仓后回调即加
    # 每档加仓动用半仓剩余预算的比例（金字塔递减）
    tier_ratios: tuple = (0.50, 0.30, 0.20, 0.15)
    max_add_rounds: int = 4        # 单只最大加仓轮数


@dataclass
class AddPositionOrder:
    symbol: str
    name: str
    current_price: float
    avg_cost: float
    held_qty: int
    add_qty: int
    add_amount: float
    tier_index: int
    reason: str

    @property
    def display(self) -> str:
        return (f"{self.name}({self.symbol}) 现价{self.current_price:.2f}"
                f"<成本{self.avg_cost:.2f} 补{self.add_qty}股"
                f"({self.add_amount:,.0f}元) [{self.reason}]")


def compute_add_quantity(
    symbol: str,
    current_price: float,
    avg_cost: float,
    held_qty: int,
    held_amount: float,
    period_holding_value: float,
    period_capital: float,
    cfg: Optional[AddPositionConfig] = None,
    name: str = "",
) -> Optional[AddPositionOrder]:
    """单只下跌加仓决策。

    Args:
        current_price: 现价
        avg_cost: 加权平均成本（含首仓与历史加仓）
        held_qty: 已持仓数量
        held_amount: 已持有该股市值
        period_holding_value: 本周期全部持仓市值
        period_capital: 周期资金池
    Returns:
        加仓订单；不符合条件返回 None
    """
    cfg = cfg or AddPositionConfig(period_capital=period_capital)
    if current_price <= 0 or period_capital <= 0:
        return None

    # 核心规则: 只有现价 < 平均成本才加仓（防追高）
    if current_price >= avg_cost:
        return None

    drawdown = (current_price - avg_cost) / avg_cost
    # 找到命中的加仓档位（越深越靠后）
    tier_index = -1
    for i, t in enumerate(cfg.add_tiers):
        if drawdown <= t:
            tier_index = i
        else:
            break
    if tier_index < 0:
        return None

    # 半仓预算 = 周期资金*50% - 当前周期总持仓市值（含该股）
    half_cap = period_capital * cfg.half_position_ratio
    remaining_half = max(half_cap - period_holding_value, 0.0)
    # 单只上限剩余 = 周期资金*20% - 该股已持有市值
    single_cap = period_capital * cfg.max_single_ratio
    single_remaining = max(single_cap - held_amount, 0.0)

    # 本档加仓预算（金字塔递减比例 * 剩余预算）
    tier_ratio = cfg.tier_ratios[tier_index] if tier_index < len(cfg.tier_ratios) else 0.10
    budget = min(remaining_half, single_remaining) * tier_ratio
    if budget < LOT * current_price:
        return None

    add_qty = math.floor(budget / current_price / LOT) * LOT
    if add_qty < LOT:
        return None
    add_amount = add_qty * current_price

    reasons = [f"现价{current_price:.2f}<成本{avg_cost:.2f}(-{abs(drawdown):.1%})"]
    if tier_index == 0:
        reasons.append("小幅回调即加（首次加仓）")
    else:
        reasons.append(f"第{tier_index + 1}档金字塔加仓(-{abs(cfg.add_tiers[tier_index]):.0%})")
    reasons.append(f"动用半仓剩余预算{tier_ratio:.0%}")

    return AddPositionOrder(
        symbol=symbol, name=name, current_price=current_price,
        avg_cost=avg_cost, held_qty=held_qty, add_qty=add_qty,
        add_amount=round(add_amount, 2), tier_index=tier_index,
        reason=";".join(reasons),
    )


def plan_add_positions(
    holdings: List[dict],
    prices: dict,
    period_capital: float,
    cfg: Optional[AddPositionConfig] = None,
) -> List[AddPositionOrder]:
    """对全部持仓批量生成加仓计划。

    Args:
        holdings: [{"symbol","name","quantity","avg_cost"}]
        prices: {symbol: 最新价}
        period_capital: 周期资金池
    Returns:
        满足条件的加仓订单列表
    """
    cfg = cfg or AddPositionConfig(period_capital=period_capital)
    # 周期总持仓市值 = 各持仓当前市值之和（用于半仓约束）
    period_holding_value = sum(
        h["quantity"] * prices.get(h["symbol"], 0.0) for h in holdings
    )
    orders: List[AddPositionOrder] = []
    for h in holdings:
        price = prices.get(h["symbol"])
        if not price or price <= 0:
            continue
        held_amount = h["quantity"] * price
        order = compute_add_quantity(
            symbol=h["symbol"], current_price=price, avg_cost=h["avg_cost"],
            held_qty=h["quantity"], held_amount=held_amount,
            period_holding_value=period_holding_value,
            period_capital=period_capital, cfg=cfg, name=h.get("name", ""),
        )
        if order:
            orders.append(order)
    return orders
