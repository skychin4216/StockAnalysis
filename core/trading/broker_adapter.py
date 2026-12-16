# -*- coding: utf-8 -*-
"""券商适配层（真实交易的唯一落点）。

`LiveTradeChannel` 只认本文件的 `BrokerAdapter` 契约，接新券商 = 加一个 Adapter，
通道层与门面层（trading_api）都不用改。

字段口径与 `smalltools/securities/models.py` 完全一致：
价格=元、数量=股、比例=百分数、时间戳=秒级 Unix。
"""
from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from typing import Dict, List, Optional

import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_SMALLTOOLS = os.path.join(_ROOT, "smalltools")
for _p in (_ROOT, _SMALLTOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from securities.interfaces import NotReadyError  # noqa: E402
from securities.models import Account, Fill, Order, Position  # noqa: E402


class BrokerAdapter(ABC):
    """券商适配器契约。子类只需实现这里的方法。"""

    name: str = "abstract"

    def __init__(self, dry_run: bool = True, **kw):
        self.dry_run = dry_run
        self._kw = kw

    # ── 能力 ──
    def ready(self) -> bool:
        """环境是否满足真实报单（客户端在跑 / 授权有效 / 依赖已装）。"""
        return False

    def describe(self) -> Dict:
        return {"name": self.name, "ready": self.ready(), "dry_run": self.dry_run}

    # ── 交易 ──
    @abstractmethod
    def submit(self, orders: List[Order]) -> List[Fill]:
        raise NotImplementedError

    def cancel(self, order_ref: str) -> Fill:
        raise NotReadyError("%s 不支持撤单" % self.name)

    def positions(self) -> List[Position]:
        return []

    def account(self) -> Account:
        return Account(gateway=self.name)

    def close(self) -> None:
        pass


class FakeBrokerAdapter(BrokerAdapter):
    """测试/演练用：内存撮合，按下单价直接成交，**绝不下真单**。

    存在的意义：让 `mode="live"` 的整条链路（通道 → 适配器 → 回执）能在
    没有券商环境时被完整测试（dry_run=True 时默认用它）。
    """

    name = "fake"

    def __init__(self, dry_run: bool = True, cash: float = 100000.0, **kw):
        super().__init__(dry_run=dry_run, **kw)
        self.cash = float(cash)
        self._pos: Dict[str, Position] = {}
        self._seq = 0
        self.fills: List[Fill] = []

    def ready(self) -> bool:
        return True

    def submit(self, orders: List[Order]) -> List[Fill]:
        out: List[Fill] = []
        for o in orders:
            now = time.time()
            err = o.validate()
            if err:
                out.append(Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                                error=err, reason=o.reason, ts=now, dry_run=True))
                continue
            px = float(o.price or 0.0)
            if px <= 0:
                out.append(Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                                error="fake 适配器需要限价", reason=o.reason, ts=now,
                                dry_run=True))
                continue
            self._seq += 1
            ref = "FAKE%06d" % self._seq
            amount = round(px * o.qty, 2)
            if o.side == "buy":
                if amount > self.cash + 1e-6:
                    out.append(Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                                    error="资金不足：需 %.2f，可用 %.2f" % (amount, self.cash),
                                    reason=o.reason, ts=now, dry_run=True))
                    continue
                self.cash = round(self.cash - amount, 2)
                p = self._pos.get(o.code)
                if p is None:
                    p = Position(code=o.code, qty=0, available=0, avg_cost=0.0)
                    self._pos[o.code] = p
                p.avg_cost = round((p.avg_cost * p.qty + amount) / (p.qty + o.qty), 4)
                p.qty += o.qty
            else:
                p = self._pos.get(o.code)
                if p is None or p.qty < o.qty:
                    out.append(Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                                    error="持仓不足", reason=o.reason, ts=now, dry_run=True))
                    continue
                self.cash = round(self.cash + amount, 2)
                p.qty -= o.qty
                p.available = max(0, p.available - o.qty)
                if p.qty <= 0:
                    self._pos.pop(o.code, None)
            f = Fill(code=o.code, side=o.side, qty=o.qty, price=px, amount=amount,
                     status="filled", order_ref=ref, reason=o.reason, ts=now, dry_run=True)
            self.fills.append(f)
            out.append(f)
        return out

    def positions(self) -> List[Position]:
        return list(self._pos.values())

    def account(self) -> Account:
        mv = sum((p.last or p.avg_cost) * p.qty for p in self._pos.values())
        return Account(cash=self.cash, market_value=mv, total=round(self.cash + mv, 2),
                       ts=time.time(), gateway=self.name)


class QmtAdapter(BrokerAdapter):
    """迅投 QMT 适配器。

    **依赖惰性导入**：只有真正 `submit` 时才 import `xtquant`，未安装 → `ready()=False`
    （`LiveTradeChannel` 因此拒单，不会静默变成"假装成交"）。
    真实启用需要的环境变量：`TRADE_LIVE=1`、`TRADE_BROKER=qmt`，
    以及本机 QMT 客户端已登录、`QMT_PATH` 指向 userdata_mini 目录。
    """

    name = "qmt"

    def __init__(self, dry_run: bool = True, path: Optional[str] = None, **kw):
        super().__init__(dry_run=dry_run, **kw)
        self.path = path or os.environ.get("QMT_PATH") or ""
        self._trader = None

    # ── 依赖探测 ──
    @staticmethod
    def _xtquant():
        try:
            from xtquant import xtconstant  # noqa: F401
            from xtquant.xttrader import XtQuantTrader  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def ready(self) -> bool:
        """2026-12-16：接入 QMT 通道单一事实源。

        直连（xttrader）不可用时**不算未就绪** —— 文件桥是本机实际可用的执行通道，
        下单会走 orders.json 由 QMT 内置策略 passorder。
        旧的判定只看 import 与配置，直连明明不可用也报 ready=True，
        真正下单时才炸「xttrader 服务连不上」——判断点与失败点错位。
        """
        if self.dry_run:
            return False
        if os.environ.get("TRADE_LIVE") != "1":
            return False
        if os.environ.get("TRADE_BROKER", "qmt").lower() != "qmt":
            return False
        try:
            from core.broker_api.qmt_channels import qmt_channels
            _c = qmt_channels()
            if _c.get("bridge_ok") or _c.get("trade_ok"):
                return True
        except Exception:  # noqa: BLE001
            pass
        # 直连兜底：路径对 + SDK 在，才认为直连可试（真连失败仍会在 _ensure 里炸）
        if not self.path or not os.path.isdir(self.path):
            return False
        return self._xtquant()

    # ── 交易 ──
    def _ensure(self):
        if self._trader is not None:
            return self._trader
        if not self.ready():
            raise NotReadyError(
                "QMT 未就绪：需 TRADE_LIVE=1 + TRADE_BROKER=qmt + （本机 QMT 客户端登录 或 "
                "文件桥可用）+ QMT_PATH 指向 userdata_mini，且已安装 xtquant")
        from xtquant.xttrader import XtQuantTrader  # noqa: F401
        from xtquant.xttype import StockAccount

        account_id = os.environ.get("QMT_ACCOUNT", "")
        session = int(time.time()) % 100000000
        t = XtQuantTrader(self.path, session)
        t.start()
        t.connect()
        t.subscribe(StockAccount(account_id))
        self._trader = t
        return t

    def submit(self, orders: List[Order]) -> List[Fill]:
        t = self._ensure()
        from xtquant import xtconstant

        out: List[Fill] = []
        for o in orders:
            err = o.validate()
            if err:
                out.append(Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                                error=err, reason=o.reason, ts=time.time()))
                continue
            side = xtconstant.STOCK_BUY if o.side == "buy" else xtconstant.STOCK_SELL
            px_type = (xtconstant.FIX_PRICE if (o.order_type == "limit" and o.price > 0)
                       else xtconstant.LATEST_PRICE)
            # 2026-11-11：xtquant 只认 600000.SH；裸码/ETF/可转债统一规范化
            try:
                from core.trading.instrument import normalize, round_qty
                ins = normalize(o.code)
                if not ins.tradable:
                    out.append(Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                                    error="证券类型不可交易: %s (%s)" % (ins.xt, ins.kind),
                                    reason=o.reason, ts=time.time()))
                    continue
                xt_code = ins.xt
                vol = round_qty(o.code, o.qty, selling=(o.side == "sell"))
                if vol <= 0:
                    out.append(Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                                    error="数量不足最小单位 %d（%s）" % (ins.lot, ins.kind),
                                    reason=o.reason, ts=time.time()))
                    continue
            except ImportError:
                xt_code, vol = o.code, int(o.qty)
            try:
                oid = t.order_stock(_account_obj(), xt_code, side, vol, px_type,
                                    float(o.price or 0), "alpha-trading", str(o.reason or ""))
            except Exception as e:  # noqa: BLE001
                out.append(Fill(code=o.code, side=o.side, qty=o.qty, status="rejected",
                                error="报单异常: %s" % e, reason=o.reason, ts=time.time()))
                continue
            out.append(Fill(code=o.code, side=o.side, qty=o.qty, price=float(o.price or 0),
                            amount=round(float(o.price or 0) * o.qty, 2), status="pending",
                            order_ref=str(oid), reason=o.reason, ts=time.time()))
        return out

    def cancel(self, order_ref: str) -> Fill:
        t = self._ensure()
        try:
            r = t.cancel_order_stock(_account_obj(), int(order_ref))
        except Exception as e:  # noqa: BLE001
            raise NotReadyError("QMT 撤单失败: %s" % e)
        return Fill(code="", side="cancel", qty=0,
                    status="cancelled" if r == 0 else "rejected",
                    order_ref=str(order_ref), error="" if r == 0 else "ret=%s" % r,
                    ts=time.time())

    def positions(self) -> List[Position]:
        """QMT 持仓（2026-11-19 补缺口）：xtquant 返回 QMT 格式，统一转内部 secid。

        此前 QmtAdapter 未覆写，继承基类空实现 → LiveTradeChannel 查持仓恒为空。
        不依赖真实 QMT：未就绪时抛 NotReadyError，绝不静默返回空假装无持仓。
        """
        t = self._ensure()
        from xtquant.xttype import StockAccount
        account_id = os.environ.get("QMT_ACCOUNT", "")
        ps = t.query_stock_positions(StockAccount(account_id)) or []
        try:
            from core.trading.instrument import to_secid
        except ImportError:  # noqa: BLE001
            def to_secid(code):
                c = str(code or "")
                return (c.split(".", 1)[1].lower() + c.split(".", 1)[0]) if "." in c else c
        out = []
        for p in ps:
            xt = str(getattr(p, "stock_code", "") or "")
            code = to_secid(xt)
            out.append(Position(
                code=code, qty=int(getattr(p, "volume", 0) or 0),
                available=int(getattr(p, "can_use_volume", getattr(p, "volume", 0)) or 0),
                avg_cost=float(getattr(p, "open_price", 0.0) or 0.0),
                market_value=float(getattr(p, "market_value", 0.0) or 0.0),
                pnl_pct=float(getattr(p, "profit_rate", 0.0) or 0.0),
            ))
        return out

    def account(self) -> Account:
        """QMT 资金（2026-11-19 补缺口）：总权益/现金/市值，未就绪抛 NotReadyError。"""
        t = self._ensure()
        from xtquant.xttype import StockAccount
        account_id = os.environ.get("QMT_ACCOUNT", "")
        a = t.query_stock_asset(StockAccount(account_id))
        mv = float(getattr(a, "market_value", 0.0) or 0.0)
        cash = float(getattr(a, "cash", 0.0) or 0.0)
        frozen = float(getattr(a, "frozen_cash", 0.0) or 0.0)
        return Account(
            cash=cash, frozen=frozen, market_value=mv,
            total=float(getattr(a, "total_asset", 0.0) or (cash + frozen + mv)),
            gateway=self.name,
        )

    def close(self) -> None:
        if self._trader is not None:
            try:
                self._trader.stop()
            except Exception:  # noqa: BLE001
                pass
            self._trader = None


def _account_obj():
    """QMT 账户对象（按需构造，避免无 xtquant 时 import 失败）。"""
    import os as _os

    from xtquant.xttype import StockAccount

    return StockAccount(_os.environ.get("QMT_ACCOUNT", ""))


def build_broker(name: str = "auto", dry_run: bool = True, **kw) -> BrokerAdapter:
    """按名字构造适配器。`dry_run=True` 一律返回 FakeBrokerAdapter（不下真单）。"""
    if dry_run:
        return FakeBrokerAdapter(dry_run=True, **kw)
    n = (name or "auto").lower()
    if n in ("fake", "test"):
        return FakeBrokerAdapter(dry_run=True, **kw)
    if n in ("auto", "qmt", "xtquant"):
        return QmtAdapter(dry_run=False, **kw)
    raise NotReadyError("未知券商适配器: %s（可用：auto/qmt/fake）" % name)
