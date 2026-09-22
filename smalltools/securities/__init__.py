# -*- coding: utf-8 -*-
"""证券接口层（securities）· 统一入口。

    from securities import make_quote, make_channel, RealtimePaperTrader, Order

    qs  = make_quote("tencent").connect()          # 行情源
    tr  = RealtimePaperTrader(qs)                  # 实时虚拟交易
    tr.submit([Order(code="600111", side="buy", qty=100, price=51.0)])
    tr.tick()
    print(tr.status_text())

    print(render_table())                          # 看现在有哪些源可用

## 目录职责

| 文件 | 作用 |
|---|---|
| `models.py` | 统一数据模型（Quote / Order / Fill / Position / Account）|
| `interfaces.py` | 抽象协议（QuoteSource / TradeChannel / MarketClock）+ 能力标签 |
| `registry.py` | 声明式注册与工厂（含 `ready=False` 的 alpha 占位）|
| `feeds.py` | 行情源实现（tencent/sina/eastmoney 可用；xtquant 待 alpha）|
| `channels.py` | 交易通道（paper 适配现有网关；qmt/live_broker 待 alpha）|
| `virtual_trading.py` | ★ 实时虚拟交易引擎（实时撮合 + 盯市）|

## 边界（用户 2026-09-22 决定）

**本仓库只放框架；真实券商接口的实现放在 alpha。**
理由：本仓库可能给协作者看，不应出现券商账号/授权细节。
`registry` 里 `tier="alpha"` 的条目即占位，`make()` 时会给出明确指引而不是
抛难懂的 ImportError。
"""
from .interfaces import (CAP_CANCEL, CAP_HISTORY, CAP_LEVEL2, CAP_LIVE,
                         CAP_QUERY_ACCOUNT, CAP_QUERY_POSITION, CAP_REALTIME,
                         CAP_SNAPSHOT, CAP_SUBMIT, CAP_TICK, MarketClock,
                         NotReadyError, QuoteSource, SecuritiesError, TradeChannel)
from .models import (Account, Fill, Order, Position, Quote, TradeRecord,
                     board_limit_ratio, quotes_to_map, to_dict)
from .registry import (QUOTE_SOURCES, TRADE_CHANNELS, describe_all, make_channel,
                       make_quote, register_channel, register_quote, render_table)

# 导入即注册（顺序无关，但必须 import 到）
from . import feeds        # noqa: F401  —— 注册 tencent / sina / eastmoney / xtquant
from . import channels     # noqa: F401  —— 注册 paper / qmt / live_broker
from .virtual_trading import RealtimePaperTrader

__all__ = [
    # 模型
    "Quote", "Order", "Fill", "Position", "Account", "TradeRecord",
    "to_dict", "quotes_to_map", "board_limit_ratio",
    # 协议
    "QuoteSource", "TradeChannel", "MarketClock",
    "SecuritiesError", "NotReadyError",
    "CAP_SNAPSHOT", "CAP_TICK", "CAP_LEVEL2", "CAP_REALTIME", "CAP_HISTORY",
    "CAP_SUBMIT", "CAP_CANCEL", "CAP_QUERY_POSITION", "CAP_QUERY_ACCOUNT", "CAP_LIVE",
    # 注册/工厂
    "register_quote", "register_channel", "make_quote", "make_channel",
    "describe_all", "render_table", "QUOTE_SOURCES", "TRADE_CHANNELS",
    # 引擎
    "RealtimePaperTrader",
]
