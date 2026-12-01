# -*- coding: utf-8 -*-
"""证券接口 · 统一数据模型（框架层）。

## 为什么需要「统一模型」

项目里行情/交易的数据结构是**各写各的**：

- `_etf_holdings.tencent_quotes()` 返回腾讯原始 dict
- `_audit_leaders.fetch_quote()` 返回另一套字段
- `_trade_gateway.Order` 是下单用的
- Kotlin 侧还有 `StockRealtime`

于是每接一个新数据源，消费方都要改一遍解析。本模块定一份**归一化后的模型**，
所有行情源/交易通道都往里转，消费方只认这一份。

## 命名约定

- 价格一律 **元**（不是分）；金额一律 **元**（不是万元/亿元）
- 数量一律 **股**
- 比例一律 **百分数**（如 `-1.25` 表示 -1.25%），字段名以 `_pct` 结尾
- 时间戳 `ts` 一律 **秒级 Unix**（本地时区解释由上层负责）

> 这些约定与 `_trade_gateway.py` 保持一致，避免两套体系。
"""
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional


# ══════════════════════════ 行情 ══════════════════════════

@dataclass
class Quote:
    """一只标的的实时快照。

    ★ `stale` 字段很重要：实时源可能返回**延迟行情**（如东财 push2delay），
    或干脆是缓存。消费方（尤其虚拟交易撮合）必须能识别，
    否则会拿一个 15 分钟前的价格去"成交"，算出假收益。
    """
    code: str                       # 统一 6 位（600111 / 000001），不带 sh/sz 前缀
    name: str = ""
    price: float = 0.0              # 最新价
    prev_close: float = 0.0         # 昨收
    open: float = 0.0
    high: float = 0.0
    low: float = 0.0
    volume: float = 0.0             # 股
    amount: float = 0.0             # 元
    change_pct: float = 0.0         # %
    turnover: float = 0.0           # 换手率 %
    pe: float = 0.0
    pb: float = 0.0
    market_cap: float = 0.0         # 总市值（元）
    ts: float = 0.0                 # 行情时间（秒级）
    stale: bool = False             # True = 延迟/缓存行情，不可用于真实撮合
    source: str = ""                # 来源标识（便于归因）

    @property
    def valid(self) -> bool:
        """可用于撮合的最低要求：有价、有昨收（才能算涨跌停）。"""
        return self.price > 0 and self.prev_close > 0

    def limit_up(self, ratio: float = 0.10) -> float:
        """涨停价（按给定涨跌幅比例，主板 0.10 / 创业科创 0.20 / 北交所 0.30）。"""
        return round(self.prev_close * (1 + ratio), 2)

    def limit_down(self, ratio: float = 0.10) -> float:
        return round(self.prev_close * (1 - ratio), 2)


# ══════════════════════════ 交易 ══════════════════════════

@dataclass
class Order:
    """下单请求（与 `_trade_gateway.Order` 语义一致，但补齐了 标的名称/时间 等）。"""
    code: str
    side: str                       # buy / sell
    qty: int                        # 股
    price: float = 0.0              # 限价；0 或 order_type=market 时按市价
    order_type: str = "limit"       # limit / market
    reason: str = ""
    name: str = ""
    ts: float = 0.0

    def validate(self) -> Optional[str]:
        """返回错误信息；None = 合法。"""
        if self.side not in ("buy", "sell"):
            return "side 必须是 buy/sell"
        if self.qty <= 0:
            return "qty 必须 > 0"
        if self.order_type == "limit" and self.price <= 0:
            return "限价单必须给 price"
        if not self.code:
            return "code 不能为空"
        return None


@dataclass
class Fill:
    """成交（或拒单）回执。"""
    code: str
    side: str
    qty: int
    price: float = 0.0
    amount: float = 0.0             # 成交金额（元，不含费用）
    fee: float = 0.0                # 费用合计（佣金+印花税+过户费）
    status: str = "filled"          # filled / rejected / pending / cancelled
    error: str = ""                 # status=rejected 时的原因
    order_ref: str = ""             # 通道侧订单号（撤单用）
    reason: str = ""
    ts: float = 0.0
    dry_run: bool = False


@dataclass
class Position:
    """持仓（含盯市结果）。"""
    code: str
    name: str = ""
    qty: int = 0                    # 总持仓
    available: int = 0              # 可卖（T+1：当日买入不可卖）
    avg_cost: float = 0.0
    last: float = 0.0               # 最新价（盯市用）
    market_value: float = 0.0
    pnl: float = 0.0                # 浮动盈亏（元）
    pnl_pct: float = 0.0            # 浮动盈亏（%）

    def mark_value(self) -> "Position":
        """按当前 `last` 重算市值与浮盈（就地更新并返回自身）。

        与 `mark()` 分开，是为了让"只有价格没有行情对象"的场景
        （如通道查询回来的持仓）也能复用同一套算法，避免两处写法漂移。
        """
        self.market_value = round(self.last * self.qty, 2)
        cost = self.avg_cost * self.qty
        self.pnl = round(self.market_value - cost, 2)
        self.pnl_pct = round((self.pnl / cost * 100.0), 2) if cost > 0 else 0.0
        return self

    def mark(self, quote: Optional[Quote]) -> "Position":
        """按最新行情重算市值与浮盈。"""
        if quote and quote.price > 0:
            self.last = quote.price
        return self.mark_value()


@dataclass
class Account:
    """账户资金与总览。"""
    cash: float = 0.0               # 可用资金
    frozen: float = 0.0             # 冻结（挂单占用）
    market_value: float = 0.0       # 持仓市值
    total: float = 0.0              # 总权益 = cash + frozen + market_value
    pnl: float = 0.0                # 累计盈亏
    ts: float = 0.0
    gateway: str = ""


@dataclass
class TradeRecord:
    """成交流水（落盘用）。"""
    ts: float
    code: str
    name: str
    side: str
    qty: int
    price: float
    amount: float
    fee: float
    pnl: float = 0.0                # 卖出时结算的已实现盈亏
    reason: str = ""
    gateway: str = ""
    dry_run: bool = True


# ══════════════════════════ 辅助 ══════════════════════════

def to_dict(obj) -> Dict:
    """dataclass → dict（落盘/推送用）。"""
    return asdict(obj) if hasattr(obj, "__dataclass_fields__") else dict(obj)


def quotes_to_map(items: List[Quote]) -> Dict[str, Quote]:
    return {q.code: q for q in items}


def board_limit_ratio(code: str) -> float:
    """按代码前缀给涨跌幅限制比例。

    创业板(300/301)/科创板(688) ±20%；北交所 ±30%；主板 ±10%。
    **撮合时务必用对** —— 拿主板 10% 去判创业板，会在涨停附近误判可成交。
    """
    c = (code or "")[-6:]
    if c.startswith(("300", "301", "302", "688", "689")):
        return 0.20
    if c.startswith(("83", "87", "43", "92")):
        return 0.30
    return 0.10
