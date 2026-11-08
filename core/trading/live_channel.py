# -*- coding: utf-8 -*-
"""真实交易通道（`mode="live"`）。

它是 `securities.interfaces.TradeChannel` 的实现，所以和虚拟盘通道**签名完全一致**，
上层（`trading_api` / exe / 守护）切换 mode 不需要改调用代码。

安全三道闸：
1. `dry_run=True`（默认）→ 走 `FakeBrokerAdapter`（内存撮合），**不触券商**；
2. `dry_run=False` 但 `TRADE_LIVE != "1"` → 抛 NotReadyError（不静默降级成假成交）；
3. `dry_run=False` 且 `TRADE_LIVE=1` 但 adapter 未就绪（客户端没登录/依赖没装）→ 抛 NotReadyError。

无论真假，每笔都会追加到 `data/_trade_orders.jsonl`（与 `_trade_gateway` 共用一个日志），
便于事后核对"到底有没有下过真单"。
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_SMALLTOOLS = os.path.join(_ROOT, "smalltools")
for _p in (_ROOT, _SMALLTOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from securities.interfaces import (  # noqa: E402
    CAP_CANCEL,
    CAP_LIVE,
    CAP_QUERY_ACCOUNT,
    CAP_QUERY_POSITION,
    CAP_SUBMIT,
    NotReadyError,
    TradeChannel,
)
from securities.models import Account, Fill, Order, Position  # noqa: E402

from .broker_adapter import BrokerAdapter, build_broker  # noqa: E402

ORDER_LOG = os.path.join(_ROOT, "data", "_trade_orders.jsonl")


class LiveTradeChannel(TradeChannel):
    """实盘通道：把 `TradeChannel` 契约转成 `BrokerAdapter` 调用。"""

    name = "live"
    capabilities = {CAP_SUBMIT, CAP_CANCEL, CAP_QUERY_POSITION, CAP_QUERY_ACCOUNT, CAP_LIVE}

    def __init__(self, dry_run: bool = True, broker: str = "auto",
                 adapter: Optional[BrokerAdapter] = None, log_path: str = ORDER_LOG, **kw):
        super().__init__(dry_run=dry_run, **kw)
        self._adapter = adapter or build_broker(broker, dry_run=dry_run, **kw)
        self._log_path = log_path

    # ── 能力 ──
    def describe(self) -> Dict:
        d = super().describe()
        try:
            d["adapter"] = self._adapter.describe()
        except Exception:  # noqa: BLE001
            d["adapter"] = {"name": getattr(self._adapter, "name", "?")}
        d["live_env"] = os.environ.get("TRADE_LIVE") == "1"
        return d

    def _guard_live(self):
        """真实报单前置校验（dry_run 时直接返回）。"""
        if self.dry_run:
            return
        if os.environ.get("TRADE_LIVE") != "1":
            raise NotReadyError("真实报单被拒：需 TRADE_LIVE=1（防误触实盘）")
        if not self._adapter.ready():
            raise NotReadyError("券商适配器未就绪：%s" % json.dumps(
                self._adapter.describe(), ensure_ascii=False))

    # ── 下单 ──
    def submit(self, orders: List[Order], reason: str = "") -> List[Fill]:
        if not orders:
            return []
        try:
            self._guard_live()
        except NotReadyError as e:
            now = time.time()
            return [Fill(code=o.code, side=o.side, qty=int(o.qty or 0), status="rejected",
                         error=str(e), reason=reason or o.reason, ts=now,
                         dry_run=self.dry_run) for o in orders]
        for o in orders:
            if reason and not o.reason:
                o.reason = reason
        fills = self._adapter.submit(orders)
        self._write_log(orders, fills, reason)
        return fills

    def cancel(self, order_ref: str) -> Fill:
        self._guard_live()
        return self._adapter.cancel(order_ref)

    def positions(self) -> List[Position]:
        try:
            out = self._adapter.positions() or []
        except Exception:  # noqa: BLE001
            return []
        for p in out:
            if isinstance(p, Position):
                p.mark_value()
        return out

    def account(self) -> Account:
        try:
            return self._adapter.account()
        except Exception:  # noqa: BLE001
            return Account(gateway=self.name)

    def close(self) -> None:
        try:
            self._adapter.close()
        except Exception:  # noqa: BLE001
            pass

    # ── 日志 ──
    def _write_log(self, orders: List[Order], fills: List[Fill], reason: str) -> None:
        try:
            os.makedirs(os.path.dirname(self._log_path), exist_ok=True)
            with open(self._log_path, "a", encoding="utf-8") as f:
                for o, fl in zip(orders, fills):
                    f.write(json.dumps({
                        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "gateway": "live",
                        "dry_run": bool(self.dry_run),
                        "order": {"symbol": o.code, "side": o.side, "qty": o.qty,
                                  "price": o.price, "order_type": o.order_type},
                        "reason": reason or o.reason,
                        "result": {"status": fl.status, "price": fl.price,
                                   "qty": fl.qty, "order_ref": fl.order_ref,
                                   "error": fl.error},
                    }, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass
