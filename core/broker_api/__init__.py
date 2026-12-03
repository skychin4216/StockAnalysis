"""券商行情/交易接口层（core.broker_api）。

场景1（已实现）：拉取 K 线 → XML DAG 选股。
场景2（本仓库架构）：券商 API 实时数据 + 真实交易。本层是统一入口，上层（选股→下单）
只调本层，券商可换、可模拟。

- 行情：get_quote_source("tencent"|"sina"|"eastmoney") 走 securities 框架（实时回退）。
  真实券商实时行情源（如 qmt/xtquant）未接入时，get_quote_source("live_broker") 明确报错指引。
- 交易：get_trade_channel("paper") 立即可用（_trade_gateway.PaperGateway，含风控+落盘）；
  真实券商（qmt/live_broker）未接入时，get_trade_channel("qmt") 明确报错指引，
  接入时在此 @register 即可被 auto_trader 无感切换。

安全：默认 dry_run（只落盘不报单）；必须显式 live=True + 环境变量 TRADE_LIVE=1 才真实交易。
"""
from __future__ import annotations

import os
import sys

_SMALL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)

from securities import (  # noqa: E402
    QuoteSource, TradeChannel, Account, Fill, Order, Position, Quote,
    SecuritiesError, NotReadyError, CAP_REALTIME, CAP_LIVE, make_quote,
)

# 框架已支持的行情源（实时回退）；真实券商实时源待接入
_KNOWN_QUOTE = ("tencent", "sina", "eastmoney", "qmt", "xtquant")


def get_quote_source(name: str = "tencent", **kw):
    """行情源。框架源直接 make_quote；真实券商实时源未接入→NotReadyError。"""
    if name in _KNOWN_QUOTE:
        return make_quote(name, **kw)
    raise NotReadyError(
        "实时行情源 '%s' 尚未接入（场景2）。真实券商实时行情请在 core.broker_api 实现 "
        "继承 QuoteSource 的源并 @register；当前可用 %s 等框架源。" % (name, "/".join(_KNOWN_QUOTE)))


def get_full_api(allow_trade: bool = False, **kw):
    """2026-11-11：迅投 xtquant **原生接口全量入口**。

    行情（K线/Tick/历史）默认可用；交易需 `allow_trade=True` + `TRADE_LIVE=1`。
    见 `core.broker_api.xtquant_full.XtquantFull`。
    """
    from .xtquant_full import XtquantFull                  # noqa: PLC0415
    return XtquantFull(allow_trade=allow_trade, **kw)


def capabilities() -> dict:
    """对外声明已开放的 QMT 能力（供 UI / 自检）。"""
    from .xtquant_full import capabilities as _cap        # noqa: PLC0415
    return _cap()


def get_trade_channel(name: str = "paper", **kw):
    """交易通道工厂。

    - paper：模拟盘（_trade_gateway.PaperGateway，立即可用，含风控+落盘 _trade_orders.jsonl）
    - qmt / live_broker：真实券商（场景2），需开户 + TRADE_LIVE=1，未接入→NotReadyError
    """
    try:
        from trade import trade_gateway as tg 
    except Exception as e:  # noqa: BLE001
        raise NotReadyError("交易网关 _trade_gateway 不可用: %s" % e)
    if name in ("paper", "sim", "simulate"):
        live = bool(kw.get("live"))
        return tg.build("paper", dry_run=not live)
    if name in ("qmt", "xtquant"):
        # 2026-09-26：QMT 真实通道落地（用户券商支持 QMT）。
        # 依赖/配置自检与「明确报错指引」在 core/broker_api/qmt.py；实际报单复用
        # smalltools/_trade_gateway.QmtGateway（xtquant），并在真实下单前过交易风控闸门。
        from . import qmt as _qmt                            # noqa: PLC0415
        return _qmt.get_gateway(
            account_id=kw.get("account_id", "") or "",
            path=kw.get("path", "") or "",
            dry_run=not bool(kw.get("live")))
    raise NotReadyError(
        "真实券商通道 '%s' 尚未接入（场景2）。接入方式：在 core.broker_api 实现继承 "
        "TradeChannel 的网关并 tg.register；当前可用 paper 模拟盘。" % name)
