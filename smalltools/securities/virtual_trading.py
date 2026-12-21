# -*- coding: utf-8 -*-
"""实时交易模拟 · 虚拟交易引擎（本次实现的核心）。

## 它和「模拟盘 paper」有什么区别

现有 `_trade_gateway.PaperGateway` 是**记账本**：你给什么价，它就按什么价记一笔。
它不知道"这个价现在到底买不买得到"。

`RealtimePaperTrader` 补的是**撮合与盯市**：

| 能力 | PaperGateway | RealtimePaperTrader |
|---|---|---|
| 记账 | ✅ | ✅（复用）|
| 用**实时行情**判能否成交 | ❌ | ✅ |
| 限价单挂单等待穿越 | ❌ | ✅ |
| 持仓**实时盯市**（浮盈随行情跳）| ❌ | ✅ |
| T+1 可卖控制 | ❌ | ✅ |
| 涨跌停不可成交 | ❌ | ✅ |
| 手续费/印花税/过户费 | 部分 | ✅ |
| 拒绝**延迟行情**撮合 | — | ✅ |

一句话：**通道管账，模拟器管"能不能成交、成交在哪一价"。**

## 撮合规则（刻意保守，宁可漏成交也不虚增收益）

- **市价单**：以 `实时价 ± 滑点` 成交（买单加滑点、卖单减滑点）
- **限价单**：买单需 `市场价 ≤ 限价` 才成交，成交价取 **市场价**（不取限价，
  避免"用了别人的让价"虚增收益）；不满足 → 挂 `pending` 等下轮
- **涨停不可买 / 跌停不可卖**（用 `board_limit_ratio` 按板块取 10/20/30%）
- **T+1**：当日买入不计入可卖
- **`stale=True` 的行情一律不撮合** —— 用延迟价成交会算出"买到已经涨上去的价"
  这种假收益，是回测虚高最常见的来源
"""
from __future__ import annotations

import json
import os
import time
from typing import Callable, Dict, List, Optional

from .interfaces import CAP_REALTIME, MarketClock, QuoteSource, TradeChannel
from .models import (Account, Fill, Order, Position, Quote, TradeRecord,
                     board_limit_ratio, to_dict)

DEFAULT_STATE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data", "_vpaper_state.json")


class RealtimePaperTrader:
    """实时虚拟交易引擎。

    典型用法::

        from securities import make_quote, RealtimePaperTrader
        trader = RealtimePaperTrader(make_quote("tencent").connect())
        trader.submit([Order(code="600111", side="buy", qty=100, price=51.0)])
        trader.tick()                 # 拉行情 → 撮合挂单 → 盯市
        print(trader.status_text())

    长驻（盘段内每 N 秒一次）::

        trader.run_loop(interval=5, on_tick=lambda t: print(t.status_line()))
    """

    def __init__(
        self,
        quote_source: QuoteSource,
        initial_cash: float = 100_000.0,
        state_path: str = DEFAULT_STATE,
        fee_rate: float = 0.00025,      # 佣金万 2.5
        min_fee: float = 5.0,           # 单笔最低 5 元
        stamp_tax: float = 0.0005,      # 印花税千 0.5（仅卖出）
        transfer_fee: float = 0.00001,  # 过户费（双向）
        slippage: float = 0.002,        # 滑点比例（0.2%）
        clock: Optional[MarketClock] = None,
        verbose: bool = True,
    ):
        self.qs = quote_source
        self.initial_cash = float(initial_cash)
        self.state_path = state_path
        self.fee_rate = fee_rate
        self.min_fee = min_fee
        self.stamp_tax = stamp_tax
        self.transfer_fee = transfer_fee
        self.slippage = slippage
        self.clock = clock or MarketClock()
        self.verbose = verbose

        # ── 状态 ──
        self.cash: float = self.initial_cash
        self.frozen: float = 0.0
        self.positions: Dict[str, Position] = {}
        self.pending: List[Order] = []
        self.trades: List[TradeRecord] = []
        self.buy_dates: Dict[str, str] = {}     # code → 最近买入日（T+1 判定）
        self.last_quotes: Dict[str, Quote] = {}
        self.created_at = time.time()
        self.tick_count = 0
        self.load()

    # ══════════════ 持久化 ══════════════

    def load(self) -> bool:
        try:
            if not os.path.exists(self.state_path):
                return False
            d = json.load(open(self.state_path, encoding="utf-8"))
            self.cash = float(d.get("cash", self.initial_cash))
            self.frozen = float(d.get("frozen", 0.0))
            self.initial_cash = float(d.get("initial_cash", self.initial_cash))
            self.created_at = float(d.get("created_at", self.created_at))
            self.buy_dates = dict(d.get("buy_dates") or {})
            self.positions = {}
            for code, p in (d.get("positions") or {}).items():
                self.positions[code] = Position(
                    code=code, name=p.get("name", ""), qty=int(p.get("qty", 0)),
                    available=int(p.get("available", 0)),
                    avg_cost=float(p.get("avg_cost", 0)),
                    last=float(p.get("last", 0)),
                ).mark_value()
            self.pending = [Order(**o) for o in (d.get("pending") or [])]
            return True
        except Exception as e:                                   # noqa: BLE001
            self._log("载入虚拟账户失败（按新账户继续）: %s" % e)
            return False

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({
                    "cash": self.cash, "frozen": self.frozen,
                    "initial_cash": self.initial_cash,
                    "created_at": self.created_at, "updated_at": time.time(),
                    "buy_dates": self.buy_dates,
                    "positions": {c: to_dict(p) for c, p in self.positions.items()},
                    "pending": [to_dict(o) for o in self.pending],
                }, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.state_path)      # 原子替换，避免写坏
        except Exception as e:                                   # noqa: BLE001
            self._log("保存虚拟账户失败: %s" % e)

    # ══════════════ 下单 ══════════════

    def submit(self, orders: List[Order], reason: str = "") -> List[Fill]:
        """接收订单：能立即成交的成交，否则挂 pending。"""
        out: List[Fill] = []
        for o in orders:
            err = o.validate()
            if err:
                out.append(Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                                error=err, ts=time.time()))
                continue
            o.ts = o.ts or time.time()
            if reason and not o.reason:
                o.reason = reason
            fill = self._try_match(o)
            out.append(fill)
            if fill.status == "pending":
                self.pending.append(o)
                self._log("⏳ 挂单 %s %s %s@%s（等价格穿越）"
                          % (o.side, o.code, o.qty, o.price or "市价"))
        self.save()
        return out

    # ══════════════ 撮合 ══════════════

    def _fee(self, amount: float, side: str) -> float:
        comm = max(amount * self.fee_rate, self.min_fee)
        tax = amount * self.stamp_tax if side == "sell" else 0.0
        transfer = amount * self.transfer_fee
        return round(comm + tax + transfer, 2)

    def _try_match(self, o: Order, quote: Optional[Quote] = None):
        """尝试撮合一笔订单。返回 Fill（status: filled/rejected/pending）。"""
        now = time.time()
        q = quote or self.last_quotes.get(o.code) or self._quote_one(o.code)
        if q is None or not q.valid:
            return Fill(code=o.code, side=o.side, qty=o.qty, status="pending",
                        error="无有效行情", reason=o.reason, ts=now)

        # ★ 拒绝延迟行情撮合：延迟价会造出"买到已涨上去的价"的假收益
        if q.stale:
            return Fill(code=o.code, side=o.side, qty=o.qty, status="pending",
                        error="行情为延迟数据（stale），不用于撮合",
                        reason=o.reason, ts=now)

        ratio = board_limit_ratio(o.code)
        up, dn = q.limit_up(ratio), q.limit_down(ratio)

        # 价格：市价 → 实时价 ± 滑点；限价 → 需穿越
        if o.order_type == "market" or o.price <= 0:
            px = q.price * (1 + self.slippage) if o.side == "buy" else q.price * (1 - self.slippage)
        else:
            if o.side == "buy":
                if q.price > o.price:
                    return Fill(code=o.code, side=o.side, qty=o.qty, status="pending",
                                error="现价 %.3f > 限价 %.3f" % (q.price, o.price),
                                reason=o.reason, ts=now)
                px = q.price                       # 成交价取市场价，不取限价
            else:
                if q.price < o.price:
                    return Fill(code=o.code, side=o.side, qty=o.qty, status="pending",
                                error="现价 %.3f < 限价 %.3f" % (q.price, o.price),
                                reason=o.reason, ts=now)
                px = q.price

        # 涨跌停：涨停买不到、跌停卖不掉
        if o.side == "buy" and q.price >= up - 1e-6:
            return Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                        error="涨停（%.2f）不成交" % up, reason=o.reason, ts=now)
        if o.side == "sell" and q.price <= dn + 1e-6:
            return Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                        error="跌停（%.2f）不成交" % dn, reason=o.reason, ts=now)

        px = round(px, 3)
        amount = round(px * o.qty, 2)

        if o.side == "buy":
            fee = self._fee(amount, "buy")
            need = amount + fee
            if need > self.cash + 1e-6:
                return Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                            error="资金不足：需 %.2f，可用 %.2f" % (need, self.cash),
                            reason=o.reason, ts=now)
            self.cash = round(self.cash - need, 2)
            pos = self.positions.get(o.code)
            if pos is None:
                pos = Position(code=o.code, name=q.name, qty=0, available=0, avg_cost=0.0)
                self.positions[o.code] = pos
            # 加权平均成本（把费用摊进成本，浮盈才不会虚高）
            total_cost = pos.avg_cost * pos.qty + amount + fee
            pos.qty += o.qty
            pos.avg_cost = round(total_cost / pos.qty, 4) if pos.qty else 0.0
            pos.name = pos.name or q.name
            self.buy_dates[o.code] = time.strftime("%Y-%m-%d")
            # T+1：当日买入不增加可卖
            pos.available = pos.available
            pos.mark(q)
            self._log("✅ 买入 %s(%s) %s股 @%.3f  费用%.2f  剩余现金%.2f"
                      % (q.name or "", o.code, o.qty, px, fee, self.cash))
        else:
            pos = self.positions.get(o.code)
            if pos is None or pos.qty <= 0:
                return Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                            error="无持仓", reason=o.reason, ts=now)
            if o.qty > pos.available:
                return Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                            error="可卖不足（T+1）：可卖 %d，委托 %d" % (pos.available, o.qty),
                            reason=o.reason, ts=now)
            fee = self._fee(amount, "sell")
            proceeds = amount - fee
            self.cash = round(self.cash + proceeds, 2)
            realized = round((px - pos.avg_cost) * o.qty - fee, 2)
            pos.qty -= o.qty
            pos.available -= o.qty
            if pos.qty <= 0:
                self.positions.pop(o.code, None)
            else:
                pos.mark(q)
            self._log("✅ 卖出 %s(%s) %s股 @%.3f  费用%.2f  已实现%.2f  现金%.2f"
                      % (q.name or "", o.code, o.qty, px, fee, realized, self.cash))
            self.trades.append(TradeRecord(
                ts=now, code=o.code, name=q.name, side="sell", qty=o.qty, price=px,
                amount=amount, fee=fee, pnl=realized, reason=o.reason,
                gateway="vpaper", dry_run=False))

        return Fill(code=o.code, side=o.side, qty=o.qty, price=px, amount=amount,
                    fee=fee, status="filled", reason=o.reason, ts=now, dry_run=False)

    def _quote_one(self, code: str) -> Optional[Quote]:
        try:
            m = self.qs.snapshot([code])
            q = m.get(code)
            if q:
                self.last_quotes[code] = q
            return q
        except Exception:                                        # noqa: BLE001
            return None

    # ══════════════ 轮询：拉行情 → 撮合挂单 → 盯市 ══════════════

    def tick(self, extra_codes: Optional[List[str]] = None) -> Dict:
        """一个心跳：刷新行情、撮合挂单、盯市。返回本轮摘要。"""
        self.tick_count += 1
        codes = set(self.positions.keys())
        codes.update(o.code for o in self.pending)
        codes.update(extra_codes or [])
        if not codes:
            return {"quotes": 0, "filled": 0, "pending": len(self.pending)}

        try:
            quotes = self.qs.snapshot(sorted(codes))
        except Exception as e:                                   # noqa: BLE001
            self._log("拉行情失败: %s" % e)
            return {"quotes": 0, "filled": 0, "pending": len(self.pending), "error": str(e)}

        self.last_quotes.update(quotes)

        # ① 盯市
        for code, pos in self.positions.items():
            q = quotes.get(code)
            if q and q.price > 0:
                pos.mark(q)
            # T+1 解禁：非当日买入的持仓全部可卖
            if self.buy_dates.get(code) != time.strftime("%Y-%m-%d"):
                pos.available = pos.qty

        # ② 撮合挂单
        filled = 0
        remain: List[Order] = []
        for o in self.pending:
            q = quotes.get(o.code)
            if q is None:
                remain.append(o)
                continue
            f = self._try_match(o, q)
            if f.status == "filled":
                filled += 1
            elif f.status == "pending" and "行情为延迟" in (f.error or ""):
                remain.append(o)            # 延迟行情不动挂单（不是价格问题）
            elif f.status == "pending":
                remain.append(o)            # 价格未到，继续等
            # rejected → 丢弃
        self.pending = remain
        self.save()
        return {"quotes": len(quotes), "filled": filled, "pending": len(self.pending)}

    # ══════════════ 查询 ══════════════

    def positions_list(self) -> List[Position]:
        return sorted(self.positions.values(), key=lambda p: -p.market_value)

    def account(self) -> Account:
        mv = round(sum(p.market_value for p in self.positions.values()), 2)
        return Account(cash=round(self.cash, 2), frozen=round(self.frozen, 2),
                       market_value=mv, total=round(self.cash + self.frozen + mv, 2),
                       pnl=round(self.cash + mv - self.initial_cash, 2),
                       ts=time.time(), gateway="vpaper")

    def status_line(self) -> str:
        a = self.account()
        pnl_pct = (a.pnl / self.initial_cash * 100) if self.initial_cash else 0.0
        return ("💼 虚拟账户 总%.2f 现金%.2f 市值%.2f 盈亏%+.2f(%+.2f%%) "
                "持仓%d 挂单%d" % (a.total, a.cash, a.market_value, a.pnl, pnl_pct,
                                   len(self.positions), len(self.pending)))

    def status_text(self) -> str:
        lines = [self.status_line(), ""]
        if not self.positions:
            lines.append("（空仓）")
        else:
            lines.append("%-8s %-8s %7s %8s %9s %10s %8s"
                         % ("代码", "名称", "数量", "成本", "现价", "市值", "浮盈%"))
            for p in self.positions_list():
                lines.append("%-8s %-8s %7d %8.3f %9.3f %10.2f %+8.2f%%"
                             % (p.code, (p.name or "")[:6], p.qty, p.avg_cost,
                                p.last, p.market_value, p.pnl_pct))
        if self.pending:
            lines.append("")
            lines.append("挂单：")
            for o in self.pending:
                lines.append("  %s %s %s @%s" % (o.side, o.code, o.qty, o.price or "市价"))
        return "\n".join(lines)

    def run_loop(self, interval: float = 5.0, max_rounds: int = 0,
                 on_tick: Optional[Callable[["RealtimePaperTrader"], None]] = None,
                 force: bool = False) -> None:
        """盘段内循环跑 `tick()`。

        @param force True = 忽略交易时段（调试/回放用）；默认只在连续竞价时段跑，
                     非盘段**不撮合**（否则会拿昨收价当实时价成交）。
        """
        rounds = 0
        while True:
            if force or self.clock.is_trading_time():
                r = self.tick()
                self._log("心跳 #%d %s → %s" % (self.tick_count, r, self.status_line()))
                if on_tick:
                    try:
                        on_tick(self)
                    except Exception as e:                       # noqa: BLE001
                        self._log("on_tick 回调异常: %s" % e)
            else:
                sess = self.clock.session()
                self._log("非交易时段（%s），等待…" % sess)
            rounds += 1
            if max_rounds and rounds >= max_rounds:
                return
            time.sleep(interval)

    # ══════════════ 工具 ══════════════

    def reset(self, initial_cash: Optional[float] = None) -> None:
        """清空虚拟账户（重新开始）。"""
        self.cash = float(initial_cash if initial_cash is not None else self.initial_cash)
        if initial_cash is not None:
            self.initial_cash = float(initial_cash)
        self.frozen = 0.0
        self.positions.clear()
        self.pending.clear()
        self.trades.clear()
        self.buy_dates.clear()
        self.save()
        self._log("虚拟账户已重置，初始资金 %.2f" % self.cash)

    def _log(self, msg: str) -> None:
        if self.verbose:
            print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)
