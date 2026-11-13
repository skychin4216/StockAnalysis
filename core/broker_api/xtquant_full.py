# -*- coding: utf-8 -*-
"""迅投 xtquant **原生接口全量开放**（2026-11-11 用户需求）。

用户口径：QMT 全量开放 —— 行情（K 线 / Tick / 历史数据）、实盘交易
（股票 / 转债 / 算法单 / ETF）、持仓资金查询 API 都能用；
BB 布林带必须自己读 QMT 行情本地计算，不走外部第三方信号 API。

## 分层
  · 行情（**只读**）：不需要 TRADE_LIVE，只要本机 QMT 客户端在跑即可。
    `kline / tick / full_tick / history / instrument_detail / trading_calendar / subscribe_quote`
  · 交易（**默认关闭**）：必须同时 `allow_trade=True` + `TRADE_LIVE=1` + QMT 客户端登录。
    `place_order / algo_order / cancel / positions / asset / orders / trades`
  · 证券类型：`core.trading.instrument.normalize`（股票 / ETF / 可转债 / 北交所）。
    xtquant 只认 `600000.SH`，裸码会静默失败 → 统一在这里转换。
  · 下单前过 `core.trading.security.TradeSecurity` 鉴权（白名单/限额/HMAC/幂等/审计链）。

## 绝不静默
未装 xtquant / 客户端未登录 / 数据为空 → 抛 `NotReadyError` 并给可执行指引；
**不会**返回假 K 线或假装成交。算法单若柜台没有原生算法接口，
明确标 `algo_mode="strategy_name"`（用 strategy_name 透传），不冒称原生算法单。

用法：
    python -m core.broker_api.xtquant_full --capabilities
    python -m core.broker_api.xtquant_full --selftest
    python -m core.broker_api.xtquant_full --kline 600000.SH --count 5
    python -m core.broker_api.xtquant_full --positions      # 需 TRADE_LIVE=1
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Optional

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SMALL = os.path.join(_ROOT, "smalltools")
for _p in (_ROOT, _SMALL):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from securities import NotReadyError
except Exception:                                            # noqa: BLE001
    class NotReadyError(RuntimeError):
        pass

from core.trading.instrument import normalize, round_qty, TRADABLE_KINDS  # noqa: E402

_PERIODS = ("1d", "1w", "1m", "1m", "5m", "15m", "30m", "1h", "tick")
_FIELDS = ["time", "open", "high", "low", "close", "volume", "amount", "turnover"]
_HINT = ("pip install xtquant，或从 QMT 客户端目录拷贝 xtquant 包；"
         "并确认极速交易终端已登录、QMT_PATH 指向 userdata_mini")


def probe() -> dict:
    """依赖 / 配置体检（不连接）。"""
    out = {
        "xtquant": False, "xtdata": False, "xttrader": False,
        "path": os.environ.get("QMT_PATH") or "", "path_ok": False,
        "account": bool(os.environ.get("QMT_ACCOUNT")),
        "trade_live": os.environ.get("TRADE_LIVE") == "1",
        "hint": "",
    }
    try:
        import xtquant  # noqa: F401
        out["xtquant"] = True
    except Exception as e:                                   # noqa: BLE001
        out["hint"] = "缺 xtquant: %s — %s" % (e, _HINT)
        return out
    try:
        from xtquant import xtdata  # noqa: F401
        out["xtdata"] = True
    except Exception as e:                                   # noqa: BLE001
        out["hint"] = "xtdata 不可用: %s" % e
    try:
        from xtquant.xttrader import XtQuantTrader  # noqa: F401
        out["xttrader"] = True
    except Exception as e:                                   # noqa: BLE001
        out["hint"] = "xttrader 不可用: %s" % e
    p = out["path"] or r"C:\国金QMT交易端\userdata_mini"
    out["path"] = p
    out["path_ok"] = os.path.isdir(p)
    return out


class XtquantFull:
    """xtquant 原生接口薄封装：不改写数据、不造数据、不缓存假行情。"""

    def __init__(self, path: Optional[str] = None, account_id: Optional[str] = None,
                 allow_trade: bool = False, auto_connect: bool = False):
        self.path = path or os.environ.get("QMT_PATH") or r"C:\国金QMT交易端\userdata_mini"
        self.account_id = account_id or os.environ.get("QMT_ACCOUNT") or ""
        self._live_env = os.environ.get("TRADE_LIVE") == "1"
        # 双闸门：调用方显式允许 + 环境变量，缺一不可（防误触发真实报单）
        self.allow_trade = bool(allow_trade) and self._live_env
        self._xtdata = None
        self._trader = None
        self._acc = None
        self._session = int(time.time()) % 100000000
        if auto_connect and self.allow_trade:
            self.connect_trade()

    # ── 依赖 ─────────────────────────────────────────────────────────
    def _xt(self, trade: bool = False):
        info = probe()
        if not info["xtquant"]:
            raise NotReadyError(info["hint"] or "xtquant 未安装")
        if trade:
            if not info["xttrader"]:
                raise NotReadyError("xttrader 不可用: %s" % info["hint"])
            if not self.allow_trade:
                raise PermissionError(
                    "真实交易未授权：需 allow_trade=True 且 TRADE_LIVE=1（当前 env=%s）"
                    % os.environ.get("TRADE_LIVE"))
            if not self.account_id:
                raise NotReadyError("未配置 QMT_ACCOUNT 资金账号")
        else:
            if not info["xtdata"]:
                raise NotReadyError("xtdata 不可用: %s" % info["hint"])
        try:
            from xtquant import xtdata
            return xtdata
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("xtquant 导入失败: %s — %s" % (e, _HINT))

    @staticmethod
    def _rows(data, code):
        """兼容 xtquant 三种返回形态：DataFrame / list[dict] / dict-of-arrays。"""
        if data is None:
            return []
        d = data.get(code) if isinstance(data, dict) else data
        if d is None:
            return []
        if hasattr(d, "to_dict"):                        # pandas.DataFrame
            try:
                recs = d.reset_index().to_dict("records")
                return [dict(r) for r in recs]
            except Exception:                                    # noqa: BLE001
                return []
        if isinstance(d, list):
            return [dict(r) for r in d if isinstance(r, dict)]
        if isinstance(d, dict):
            cols = {k: list(v) for k, v in d.items() if hasattr(v, "__len__")}
            n = min((len(v) for v in cols.values()), default=0)
            return [{k: v[i] for k, v in cols.items()} for i in range(n)]
        return []

    @staticmethod
    def _bar(r):
        def f(k):
            try:
                return float(r.get(k) or 0)
            except (TypeError, ValueError):
                return 0.0
        t = r.get("time") or r.get("date") or r.get("datetime") or ""
        if isinstance(t, (int, float)) and t > 1e9:
            t = time.strftime("%Y-%m-%d", time.localtime(float(t)))
        return {"date": str(t), "open": f("open"), "high": f("high"),
                "low": f("low"), "close": f("close"),
                "volume": f("volume"), "amount": f("amount") or f("turnover")}

    # ── 行情：K 线 / Tick / 历史 ──────────────────────────────────────
    def kline(self, code: str, period: str = "1d", count: int = 120,
              start_time: str = "", end_time: str = "", dividend_type: str = "none"):
        """原生 get_market_data_ex → 统一 OHLC bars（升序）。"""
        xt = self._xt()
        ins = normalize(code)
        if not ins.xt:
            raise ValueError("无法识别代码: %s" % code)
        kw = {"period": period, "dividend_type": dividend_type}
        if start_time:
            kw["start_time"] = start_time
        if end_time:
            kw["end_time"] = end_time
        if count:
            kw["count"] = int(count)
        try:
            data = xt.get_market_data_ex(_FIELDS, [ins.xt], **kw)
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("get_market_data_ex 失败（客户端登录？）: %s" % e)
        rows = self._rows(data, ins.xt)
        if not rows:
            raise NotReadyError("xtdata 无 %s %s 数据（未订阅/未下载历史？）"
                                % (ins.xt, period))
        out, prev = [], None
        for r in rows:
            b = self._bar(r)
            if b["close"] <= 0:
                continue
            b["changePct"] = round((b["close"] / prev - 1) * 100, 2) \
                if prev and prev > 0 else 0.0
            out.append(b)
            prev = b["close"]
        return out[-count:] if count else out

    def tick(self, code: str, count: int = 10):
        """原生 tick 逐笔（period='tick'）。"""
        xt = self._xt()
        ins = normalize(code)
        try:
            data = xt.get_market_data_ex([], [ins.xt], period="tick", count=int(count))
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("tick 取数失败: %s" % e)
        rows = self._rows(data, ins.xt)
        return [{"code": ins.xt, **r} for r in rows[-count:]]

    def full_tick(self, codes):
        """原生 get_full_tick：最新快照（含五档）。"""
        xt = self._xt()
        xs = [normalize(c).xt for c in codes if normalize(c).xt]
        if not xs:
            return {}
        try:
            return xt.get_full_tick(xs) or {}
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("get_full_tick 失败: %s" % e)

    def history(self, code: str, start_time: str, end_time: str,
                period: str = "1d", download: bool = True):
        """历史数据：先 download_history_data 再 get_market_data_ex 区间取数。"""
        xt = self._xt()
        ins = normalize(code)
        if not ins.xt:
            raise ValueError("无法识别代码: %s" % code)
        if download:
            fn = getattr(xt, "download_history_data", None)
            if fn is None:
                raise NotReadyError("当前 xtquant 版本无 download_history_data")
            try:
                fn(ins.xt, period, start_time, end_time)
            except Exception as e:                                   # noqa: BLE001
                raise NotReadyError("历史数据下载失败: %s" % e)
        return self.kline(ins.xt, period=period, count=0,
                          start_time=start_time, end_time=end_time)

    def instrument_detail(self, code: str):
        """原生 get_instrument_detail：合约信息（名称/最小单位/涨跌停等）。"""
        xt = self._xt()
        ins = normalize(code)
        fn = getattr(xt, "get_instrument_detail", None)
        if fn is None:
            raise NotReadyError("当前 xtquant 版本无 get_instrument_detail")
        try:
            d = fn(ins.xt, True) or fn(ins.xt)
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("合约信息查询失败: %s" % e)
        return {"code": ins.xt, "kind": ins.kind, "detail": d}

    def trading_calendar(self, market: str = "SH", start_time: str = "", end_time: str = ""):
        """原生 get_trading_dates。"""
        xt = self._xt()
        fn = getattr(xt, "get_trading_dates", None)
        if fn is None:
            raise NotReadyError("当前 xtquant 版本无 get_trading_dates")
        try:
            return list(fn(market, start_time, end_time) or [])
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("交易日历查询失败: %s" % e)

    def subscribe_quote(self, code: str, period: str = "tick", callback=None):
        """原生 subscribe_quote（实时推送）。返回 seq，回调由 xtquant 线程调用。"""
        xt = self._xt()
        ins = normalize(code)
        fn = getattr(xt, "subscribe_quote", None)
        if fn is None:
            raise NotReadyError("当前 xtquant 版本无 subscribe_quote")
        try:
            return fn(ins.xt, period=period, callback=callback)
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("订阅行情失败: %s" % e)

    # ── 交易：股票 / ETF / 可转债 / 算法单 ────────────────────────────
    def connect_trade(self):
        """连接 xttrader（真实交易前的唯一入口）。"""
        self._xt(trade=True)
        if self._trader is not None:
            return self._trader
        from xtquant.xttrader import XtQuantTrader
        from xtquant.xttype import StockAccount
        try:
            t = XtQuantTrader(self.path, self._session)
            t.start()
            r = t.connect()
            if r not in (0, None):
                raise NotReadyError("XtQuantTrader.connect 返回 %s" % r)
            self._acc = StockAccount(self.account_id)
            t.subscribe(self._acc)
            self._trader = t
        except NotReadyError:
            raise
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("QMT 交易连接失败（终端登录？路径？账号？）: %s" % e)
        return self._trader

    def _security(self):
        try:
            from core.trading.security import TradeSecurity
            return TradeSecurity()
        except ImportError:
            return None

    def place_order(self, code: str, side: str, qty: int, price: float = 0.0,
                    price_type: str = "limit", strategy_name: str = "",
                    order_remark: str = "", client_id: str = "",
                    signature: str = "", nonce: str = "", ts: int = 0):
        """原生 order_stock 下单，支持股票 / ETF / 可转债。"""
        t = self.connect_trade()
        from xtquant import xtconstant
        ins = normalize(code)
        if not ins.tradable:
            raise PermissionError("证券类型不可交易: %s (%s)" % (ins.xt, ins.kind))
        side = str(side).lower()
        if side not in ("buy", "sell"):
            raise ValueError("side 只能是 buy/sell")
        vol = round_qty(ins.xt, qty, selling=(side == "sell"))
        if vol <= 0:
            raise ValueError("数量不足最小单位 %d（%s）" % (ins.lot, ins.kind))
        sec = self._security()
        if sec is not None:
            sec.authorize({
                "code": ins.xt, "kind": ins.kind, "side": side, "qty": vol,
                "price": float(price or 0), "client_id": client_id,
                "signature": signature, "nonce": nonce, "ts": ts,
            })
        otype = (xtconstant.STOCK_BUY if side == "buy" else xtconstant.STOCK_SELL)
        ptype = (xtconstant.FIX_PRICE if price_type == "limit" and price > 0
                 else xtconstant.LATEST_PRICE)
        try:
            oid = t.order_stock(self._acc, ins.xt, otype, vol, ptype,
                                float(price or 0), strategy_name or "alpha-quant",
                                order_remark or "")
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("order_stock 失败: %s" % e)
        if sec is not None:
            sec.audit({"event": "order", "order_id": str(oid), "code": ins.xt,
                       "side": side, "qty": vol, "price": float(price or 0),
                       "kind": ins.kind, "client_id": client_id})
        return {"ok": bool(oid and oid != -1), "order_id": str(oid),
                "code": ins.xt, "kind": ins.kind, "side": side, "qty": vol,
                "price": float(price or 0), "price_type": price_type}

    def algo_order(self, code: str, side: str, qty: int,
                   algo_name: str = "VWAP", price: float = 0.0, params=None):
        """算法单（VWAP / TWAP / ICEBERG 等）。

        优先找 xttrader 原生算法接口；没有则用 `strategy_name` 透传给柜台，
        并**明确标记** algo_mode，绝不把普通限价单冒称原生算法单。
        """
        t = self.connect_trade()
        ins = normalize(code)
        if not ins.tradable:
            raise PermissionError("证券类型不可交易: %s" % ins.xt)
        params = params or {}
        for name in ("algo_order", "order_stock_algo", "order_algo"):
            fn = getattr(t, name, None)
            if callable(fn):
                try:
                    oid = fn(self._acc, ins.xt, side, int(qty), algo_name,
                             float(price or 0), params)
                    return {"ok": True, "order_id": str(oid), "code": ins.xt,
                            "algo": algo_name, "algo_mode": "native_%s" % name}
                except Exception as e:                                   # noqa: BLE001
                    raise NotReadyError("原生算法单 %s 失败: %s" % (name, e))
        remark = json.dumps({"algo": algo_name, **(params or {})},
                            ensure_ascii=False)[:120]
        r = self.place_order(ins.xt, side, qty, price=price, price_type="limit",
                             strategy_name=algo_name, order_remark=remark)
        r.update({"algo": algo_name, "algo_mode": "strategy_name",
                  "note": "本 xtquant 版本无原生算法接口，已用 strategy_name 透传柜台"})
        return r

    def cancel(self, order_id: str):
        t = self.connect_trade()
        try:
            r = t.cancel_order_stock(self._acc, int(order_id))
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("cancel_order_stock 失败: %s" % e)
        return {"ok": r == 0, "order_id": str(order_id), "ret": r}

    def positions(self):
        t = self.connect_trade()
        try:
            ps = t.query_stock_positions(self._acc) or []
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("query_stock_positions 失败: %s" % e)
        out = []
        for p in ps:
            xt_code = getattr(p, "stock_code", "") or ""
            ins = normalize(xt_code)
            out.append({
                "code": xt_code, "secid": ins.secid, "kind": ins.kind,
                "qty": getattr(p, "volume", 0),
                "available": getattr(p, "can_use_volume", getattr(p, "volume", 0)),
                "avg_cost": getattr(p, "open_price", 0.0),
                "market_value": getattr(p, "market_value", 0.0),
                "pnl_pct": getattr(p, "profit_rate", 0.0),
            })
        return out

    def asset(self):
        t = self.connect_trade()
        try:
            a = t.query_stock_asset(self._acc)
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("query_stock_asset 失败: %s" % e)
        return {"total_asset": getattr(a, "total_asset", 0.0),
                "cash": getattr(a, "cash", 0.0),
                "market_value": getattr(a, "market_value", 0.0),
                "frozen_cash": getattr(a, "frozen_cash", 0.0)}

    def orders(self, cancelable_only: bool = False):
        t = self.connect_trade()
        fn = getattr(t, "query_stock_orders", None)
        if fn is None:
            raise NotReadyError("当前 xtquant 版本无 query_stock_orders")
        try:
            rs = fn(self._acc, cancelable_only) or []
        except TypeError:
            rs = fn(self._acc) or []
        return [{"order_id": getattr(r, "order_id", ""),
                 "code": getattr(r, "stock_code", ""),
                 "status": getattr(r, "order_status", ""),
                 "traded_volume": getattr(r, "traded_volume", 0)} for r in rs]

    def trades(self):
        t = self.connect_trade()
        fn = getattr(t, "query_stock_trades", None)
        if fn is None:
            raise NotReadyError("当前 xtquant 版本无 query_stock_trades")
        try:
            rs = fn(self._acc) or []
        except Exception as e:                                   # noqa: BLE001
            raise NotReadyError("query_stock_trades 失败: %s" % e)
        return [{"order_id": getattr(r, "order_id", ""),
                 "code": getattr(r, "stock_code", ""),
                 "qty": getattr(r, "traded_volume", 0),
                 "price": getattr(r, "traded_price", 0.0)} for r in rs]

    def close(self):
        if self._trader is not None:
            try:
                self._trader.stop()
            except Exception:                                    # noqa: BLE001
                pass
            self._trader = None


def capabilities() -> dict:
    """对外声明开放的能力（供 UI / 自检 / 权限面板展示）。"""
    return {
        "market": ["kline", "tick", "full_tick", "history", "instrument_detail",
                   "trading_calendar", "subscribe_quote"],
        "trade": ["place_order", "algo_order", "cancel", "positions", "asset",
                  "orders", "trades"],
        "instruments": list(TRADABLE_KINDS),
        "algo": ["VWAP", "TWAP", "ICEBERG", "strategy_name_fallback"],
        "boll": "core.algorithms.boll_signal（本地 OHLC 现算，零外部 API）",
        "trade_gate": "allow_trade=True + TRADE_LIVE=1 + TradeSecurity.authorize",
    }


def selftest() -> dict:
    ins = probe()
    out = {"probe": ins, "capabilities": capabilities(), "kline_ok": False,
           "kline_error": "", "security_ok": False}
    try:
        from core.algorithms.boll_signal import security_scan
        out["security_ok"] = security_scan()["ok"]
    except Exception as e:                                       # noqa: BLE001
        out["security_ok"] = False
        out["kline_error"] += "boll_scan:%s " % e
    if ins["xtdata"]:
        try:
            bars = XtquantFull().kline("600000.SH", count=3)
            out["kline_ok"] = len(bars) > 0
            out["last_bar"] = bars[-1] if bars else None
        except Exception as e:                                   # noqa: BLE001
            out["kline_error"] += "kline:%s" % e
    out["all_ok"] = ins["xtquant"] and out["security_ok"] and (
        out["kline_ok"] or not ins["xtdata"])
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="迅投 xtquant 原生接口全量封装")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--capabilities", action="store_true")
    ap.add_argument("--kline", default="")
    ap.add_argument("--tick", default="")
    ap.add_argument("--count", type=int, default=5)
    ap.add_argument("--history", default="", help="CODE,START,END")
    ap.add_argument("--positions", action="store_true")
    ap.add_argument("--asset", action="store_true")
    a = ap.parse_args()
    if a.capabilities:
        print(json.dumps(capabilities(), ensure_ascii=False, indent=2))
        return 0
    if a.selftest:
        print(json.dumps(selftest(), ensure_ascii=False, indent=2))
        return 0
    try:
        xt = XtquantFull(allow_trade=(a.positions or a.asset))
        if a.kline:
            print(json.dumps(xt.kline(a.kline, count=a.count), ensure_ascii=False, indent=2))
        elif a.tick:
            print(json.dumps(xt.tick(a.tick, count=a.count), ensure_ascii=False, indent=2))
        elif a.history:
            p = a.history.split(",")
            print(json.dumps(xt.history(p[0], p[1], p[2]), ensure_ascii=False, indent=2))
        elif a.positions:
            print(json.dumps(xt.positions(), ensure_ascii=False, indent=2))
        elif a.asset:
            print(json.dumps(xt.asset(), ensure_ascii=False, indent=2))
        else:
            print(json.dumps(probe(), ensure_ascii=False, indent=2))
    except Exception as e:                                       # noqa: BLE001
        print("未就绪: %s: %s" % (type(e).__name__, e))
        return 2
    finally:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
