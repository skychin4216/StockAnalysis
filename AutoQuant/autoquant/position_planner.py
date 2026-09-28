# -*- coding: utf-8 -*-
"""position_planner.py — 建仓计划生成（架构P0: 选股→买什么/买多少/什么价）。

参考 StockAnalysis AutoTradePortfolioEngine 资金规则 + 豆包完全交易系统风控体系:
 - 分周期总仓上限: 超短15% / 短线25% / 中线40% / 长线50%（占总资金）
 - 分周期单票上限: 超短3% / 短线6% / 中线10% / 长线15%（占总资金）
 - 每周期最大持仓数: 超短3 / 短线5 / 中线5 / 长线5（generate_orders 镜像）
 - 大盘仓位水阀: 多头90% / 震荡50% / 空头20%（与周期总仓上限取小）
结合本项目 v3 结论: 每周期只买强度第一(TOP1)、配置短中线倾斜(25/50/25/0)。
"""
import math
from typing import Dict, List, Optional

PERIOD_NAMES = {"ultra_short": "超短线", "short": "短线",
                "mid": "中线", "long": "长线"}
# 跨周期去重优先级（与 backtest_selection 一致）: 长周期优先
DEDUP_PRIORITY = ["long", "mid", "short", "ultra_short"]
ALLOC_TILT = {"ultra_short": .25, "short": .5, "mid": .25, "long": .0}
POSITION_VALVE = {"BULLISH": 0.9, "SIDEWAYS": 0.5, "BEARISH": 0.2}
# 豆包完全交易系统风控: 分周期总仓上限(占总资金比例)
PERIOD_CAP_RATIO = {"ultra_short": 0.15, "short": 0.25, "mid": 0.40, "long": 0.50}
# 豆包完全交易系统风控: 分周期单票上限(占总资金比例)
PERIOD_SINGLE_RATIO = {"ultra_short": 0.03, "short": 0.06, "mid": 0.10, "long": 0.15}
# 豆包完全交易系统风控: 分周期最大持仓数
PERIOD_MAX_HOLDINGS = {"ultra_short": 3, "short": 5, "mid": 5, "long": 5}
LOT = 100


def _hold_days() -> Dict[str, int]:
    try:
        from backtest_selection import HOLD_DAYS
        return dict(HOLD_DAYS)
    except Exception:
        return {"ultra_short": 3, "short": 15, "mid": 45, "long": 180}


def build_position_plan(reports: Dict[str, object], capital: float,
                        alloc_mode: str, prices: Dict[str, float],
                        names: Optional[Dict[str, str]] = None) -> dict:
    """由多周期选股报告生成建仓计划。

    Args:
        reports: {period: SelectionReport}（未做跨周期去重的原始报告）
        capital: 总资金
        alloc_mode: "tilt"=短中线倾斜25/50/25/0, "equal"=等权
        prices: {symbol: 最新收盘价}
        names: {symbol: 名称}
    Returns:
        {"rows": [...], "summary": {...}, "notes": [...]}
    """
    names = names or {}
    hold_days = _hold_days()
    notes: List[str] = []

    # ── 1) 多周期共振统计 + 跨周期去重（长周期优先，与回测口径一致）──
    hit_periods: Dict[str, set] = {}
    for p, rep in reports.items():
        for r in getattr(rep, "results", []) or []:
            hit_periods.setdefault(r.symbol, set()).add(p)
    taken: set = set()
    picks: Dict[str, object] = {}   # period -> top1 result
    market = None
    for p in DEDUP_PRIORITY:
        rep = reports.get(p)
        if rep is None:
            continue
        market = market or getattr(rep, "market", None)
        if getattr(rep, "blocked", False):
            notes.append(f"{PERIOD_NAMES[p]}: 被拦截({rep.reason})")
            continue
        results = [r for r in (rep.results or []) if not r.is_probe]
        for r in results:
            if r.symbol not in taken:
                picks[p] = r
                taken.add(r.symbol)
                break  # TOP1_ONLY: 每周期只建强度第一
        if p not in picks and results:
            notes.append(f"{PERIOD_NAMES[p]}: 首选已被更长周期占用")

    # ── 2) 权重与大盘水阀 ──
    direction = getattr(market, "direction", "SIDEWAYS") if market else "SIDEWAYS"
    valve = POSITION_VALVE.get(direction, 0.5)
    selected = list(picks.keys())
    if not selected:
        return {"rows": [], "summary": {"capital": capital, "invested": 0.0,
                                        "cash": capital, "position": 0.0,
                                        "valve": valve, "direction": direction},
                "notes": notes or ["无符合条件的建仓标的（宁缺勿滥）"]}
    if alloc_mode == "equal":
        weights = {p: 1.0 / len(selected) for p in selected}
    else:
        raw = {p: ALLOC_TILT.get(p, 0.0) for p in selected}
        if sum(raw.values()) <= 0:
            raw = {p: 1.0 for p in selected}
            notes.append("倾斜模式下所选周期基础权重为0，已退化为等权")
        tot = sum(raw.values())
        weights = {p: v / tot for p, v in raw.items()}
    if "long" in selected and alloc_mode == "tilt" and ALLOC_TILT["long"] == 0:
        pass  # 长线在倾斜模式权重0 → 不会分配资金，天然体现v3结论

    # ── 3) 逐票生成订单（豆包体系: 分周期总仓上限 × 大盘水阀，分周期单票上限）──
    # 单周期总仓上限 = 总资金 × PERIOD_CAP_RATIO[周期] × 大盘水阀
    # 单票上限 = 总资金 × PERIOD_SINGLE_RATIO[周期]
    # 剩余现金留作下跌加仓与应对波动（与豆包完全交易系统一致）
    investable = capital * valve
    notes.append(f"大盘方向{direction}，仓位水阀{valve:.0%}，"
                 f"分周期总仓上限(超短15%/短25%/中40%/长50%)与单票上限(3%/6%/10%/15%)")
    rows = []
    invested = 0.0
    for p in DEDUP_PRIORITY:
        if p not in picks:
            continue
        r = picks[p]
        price = prices.get(r.symbol)
        if not price or price <= 0:
            notes.append(f"{r.symbol} 无最新价格，跳过")
            continue
        period_cap = capital * PERIOD_CAP_RATIO.get(p, 0.25) * valve
        budget = min(investable * weights[p], period_cap)
        budget = min(budget, capital * PERIOD_SINGLE_RATIO.get(p, 0.06))
        qty = math.floor(budget / price / LOT) * LOT
        if qty < LOT:
            notes.append(f"{names.get(r.symbol, r.symbol)}({PERIOD_NAMES[p]}) "
                         f"预算{budget:,.0f}元不足1手，跳过")
            continue
        amount = qty * price
        rep = reports[p]
        sl = getattr(rep.profile, "stop_loss", -0.08)
        tp = getattr(rep.profile, "take_profit", 0.15)
        resonance = len(hit_periods.get(r.symbol, set())) >= 2
        note = ("T+1次日必卖" if p == "ultra_short" else "")
        if getattr(r, "relaxed", False):
            note = ("放宽通道;" + note) if note else "放宽通道"
        rows.append({
            "period": p, "period_name": PERIOD_NAMES[p],
            "symbol": r.symbol, "name": names.get(r.symbol, ""),
            "strength": round(getattr(r, "strength", 0.0), 1),
            "resonance": "🎯" if resonance else "",
            "price": round(price, 2),
            "order_limit": round(price * 1.01, 2),
            "amount": round(amount, 2), "qty": qty,
            "stop_price": round(price * (1 + sl), 2),
            "tp_price": round(price * (1 + tp), 2),
            "stop_pct": f"{sl:+.0%}", "tp_pct": f"{tp:+.0%}",
            "hold_days": hold_days.get(p, 10),
            "note": note,
        })
        invested += amount

    rows.sort(key=lambda x: DEDUP_PRIORITY.index(x["period"]))
    summary = {"capital": capital, "invested": round(invested, 2),
               "cash": round(capital - invested, 2),
               "position": invested / capital if capital else 0.0,
               "valve": valve, "direction": direction,
               "half_position": min(valve, 0.5),
               "count": len(rows)}
    return {"rows": rows, "summary": summary, "notes": notes}


def plan_to_holdings_rows(rows: List[dict], buy_date: str,
                          sectors: Optional[Dict[str, str]] = None) -> List[str]:
    """建仓计划 → holdings.csv 行（symbol,name,quantity,avg_cost,buy_date,sector）。"""
    sectors = sectors or {}
    out = []
    for x in rows:
        sec = sectors.get(x["symbol"], "")
        out.append(f"{x['symbol']},{x['name']},{x['qty']},"
                   f"{x['price']},{buy_date},{sec}")
    return out
