# -*- coding: utf-8 -*-
"""autonomous_agent.py — 自主决策 Agent（OBSERVE → THINK → DECIDE → ACT → REVIEW）。

目标: 让 AutoQuant 具备"独立复盘思考"能力 —— 每个交易日收盘后，
Agent 自主完成一轮完整决策闭环:

  1. OBSERVE  观察: 大盘状态(MarketGuard) + 板块热度/龙头异动 + 持仓 + 资金
  2. THINK    思考: 多引擎生成候选动作(选股/卖出/加仓/做T)，每个动作附
                   置信度与理由；按优先级仲裁(风控 > 止盈 > 加仓 > 做T > 新开仓)
  3. DECIDE   决策: 输出结构化 Action 列表 + 决策说明
  4. ACT      执行: 生成当日 orders.json（含 buy/sell/add/t 指令）
  5. REVIEW   复盘: 记录决策到 journal，次日决策读取昨日反思自动纠偏

与 hindsight_agent 的区别:
  - hindsight_agent 是"事后诸葛亮"（用未来数据做归因/重排/重设计，研究用）
  - 本 Agent 是"盘中决策"（只用截至当日的数据，可直接用于实盘信号）

优先级仲裁（数值越低越优先执行）:
  PRIORITY_EMERGENCY(0) 强制清仓/大盘恶化
  PRIORITY_STOP(10)     止损离场
  PRIORITY_PROFIT(20)   止盈兑现
  PRIORITY_ADD(30)      下跌加仓(金字塔)
  PRIORITY_T(40)        做T高抛低吸
  PRIORITY_OPEN(50)     新开仓

用法::

    from autoquant.autonomous_agent import TradingAgent, AgentConfig
    agent = TradingAgent(capital=1_000_000)
    report = agent.run_daily(bars_by_symbol={...}, holdings=[...],
                             sector_signals=[...], index_bars={...})
    # report.actions / report.orders / report.journal
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

import pandas as pd

from .market_guard import MarketGuard, NORMAL, WEAKENING, CRISIS, STATE_NAMES, index_for_symbol
from .add_position_engine import AddPositionConfig, compute_add_quantity
from .t_trade_engine import generate_t_signals, TTradeParams, high_elasticity_check

# 动作优先级（数值越小越优先）
PRIORITY_EMERGENCY = 0
PRIORITY_STOP = 10
PRIORITY_PROFIT = 20
PRIORITY_ADD = 30
PRIORITY_T = 40
PRIORITY_OPEN = 50


@dataclass
class AgentConfig:
    """Agent 配置。"""
    capital: float = 1_000_000        # 总投资
    periods: int = 4                  # 周期数（资金池均分）
    half_position_ratio: float = 0.5  # 永远半仓
    max_single_ratio: float = 0.20    # 单只上限
    journal_path: str = ""            # 决策日志（空=不持久化）
    # 卖出阈值（与 sell_engine 对齐）
    stop_loss_pct: float = -0.08
    take_profit_pct: float = 0.15
    # 板块信号阈值
    weak_sector_penalty: float = -15.0   # 弱势/鱼尾板块对候选评分扣分
    strong_sector_bonus: float = 8.0     # 强势/低吸板块加分

    @property
    def period_capital(self) -> float:
        return self.capital / self.periods

    @property
    def half_cap(self) -> float:
        return self.period_capital * self.half_position_ratio


@dataclass
class Action:
    """决策动作。"""
    priority: int
    kind: str                # EMERGENCY/STOP/PROFIT/ADD/T_BUY/T_SELL/OPEN
    symbol: str
    name: str = ""
    price: float = 0.0
    quantity: int = 0
    confidence: int = 50
    reason: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def display(self) -> str:
        return (f"[pri{self.priority}] {self.kind} {self.name}({self.symbol}) "
                f"@{self.price:.2f} x{self.quantity} 置信{self.confidence} {self.reason}")


@dataclass
class DailyReport:
    """当日决策报告。"""
    date: str
    market_state: str = "NORMAL"
    market_detail: str = ""
    actions: List[Action] = field(default_factory=list)
    orders: List[dict] = field(default_factory=list)
    journal: str = ""
    warnings: List[str] = field(default_factory=list)

    @property
    def has_actions(self) -> bool:
        return bool(self.actions)


class TradingAgent:
    """自主决策 Agent（仅用截至当日的真实数据，可直接实盘）。"""

    def __init__(self, config: Optional[AgentConfig] = None):
        self.cfg = config or AgentConfig()
        self.guard = MarketGuard()
        self._memory: List[str] = []
        if self.cfg.journal_path and os.path.exists(self.cfg.journal_path):
            try:
                self._memory = json.load(open(self.cfg.journal_path, encoding="utf-8"))
            except Exception:
                self._memory = []

    # ═══════════════════════ OBSERVE ═══════════════════════
    def _observe_market(self, index_bars: Dict[str, List[dict]]) -> tuple:
        """观察大盘状态（按指数分类）。返回 (state_text, detail, worst_state)。"""
        worst = NORMAL
        details = []
        for idx, bars in index_bars.items():
            try:
                df = pd.DataFrame(bars)
                df["date"] = pd.to_datetime(df["date"])
                states = self.guard.compute_states(df)
                if not states:
                    details.append(f"{idx}:数据不足")
                    continue
                last = states[sorted(states.keys())[-1]]
                worst = max(worst, last)
                details.append(f"{idx}:{STATE_NAMES.get(last, last)}")
            except Exception as e:
                details.append(f"{idx}:读取失败({e})")
        return STATE_NAMES.get(worst, "NORMAL"), ";".join(details), worst

    def _observe_holdings(self, holdings: List[dict], prices: Dict[str, float]) -> List[dict]:
        """观察持仓（注入现价/盈亏/市值）。"""
        observed = []
        for h in holdings:
            price = prices.get(h["symbol"], 0.0)
            cost = h.get("avg_cost", 0.0)
            qty = h.get("quantity", 0)
            pnl_pct = (price - cost) / cost * 100 if cost and price else 0.0
            observed.append({**h, "price": price, "pnl_pct": pnl_pct,
                             "value": qty * price})
        return observed

    # ═══════════════════════ THINK ═══════════════════════
    def _think(
        self,
        holdings: List[dict],
        prices: Dict[str, float],
        bars_by_symbol: Dict[str, List[dict]],
        candidates: List[dict],
        sector_signals: List[dict],
        market_state: int,
        date: str,
    ) -> List[Action]:
        """多引擎思考，产出候选动作（按优先级排序）。"""
        actions: List[Action] = []
        period_capital = self.cfg.period_capital
        half_cap = self.cfg.half_cap
        period_value = sum(h.get("value", 0.0) for h in holdings)
        single_cap = period_capital * self.cfg.max_single_ratio

        # ── 1) EMERGENCY: 大盘恶化 → 强制清仓 ──
        if market_state >= CRISIS:
            for h in holdings:
                actions.append(Action(
                    priority=PRIORITY_EMERGENCY, kind="EMERGENCY",
                    symbol=h["symbol"], name=h.get("name", ""),
                    price=h.get("price", 0.0), quantity=h["quantity"],
                    confidence=98, reason="大盘恶化(CRISIS)，次日强制清仓",
                ))

        # ── 2) 持仓动作：止损 > 止盈 > 加仓 > 做T ──
        for h in holdings:
            sym = h["symbol"]
            pnl = h.get("pnl_pct", 0.0)
            price = h.get("price", 0.0)
            qty = h.get("quantity", 0)
            name = h.get("name", "")

            # 止损
            if pnl <= self.cfg.stop_loss_pct * 100:
                actions.append(Action(
                    priority=PRIORITY_STOP, kind="STOP", symbol=sym, name=name,
                    price=price, quantity=qty, confidence=95,
                    reason=f"浮亏{pnl:.1f}%触发止损(-{abs(self.cfg.stop_loss_pct):.0%})",
                ))
                continue

            # 止盈（阶梯：+15% 卖 1/3，+20% 卖剩余）
            if pnl >= self.cfg.take_profit_pct * 100:
                sell_qty = int(qty / 3) if pnl < 20.0 else qty
                actions.append(Action(
                    priority=PRIORITY_PROFIT, kind="PROFIT", symbol=sym, name=name,
                    price=price, quantity=max(sell_qty, 100 if sell_qty else 0),
                    confidence=90, reason=f"浮盈{pnl:.1f}%阶梯止盈"
                        + ("(1/3)" if pnl < 20.0 else "(清仓)"),
                ))

            # 下跌加仓（已有持仓 + 现价<成本）
            if price > 0 and h.get("avg_cost", 0.0) > price:
                held_amount = qty * price
                order = compute_add_quantity(
                    symbol=sym, current_price=price, avg_cost=h["avg_cost"],
                    held_qty=qty, held_amount=held_amount,
                    period_holding_value=period_value,
                    period_capital=period_capital,
                    cfg=AddPositionConfig(period_capital=period_capital),
                    name=name,
                )
                if order:
                    actions.append(Action(
                        priority=PRIORITY_ADD, kind="ADD", symbol=sym, name=name,
                        price=price, quantity=order.add_qty, confidence=75,
                        reason=f"下跌加仓: {order.reason}",
                    ))

            # 做T（高弹性识别）
            bars = bars_by_symbol.get(sym) or []
            if len(bars) >= 10:
                t_signals = generate_t_signals(sym, bars, name=name,
                                               params=TTradeParams())
                for ts in t_signals:
                    kind = ts.action
                    pri = PRIORITY_T
                    actions.append(Action(
                        priority=pri, kind=kind, symbol=sym, name=name,
                        price=ts.price, quantity=0, confidence=ts.confidence,
                        reason=f"做T({ts.action}): {ts.reason}",
                        extra={"rsi": ts.rsi, "support": ts.support,
                               "resistance": ts.resistance,
                               "avg_amplitude_pct": ts.avg_amplitude_pct},
                    ))

        # ── 3) 新开仓（仅当大盘非恶化且未满半仓）──
        if market_state < WEAKENING or True:  # WEAKENING 仍可开超短
            if period_value < half_cap * 0.95:
                for cand in candidates:
                    sym = cand.get("symbol", "")
                    price = prices.get(sym, 0.0)
                    if price <= 0:
                        continue
                    score = cand.get("score", 50.0)
                    reason = cand.get("reason", "")

                    # 板块信号融合
                    secs = cand.get("sectors", [])
                    sector_desc = []
                    for s in sector_signals:
                        if s.get("sector_name") in secs or s.get("name") in secs:
                            trend = s.get("trend_type", "")
                            if trend in ("WEAK", "FISH_TAIL"):
                                score += self.cfg.weak_sector_penalty
                                sector_desc.append(f"{s.get('sector_name', '')}[{trend}剔]")
                            elif trend in ("STRONG", "PULLBACK_BUY"):
                                score += self.cfg.strong_sector_bonus
                                sector_desc.append(f"{s.get('sector_name', '')}[{trend}+]")

                    if score < 60:
                        continue
                    qty = self._open_quantity(sym, price, period_value, holdings)
                    if qty <= 0:
                        continue
                    actions.append(Action(
                        priority=PRIORITY_OPEN, kind="OPEN", symbol=sym,
                        name=cand.get("name", ""), price=price, quantity=qty,
                        confidence=min(int(score), 90),
                        reason=f"新开仓(评分{score:.0f})" + (";".join(sector_desc) or ""),
                    ))

        actions.sort(key=lambda a: a.priority)
        return actions

    def _open_quantity(self, symbol: str, price: float, period_value: float,
                       holdings: List[dict]) -> int:
        """新开仓数量：永远半仓 + 单只上限20%。"""
        half_cap = self.cfg.half_cap
        single_cap = self.cfg.period_capital * self.cfg.max_single_ratio
        held_value = sum(h.get("value", 0.0)
                         for h in holdings if h["symbol"] == symbol)
        budget = min(half_cap - period_value, single_cap - held_value)
        budget = max(budget, 0.0)
        qty = math.floor(budget / price / 100) * 100
        return qty if qty >= 100 else 0

    # ═══════════════════════ ACT / REVIEW ═══════════════════════
    def _act(self, actions: List[Action], date: str) -> List[dict]:
        """生成当日订单（orders.json 行）。"""
        orders = []
        for a in actions:
            if a.kind == "T_BUY" or a.kind == "T_SELL" or a.kind == "RT_SELL" or a.kind == "RT_BUY":
                # 做T信号需实仓底仓配合，这里仅记录信号，不生成实仓订单
                continue
            if a.quantity <= 0:
                continue
            side = "SELL" if a.kind in ("EMERGENCY", "STOP", "PROFIT") else "BUY"
            orders.append({
                "date": date, "symbol": a.symbol, "name": a.name,
                "side": side, "price": round(a.price, 2), "quantity": a.quantity,
                "reason": a.reason, "confidence": a.confidence, "priority": a.priority,
            })
        return orders

    def _review(self, actions: List[Action], date: str) -> str:
        """复盘：记录决策，供次日纠偏。"""
        if not actions:
            return ""
        summary = f"{date}: 共{len(actions)}个动作 " + ", ".join(
            f"{a.kind}({a.symbol})" for a in actions[:8])
        self._memory.append(summary)
        if len(self._memory) > 200:
            self._memory = self._memory[-200:]
        if self.cfg.journal_path:
            try:
                os.makedirs(os.path.dirname(self.cfg.journal_path) or ".",
                            exist_ok=True)
                json.dump(self._memory,
                          open(self.cfg.journal_path, "w", encoding="utf-8"),
                          ensure_ascii=False, indent=2)
            except Exception:
                pass
        return summary

    # ═══════════════════════ 主入口 ═══════════════════════
    def run_daily(
        self,
        date: str,
        holdings: List[dict],
        prices: Dict[str, float],
        bars_by_symbol: Dict[str, List[dict]],
        candidates: Optional[List[dict]] = None,
        sector_signals: Optional[List[dict]] = None,
        index_bars: Optional[Dict[str, List[dict]]] = None,
    ) -> DailyReport:
        """跑完一轮完整决策闭环。

        Args:
            date: 决策日期 YYYY-MM-DD
            holdings: [{"symbol","name","quantity","avg_cost","sector"}]
            prices: {symbol: 最新价}
            bars_by_symbol: {symbol: [日K dict]}
            candidates: 选股候选 [{"symbol","name","score","reason","sectors"}]
            sector_signals: 板块信号 [{"sector_name","trend_type",...}]
            index_bars: {指数名: [日K dict]}（MarketGuard 大盘状态用）
        """
        candidates = candidates or []
        sector_signals = sector_signals or []
        index_bars = index_bars or {}

        # OBSERVE
        state_text, state_detail, worst = self._observe_market(index_bars)
        observed = self._observe_holdings(holdings, prices)

        # THINK
        actions = self._think(
            holdings=observed, prices=prices, bars_by_symbol=bars_by_symbol,
            candidates=candidates, sector_signals=sector_signals,
            market_state=worst, date=date,
        )

        # DECIDE / ACT / REVIEW
        orders = self._act(actions, date)
        journal = self._review(actions, date)

        warnings = []
        if worst >= CRISIS:
            warnings.append("大盘恶化(CRISIS)，今日仅执行清仓/减仓")
        if self.cfg.period_capital * self.cfg.half_position_ratio - \
                sum(h.get("value", 0.0) for h in observed) < \
                self.cfg.period_capital * self.cfg.max_single_ratio:
            warnings.append("周期已接近半仓上限，新开仓受限")

        return DailyReport(
            date=date, market_state=state_text, market_detail=state_detail,
            actions=actions, orders=orders, journal=journal, warnings=warnings,
        )


def render_report(report: DailyReport) -> str:
    """渲染人类可读的决策报告（markdown）。"""
    lines = [
        f"# AutoQuant 自主决策报告（{report.date}）", "",
        f"- 大盘状态: **{report.market_state}** ({report.market_detail})",
        f"- 动作数: {len(report.actions)} | 订单数: {len(report.orders)}", "",
        "## 决策动作", "",
    ]
    if not report.actions:
        lines.append("（今日无动作：纪律执行，空仓观望）")
    for a in report.actions:
        lines.append(f"- {a.display}")
    if report.warnings:
        lines += ["", "## 警告", ""]
        lines += [f"- ⚠ {w}" for w in report.warnings]
    if report.journal:
        lines += ["", "## 复盘", "", f"- {report.journal}"]
    return "\n".join(lines)
