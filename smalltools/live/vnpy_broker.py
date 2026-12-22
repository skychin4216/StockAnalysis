# -*- coding: utf-8 -*-
"""vnpy 实盘/模拟交易通道（VnpyTrader）——出处：vnpy 4.4.0

**出处（命名沿用 vnpy 与本仓库已删的 ui/vnpy_integration.py）**
- 引擎：`vnpy/trader/engine.py :: MainEngine` + `vnpy/event/engine.py :: EventEngine`
  （事件循环 + 插件式 gateway，行情/委托/成交/持仓/账户全靠事件推）
- 网关：`vnpy/gateway/ctp.py :: CtpGateway`（CTP 期货柜台，官方内置）
  股票柜台需额外插件（`vnpy_xtp` / `vnpy_tora` / `vnpy_sec`，本项目未安装）
- 接口：原 `ui/vnpy_integration.py :: VnpyTrader`
  （`connect / send_order / get_positions / get_account_balance / start_gui / close` 同名保留，
   另加 `cancel_order / snapshot / subscribe` 供「📡 实盘监控」页三表使用）
- 对象/常量：`vnpy/trader/object.py`（OrderData/TradeData/PositionData/AccountData/TickData）
  、`vnpy/trader/constant.py`（Direction/Offset/OrderType/Exchange）

**设计约束（与 GUI 的关系）**
- **懒加载 vnpy**：没装 vnpy 或没账户时，本模块只会在 `available()` 返回 False，
  绝不阻塞 exe 启动（原 vnpy_integration 的教训：顶层 import 会把 vnpy/qlib 整包塞进 exe）。
- 事件回调只更新内存快照（带锁），GUI 用 `snapshot()` 拉取，不跨线程碰控件。
- 未调用 `connect()` 时 `snapshot()` 返回 `status="未连接"` 的空表。

配置（`data/_vnpy_cfg.json`，可留空先用模拟）：
    {"gateway": "ctp",
     "setting": {"用户名": "", "密码": "", "经纪商代码": "9999",
                 "交易服务器": "tcp://180.168.146.187:10130",
                 "行情服务器": "tcp://180.168.146.187:10131",
                 "产品名称": "", "授权编码": "", "柜台环境": "实盘"}}

用法：
    from live.vnpy_broker import VnpyTrader
    t = VnpyTrader(log=print)
    t.connect()                    # 读 data/_vnpy_cfg.json
    t.snapshot()                   # {status, positions[], orders[], trades[], account}
    t.send_order("rb2510", "多", "开", 3500.0, 1)
    t.cancel_order(vt_orderid)
    t.close()
"""
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import threading
import time
from datetime import datetime

if HERE not in sys.path:
    sys.path.insert(0, HERE)

if getattr(sys, "frozen", False):
    try:
        from util import bootstrap as _bs_root
        _r = _bs_root.repo_root()
        DATA_DIR = os.path.join(_r, "data") if (_r and os.path.isdir(os.path.join(_r, "data"))) \
            else os.path.join(os.path.dirname(sys.executable), "data")
    except Exception:  # noqa: BLE001
        DATA_DIR = os.path.join(os.path.dirname(sys.executable), "data")
else:
    DATA_DIR = os.path.join(os.path.dirname(HERE), "data")
CFG_PATH = os.path.join(DATA_DIR, "_vnpy_cfg.json")

# 中文 → vnpy 常量（GUI 里用中文更直观，vnpy 内部要枚举）
_DIRECTION = {"多": "LONG", "空": "SHORT", "买": "LONG", "卖": "SHORT"}
_OFFSET = {"开": "OPEN", "平": "CLOSE", "平今": "CLOSETODAY", "平昨": "CLOSEYESTERDAY"}
_ORDERTYPE = {"限价": "LIMIT", "市价": "MARKET", "停止": "STOP"}


def available():
    """vnpy 是否可用（未装也不影响其它功能）。"""
    try:
        import vnpy  # noqa: F401
        from vnpy.trader.engine import MainEngine  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def load_cfg(path=None):
    path = path or CFG_PATH
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _exchange_of(symbol):
    """A 股按前缀猜交易所；期货交给 CTP 网关自己解析（这里只兜底）。"""
    from vnpy.trader.constant import Exchange
    s = str(symbol).lower()
    if s.startswith("sh6") or s.startswith("sh5") or s.startswith("sh000"):
        return Exchange.SSE
    if s.startswith("sz0") or s.startswith("sz3") or s.startswith("sz1"):
        return Exchange.SZSE
    if s.startswith("bj"):
        return Exchange.BSE
    return None


class VnpyTrader:
    """vnpy 主引擎封装（等同原 ui/vnpy_integration.py 的 VnpyTrader）。"""

    def __init__(self, log=None):
        self._log = log or (lambda s: None)
        self.status = "未初始化"
        self.event_engine = None
        self.main_engine = None
        self.gateway_name = ""
        self.connected = False
        self._lock = threading.RLock()
        self._positions = {}
        self._orders = {}
        self._trades = []
        self._account = {}
        self._ticks = {}
        self._started_at = None

    # ── 生命周期 ───────────────────────────────────────────────────────────
    def connect(self, cfg=None, wait=3.0):
        """创建 EventEngine/MainEngine → 添加 gateways → connect(setting)。

        wait：等多少秒收集首轮事件（CTP 登录是异步的），仅影响返回时的状态显示。
        """
        if not available():
            self.status = "vnpy 不可用（pip install vnpy vnpy_ctp）"
            self._log(self.status)
            return False
        cfg = cfg if cfg is not None else load_cfg()
        gateway = (cfg.get("gateway") or "ctp").lower()
        setting = cfg.get("setting") or {}

        from vnpy.event import EventEngine
        from vnpy.trader.engine import MainEngine
        from vnpy.trader.event import (EVENT_TICK, EVENT_ORDER, EVENT_TRADE,
                                       EVENT_POSITION, EVENT_ACCOUNT, EVENT_LOG)

        self.event_engine = EventEngine()
        self.main_engine = MainEngine(self.event_engine)
        self.event_engine.register(EVENT_ORDER, self._on_order)
        self.event_engine.register(EVENT_TRADE, self._on_trade)
        self.event_engine.register(EVENT_POSITION, self._on_position)
        self.event_engine.register(EVENT_ACCOUNT, self._on_account)
        self.event_engine.register(EVENT_TICK, self._on_tick)
        self.event_engine.register(EVENT_LOG, self._on_log)

        # 内置 gateway 注册表（vnpy 4.x：ctp 在 vnpy.gateway.ctp；也可用 vnpy_ctp 插件）
        if gateway == "ctp":
            try:
                from vnpy.gateway.ctp import CtpGateway
            except Exception:  # noqa: BLE001
                try:
                    from vnpy_ctp import CtpGateway   # 独立包 vnpy_ctp
                except Exception as e:  # noqa: BLE001
                    self.status = "CTP 网关加载失败：%s（pip install vnpy_ctp）" % e
                    self._log(self.status)
                    return False
            self.gateway_name = self.main_engine.add_gateway(CtpGateway)
        else:
            self.status = "不支持的 gateway：%s（当前只接 ctp）" % gateway
            self._log(self.status)
            return False

        self.status = "正在连接 %s …" % self.gateway_name
        self._log(self.status)
        self.main_engine.connect(setting, self.gateway_name)
        self._started_at = time.time()
        deadline = time.time() + max(wait, 0)
        while time.time() < deadline:
            time.sleep(0.2)
            if self._account or self._positions:
                break
        self.connected = bool(self._account)
        self.status = ("已连接（%s）" % self.gateway_name) if self.connected \
            else "已发起连接，尚未收到账户回报（检查账号/服务器/授权码）"
        self._log(self.status)
        return self.connected

    def close(self):
        try:
            if self.main_engine:
                self.main_engine.close()
        except Exception as e:  # noqa: BLE001
            self._log("关闭 MainEngine 失败: %s" % e)
        try:
            if self.event_engine:
                self.event_engine.stop()
        except Exception:  # noqa: BLE001
            pass
        self.connected = False
        self.status = "已断开"

    def start_gui(self):  # 兼容旧接口（vnpy 自带交易终端，本项目不用）
        raise NotImplementedError("本项目用「📡 实盘监控」页，不内嵌 vnpy MainWindow")

    # ── 交易接口 ───────────────────────────────────────────────────────────
    def subscribe(self, symbol, exchange=None):
        from vnpy.trader.object import SubscribeRequest
        if not self.main_engine:
            return None
        req = SubscribeRequest(symbol=str(symbol), exchange=exchange or _exchange_of(symbol))
        return self.main_engine.subscribe(req, self.gateway_name)

    def send_order(self, symbol, direction="多", offset="开", price=0.0, volume=1,
                   order_type="限价", exchange=None):
        """下单：direction 多/空，offset 开/平/平今/平昨，order_type 限价/市价。"""
        if not self.main_engine:
            return None
        from vnpy.trader.constant import Direction, Offset, OrderType
        from vnpy.trader.object import OrderRequest
        d = getattr(Direction, _DIRECTION.get(direction, "LONG"))
        o = getattr(Offset, _OFFSET.get(offset, "NONE"), None)
        t = getattr(OrderType, _ORDERTYPE.get(order_type, "LIMIT"))
        req = OrderRequest(symbol=str(symbol), exchange=exchange or _exchange_of(symbol),
                           direction=d, type=t, volume=float(volume), price=float(price),
                           offset=o)
        vt_orderids = self.main_engine.send_order(req, self.gateway_name)
        self._log("已报单 %s %s/%s %.2f×%.0f → %s"
                  % (symbol, direction, offset, float(price), float(volume), vt_orderids))
        return vt_orderids

    def cancel_order(self, vt_orderid):
        if not self.main_engine:
            return False
        from vnpy.trader.object import CancelRequest
        order = self._orders.get(vt_orderid)
        if not order:
            self._log("找不到委托 %s" % vt_orderid)
            return False
        req = CancelRequest(orderid=order["orderid"], symbol=order["symbol"],
                            exchange=None, orderid_=order["orderid"])
        self.main_engine.cancel_order(req, self.gateway_name)
        return True

    # ── 快照（GUI 只读）────────────────────────────────────────────────────
    def snapshot(self):
        with self._lock:
            return {
                "status": self.status,
                "connected": self.connected,
                "gateway": self.gateway_name,
                "updated_at": datetime.now().strftime("%H:%M:%S"),
                "positions": sorted(self._positions.values(),
                                    key=lambda x: (x.get("symbol") or "")),
                "orders": sorted(self._orders.values(),
                                 key=lambda x: x.get("time") or "", reverse=True)[:200],
                "trades": sorted(self._trades,
                                 key=lambda x: x.get("time") or "", reverse=True)[:200],
                "account": dict(self._account),
            }

    def get_positions(self):
        """对齐旧接口：返回 [{symbol, direction, volume, price, pnl}]。"""
        return self.snapshot()["positions"]

    def get_account_balance(self):
        """对齐旧接口：{balance, available, margin, pnl}。"""
        acc = self.snapshot()["account"]
        return {"balance": acc.get("balance"), "available": acc.get("available"),
                "margin": acc.get("margin"), "pnl": acc.get("pnl")} if acc else None

    # ── 事件回调（EventEngine 线程）────────────────────────────────────────
    def _on_log(self, event):
        try:
            msg = event.data.msg
            if msg:
                self._log("[vnpy] %s" % msg)
        except Exception:  # noqa: BLE001
            pass

    def _on_order(self, event):
        o = event.data
        with self._lock:
            self._orders[o.vt_orderid] = {
                "vt_orderid": o.vt_orderid, "orderid": o.orderid,
                "symbol": o.symbol, "direction": str(o.direction.value),
                "offset": str(getattr(o.offset, "value", "")),
                "type": str(o.type.value), "price": float(o.price or 0),
                "volume": float(o.volume or 0), "traded": float(o.traded or 0),
                "status": str(o.status.value),
                "time": o.datetime.strftime("%m-%d %H:%M:%S") if o.datetime else "",
                "reference": getattr(o, "reference", ""),
            }

    def _on_trade(self, event):
        t = event.data
        with self._lock:
            self._trades.append({
                "tradeid": t.tradeid, "symbol": t.symbol,
                "direction": str(t.direction.value),
                "offset": str(getattr(t.offset, "value", "")),
                "price": float(t.price or 0), "volume": float(t.volume or 0),
                "time": t.datetime.strftime("%m-%d %H:%M:%S") if t.datetime else "",
            })
            self._trades = self._trades[-500:]

    def _on_position(self, event):
        p = event.data
        key = "%s.%s" % (p.symbol, getattr(p.direction, "value", ""))
        with self._lock:
            self._positions[key] = {
                "symbol": p.symbol, "direction": str(getattr(p.direction, "value", "")),
                "volume": float(p.volume or 0), "frozen": float(getattr(p, "frozen", 0) or 0),
                "price": float(p.price or 0), "pnl": float(getattr(p, "pnl", 0) or 0),
                "yd_volume": float(getattr(p, "yd_volume", 0) or 0),
            }

    def _on_account(self, event):
        a = event.data
        with self._lock:
            self._account = {
                "accountid": getattr(a, "accountid", ""),
                "balance": float(a.balance or 0), "available": float(a.available or 0),
                "margin": float(getattr(a, "margin", 0) or 0),
                "pnl": float(getattr(a, "pnl", 0) or 0),
                "frozen": float(getattr(a, "frozen", 0) or 0),
            }
            self.connected = True

    def _on_tick(self, event):
        t = event.data
        with self._lock:
            self._ticks[t.vt_symbol] = {
                "vt_symbol": t.vt_symbol,
                "last": float(t.last_price or 0),
                "bid": float(getattr(t, "bid_price_1", 0) or 0),
                "ask": float(getattr(t, "ask_price_1", 0) or 0),
                "time": t.datetime.strftime("%H:%M:%S") if t.datetime else "",
            }


if __name__ == "__main__":
    print("vnpy 可用:", available())
    t = VnpyTrader(log=print)
    print("配置:", CFG_PATH, "存在" if os.path.exists(CFG_PATH) else "缺失")
    print("未连接快照:", {k: v for k, v in t.snapshot().items()
                          if k in ("status", "connected", "gateway")})
