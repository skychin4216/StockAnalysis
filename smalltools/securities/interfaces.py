# -*- coding: utf-8 -*-
"""证券接口 · 抽象协议（框架层）。

## 本仓库只放框架

按用户 2026-09-22 决定：**真实券商接口的实现放在 alpha，这里只定义契约**。
好处是本仓库（可能给协作者看）不出现任何券商账号/授权细节，
而 alpha 侧只要实现下面两个 ABC 就能接进来。

## 两个核心抽象

    QuoteSource   行情源 —— 只管「读行情」，绝不涉及下单
    TradeChannel  交易通道 —— 只管「下单/查持仓」，行情由 QuoteSource 提供

**为什么拆开**：行情源可以多路并联（腾讯/东财/券商），交易通道通常只有一个
（你的账户）。把它们合成一个"Broker"会导致换行情源就要动交易代码。
`_trade_gateway.py` 只做了交易这一半，本框架把行情这一半补齐。

## 能力声明（capabilities）

不同源能力差别很大（有的能推 tick、有的只能 3 秒轮询；有的支持撤单、有的不能）。
用 `capabilities` 显式声明，上层据此降级，而不是"试了才知道不行"。
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Dict, List, Optional

from .models import Account, Fill, Order, Position, Quote

# ── 能力标签（QuoteSource.capabilities）──
CAP_SNAPSHOT = "snapshot"        # 支持批量快照（最基本，几乎都有）
CAP_TICK = "tick"                # 支持逐笔/推送
CAP_LEVEL2 = "level2"            # 支持 Level-2 盘口
CAP_REALTIME = "realtime"        # 真·实时；**不声明即视为延迟行情**
CAP_HISTORY = "history"          # 支持历史K线

# ── 能力标签（TradeChannel.capabilities）──
CAP_SUBMIT = "submit"
CAP_CANCEL = "cancel"
CAP_QUERY_POSITION = "query_position"
CAP_QUERY_ACCOUNT = "query_account"
CAP_LIVE = "live"                # 真实报单（未声明 = 仅虚拟/模拟）


class SecuritiesError(RuntimeError):
    """证券接口统一异常基类（上层可捕获后降级）。"""


class NotReadyError(SecuritiesError):
    """接口未就绪：未连接 / 未授权 / 未实现（框架骨架默认抛这个）。"""


class QuoteSource(ABC):
    """行情源抽象。

    实现者只需保证 `snapshot()` 能返回**归一化 Quote**；其余方法给默认实现。
    """

    name: str = "abstract"
    capabilities: set = {CAP_SNAPSHOT}

    def __init__(self, **kw):
        self._connected = False
        self._kw = kw

    # ── 生命周期 ──
    def connect(self) -> "QuoteSource":
        self._connected = True
        return self

    def close(self) -> None:
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    def _require_connected(self) -> None:
        if not self._connected:
            raise NotReadyError("%s 未连接，请先 connect()" % self.name)

    # ── 核心能力 ──
    @abstractmethod
    def snapshot(self, codes: List[str]) -> Dict[str, Quote]:
        """批量取快照 → {6位代码: Quote}。取不到的标的**不放进结果**（不要塞 0 价）。"""
        raise NotImplementedError

    # ── 可选能力（默认不支持；支持就重写并声明 capability）──
    def subscribe(self, codes: List[str], on_quote=None) -> None:
        """订阅推送（CAP_TICK）。默认不支持 → 抛 NotReady 供上层降级到轮询。"""
        raise NotReadyError("%s 不支持推送订阅，请用 snapshot 轮询" % self.name)

    def history(self, code: str, start: str, end: str, period: str = "day") -> List[dict]:
        """历史K线（CAP_HISTORY）。返回 [{date, open, high, low, close, volume}, ...]。"""
        raise NotReadyError("%s 不支持历史K线" % self.name)

    # ── 元信息 ──
    def describe(self) -> Dict:
        return {
            "name": self.name,
            "kind": "quote_source",
            "capabilities": sorted(self.capabilities),
            "connected": self._connected,
            "realtime": CAP_REALTIME in self.capabilities,
        }


class TradeChannel(ABC):
    """交易通道抽象。

    与现有 `smalltools/_trade_gateway.py` 的 `TradeGateway` 是**同一层**，
    但补了：能力声明、统一 Fill 回执、以及"未实现时明确报错"而不是静默。

    迁移策略：`PaperChannel` 直接适配现有 `PaperGateway`（不重写），
    保证已有风控/落盘逻辑继续生效。
    """

    name: str = "abstract"
    capabilities: set = set()

    def __init__(self, dry_run: bool = True, **kw):
        self.dry_run = dry_run
        self._kw = kw

    # ── 契约 ──
    @abstractmethod
    def submit(self, orders: List[Order], reason: str = "") -> List[Fill]:
        """提交订单，返回**与入参一一对应**的 Fill 列表（拒单也要占位）。"""
        raise NotImplementedError

    def cancel(self, order_ref: str) -> Fill:
        """撤单（CAP_CANCEL）。"""
        raise NotReadyError("%s 不支持撤单" % self.name)

    def positions(self) -> List[Position]:
        raise NotReadyError("%s 不支持查持仓" % self.name)

    def account(self) -> Account:
        raise NotReadyError("%s 不支持查账户" % self.name)

    def close(self) -> None:
        pass

    # ── 元信息 ──
    def describe(self) -> Dict:
        return {
            "name": self.name,
            "kind": "trade_channel",
            "capabilities": sorted(self.capabilities),
            "dry_run": self.dry_run,
            "live": CAP_LIVE in self.capabilities and not self.dry_run,
        }


class MarketClock:
    """交易时段判定（框架层给一个够用的默认实现）。

    A 股时段（2026-10-28 补齐集合竞价，原实现把 09:15–09:25 直接当"不可交易"跳过）：
    - 开盘集合竞价 09:15–09:25（09:20 前可撤单，09:20–09:25 只收不撤），09:25 撮合出开盘价
    - 连续竞价 09:30–11:30、13:00–15:00
    - 收盘集合竞价 14:57–15:00（沪深都有，沪市 2018-08-20 起）
    → `is_trading_time()` 仍是"连续竞价"语义（撮合循环按它节流，否则非盘段会乱成交）；
      `is_auction()` / `can_submit()` 用于报单与竞价因子采集，两者别混用。
    """

    MORNING = (9 * 60 + 30, 11 * 60 + 30)
    AFTERNOON = (13 * 60, 14 * 60 + 57)           # 连续竞价到 14:57，之后是收盘集合竞价
    AUCTION_OPEN = (9 * 60 + 15, 9 * 60 + 25)     # 开盘集合竞价（可报单，09:25 成交）
    AUCTION_CLOSE = (14 * 60 + 57, 15 * 60)       # 收盘集合竞价
    AUCTION_OPEN_FREEZE = 9 * 60 + 20             # 09:20 后不可撤单

    def __init__(self, now_fn=None):
        self._now_fn = now_fn or time.localtime

    def _hm(self) -> int:
        t = self._now_fn()
        return t.tm_hour * 60 + t.tm_min

    def is_weekend(self) -> bool:
        return self._now_fn().tm_wday >= 5

    def is_trading_time(self) -> bool:
        """是否处于**连续竞价**时段（不含节假日判断，需上层接交易日历）。"""
        if self.is_weekend():
            return False
        hm = self._hm()
        return self.MORNING[0] <= hm < self.MORNING[1] or self.AFTERNOON[0] <= hm < self.AFTERNOON[1]

    def is_auction(self) -> bool:
        """是否处于集合竞价时段（开盘 09:15–09:25 或收盘 14:57–15:00）。"""
        if self.is_weekend():
            return False
        hm = self._hm()
        return (self.AUCTION_OPEN[0] <= hm < self.AUCTION_OPEN[1]
                or self.AUCTION_CLOSE[0] <= hm < self.AUCTION_CLOSE[1])

    def auction_cancelable(self) -> bool:
        """开盘竞价期间是否还能撤单（09:20 之后不能撤；收盘竞价不可撤单）。"""
        hm = self._hm()
        if self.AUCTION_CLOSE[0] <= hm < self.AUCTION_CLOSE[1]:
            return False
        return self.AUCTION_OPEN[0] <= hm < self.AUCTION_OPEN_FREEZE

    def can_submit(self) -> bool:
        """能否报单 = 连续竞价 或 集合竞价（集合竞价只暂存、09:25/15:00 撮合）。"""
        return self.is_trading_time() or self.is_auction()

    def session(self) -> str:
        """当前盘段：pre / auction_am / am / noon / pm / auction_pm / post。"""
        if self.is_weekend():
            return "post"
        hm = self._hm()
        if hm < self.AUCTION_OPEN[0]:
            return "pre"
        if hm < self.AUCTION_OPEN[1]:
            return "auction_am"
        if hm < self.MORNING[1]:
            return "am"
        if hm < self.AFTERNOON[0]:
            return "noon"
        if hm < self.AUCTION_CLOSE[0]:
            return "pm"
        if hm < self.AUCTION_CLOSE[1]:
            return "auction_pm"
        return "post"
