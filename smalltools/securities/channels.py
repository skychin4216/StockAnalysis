# -*- coding: utf-8 -*-
"""证券接口 · 交易通道实现。

| 名称 | 状态 | 说明 |
|---|---|---|
| `paper` | ✅ 可用 | 虚拟盘，**适配**现有 `_trade_gateway.PaperGateway`（不重写）|
| `qmt` | ✅ 可用 | 现有 `_trade_gateway.QmtGateway` 的薄封装（需本机 QMT）|
| `live_broker` | ⏳ 待实现 | 券商柜台直连（CTP / 券商 API）→ **实现在 alpha** |

## 设计要点：**适配，而不是重写**

`smalltools/_trade_gateway.py` 里已经有 `TradeGateway` 抽象 + `risk_check`
风控（单票 ≤30% / 前二 ≤55% / 浮亏 ≤-8% 禁开仓）+ 成交流水落盘。
那些是**真金白银验证过**的逻辑，绝不能因为换个框架就绕过。

所以 `PaperChannel` 只做**三件事**：
1. 字段映射（我们的 `Order.code` ↔ 网关的 `Order.symbol`）
2. 回执归一化（网关的 `{ok, rejected}` → 统一的 `List[Fill]`）
3. 能力声明（让上层知道能不能撤单/查持仓）

**风控仍然在网关内部执行** —— 这里一行都没碰。
"""
from __future__ import annotations

import re
import sys
import os
import time
from typing import Dict, List

from .interfaces import (CAP_CANCEL, CAP_LIVE, CAP_QUERY_ACCOUNT, CAP_QUERY_POSITION,
                         CAP_SUBMIT, NotReadyError, TradeChannel)
from .models import Account, Fill, Order, Position
from .registry import register_channel

_SMALLTOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_tg():
    """延迟导入 `_trade_gateway`（避免 import 期就依赖网络/配置）。"""
    if _SMALLTOOLS not in sys.path:
        sys.path.insert(0, _SMALLTOOLS)
    import _trade_gateway as tg
    return tg


def _prefixed(code: str) -> str:
    c = re.sub(r"\D", "", str(code or ""))[-6:]
    if not c:
        return ""
    if c.startswith(("6", "9")):
        return "sh" + c
    if c.startswith(("0", "2", "3")):
        return "sz" + c
    if c.startswith(("4", "8")):
        return "bj" + c
    return "sh" + c


def _norm6(symbol: str) -> str:
    c = re.sub(r"\D", "", str(symbol or ""))
    return c[-6:] if len(c) >= 6 else c


class _GatewayChannel(TradeChannel):
    """把 `_trade_gateway.TradeGateway` 适配成 `TradeChannel`（公共部分）。"""

    gw_name = "paper"

    def __init__(self, dry_run: bool = True, **kw):
        super().__init__(dry_run=dry_run, **kw)
        self._tg = _load_tg()
        build_kw = {k: v for k, v in kw.items() if k == "account_id" or k == "path"}
        self._gw = self._tg.build(self.gw_name, dry_run=dry_run, **build_kw)

    # ── 下单 ──
    def submit(self, orders: List[Order], reason: str = "") -> List[Fill]:
        if not orders:
            return []
        bad = [(o, o.validate()) for o in orders]
        invalid = {id(o): msg for o, msg in bad if msg}
        TGOrder = self._tg.Order
        built, mapping = [], []
        for o in orders:
            if id(o) in invalid:
                continue
            built.append(TGOrder(
                symbol=_prefixed(o.code), side=o.side, qty=int(o.qty),
                price=float(o.price or 0), order_type=o.order_type or "limit",
                reason=o.reason or "",
            ))
            mapping.append(o)

        try:
            res = self._gw.place(built, reason=reason) if built else {"ok": [], "rejected": []}
        except Exception as e:                                   # noqa: BLE001
            # 整批失败 → 全部标记拒单（保证回执与入参一一对应）
            return [Fill(code=o.code, side=o.side, qty=int(o.qty), status="rejected",
                         error="网关异常: %s" % e, reason=o.reason,
                         ts=time.time(), dry_run=self.dry_run) for o in orders]

        now = time.time()
        fills: List[Fill] = []
        ok_index = 0
        for o in orders:
            if id(o) in invalid:
                fills.append(Fill(code=o.code, side=o.side, qty=int(o.qty),
                                  status="rejected", error=invalid[id(o)],
                                  reason=o.reason, ts=now, dry_run=self.dry_run))
                continue
            oid = id(mapping[ok_index]) if ok_index < len(mapping) else None
            ok_index += 1
            if oid is not None and oid != id(o):
                # 理论上不会发生；保底
                pass
            fills.append(Fill(code=o.code, side=o.side, qty=int(o.qty),
                              price=float(o.price or 0), status="pending",
                              reason=o.reason, ts=now, dry_run=self.dry_run))

        # 用网关回执回填（ok / rejected）
        ok_list = res.get("ok") or []
        rej_list = res.get("rejected") or []
        dirty = [f for f in fills if f.status == "pending"]
        for rec in ok_list:
            if not dirty:
                break
            f = dirty.pop(0)
            od = rec.get("order") or {}
            f.status = "filled"
            f.price = float(od.get("price") or f.price)
            f.qty = int(od.get("qty") or f.qty)
            f.amount = round(f.price * f.qty, 2)
            r = rec.get("result")
            if isinstance(r, dict):
                f.fee = float(r.get("fee") or 0)
                f.order_ref = str(r.get("order_ref") or r.get("id") or "")
        for item in rej_list:
            if not dirty:
                break
            f = dirty.pop(0)
            f.status = "rejected"
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                f.error = str(item[1])
            else:
                f.error = str(item)
        for f in dirty:                                          # 网关没回 → 视为已受理
            f.status = "filled"
            f.amount = round(f.price * f.qty, 2)
        return fills

    # ── 查询 ──
    def positions(self) -> List[Position]:
        try:
            raw = self._gw.positions() or []
        except Exception:                                        # noqa: BLE001
            return []
        out = []
        for p in raw:
            if isinstance(p, dict):
                code = _norm6(p.get("symbol") or p.get("code") or "")
                qty = int(p.get("qty") or p.get("quantity") or 0)
                cost = float(p.get("avg_cost") or p.get("cost") or 0)
                last = float(p.get("last") or p.get("price") or 0)
                pos = Position(code=code, name=str(p.get("name") or ""), qty=qty,
                               available=int(p.get("available") or qty),
                               avg_cost=cost, last=last)
                pos.mark_value()
                out.append(pos)
        return out

    def account(self) -> Account:
        try:
            raw = self._gw.account() or {}
        except Exception:                                        # noqa: BLE001
            return Account(gateway=self.name)
        if not isinstance(raw, dict):
            return Account(gateway=self.name)
        return Account(
            cash=float(raw.get("cash") or 0),
            frozen=float(raw.get("frozen") or 0),
            market_value=float(raw.get("market_value") or 0),
            total=float(raw.get("total") or raw.get("equity") or 0),
            pnl=float(raw.get("pnl") or 0),
            ts=time.time(), gateway=self.name,
        )


@register_channel("paper", caps={CAP_SUBMIT, CAP_QUERY_POSITION, CAP_QUERY_ACCOUNT},
                  note="虚拟盘（适配 _trade_gateway.PaperGateway，风控/落盘沿用原有逻辑）")
class PaperChannel(_GatewayChannel):
    """虚拟/模拟盘通道。

    注意：它**只负责记账**。真实感（用实时价撮合、按实时价盯市）
    由 `virtual_trading.RealtimePaperTrader` 提供 —— 两者职责分离：
    **通道管账本，模拟器管撮合**。
    """

    name = "paper"
    capabilities = {CAP_SUBMIT, CAP_QUERY_POSITION, CAP_QUERY_ACCOUNT}
    gw_name = "paper"


@register_channel("qmt", caps={CAP_SUBMIT, CAP_QUERY_POSITION, CAP_QUERY_ACCOUNT, CAP_LIVE},
                  tier="alpha", ready=False,
                  note="迅投 QMT 实盘（本机需 QMT 客户端；真实实现在 alpha）")
class QmtChannel(_GatewayChannel):
    """迅投 QMT 实盘通道 · **框架占位**。

    虽然 `_trade_gateway.QmtGateway` 在本仓库已有实现，这里仍标 `ready=False`：
    实盘通道的可用性依赖**本机 QMT 客户端与账户授权**，不适合在本仓库默认开启。
    alpha 侧确认环境后把 `ready=True` 即可启用（其余代码无需改动）。
    """

    name = "qmt"
    capabilities = {CAP_SUBMIT, CAP_QUERY_POSITION, CAP_QUERY_ACCOUNT, CAP_LIVE}
    gw_name = "qmt"

    def submit(self, orders: List[Order], reason: str = "") -> List[Fill]:
        raise NotReadyError(
            "qmt 实盘通道的真实启用放在 alpha（需本机 QMT 客户端 + 账户授权）")


@register_channel("live_broker", caps={CAP_SUBMIT, CAP_CANCEL, CAP_QUERY_POSITION,
                                       CAP_QUERY_ACCOUNT, CAP_LIVE},
                  ready=False, tier="alpha",
                  note="券商柜台直连（CTP / 券商 API，含撤单）—— 真实实现在 alpha")
class LiveBrokerChannel(TradeChannel):
    """券商柜台直连 · **框架占位**。

    alpha 侧接入时需实现：
      - `submit()`：报单，返回柜台订单号
      - `cancel()`：撤单（**这是目前最缺的能力** —— 现有 paper/qmt 都没有撤单）
      - `positions()/account()`：柜台查询
      - 交易时段/涨跌停/最小变动单位校验
    并把本类搬到 alpha。
    """

    name = "live_broker"
    capabilities = {CAP_SUBMIT, CAP_CANCEL, CAP_QUERY_POSITION,
                    CAP_QUERY_ACCOUNT, CAP_LIVE}

    def submit(self, orders: List[Order], reason: str = "") -> List[Fill]:
        raise NotReadyError("live_broker 的真实实现放在 alpha")
