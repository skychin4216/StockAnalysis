# -*- coding: utf-8 -*-
"""统一交易接口（PC 侧唯一门面，2026-10-31 用户需求）。

## 三种模式（同一套 `TradeChannel` 契约，切换只改一个参数）

| mode | 通道 | 撮合方式 | 落盘 | 用途 |
|---|---|---|---|---|
| `virtual`（默认） | `VirtualChannel` | 实时价撮合：涨跌停拒单 / T+1 / 佣金+印花税+过户费 / 滑点 | `data/_vpaper_state.json` | 模拟盘、策略回放、做T演练 |
| `paper` | `securities.channels.PaperChannel` | 纯记账（现金+加权成本，无撮合） | `data/_paper_account.json` | 历史兼容、极简账本 |
| `live` | `core.trading.live_channel.LiveTradeChannel` | 券商适配层（QMT/券商 API） | `data/_trade_orders.jsonl` + 券商柜台 | 真实交易（**只在 alpha 维护**） |

三条路径返回**同一套模型**：`securities.models.Order / Fill / Position / Account`，
所以 exe / 守护 / 脚本都不需要知道底层是虚拟还是实盘。

## 安全

- `live` 默认 `dry_run=True` → 走 `FakeBrokerAdapter`（内存撮合），不触券商；
- 真实报单需 `TRADE_LIVE=1` + 适配器就绪（`TRADE_BROKER=qmt`、QMT 客户端登录、xtquant 已装），
  否则**整批拒单并回填 error**，不会静默变成"假成交"。

## 用法

```python
from trading_api import open_channel, place, snapshot

ch = open_channel("virtual")                    # 或 "paper" / "live"
print(place("virtual", "600141", "buy", 1000, price=30.0))
print(snapshot("virtual"))
```

CLI：
```
python smalltools/trading_api.py --describe
python smalltools/trading_api.py --mode virtual --status
python smalltools/trading_api.py --mode virtual --buy 600141:1000@30.0
python smalltools/trading_api.py --mode virtual --sell 600141:1000@31.0
python smalltools/trading_api.py --mode live --status          # 看适配器是否就绪
```
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from securities.interfaces import (  # noqa: E402
    CAP_QUERY_ACCOUNT,
    CAP_QUERY_POSITION,
    CAP_SUBMIT,
    TradeChannel,
)
from securities.models import Account, Fill, Order, Position  # noqa: E402

MODES = ("virtual", "paper", "live")
DEFAULT_MODE = os.environ.get("TRADE_MODE", "virtual")


# ══════════════════ 虚拟盘通道（实时价撮合） ══════════════════

class VirtualChannel(TradeChannel):
    """把 `securities.virtual_trading.RealtimePaperTrader` 适配成 `TradeChannel`。

    与 `PaperChannel` 的分工：**本类负责撮合**（涨跌停/T+1/费用/滑点/实时价），
    `PaperChannel` 只记账。两者接口一致，可以互换。
    """

    name = "virtual"
    capabilities = {CAP_SUBMIT, CAP_QUERY_POSITION, CAP_QUERY_ACCOUNT}

    def __init__(self, dry_run: bool = True, quote_source: str = "tencent",
                 initial_cash: float = 200000.0, state_path: Optional[str] = None,
                 reset: bool = False, **kw):
        super().__init__(dry_run=dry_run, **kw)
        from securities.virtual_trading import DEFAULT_STATE, RealtimePaperTrader

        qs = None
        if quote_source:
            try:
                from securities.registry import make_quote
                qs = make_quote(quote_source)
            except Exception:  # noqa: BLE001
                qs = None
        path = state_path or DEFAULT_STATE
        if reset and os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass
        self._t = RealtimePaperTrader(
            qs, initial_cash=initial_cash, state_path=path, verbose=False)

    def submit(self, orders: List[Order], reason: str = "") -> List[Fill]:
        return self._t.submit(orders, reason=reason)

    def positions(self) -> List[Position]:
        return self._t.positions_list()

    def account(self) -> Account:
        return self._t.account()

    def describe(self) -> Dict:
        d = super().describe()
        d["state_path"] = getattr(self._t, "state_path", "")
        return d


# ══════════════════ 门面 ══════════════════

def open_channel(mode: str = DEFAULT_MODE, dry_run: bool = True, **kw) -> TradeChannel:
    """按 mode 打开交易通道。未知 mode 抛 ValueError（不静默回退）。"""
    m = (mode or DEFAULT_MODE).lower()
    if m == "virtual":
        return VirtualChannel(dry_run=dry_run, **kw)
    if m == "paper":
        from securities.registry import make_channel
        return make_channel("paper", dry_run=dry_run, **kw)
    if m == "live":
        from core.trading.live_channel import LiveTradeChannel
        return LiveTradeChannel(dry_run=dry_run, **kw)
    raise ValueError("未知交易模式: %s（可选 %s）" % (mode, "/".join(MODES)))


def _order(code: str, side: str, qty: int, price: float = 0.0,
           order_type: str = "limit", reason: str = "") -> Order:
    c = "".join(ch for ch in str(code) if ch.isdigit())[-6:]
    return Order(code=c, side=side, qty=int(qty), price=float(price or 0),
                 order_type=order_type, reason=reason, ts=time.time())


def place(mode: str, code: str, side: str, qty: int, price: float = 0.0,
          order_type: str = "limit", reason: str = "", dry_run: bool = True,
          channel: Optional[TradeChannel] = None) -> Dict:
    """单笔下单（最常用入口），返回 Fill 的 dict。"""
    ch = channel or open_channel(mode, dry_run=dry_run)
    fills = ch.submit([_order(code, side, qty, price, order_type, reason)], reason=reason)
    return _fill_dict(fills[0]) if fills else {}


def snapshot(mode: str = DEFAULT_MODE, dry_run: bool = True,
             channel: Optional[TradeChannel] = None) -> Dict:
    """账户 + 持仓（统一模型 → dict，可直接给 GUI/APK 推送）。"""
    ch = channel or open_channel(mode, dry_run=dry_run)
    acc = ch.account()
    pos = ch.positions()
    return {
        "mode": mode,
        "account": {"cash": round(acc.cash, 2), "frozen": round(acc.frozen, 2),
                    "market_value": round(acc.market_value, 2),
                    "total": round(acc.total, 2), "pnl": round(acc.pnl, 2),
                    "gateway": acc.gateway or mode},
        "positions": [_pos_dict(p) for p in pos],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def describe() -> Dict:
    """三种模式的能力与就绪状态（设置页/自检用）。"""
    out = {}
    for m in MODES:
        try:
            ch = open_channel(m, dry_run=True)
            out[m] = ch.describe()
        except Exception as e:  # noqa: BLE001
            out[m] = {"name": m, "error": str(e)}
    return out


# ══════════════════ 序列化 ══════════════════

def _fill_dict(f: Fill) -> Dict:
    return {"code": f.code, "side": f.side, "qty": f.qty, "price": f.price,
            "amount": f.amount, "fee": f.fee, "status": f.status, "error": f.error,
            "order_ref": f.order_ref, "reason": f.reason, "dry_run": f.dry_run}


def _pos_dict(p: Position) -> Dict:
    return {"code": p.code, "name": p.name, "qty": p.qty, "available": p.available,
            "avg_cost": round(p.avg_cost, 3), "last": round(p.last, 3),
            "market_value": round(p.market_value, 2), "pnl": round(p.pnl, 2),
            "pnl_pct": round(p.pnl_pct, 2)}


# ══════════════════ CLI ══════════════════

def _parse_spec(spec: str, side: str) -> Order:
    """`600141:1000@30.0` 或 `600141:1000`（市价）。"""
    body, _, px = spec.partition("@")
    code, _, qty = body.replace("：", ":").partition(":")
    price = float(px) if px else 0.0
    return _order(code, side, int(qty or 0), price,
                  "limit" if price > 0 else "market", "cli")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="统一交易接口（virtual / paper / live）")
    ap.add_argument("--mode", default=DEFAULT_MODE, choices=list(MODES))
    ap.add_argument("--live", action="store_true", help="真实报单（需 TRADE_LIVE=1 且适配器就绪）")
    ap.add_argument("--describe", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--buy", action="append", default=[], help="600141:1000@30.0")
    ap.add_argument("--sell", action="append", default=[])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.describe:
        print(json.dumps(describe(), ensure_ascii=False, indent=2))
        return 0

    ch = open_channel(a.mode, dry_run=not a.live)
    if a.buy or a.sell:
        orders = [_parse_spec(s, "buy") for s in a.buy] + \
                 [_parse_spec(s, "sell") for s in a.sell]
        fills = ch.submit(orders, reason="cli")
        for f in fills:
            print(json.dumps(_fill_dict(f), ensure_ascii=False))
        return 0 if all(f.status != "rejected" for f in fills) else 1

    snap = snapshot(a.mode, dry_run=not a.live, channel=ch)
    if a.json:
        print(json.dumps(snap, ensure_ascii=False, indent=2))
    else:
        acc = snap["account"]
        print("[%s] 现金 %.2f ｜ 市值 %.2f ｜ 总权益 %.2f ｜ 持仓 %d 只"
              % (a.mode, acc["cash"], acc["market_value"], acc["total"],
                 len(snap["positions"])))
        for p in snap["positions"]:
            print("  %s %-8s %6d股 可卖%6d 成本%.3f 现价%.3f 浮盈%+.2f%%"
                  % (p["code"], p["name"], p["qty"], p["available"],
                     p["avg_cost"], p["last"], p["pnl_pct"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
