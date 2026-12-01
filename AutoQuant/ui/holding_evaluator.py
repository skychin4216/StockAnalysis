# -*- coding: utf-8 -*-
"""真实持仓买卖评估模块。

移植自 StockAnalysis 的 HoldingDiagnosticNode（三维健康度评分：
技术*0.35 + 风险*0.35 + 资金*0.30）与 MarketAnalyzer 持仓建议逻辑，
并集成本项目 sell_engine（卖出触发）与 risk.py（加仓风控）。
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from .period_selector import moving_average, analyze_market, MarketState
from .sell_engine import AutoSellEngine, PositionSnapshot, SellDecision

# 建议分级阈值
ADVICE_TIERS = (
    (75.0, "健康持有"),
    (55.0, "正常持有，关注变化"),
    (40.0, "偏弱，考虑减仓或做T"),
    (25.0, "风险偏高，建议减仓"),
    (float("-inf"), "建议清仓"),
)


@dataclass
class HoldingInput:
    symbol: str
    name: str = ""
    quantity: int = 0
    avg_cost: float = 0.0
    buy_date: str = ""
    sector: str = ""


@dataclass
class HoldingEvaluation:
    symbol: str
    name: str = ""
    quantity: int = 0
    avg_cost: float = 0.0
    current_price: float = 0.0
    market_value: float = 0.0
    profit_pct: float = 0.0
    holding_days: int = 0
    tech_score: float = 50.0
    risk_score: float = 70.0
    fund_score: float = 50.0
    health_score: float = 0.0
    advice: str = ""
    warnings: List[str] = field(default_factory=list)
    sell_signal: Optional[SellDecision] = None

    @property
    def display(self) -> str:
        sig = f" | 卖出信号:{self.sell_signal.rule}" if (
            self.sell_signal and self.sell_signal.action != "HOLD") else ""
        return (f"{self.symbol} {self.name} 健康{self.health_score:.0f} "
                f"[技{self.tech_score:.0f}/险{self.risk_score:.0f}/资{self.fund_score:.0f}] "
                f"盈亏{self.profit_pct:+.1f}% → {self.advice}{sig}")


def load_holdings(csv_path: str) -> List[HoldingInput]:
    """读取持仓 CSV：symbol,name,quantity,avg_cost,buy_date[,sector]。"""
    holdings: List[HoldingInput] = []
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if not row.get("symbol"):
                continue
            holdings.append(HoldingInput(
                symbol=row["symbol"].strip(),
                name=row.get("name", "").strip(),
                quantity=int(float(row.get("quantity", 0) or 0)),
                avg_cost=float(row.get("avg_cost", 0) or 0),
                buy_date=row.get("buy_date", "").strip(),
                sector=row.get("sector", "").strip(),
            ))
    return holdings


class HoldingEvaluator:
    """真实持仓评估器。"""

    def __init__(self, period: str = "short",
                 adaptive_stop_loss: Optional[float] = None):
        self.period = period
        self.sell_engine = AutoSellEngine(period, adaptive_stop_loss)

    # ------------------------------------------------------------------
    def evaluate(self, holdings: List[HoldingInput],
                 prices: Dict[str, pd.DataFrame],
                 sector_changes: Optional[Dict[str, float]] = None,
                 today: Optional[str] = None) -> List[HoldingEvaluation]:
        sector_changes = sector_changes or {}
        results: List[HoldingEvaluation] = []
        for h in holdings:
            df = prices.get(h.symbol)
            ev = self._evaluate_one(h, df, sector_changes.get(h.sector))
            results.append(ev)
        results.sort(key=lambda e: e.health_score)
        return results

    def _evaluate_one(self, h: HoldingInput, df: Optional[pd.DataFrame],
                      sector_change: Optional[float]) -> HoldingEvaluation:
        ev = HoldingEvaluation(symbol=h.symbol, name=h.name,
                               quantity=h.quantity, avg_cost=h.avg_cost)
        if df is None or len(df) < 30:
            ev.advice = "数据不足，无法评估"
            ev.warnings.append("历史数据不足30日")
            return ev

        last_close = float(df["close"].iloc[-1])
        ev.current_price = last_close
        ev.market_value = last_close * h.quantity
        if h.avg_cost > 0:
            ev.profit_pct = (last_close / h.avg_cost - 1.0) * 100.0
        ev.holding_days = self._holding_days(h, df)

        ev.tech_score = self._tech_score(df)
        ev.risk_score = self._risk_score(df, ev.profit_pct)
        ev.fund_score = self._fund_score(df)
        ev.health_score = ev.tech_score * 0.35 + ev.risk_score * 0.35 \
            + ev.fund_score * 0.30

        # 警告
        if ev.profit_pct <= -8.0:
            ev.warnings.append(f"亏损{ev.profit_pct:.1f}%已达止损区")
        for label, score in (("技术", ev.tech_score), ("风险", ev.risk_score),
                             ("资金", ev.fund_score)):
            if score < 30:
                ev.warnings.append(f"{label}分过低({score:.0f})")
        ma60 = moving_average(df["close"], 60).iloc[-1]
        if not math.isnan(ma60) and ma60 > 0 and last_close < ma60 * 0.90:
            ev.warnings.append("低于MA60超过10%")

        # 卖出信号
        pos = PositionSnapshot(symbol=h.symbol, avg_cost=h.avg_cost,
                               quantity=h.quantity, holding_days=ev.holding_days)
        ev.sell_signal = self.sell_engine.evaluate(pos, df, sector_change)

        # 建议 = 健康度分级；若卖出引擎触发全仓卖出则升级
        advice = self._advice_by_health(ev.health_score)
        if ev.sell_signal and ev.sell_signal.action == "SELL":
            advice = f"建议清仓（{ev.sell_signal.rule}）"
        elif ev.sell_signal and ev.sell_signal.action == "REDUCE":
            advice = f"建议减仓（{ev.sell_signal.rule}）"
        ev.advice = advice
        return ev

    @staticmethod
    def _holding_days(h: HoldingInput, df: pd.DataFrame) -> int:
        if not h.buy_date:
            return 0
        try:
            buy = pd.Timestamp(h.buy_date)
            dates = pd.to_datetime(df["date"])
            return int((dates.iloc[-1] - buy).days)
        except Exception:
            return 0

    @staticmethod
    def _advice_by_health(score: float) -> str:
        for threshold, advice in ADVICE_TIERS:
            if score >= threshold:
                return advice
        return ADVICE_TIERS[-1][1]

    # ---------------- 三维评分 ----------------
    def _tech_score(self, df: pd.DataFrame) -> float:
        """技术分：基准50。MA排列 ±20 / 价格vs均线 ±15 / 5日动量 ±15。"""
        score = 50.0
        close = df["close"]
        ma5 = moving_average(close, 5).iloc[-1]
        ma10 = moving_average(close, 10).iloc[-1]
        ma20 = moving_average(close, 20).iloc[-1]
        if math.isnan(ma5) or math.isnan(ma10) or math.isnan(ma20):
            return score
        price = float(close.iloc[-1])

        # MA 排列
        if ma5 > ma10 > ma20:
            score += 20
        elif ma5 > ma10 or ma10 > ma20:
            score += 10
        elif ma5 < ma10 < ma20:
            score -= 20
        else:
            score -= 10

        # 价格 vs 均线
        if price > ma5 and ma5 > ma20:
            score += 15
        elif price > ma20:
            score += 5
        elif price < ma5 and ma5 < ma20:
            score -= 15
        elif price < ma20:
            score -= 5

        # 5日动量
        if len(close) >= 6:
            mom = (float(close.iloc[-1]) / float(close.iloc[-6]) - 1.0) * 100.0
            if mom > 5:
                score += 15
            elif mom > 2:
                score += 10
            elif mom > 0:
                score += 5
            elif mom > -2:
                score -= 5
            elif mom > -5:
                score -= 10
            else:
                score -= 15
        return float(np.clip(score, 0, 100))

    def _risk_score(self, df: pd.DataFrame, profit_pct: float) -> float:
        """风险分：基准70。盈亏 ±30 / 距高点回撤 ±20 / 波动率 ±10。"""
        score = 70.0
        # 盈亏
        if profit_pct > 10:
            score += 20
        elif profit_pct > 5:
            score += 15
        elif profit_pct > 0:
            score += 10
        elif profit_pct > -3:
            score -= 5
        elif profit_pct > -5:
            score -= 15
        elif profit_pct > -8:
            score -= 25
        else:
            score -= 30

        # 距收盘历史最高回撤
        peak = float(df["close"].max())
        last = float(df["close"].iloc[-1])
        if peak > 0:
            dd = (last - peak) / peak * 100.0
            if dd > -5:
                score += 10
            elif dd > -10:
                score -= 5
            elif dd > -15:
                score -= 15
            else:
                score -= 20

        # 波动率（日收益平方均值）
        rets = df["close"].pct_change().dropna().tail(20) * 100.0
        if len(rets):
            vol = float((rets ** 2).mean())
            if vol < 1:
                score += 10
            elif vol < 4:
                score += 0
            elif vol < 9:
                score -= 5
            else:
                score -= 10
        return float(np.clip(score, 0, 100))

    def _fund_score(self, df: pd.DataFrame) -> float:
        """资金分：基准50。量价配合 / 量能趋势 / 连续放量方向。"""
        score = 50.0
        if len(df) < 10:
            return score
        close = df["close"].to_numpy()
        vol = df["volume"].astype(float).to_numpy()

        # 近5日 vs 前5日
        p_chg = close[-1] / close[-6] - 1.0
        v_chg = vol[-5:].mean() / max(vol[-10:-5].mean(), 1e-9) - 1.0
        if p_chg > 0 and v_chg > 0.1:
            score += 25          # 价涨量增
        elif p_chg < 0 and v_chg > 0.1:
            score -= 25          # 价跌量增
            if p_chg < -0.05:
                score -= 20      # 放量暴跌
        elif p_chg > 0 and v_chg < -0.1:
            score += 10          # 缩量上涨（尚可）

        # 近3日量能趋势
        if len(close) >= 4:
            p3 = close[-1] / close[-4] - 1.0
            v3 = vol[-3:].mean() / max(vol[-6:-3].mean(), 1e-9) - 1.0
            if p3 > 0 and v3 > 0:
                score += 15      # 放量上涨
            elif p3 < 0 and v3 > 0:
                score -= 15      # 放量下跌
            elif p3 < 0 and v3 < 0:
                score += 10      # 缩量下跌（抛压衰竭）

        # 连续放量方向 ×3
        streak = 0
        direction = 0
        for i in range(len(vol) - 1, max(len(vol) - 6, 0), -1):
            if vol[i] <= vol[i - 1]:
                break
            streak += 1
            direction = 1 if close[i] >= close[i - 1] else -1
        if streak >= 2:
            score += 3 * streak * direction
        return float(np.clip(score, 0, 100))

    # ------------------------------------------------------------------
    def portfolio_warnings(self, evaluations: List[HoldingEvaluation]) -> List[str]:
        """组合层提示：持仓数量、板块集中度。"""
        warns: List[str] = []
        n = len(evaluations)
        if n > 6:
            warns.append(f"持仓{n}只偏多，建议集中到5-6只")
        sectors = [e for e in evaluations]
        total = sum(e.market_value for e in sectors) or 1.0
        return warns


def summarize(evaluations: List[HoldingEvaluation]) -> str:
    """文本摘要。"""
    lines = []
    total_value = sum(e.market_value for e in evaluations)
    total_cost = sum(e.avg_cost * e.quantity for e in evaluations)
    pnl = (total_value / total_cost - 1.0) * 100.0 if total_cost > 0 else 0.0
    lines.append(f"持仓{len(evaluations)}只 市值{total_value:,.0f} 盈亏{pnl:+.1f}%")
    for e in evaluations:
        lines.append("  " + e.display)
        for w in e.warnings:
            lines.append("    ⚠ " + w)
    return "\n".join(lines)
