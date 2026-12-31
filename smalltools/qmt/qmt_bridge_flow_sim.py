# -*- coding: utf-8 -*-
"""QMT 文件桥「下单 → 撤单 → 成交 → 导出」全链路隔离模拟（2026-12-27）。

回答「撤单/成交导出均为空，模拟下单、撤销等常用操作，确认函数执行正常」：
  PC 侧 qmt_bridge_order.build_order/submit_buy_orders/submit_sell_orders/
  remark_for_order/submit_cancels → WBO.resonance_poll（真实 HMAC/心跳/30s token
  与 fail-closed 闸、passorder、process_cancels、_export_orders、_export_deals、
  deals_history 累积）→ order_callback / deal_callback → fills.json。
  全部在 output/qmt_bridge_sim_root/data/qmt_bridge 下进行，绝不触碰真实 QMT 队列。

用法：python smalltools/qmt/qmt_bridge_flow_sim.py
"""
from __future__ import print_function
import hashlib
import hmac
import importlib.util
import json
import os
import shutil
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from live import qmt_bridge_order as QBO  # noqa: E402
from qmt import qmt_inner_config as QC  # noqa: E402
from qmt import qmt_order_keepalive as KA  # noqa: E402

SIM_ROOT = os.path.join(_ROOT, "output", "qmt_bridge_sim_root")
SIM_BRIDGE = os.path.join(SIM_ROOT, "data", "qmt_bridge")
WBO_PATH = os.path.join(_ROOT, "core", "qmt", "WBO.py")


def _load_wbo():
    spec = importlib.util.spec_from_file_location("sim_wbo", WBO_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def _read(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def _obj(**kw):
    return type("SimObj", (), kw)()


def main():
    if os.path.exists(SIM_ROOT):
        shutil.rmtree(SIM_ROOT, ignore_errors=True)
    os.makedirs(SIM_BRIDGE, exist_ok=True)
    os.environ["STOCKANALYSIS_ROOT"] = SIM_ROOT

    # 隔离 QBO 全部落盘路径
    QBO.BRIDGE_DIR = SIM_BRIDGE
    QBO.ORDERS_PATH = os.path.join(SIM_BRIDGE, "orders.json")
    QBO.PENDING_PATH = os.path.join(SIM_BRIDGE, "short_t_exit_pending.json")
    QBO.CANCEL_PATH = os.path.join(SIM_BRIDGE, "cancel_orders.json")
    QBO.LOCAL_ONLY_PATH = os.path.join(SIM_ROOT, "data", "records", "local_only_orders.json")

    WBO = _load_wbo()
    WBO._bridge_dir = lambda: SIM_BRIDGE
    # 签发真格式 HMAC token + 心跳 + 模拟模式旗标（全部落在隔离目录）
    raw_key = b"SIM_HMAC_KEY_" + b"0" * 20
    _write(os.path.join(SIM_BRIDGE, "qmt_hmac.key"), {"key": raw_key.decode()})
    with open(os.path.join(SIM_BRIDGE, "qmt_hmac.key"), "wb") as f:
        f.write(raw_key)
    ts = str(time.time())
    body = "%s|%s|%s" % (ts, WBO.ACCOUNT_ID, WBO.STRATEGY_NAME)
    sig = hmac.new(raw_key, body.encode("utf-8"), hashlib.sha256).hexdigest()
    token = "%s|%s|%s|%s" % (ts, WBO.ACCOUNT_ID, WBO.STRATEGY_NAME, sig)
    _write(os.path.join(SIM_BRIDGE, "live_heartbeat.json"),
           {"live": True, "ts": time.time(), "account": WBO.ACCOUNT_ID, "sim": False})
    _write(os.path.join(SIM_BRIDGE, "sim_mode.flag"), {"sim": False})
    _write(os.path.join(SIM_BRIDGE, "orders.json"),
           {"updated": "", "meta": {}, "orders": []})
    _write(os.path.join(SIM_BRIDGE, "cancel_orders.json"), {"ts": 0, "cancels": []})
    _write(os.path.join(SIM_BRIDGE, "fills.json"), {"fills": []})
    _write(os.path.join(SIM_BRIDGE, "deals_export.json"), {"ts": 0, "deals": []})

    # 2026-12-29：下单闸 isolation —— 避免实盘 orders_export.json 的在挂单
    # 触发磨底脉冲闸/大幅减仓通知，污染隔离模拟。
    _write(os.path.join(SIM_BRIDGE, "orders_export.json"), {"ts": time.time(), "orders": []})
    _write(os.path.join(SIM_BRIDGE, "sim_holdings.json"),
           [{"code": "588170", "qty": 452200, "name": "科创半导体ETF华夏"}])
    from t import t_order_gate as _GATE
    _GATE.EXPORT_ORDERS = os.path.join(SIM_BRIDGE, "orders_export.json")
    _GATE.HOLDINGS = os.path.join(SIM_BRIDGE, "sim_holdings.json")
    _GATE.NOTIFY_DEDUP = os.path.join(SIM_BRIDGE, "sim_notify_dedup.json")
    _GATE.VOLUME_STATS = os.path.join(SIM_BRIDGE, "sim_volume_stats.json")
    _GATE._RT_CACHE = {"ts": 0.0, "data": {}}
    # 板块层闸同样隔离：模拟环境用全 up 的代理表，避免当前真实板块下行误拦模拟买单
    _write(os.path.join(SIM_BRIDGE, "sim_sector_trend.json"),
           {"as_of": "sim", "stale": False,
            "sectors": {"半导体": {"trend": "up"}, "消费电子": {"trend": "up"}}})
    try:
        from t import t_sector_gate as _TSG
        _TSG.SECTOR_FILE = os.path.join(SIM_BRIDGE, "sim_sector_trend.json")
        _TSG.BOARD_MAP = os.path.join(SIM_BRIDGE, "sim_board_map.json")
    except Exception:  # noqa: BLE001
        pass

    orig_token, orig_ka = QC.live_token, KA.start_keepalive_bg
    QC.live_token = lambda: token
    KA.start_keepalive_bg = lambda *a, **kw: None

    passed = []

    def check(name, cond, detail=""):
        passed.append((name, bool(cond), detail))
        print("  %s %-36s %s" % ("✓" if cond else "✗", name, detail))
        if not cond:
            raise AssertionError("%s 失败: %s" % (name, detail))

    try:
        print("=== QMT 文件桥下单/撤单/成交/导出隔离模拟 ===")
        # 1. build_order + remark 派生（实盘 B|/S|）
        o_sell = QBO.build_order("588170", "科创半导体ETF华夏", "sell", 20000, 0.735,
                                 reason="SIM反T高抛", tag_prefix="SIM")
        o_buy = QBO.build_order("588170", "科创半导体ETF华夏", "buy", 20000, 0.700,
                                reason="SIM正T低吸", tag_prefix="SIM")
        o_cancel = QBO.build_order("002475", "立讯精密", "buy", 500, 30.0,
                                   reason="SIM撤单测试", tag_prefix="SIM")
        check("build_order 生成3笔", all([o_sell, o_buy, o_cancel]))
        for o in (o_sell, o_buy, o_cancel):
            o["account"] = "qmt_live"
            o["sim"] = False

        r_sell = QBO.submit_sell_orders([o_sell], reason="SIM反T")
        r_buy = QBO.submit_buy_orders([o_buy], reason="SIM正T")
        r_can = QBO.submit_buy_orders([o_cancel], reason="SIM待撤")
        check("卖/买/待撤三单入桥",
              r_sell["submitted"] == 1 and r_buy["submitted"] == 1 and r_can["submitted"] == 1,
              "routes=%s/%s/%s" % (r_sell["route"], r_buy["route"], r_can["route"]))
        remark_sell = QBO.remark_for_order(o_sell["id"])
        remark_buy = QBO.remark_for_order(o_buy["id"])
        check("B|/S| remark 确定性派生",
              remark_sell.startswith("S|") and remark_buy.startswith("B|"),
              "%s , %s" % (remark_sell, remark_buy))

        # 2. 模拟 QMT 端 passorder + 委托/成交查询
        calls = []

        def fake_passorder(op, orderType, account, code, prType, price, qty,
                           strategy, quickTrade, user_order_id, ctx):
            calls.append({"op": op, "code": code, "price": price, "qty": qty,
                          "remark": user_order_id})
            return 0

        fake_deals = [
            _obj(m_strInstrumentID="588170", m_strExchangeID="SH", m_nVolume=20000,
                 m_dPrice=0.735, m_nOffsetFlag=49, m_strTradeTime="2026-12-27 10:15:00",
                 m_strOrderSysID="SIM-DEAL-1", m_strRemark=remark_sell),
        ]
        fake_orders = [
            _obj(m_strInstrumentID="588170", m_strExchangeID="SH", m_nVolumeTotalOriginal=20000,
                 m_nVolumeTraded=0, m_dLimitPrice=0.735, m_nOrderStatus=49,
                 m_strOrderSysID="SIM-ORD-1", m_strRemark=remark_sell),
            _obj(m_strInstrumentID="588170", m_strExchangeID="SH", m_nVolumeTotalOriginal=20000,
                 m_nVolumeTraded=0, m_dLimitPrice=0.700, m_nOrderStatus=49,
                 m_strOrderSysID="SIM-ORD-2", m_strRemark=remark_buy),
            _obj(m_strInstrumentID="002475", m_strExchangeID="SZ", m_nVolumeTotalOriginal=500,
                 m_nVolumeTraded=0, m_dLimitPrice=30.0, m_nOrderStatus=49,
                 m_strOrderSysID="SIM-ORD-3", m_strRemark=QBO.remark_for_order(o_cancel["id"])),
        ]
        fake_positions = [
            _obj(m_strInstrumentID="588170", m_strExchangeID="SH",
                 m_nVolume=447800, m_dOpenPrice=0.782, m_nCanUseVolume=447800),
        ]

        def fake_gtd(account, kind, what):
            return {"order": fake_orders, "deal": fake_deals,
                    "position": fake_positions}.get(what, [])

        def fake_cancel(order_id, ctx):
            return 0

        _exports = ("_export_financial", "_fetch_minute_history", "_fetch_period_history",
                    "_export_minute", "_export_market_data", "_export_auction",
                    "_export_extended", "_export_contract_meta", "_export_positions",
                    "_export_account", "_export_tick")
        for fn in _exports:
            setattr(WBO, fn, lambda *a, **kw: None)
        WBO.get_trade_detail_data = fake_gtd
        WBO.passorder = fake_passorder
        WBO._resolve_cancel_fn = lambda: fake_cancel
        WBO._call_cancel_fn = lambda fn, oid, ctx: 0

        ctx = _obj(bridge_dir=SIM_BRIDGE, processed=set(), batch=None)
        WBO.resonance_poll(ctx)
        check("WBO 消费3笔并调 passorder", len(calls) == 3,
              "ops=%s" % [c["op"] for c in calls])
        check("买 op=23 / 卖 op=24",
              sorted(c["op"] for c in calls) == [23, 23, 24])
        fills = _read(os.path.join(SIM_BRIDGE, "fills.json"), {}).get("fills") or []
        check("SENT 回报落 fills", len([f for f in fills if f.get("status") == "SENT"]) == 3)

        # 3. 成交回调 + 成交导出 + 历史累积
        WBO.deal_callback(ctx, fake_deals[0])
        WBO._export_deals(ctx)
        deals = _read(os.path.join(SIM_BRIDGE, "deals_export.json"), {}).get("deals") or []
        hist = _read(os.path.join(SIM_BRIDGE, "deals_history.json"), {}).get("deals") or []
        deal_fills = [f for f in _read(os.path.join(SIM_BRIDGE, "fills.json"), {}).get("fills") or []
                      if f.get("status") == "DEAL"]
        check("DEAL 回调写 fills", len(deal_fills) == 1 and deal_fills[0].get("side") == "sell")
        check("当日成交导出", len(deals) == 1 and deals[0]["code"] == "sh588170")
        check("deals_history 累积", len(hist) == 1)
        # 次日 n=0 覆盖 deals_export，但 history 保留
        # _export_deals 有 60 秒节流（ContextInfo._last_deal），模拟跨日需显式重置
        WBO.get_trade_detail_data = lambda *a, **kw: []
        ctx._last_deal = 0
        WBO._export_deals(ctx)
        deals2 = _read(os.path.join(SIM_BRIDGE, "deals_export.json"), {}).get("deals") or []
        hist2 = _read(os.path.join(SIM_BRIDGE, "deals_history.json"), {}).get("deals") or []
        check("次日空成交不清历史", len(deals2) == 0 and len(hist2) == 1)

        # 4. 撤单请求 → WBO 消费 → CANCELLED
        WBO.ORDER_ID_MAP[QBO.remark_for_order(o_cancel["id"])] = "SIM-ORD-3"
        rc = QBO.submit_cancels([QBO.remark_for_order(o_cancel["id"])], reason="SIM撤单")
        check("submit_cancels 入队", rc.get("submitted") == 1)
        WBO.process_cancels(ctx)
        cd = _read(os.path.join(SIM_BRIDGE, "cancel_orders.json"), {})
        check("WBO 消费撤单", bool((cd.get("cancels") or [{}])[0].get("consumed")))

        # 5. 订单/成交/持仓导出
        WBO.get_trade_detail_data = fake_gtd
        ctx._last_deal = 0
        WBO._export_orders(ctx)
        WBO._export_deals(ctx)
        oe = _read(os.path.join(SIM_BRIDGE, "orders_export.json"), {}).get("orders") or []
        check("orders_export 有委托", len(oe) >= 3, "n=%d" % len(oe))
        print("=== 全部 %d 项通过（隔离目录：%s）===" % (len(passed), SIM_BRIDGE))
        return 0
    finally:
        QC.live_token, KA.start_keepalive_bg = orig_token, orig_ka


if __name__ == "__main__":
    sys.exit(main())
