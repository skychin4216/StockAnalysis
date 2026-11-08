# -*- coding: utf-8 -*-
"""统一交易接口 · 真实通道（**只在 alpha / AlphaQuantSystem 仓库维护**）。

设计分层：

    trading_api.open_channel(mode)          ← 唯一入口（smalltools/trading_api.py）
        ├── mode="virtual"  本地撮合虚拟盘（securities.virtual_trading，实时价/涨跌停/T+1/费用/滑点）
        ├── mode="paper"    纯记账（_trade_gateway.PaperGateway）
        └── mode="live"     core.trading.live_channel.LiveTradeChannel ← 本包
                                └── BrokerAdapter（券商适配层）
                                      ├── FakeBrokerAdapter（测试；不下真单）
                                      └── QmtAdapter（xtquant 惰性导入；未安装 → ready()=False）

安全约束（硬编码，不可用配置绕开）：
1. `dry_run=True` 时**永远不会**调用券商接口，只走 FakeBrokerAdapter；
2. 真实报单必须同时满足 `TRADE_LIVE=1` 且 adapter.ready()，否则抛 NotReadyError；
3. 所有报单无论真假都写 `data/_trade_orders.jsonl`（与 _trade_gateway 同一份日志）。
"""
from .broker_adapter import (
    BrokerAdapter,
    FakeBrokerAdapter,
    QmtAdapter,
    build_broker,
)
from .live_channel import LiveTradeChannel

__all__ = [
    "BrokerAdapter",
    "FakeBrokerAdapter",
    "QmtAdapter",
    "build_broker",
    "LiveTradeChannel",
]
