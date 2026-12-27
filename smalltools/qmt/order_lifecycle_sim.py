# -*- coding: utf-8 -*-
"""交易全生命周期离线模拟 + 日志核查（2026-12-27）。

回答「下单取消、以及下单之后未成交同时股价斜率一直涨/一直跌，应该怎么处理」：
用 qmt_order_monitor.run_once() 真实决策链 + 隔离日志逐分钟驱动，覆盖
  预览订单 → 报单(SENT) → 在途未成交(买/卖 × 斜率上/下) →
  破位 / 超时 / 临近收盘 / 反T截止 / 撤改上限 / 撤单冷却 →
  撤单桥调用(remark 映射) → 日志落盘核查。

安全：全程 mode="report"（决策与日志真实执行，但不写 cancel_orders.json、
不调 passorder），第二阶段仅对 QBO.submit_cancels/submit_sell_orders 打桩，
绝不触碰真实 QMT 队列或 data/qmt_bridge/cancel_orders.json。

用法：python smalltools/qmt/order_lifecycle_sim.py
输出：output/order_lifecycle_sim.jsonl（隔离日志） + 控制台汇总
"""
import datetime
import io
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from qmt import qmt_order_monitor as OM  # noqa: E402

OUT_DIR = os.path.join(_ROOT, "output")
SIM_LOG = os.path.join(OUT_DIR, "order_lifecycle_sim.jsonl")
DAY0 = datetime.datetime(2026, 12, 25, 9, 30, 0)


def _ts(hm, extra_min=0):
    hh, mm = [int(x) for x in hm.split(":")]
    return (DAY0.replace(hour=hh, minute=mm) + datetime.timedelta(minutes=extra_min)).timestamp()


def _bars(pre=10.0):
    """25 根日线：MA5/10/20/low5 稳定，避免触发日线破位掩盖斜率决策。"""
    return [{"date": "2026-12-%02d" % (1 + i % 24), "close": pre,
             "low": round(pre * 0.99, 3), "volume": 100000.0} for i in range(25)]


def _order(code, side, price, tag="", **kw):
    # qty=500 符合 data/trade_guard.json maxOrderQty=500，避免改价重挂被风控挡掉
    o = {"code": code, "side": side, "price": price, "qty": 500, "traded": 0,
         "status": 50, "can_cancel": True, "remark": "B|TEST|%s" % code,
         "order_id": "SIM-%s" % code}
    o.update(kw)
    if tag:
        o["remark"] = tag
    return o


LAST_REPLACE = {"price": None}


def _run_series(name, order, prices, cfg, start_hm="10:00", step_min=1,
                init_state=None, pre_close=10.0, expect=None):
    """按分钟逐轮喂价格，返回 (最后一轮 decision/summary, 状态, 事件数)。"""
    state = init_state if init_state is not None else {"orders": {}, "seen_fills": {}, "reverse_t": {}}
    ostate = state["orders"].setdefault(order["remark"], {"first_seen": _ts(start_hm)})
    last = None
    LAST_REPLACE["price"] = None
    for i, px in enumerate(prices):
        now_ts = _ts(start_hm, i * step_min)
        now_hms = datetime.datetime.fromtimestamp(now_ts).strftime("%H:%M")
        q = {order["code"]: {"price": px, "pre_close": pre_close}}
        summary = OM.run_once(
            cfg=cfg, now_ts=now_ts,
            quotes_override=q,
            bars_override={order["code"]: _bars(pre_close)},
            pending_override=[order],
            fills_override={"fills": []}, deals_override={"deals": []},
            state=state, dry_log=False,
        )
        if summary["cancels"]:
            last = ("cancel", summary["cancels"][-1]["reason"])
        elif summary["replaces"]:
            last = ("replace", summary["replaces"][-1]["reason"])
            LAST_REPLACE["price"] = summary["replaces"][-1].get("new_price")
        elif summary["alerts"]:
            last = ("alert", summary["alerts"][-1]["reason"])
        else:
            st_now = state["orders"].get(order["remark"], ostate)
            last = ("hold", st_now.get("last_reason") or "等待")
        if expect and expect[0] == last[0] and expect[1] in last[1]:
            break
    return last, state, ostate


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    # 日志隔离：记录真实 log_event 输出，但不污染实盘 qmt_order_monitor.jsonl
    OM.LOG_PATH = SIM_LOG
    with io.open(SIM_LOG, "w", encoding="utf-8"):
        pass
    cfg = dict(OM.DEFAULTS)
    cfg.update({"mode": "report", "allow_place": False, "slope_enabled": True})

    cases = []
    # ① 买入未成交 + 斜率持续下跌：向挂价靠拢 → 等回踩，不撤
    last, _, _ = _run_series(
        "buy_slope_down", _order("sh588170", "buy", 10.00),
        [10.30, 10.22, 10.14, 10.06], cfg,
        expect=("hold", "斜率持续下行"))
    cases.append(("买入未成交·斜率持续下跌", "hold", "斜率持续下行", last))

    # ② 买入未成交 + 斜率持续上涨：低吸失效 → 撤单不追高
    last, _, _ = _run_series(
        "buy_slope_up", _order("sh588171", "buy", 10.00),
        [10.02, 10.06, 10.11, 10.16], cfg,
        expect=("cancel", "斜率持续上行"))
    cases.append(("买入未成交·斜率持续上涨", "cancel", "斜率持续上行", last))

    # ③ 买入未成交 + 暴跌破位（斜率判据之前的安全闸）
    last, _, _ = _run_series(
        "buy_breakdown", _order("sh588172", "buy", 10.00),
        [9.80], cfg, start_hm="10:00", pre_close=10.20,
        expect=("cancel", "趋势暴跌/破位"))
    cases.append(("买入未成交·暴跌破位", "cancel", "趋势暴跌/破位", last))

    # ④ 买入未成交 + 超时 30 分钟
    last, _, _ = _run_series(
        "buy_timeout", _order("sh588173", "buy", 10.00),
        [10.10], cfg, start_hm="10:00",
        init_state={"orders": {"B|TEST|sh588173": {"first_seen": _ts("09:30"),
                                                   "last_seen": "2026-12-25 10:00:00"}},
                    "seen_fills": {}, "reverse_t": {}},
        expect=("cancel", "超时"))
    cases.append(("买入未成交·超时30分", "cancel", "超时", last))

    # ⑤ 买入未成交 + 14:50 临近收盘
    last, _, _ = _run_series(
        "buy_close", _order("sh588174", "buy", 10.00),
        [10.10], cfg, start_hm="14:50", expect=("cancel", "临近收盘"))
    cases.append(("买入未成交·临近收盘", "cancel", "临近收盘", last))

    # ⑥ 卖出未成交 + 斜率持续下跌：离挂价越来越远 → 下移改价保离场
    last, _, _ = _run_series(
        "sell_slope_down", _order("sh588175", "sell", 10.30),
        [10.20, 10.14, 10.08], cfg,
        expect=("replace", "斜率持续下行"))
    cases.append(("卖出未成交·斜率持续下跌", "replace", "斜率持续下行", last))
    replace_px = float(LAST_REPLACE["price"] or 0)
    replace_ok = abs(replace_px - 10.079) < 1e-6  # cur=10.080 - 1tick(0.001)

    # ⑦ 卖出未成交 + 斜率持续上涨：接近挂价 → 保持挂单不降价
    last, _, _ = _run_series(
        "sell_slope_up", _order("sh588176", "sell", 10.30),
        [10.02, 10.08, 10.15, 10.22], cfg,
        expect=("hold", "斜率持续上行"))
    cases.append(("卖出未成交·斜率持续上涨", "hold", "斜率持续上行", last))

    # ⑧ 卖出未成交 + 超时 20 分且挂价高于现价 3%
    last, _, _ = _run_series(
        "sell_timeout", _order("sh588177", "sell", 10.50),
        [10.10], cfg, start_hm="10:00",
        init_state={"orders": {"B|TEST|sh588177": {"first_seen": _ts("09:30"),
                                                   "last_seen": "2026-12-25 10:00:00"}},
                    "seen_fills": {}, "reverse_t": {}},
        expect=("replace", "超时"))
    cases.append(("卖出未成交·超时改价", "replace", "超时", last))

    # ⑨ 卖出重挂已达 2 次上限 → 只撤不挂
    last, _, _ = _run_series(
        "sell_cap", _order("sh588178", "sell", 10.60),
        [10.10], cfg, start_hm="10:00",
        init_state={"orders": {"B|TEST|sh588178": {
            "first_seen": _ts("09:30"), "replace_count": 2,
            "last_seen": "2026-12-25 10:00:00"}},
            "seen_fills": {}, "reverse_t": {}},
        expect=("cancel", "重挂上限"))
    cases.append(("卖出未成交·重挂上限", "cancel", "重挂上限", last))

    # ⑩ 反T标记单 + 14:45 截止
    last, _, _ = _run_series(
        "revt_cutoff", _order("sh588179", "sell", 10.20, tag="REVT|T|test"),
        [10.10], cfg, start_hm="14:45", expect=("cancel", "反T截止"))
    cases.append(("反T挂单·14:45截止", "cancel", "反T截止", last))

    # 第二阶段：auto_cancel 真实桥接调用校验（打桩，不写盘）
    from live import qmt_bridge_order as QBO
    orig_cancel, orig_sell, orig_build = (QBO.submit_cancels, QBO.submit_sell_orders,
                                          QBO.build_order)
    calls = {"cancel": [], "place": []}
    QBO.submit_cancels = lambda remarks, reason="": (
        calls["cancel"].append((remarks, reason)) or {"ok": True, "stub": True})
    QBO.build_order = lambda code, name, side, qty, price, reason="", **kw: {
        "code": code, "side": side, "qty": qty, "price": price, "reason": reason}
    QBO.submit_sell_orders = lambda orders, reason="": (
        calls["place"].append((orders, reason)) or {"ok": True, "stub": True})
    try:
        cfg_live = dict(cfg)
        cfg_live.update({"mode": "auto_cancel", "allow_place": True})
        st = {"orders": {}, "seen_fills": {}, "reverse_t": {}}
        o_b = _order("sh588180", "buy", 10.00)
        OM.decide_order(o_b, {"price": 10.20, "pre_close": 10.0},
                        OM.trend_metrics(_bars(), 10.20),
                        st["orders"].setdefault(o_b["remark"], {"first_seen": _ts("10:00")}),
                        cfg_live, now_ts=_ts("10:00"), now_hms="10:00")
        # 逐轮喂上行价触发撤单
        for i, px in enumerate([10.02, 10.07, 10.13]):
            OM.run_once(cfg=cfg_live, now_ts=_ts("10:00", i),
                        quotes_override={o_b["code"]: {"price": px, "pre_close": 10.0}},
                        bars_override={o_b["code"]: _bars()},
                        pending_override=[o_b], fills_override={"fills": []},
                        deals_override={"deals": []}, state=st, dry_log=False)
        # 撤单冷却：同一单 25s 内第二次不应再写桥
        n_before = len(calls["cancel"])
        ostate = st["orders"][o_b["remark"]]
        OM._do_cancel(o_b, ostate, "二次撤单测试", cfg_live, _ts("10:02") + 5)
        cooldown_ok = len(calls["cancel"]) == n_before

        o_s = _order("sh588181", "sell", 10.30)
        for i, px in enumerate([10.20, 10.14, 10.08]):
            OM.run_once(cfg=cfg_live, now_ts=_ts("10:00", i),
                        quotes_override={o_s["code"]: {"price": px, "pre_close": 10.0}},
                        bars_override={o_s["code"]: _bars()},
                        pending_override=[o_s], fills_override={"fills": []},
                        deals_override={"deals": []}, state=st, dry_log=False)
        bridge_ok = bool(calls["cancel"]) and bool(calls["place"])
    finally:
        QBO.submit_cancels, QBO.submit_sell_orders, QBO.build_order = (
            orig_cancel, orig_sell, orig_build)

    # 日志核查
    with io.open(SIM_LOG, encoding="utf-8") as f:
        logs = [json.loads(ln) for ln in f if ln.strip()]
    log_ok = len(logs) >= len(cases)
    events = {}
    for r in logs:
        events[r.get("event")] = events.get(r.get("event"), 0) + 1

    print("=== 交易全生命周期离线模拟 ===")
    ok_all = True
    for title, want_act, want_kw, got in cases:
        ok = got[0] == want_act and want_kw in got[1]
        ok_all = ok_all and ok
        print("  %s %-24s 期望=%-7s 实际=%-7s %s"
              % ("✓" if ok else "✗", title, want_act, got[0], got[1][:78]))
    print("  卖单改价：1tick 改价=%.3f（期望 10.079，非 cur*0.995=10.030） %s"
          % (replace_px, "✓" if replace_ok else "✗"))
    print("  斜率窗口：%.1f 分 / %.2f%% / 一致 %.0f%% / 最短观察 %d 秒"
          % (cfg["slope_window_min"], 100 * cfg["slope_min_pct"],
             100 * cfg["slope_min_consistency"], cfg["slope_min_span_sec"]))
    print("  桥接调用：cancel=%d place=%d 冷却拦截=%s  %s"
          % (len(calls["cancel"]), len(calls["place"]), cooldown_ok,
             "✓" if bridge_ok and cooldown_ok else "✗"))
    print("  日志核查：%s 共 %d 条 %s ｜ %s"
          % ("✓" if log_ok else "✗", len(logs), json.dumps(events, ensure_ascii=False), SIM_LOG))
    ok_all = ok_all and bridge_ok and cooldown_ok and log_ok and replace_ok
    print("=== %s ===" % ("全部通过" if ok_all else "存在失败"))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
