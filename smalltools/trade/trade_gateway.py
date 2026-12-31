# -*- coding: utf-8 -*-
"""统一交易网关（exe 实时交易接口，2026-09-20 骨架 + 模拟盘实现）。

## 设计目标

给 exe / 守护 / APK 一个**统一的交易接口**，底层券商可换（QMT / PTrade / 模拟），
上层（选股 → 下单）代码不用改。对齐用户选择："10 万起、口碑较好的券商" → 首选 **QMT（迅投）**。

    ┌──────────────┐   统一订单模型     ┌─────────────┐
    │ exe / 守护    │ ───────────────→  │ TradeGateway │──→ QmtGateway    (实盘, 需开户)
    │ 选股/建仓逻辑 │ ←───────────────  │  抽象层      │──→ PaperGateway  (模拟, 立即可用)
    └──────────────┘   持仓/成交回报     └─────────────┘──→ PtradeGateway (预留)
                                              │
                                       风控前置（复用项目组合纪律）

## 安全设计（重要）

- **默认 `dry_run=True`**：所有下单只记录 + 落盘，**不真的报单**。
  必须显式 `TradeGateway(dry_run=False)` 或环境变量 `TRADE_LIVE=1` 才会真实交易。
- 风控前置（下单前硬校验，任一不过直接拒单）：
    单票占持仓市值 ≤ 30% ｜ 前 2 大合计 ≤ 55% ｜ 组合整体浮亏 ≤ -8% 时禁开新仓
    （与 `_publish_candidates` 的「⚠️ 组合纪律」同阈值）
- 全部指令落盘 `data/trade_orders.jsonl`（含时间/理由/风控快照），可事后审计。

## 统一订单模型

    Order(symbol="sh600000", side="buy"|"sell", price=0.0(市价), qty=100,
          order_type="limit"|"market", reason="选股BULLISH 招行")

## 用法（示例）

    python trade_gateway.py --check                     # 查看当前可用网关与配置
    python trade_gateway.py --paper-demo                # 模拟盘跑一笔，验证链路
    python trade_gateway.py --positions                 # 查持仓（模拟盘读本地）

## 接入 QMT 时要做的事（开户后）

    1. `pip install xtquant`（或从 QMT 客户端目录拷贝）
    2. 启动 QMT 客户端并登录（交易需 `xttrader` 连接成功）
    3. 在 `QmtGateway.__init__` 里填 `path`（QMT userdata_mini 目录）与 `account_id`
    4. 把 `TRADE_LIVE=1` 写进守护环境变量（`daemon_ctl.py` 已有注入位置）
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

ROOT = os.path.dirname(HERE)
try:
    from util import bootstrap as _bootstrap
    ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass
ORDER_LOG = os.path.join(ROOT, "data", "trade_orders.jsonl")
PAPER_STATE = os.path.join(ROOT, "data", "_paper_account.json")

# ── 风控阈值（与 _publish_candidates 的组合纪律同口径）──
RISK_SINGLE_MAX = 0.30      # 单票占持仓市值上限（2026-10-31 用户口径：单票 ≤30%）
RISK_TOP2_MAX = 0.55        # 前 2 大合计
RISK_DRAWDOWN_STOP = -0.08  # 组合整体浮亏线：跌破后禁开新仓
# 2026-10-31 用户口径：**尽量半仓，尤其是下跌时期**。
# 总仓位 = 持仓市值 / 总权益；正常上限 50%，组合浮亏 ≤ -3%（下跌期）收紧到 35%。
RISK_MAX_GROSS = 0.50
RISK_MAX_GROSS_DOWN = 0.35
RISK_DOWN_DD = -0.03


class Order(object):
    __slots__ = ("symbol", "side", "price", "qty", "order_type", "reason", "request_id")

    def __init__(self, symbol, side, qty, price=0.0, order_type="limit", reason="",
                 request_id=None):
        self.symbol = symbol                # sh600000
        self.side = side.lower()            # buy / sell
        self.price = float(price or 0)
        self.qty = int(qty)
        self.order_type = order_type        # limit / market
        self.reason = reason
        # 2026-12-30：意图生成即分配不可变 request_id，贯穿风控/网关/回报/拦截记录
        try:
            from qmt import request_id as _RID
            self.request_id = str(request_id or _RID.new())
        except Exception:  # noqa: BLE001
            self.request_id = str(request_id or "")

    def to_dict(self):
        return {"symbol": self.symbol, "side": self.side, "price": self.price,
                "qty": self.qty, "order_type": self.order_type, "reason": self.reason,
                "request_id": self.request_id}


def risk_check(orders, positions, account):
    """下单前风控：返回 (通过列表, 拒单原因列表)。

    positions: [{symbol, market_value, pnl_pct, ...}]；account: {"total_value":..}
    """
    ok, rejects = [], []
    total = float((account or {}).get("total_value") or 0)
    dd = float((account or {}).get("drawdown") or 0)
    if dd <= RISK_DRAWDOWN_STOP:
        for o in orders:
            if o.side == "buy":
                rejects.append((o, "组合浮亏 %.1f%% 已触 %.0f%% → 禁开新仓"
                                % (dd * 100, RISK_DRAWDOWN_STOP * 100)))
            else:
                ok.append(o)
        return ok, rejects
    mv = {p["symbol"]: float(p.get("market_value") or 0) for p in (positions or [])}
    gross = sum(mv.values())
    # 2026-10-31：下跌期收紧要半仓（浮亏 ≤ -3% 时总仓位上限 35%，否则 50%）
    cap_gross = RISK_MAX_GROSS_DOWN if dd <= RISK_DOWN_DD else RISK_MAX_GROSS
    # 2026-12-23：接入账户级仓位额度（市场宽度分层：冰点80/偏冷65/中性50/偏热40/沸点30 + 回撤收紧）
    _cash = float((account or {}).get("cash") or 0)
    _cash_known = bool((account or {}).get("cash_known")) or _cash > 0
    try:
        from live import position_quota as _PQ
        _snap = {"ok": total > 0, "total": total, "market_value": gross,
                 "cash": _cash, "cash_known": _cash_known, "drawdown": dd,
                 "positions": [{"code": _PQ._norm(k), "market_value": v,
                                "qty": 0, "can_use": 0, "price": 0}
                               for k, v in mv.items()]}
        _st = _PQ.quota_state(snap=_snap)
        cap_gross = min(cap_gross, float(_st.get("cap_ratio") or cap_gross)) \
            if float(_st.get("cap_ratio") or 0) > 0 else cap_gross
        if _st.get("no_new_reason"):
            for o in orders:
                if o.side == "buy":
                    rejects.append((o, _st["no_new_reason"]))
                else:
                    ok.append(o)
            return ok, rejects
    except Exception:  # noqa: BLE001
        _st = None
    for o in orders:
        if o.side != "buy":
            ok.append(o)
            continue
        add = o.qty * (o.price or 0)
        after = (mv.get(o.symbol, 0) + add)
        if total > 0 and (gross + add) / total > cap_gross:
            rejects.append((o, "总仓位将达 %.1f%% > %.0f%%（%s）"
                            % ((gross + add) / total * 100, cap_gross * 100,
                               "下跌期半仓" if cap_gross == RISK_MAX_GROSS_DOWN else "常态半仓")))
            continue
        if total > 0 and after / total > RISK_SINGLE_MAX:
            rejects.append((o, "单票占比将达 %.1f%% > %.0f%%"
                            % (after / total * 100, RISK_SINGLE_MAX * 100)))
            continue
        # 2026-12-23：可用现金校验（账户有现金口径时才校验；留 0.5% 手续费缓冲）
        if _cash_known and total > 0:
            _spent = sum((oo.qty * (oo.price or 0)) for oo in ok if oo.side == "buy")
            if add > max(0.0, _cash * 0.995 - _spent) + 1e-6:
                rejects.append((o, "可用现金不足：需%.0f 剩余%.0f"
                                % (add, max(0.0, _cash * 0.995 - _spent))))
                continue
        top2 = sorted([v for k, v in mv.items() if k != o.symbol] + [after],
                      reverse=True)[:2]
        if total > 0 and sum(top2) / total > RISK_TOP2_MAX:
            rejects.append((o, "前2大合计将达 %.1f%% > %.0f%%"
                            % (sum(top2) / total * 100, RISK_TOP2_MAX * 100)))
            continue
        ok.append(o)
        # 2026-11-19 安全修复：已放行订单必须累加进敞口快照，否则同一票6档各自拿
        # 同一基线判断，6笔全过后单票占比72%、总仓位72%（三道风控线全被穿透）。
        mv[o.symbol] = after
        gross += add
    return ok, rejects


def _load_guard():
    """懒加载交易风控闸门；不可用返回 None（调用方在真单时必须 fail-closed 拒单）。"""
    try:
        from trade import trade_guard as g # noqa: PLC0415
        return g
    except Exception:                                        # noqa: BLE001
        return None


class TradeGateway(object):
    """交易网关抽象基类。子类实现 _do_* 系列即可。"""

    name = "abstract"

    def __init__(self, dry_run=True, log_path=ORDER_LOG):
        env_live = (os.environ.get("TRADE_LIVE") or "").strip() in ("1", "true", "yes")
        # 2026-11-11 安全修复（fail-closed）：必须「调用方显式 dry_run=False」
        # **且**「TRADE_LIVE=1」同时满足才允许真实报单。
        # 旧实现 `dry_run and not env_live` 会让环境变量**反向解除**默认 dry_run：
        # 守护里任何没显式传参的 build() 都会因 TRADE_LIVE=1 静默变成真单。
        self.dry_run = (not env_live) or bool(dry_run)
        self.log_path = log_path

    # ── 子类需实现 ────────────────────────────────────────
    def _do_place(self, order):
        raise NotImplementedError

    def _do_query_positions(self):
        return []

    def _do_query_account(self):
        return {"total_value": 0.0, "drawdown": 0.0, "cash": 0.0}

    # ── 对外统一接口 ──────────────────────────────────────
    def place(self, orders, reason=""):
        """批量下单（含风控 + 交易闸门）。返回 {"ok":[...], "rejected":[...], "dry_run":bool}。

        2026-09-26：**真实报单（dry_run=False）时逐笔过「交易风控闸门」**
        （`data/trade_guard.json`，由手机「远程」面板可改）：总开关 / 买卖分闸 /
        单笔最大股数与最高单价 / 每日最多笔数。任一条不过 → 拒单并写明理由。
        dry_run 只落盘，不受闸门拦截（保证回测与模拟测试可跑）。
        """
        pos, acc = self._do_query_positions(), self._do_query_account()
        # 2026-11-18 安全：账户查询失败(total<=0)时风控无法计算 → fail-closed 拒单，
        # 不再"全部跳过校验直接放行"（QMT断线但 trader 对象还在会误下单）。
        total = float(acc.get("total_value") or 0) if isinstance(acc, dict) else 0.0
        if not self.dry_run and total <= 0:
            # 2026-11-19 审查修：旧版引用未定义的 rej 抛 UnboundLocalError，记账全丢
            rej = [(o, "🛡 账户资产查询失败(total<=0)：风控拒绝，防误下单") for o in orders]
            for o, why in rej:
                self._log({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "gateway": self.name,
                           "order": o.to_dict(), "request_id": o.request_id, "rejected": why})
            ok = []
            return {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "gateway": self.name,
                    "dry_run": self.dry_run, "filled": [], "ok": [], "rejected": rej}
        # 2026-11-23 修 P0：原代码引用未定义的 ok/rej → 必抛 UnboundLocalError，
        # 导致每一笔下单 100% 失败（paper 与 qmt 全挂）。risk_check 返回 (ok, rejects)。
        ok, rej = risk_check(orders, pos, acc)
        rej = list(rej or [])
        if not self.dry_run and ok:
            guard = _load_guard()
            # 2026-11-19：真单时 guard 不可用必须 fail-closed（旧版跳过闸门直接报单）
            if guard is None:
                rej = list(rej) + [(o, "🛡 交易闸门模块不可用：真单fail-closed拒单") for o in ok]
                ok = []
            else:
                passed, blocked, shadow = [], [], []
                for o in ok:
                    g = guard.check_order(int(o.qty), float(o.price or 0), kind=o.side)
                    if g.get("ok") and g.get("dryRun"):
                        shadow.append((o, "🛡 影子模式(dryRun)：只记审计不真报单"))
                    elif g.get("ok"):
                        passed.append(o)
                    else:
                        blocked.append((o, "🛡 交易闸门拒单：%s" % g.get("reason")))
                ok = passed
                rej = list(rej) + blocked + shadow
        filled, failed = [], []
        for o in ok:
            rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "gateway": self.name,
                   "dry_run": self.dry_run, "order": o.to_dict(),
                   "request_id": o.request_id, "reason": o.reason or reason}
            if not self.dry_run:
                try:
                    rec["result"] = self._do_place(o)
                except Exception as e:  # noqa: BLE001
                    rec["result"] = {"ok": False, "err": "%s: %s" % (type(e).__name__, e)}
            else:
                rec["result"] = {"ok": True, "note": "dry_run 未真实报单"}
            if isinstance(rec["result"], dict):
                rec["result"]["request_id"] = o.request_id
            self._log(rec)
            # 2026-11-19 审查修：只有 result.ok=True 才算成功，失败单进 rejected
            if rec["result"].get("ok"):
                filled.append(rec)
            else:
                failed.append((o, "报单失败：%s" % rec["result"].get("err", rec["result"])))
        for o, why in list(rej) + failed:
            self._log({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "gateway": self.name,
                       "order": o.to_dict(), "request_id": o.request_id, "rejected": why})
        return {"ok": filled, "rejected": [(o.to_dict(), w) for o, w in list(rej) + failed],
                "dry_run": self.dry_run}

    def positions(self):
        return self._do_query_positions()

    def account(self):
        return self._do_query_account()

    def _log(self, rec):
        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass


class PaperGateway(TradeGateway):
    """模拟盘：持仓/资金落盘 `data/_paper_account.json`，立即可用、零风险。"""

    name = "paper"

    def _load(self):
        try:
            with open(PAPER_STATE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            # 2026-10-31 用户口径：每个账户初始资金 20 万（原 10 万）
            return {"cash": 200000.0, "positions": {}}

    def _save(self, st):
        os.makedirs(os.path.dirname(PAPER_STATE), exist_ok=True)
        with open(PAPER_STATE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)

    def _do_query_positions(self):
        st = self._load()
        return [{"symbol": k, "market_value": v.get("qty", 0) * v.get("cost", 0),
                 "pnl_pct": 0.0, "qty": v.get("qty", 0), "cost": v.get("cost", 0)}
                for k, v in (st.get("positions") or {}).items()]

    def _do_query_account(self):
        st = self._load()
        pos_mv = sum(v.get("qty", 0) * v.get("cost", 0)
                     for v in (st.get("positions") or {}).values())
        return {"total_value": st.get("cash", 0) + pos_mv,
                "cash": st.get("cash", 0), "drawdown": st.get("drawdown", 0.0)}

    def _do_place(self, order):
        st = self._load()
        pos = st.setdefault("positions", {})
        cur = pos.get(order.symbol) or {"qty": 0, "cost": 0}
        price = order.price or cur.get("cost", 0)
        if order.side == "buy":
            cost = price * order.qty
            if cost > st.get("cash", 0):
                return {"ok": False, "err": "现金不足"}
            st["cash"] = st.get("cash", 0) - cost
            q = cur.get("qty", 0) + order.qty
            cur["cost"] = ((cur.get("cost", 0) * cur.get("qty", 0)) + cost) / q if q else 0
            cur["qty"] = q
        else:
            q = max(0, cur.get("qty", 0) - order.qty)
            st["cash"] = st.get("cash", 0) + price * (cur.get("qty", 0) - q)
            cur["qty"] = q
        pos[order.symbol] = cur
        self._save(st)
        return {"ok": True, "fill": {"symbol": order.symbol, "qty": order.qty, "price": price}}


class QmtGateway(TradeGateway):
    """QMT 实盘（迅投 xtquant）—— **开户后填两个参数即可启用**。

    前置：pip install xtquant（或从 QMT 客户端目录拷贝）+ QMT 客户端登录。
    """

    name = "qmt"

    def __init__(self, path=None, account_id=None, dry_run=True):
        super().__init__(dry_run=dry_run)
        self.path = path or os.environ.get("QMT_PATH") or r"C:\国金QMT交易端\userdata_mini"
        self.account_id = account_id or os.environ.get("QMT_ACCOUNT") or ""
        self._trader = None
        self._acc = None
        # 2026-12-16：直连不可用时的文件桥回落标记
        self._bridged = False
        self._bridge_reason = ""

    def connect(self):
        # 2026-12-16：接入 QMT 通道单一事实源（core/broker_api/qmt_channels）。
        # 直连不可用时**不再抛错**，自动改走文件桥（orders.json），
        # 由 QMT 内置策略统一 passorder —— 这是本机唯一实际可用的执行通道
        # （xttrader 需 xtquantservice，极简版未启用 → connect() 返回 -1）。
        try:
            from core.broker_api.qmt_channels import qmt_channels
            _ch = qmt_channels()
        except Exception:  # noqa: BLE001
            _ch = {"trade_ok": True, "preferred": "direct", "reason": "通道模块不可用，按直连尝试"}
        if not _ch.get("trade_ok") and _ch.get("preferred") == "bridge":
            self._bridged = True
            self._bridge_reason = _ch.get("reason") or ""
            return True

        from xtquant.xttrader import XtQuantTrader          # noqa: PLC0415
        from xtquant.xttype import StockAccount             # noqa: PLC0415
        sid = int(time.time())
        self._trader = XtQuantTrader(self.path, sid)
        self._trader.start()
        r = self._trader.connect()
        if r != 0:
            # 2026-12-16 修正误导文案：原写「客户端需已登录」，但用户当天确实一直登录，
            # 真因是 **PC 侧 xttrader 服务连不上**（极简版未开 xtquantservice / userdata_mini
            # 路径不对 / 未配 QMT_PATH），跟客户端登录态无关 —— 报错指向错误方向会浪费排查时间。
            raise RuntimeError(
                "QMT PC 直连失败（code=%s）：xttrader 服务连不上，"
                "与客户端是否登录无关。请检查 ①QMT_PATH 是否指向极简版 userdata_mini"
                "（本机默认 %s）②极简版是否开启 xtquantservice ③账号是否已订阅。"
                "PC 直连不可用时请走文件桥接（data/qmt_bridge/orders.json），"
                "由 QMT 内置策略 WBO 统一 passorder。" % (r, self.path))
        self._acc = StockAccount(self.account_id)
        if self._trader.subscribe(self._acc) != 0:
            raise RuntimeError("QMT 账户订阅失败：检查 account_id 是否正确")
        return True

    def _do_place(self, order):
        if self._trader is None:
            self.connect()
        if getattr(self, "_bridged", False):
            # 2026-12-16：直连不可用 → 走文件桥（QMT 内置策略统一 passorder）
            return self._bridge_place(order)
        from xtquant import xtconstant                       # noqa: PLC0415
        # 2026-11-11：统一走证券类型单一事实源（支持裸码 / ETF / 可转债 / 北交所）
        try:
            import sys as _sys
            if ROOT not in _sys.path:
                _sys.path.insert(0, ROOT)
            from core.trading.instrument import normalize, round_qty
            ins = normalize(order.symbol)
            if not ins.tradable:
                raise ValueError("证券类型不可交易: %s (%s)" % (ins.xt, ins.kind))
            code = ins.xt
            vol = round_qty(order.symbol, order.qty,
                            selling=(order.side == "sell"))
            if vol <= 0:
                raise ValueError("数量不足最小单位 %d（%s）" % (ins.lot, ins.kind))
        except ImportError:
            code = ("%s.%s" % (order.symbol[2:], order.symbol[:2].upper())
                    if order.symbol[:2] in ("sh", "sz") else order.symbol)
            vol = order.qty
        typ = xtconstant.STOCK_BUY if order.side == "buy" else xtconstant.STOCK_SELL
        ptype = (xtconstant.FIX_PRICE if order.order_type == "limit"
                 else xtconstant.LATEST_PRICE)
        oid = self._trader.order_stock(self._acc, code, typ, vol, ptype,
                                       order.price or 0, "stockanalysis", order.reason or "")
        return {"ok": bool(oid and oid > 0), "order_id": oid}

    def _do_query_positions(self):
        if self._trader is None:
            self.connect()
        if getattr(self, "_bridged", False):
            return self._bridge_positions()
        # 2026-11-19 边界转换：xtquant 返回 QMT 格式(600000.SH)，而本模块 Order.symbol
        # 约定内部格式(sh600000)。旧版直接把 p.stock_code 塞进 symbol，导致下游
        # （做T/风控/kline_store 查询）按 sh600000 取不到数据。统一走 instrument 单一事实源。
        try:
            import sys as _sys
            if ROOT not in _sys.path:
                _sys.path.insert(0, ROOT)
            from core.trading.instrument import to_secid
        except ImportError:  # 兜底：无 instrument 时手工转（仅影响展示，不报单）
            def to_secid(code):
                c = str(code or "")
                if "." in c:
                    num, mkt = c.split(".", 1)
                    return mkt.lower() + num
                return c
        out = []
        for p in (self._trader.query_stock_positions(self._acc) or []):
            xt = str(getattr(p, "stock_code", "") or "")
            secid = to_secid(xt)
            out.append({
                "symbol": secid,            # 统一内部格式 sh600000（与 Order.symbol 一致）
                "xt": xt,                   # 保留 QMT 原码 600000.SH 供报单/追溯
                "secid": secid,
                "qty": getattr(p, "volume", 0),
                "available": getattr(p, "can_use_volume", getattr(p, "volume", 0)),
                "avg_cost": getattr(p, "open_price", 0.0),
                "market_value": getattr(p, "market_value", 0.0),
                "pnl_pct": getattr(p, "profit_rate", 0.0),
            })
        return out

    def _do_query_account(self):
        if self._trader is None:
            self.connect()
        if getattr(self, "_bridged", False):
            # 2026-12-23：优先读 QMT 策略导出的 account.json（总资产/可用资金/市值）；
            # 缺文件才回落旧口径（仅持仓市值，cash 不可得，不猜）。
            try:
                with open(os.path.join(ROOT, "data", "qmt_bridge", "account.json"),
                          encoding="utf-8") as _f:
                    _a = json.load(_f) or {}
                if float(_a.get("total_asset") or 0) > 0:
                    return {"total_value": float(_a.get("total_asset") or 0),
                            "cash": float(_a.get("available_cash",
                                                 _a.get("cash", 0)) or 0),
                            "market_value": float(_a.get("market_value") or 0),
                            "cash_known": True, "drawdown": 0.0,
                            "source": "qmt_bridge_account", "ts": _a.get("ts")}
            except Exception:  # noqa: BLE001
                pass
            mv = 0.0
            try:
                for p in self._bridge_positions():
                    mv += float(p.get("market_value") or 0)
            except Exception:  # noqa: BLE001
                mv = 0.0
            return {"total_value": mv, "cash": 0.0, "market_value": mv,
                    "drawdown": 0.0, "source": "bridge",
                    "note": "文件桥模式无资金口径，cash 不可得（不猜）"}
        a = self._trader.query_stock_asset(self._acc)
        return {"total_value": getattr(a, "total_asset", 0.0),
                "cash": getattr(a, "cash", 0.0),
                "market_value": getattr(a, "market_value", 0.0),
                "drawdown": 0.0}


    # ---------------------------------------------------------- 文件桥回落实现
    # 2026-12-16：xttrader 直连不可用（xtquantservice 未启用）时的唯一可用通道。
    # 写单 → data/qmt_bridge/orders.json（QMT 内置策略 passorder）
    # 读持仓 → data/qmt_bridge/positions_export.json（QMT 策略导出）

    def _bridge_place(self, order):
        try:
            from live import qmt_bridge_order as _QBO
        except Exception:  # noqa: BLE001
            from smalltools.live import qmt_bridge_order as _QBO
        code6 = str(order.symbol)[-6:]
        # 2026-12-25：选股单（任意周期）显式标注 AUTO| / trade_gateway，
        # 与做T/解套的 STEXIT| 区分，避免被 QMT 侧「仅限 QMT 已入选股票」闸误拦
        o = _QBO.build_order(code6, "", order.side, order.qty, order.price,
                              reason=order.reason or "trade_gateway",
                              source="trade_gateway", tag_prefix="AUTO",
                              request_id=getattr(order, "request_id", None))
        if not o:
            return {"ok": False, "error": "构造桥接订单失败（代码/数量/价格非法）"}
        res = _QBO.submit_sell_orders([o], reason=order.reason or "trade_gateway")
        ok = bool(res.get("ok"))
        return {"ok": ok, "route": res.get("route"), "order_id": o.get("id"),
                "request_id": o.get("request_id"),
                "reasons": res.get("reasons"), "submitted": res.get("submitted")}

    def _bridge_positions(self):
        import json as _json
        path = os.path.join(ROOT, "data", "qmt_bridge", "positions_export.json")
        out = []
        try:
            with open(path, "r", encoding="utf-8") as f:
                doc = _json.load(f)
        except Exception:  # noqa: BLE001
            return out
        try:
            from core.trading.instrument import to_secid
        except Exception:  # noqa: BLE001
            def to_secid(code):
                c = str(code or "")
                if "." in c:
                    num, mkt = c.split(".", 1)
                    return mkt.lower() + num
                return c
        for p in (doc.get("positions") or []):
            secid = to_secid(p.get("code") or "")
            qty = int(p.get("qty") or 0)
            avg = float(p.get("avg") or 0)
            out.append({"symbol": secid, "secid": secid, "xt": p.get("code") or "",
                        "qty": qty, "available": int(p.get("can_use") or qty),
                        "avg_cost": avg, "market_value": qty * avg,
                        "pnl_pct": 0.0, "source": "bridge"})
        return out


GATEWAYS = {"paper": PaperGateway, "qmt": QmtGateway}


def build(name="paper", **kw):
    """工厂：`build("qmt", account_id="123456")`。"""
    cls = GATEWAYS.get(name)
    if not cls:
        raise ValueError("未知网关: %s（可选 %s）" % (name, list(GATEWAYS)))
    return cls(**kw)


def main():
    ap = argparse.ArgumentParser(description="统一交易网关（exe 实时交易接口）")
    ap.add_argument("--check", action="store_true", help="查看可用网关与当前配置")
    ap.add_argument("--paper-demo", action="store_true", help="模拟盘跑一笔买+卖，验证链路")
    ap.add_argument("--positions", action="store_true", help="查持仓")
    ap.add_argument("--gateway", default="paper", choices=list(GATEWAYS))
    ap.add_argument("--symbol", default="sh600000")
    ap.add_argument("--qty", type=int, default=100)
    a = ap.parse_args()

    if a.check:
        print("可用网关:", list(GATEWAYS))
        print("TRADE_LIVE 环境变量:", os.environ.get("TRADE_LIVE") or "(未设置 → 全部 dry_run)")
        print("订单日志:", ORDER_LOG)
        try:
            import xtquant  # noqa: PLC0415, F401
            print("xtquant: ✅ 已安装（QMT 实盘可用）")
        except ImportError:
            print("xtquant: ❌ 未安装（QMT 需开户 + 安装客户端自带包）")
        return 0

    gw = build(a.gateway)
    if a.positions:
        print("账户:", gw.account())
        print("持仓:", gw.positions())
        return 0

    if a.paper_demo:
        r1 = gw.place([Order(a.symbol, "buy", a.qty, 10.0, reason="paper demo 买入")])
        r2 = gw.place([Order(a.symbol, "sell", a.qty, 10.5, reason="paper demo 卖出")])
        print("买入:", json.dumps(r1, ensure_ascii=False)[:200])
        print("卖出:", json.dumps(r2, ensure_ascii=False)[:200])
        print("账户:", gw.account())
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
