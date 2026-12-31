# -*- coding: utf-8 -*-
"""低开正T（先买后卖）实盘闭环（2026-12-27）。

开场时机统计（data/stats_archive/t_588170_fwd_entry_ab.json / t_588170_fwd_entry_final.json，
588170 244 日 1m，120 个低开日）：
  · 09:31 首根 1m 收盘买入 + 止盈 buy+0.010 + 止损 buy-0.006 + 14:45 截止：
    低开 120 日胜 70.8% / 均 +80 元/20000 股；深低开≤-0.85%（85 日）胜 75% / 均 +99 元。
  · 等待 5/10/15/20 分钟或「斜率确认」再买全部更差（低开反弹集中在开盘首分钟），
    故本链路不是 09:30:00 盲买，而是 **09:31 首根 1m 收盘确认 + 严格止损** 入场。

状态机：WAIT_BUY → (买单成交) → WAIT_SELL → DONE
  · 买单 2 分钟未成交 → 撤单放弃（不追价）；
  · 现价跌破 buy*(1-0.006) → 止损卖出（T+0 ETF 当日可卖）；
  · 14:45 截止仍有持仓 → 市价化卖单（cur-0.001）强制了结；
  · 单票每日一次，股数受 sell_qty_range / daily_max_sell_qty / can_use 三重上限约束。

安全：dry=True 只决策不写桥；仅 qmt_live 账户且 TRADE_LIVE 闸由 qmt_bridge_order 控制。
用法：python smalltools/t/etf_forward_t.py [--apply]
"""
from __future__ import print_function

import argparse
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from t import stock_t_profile as STP  # noqa: E402
from t import t_common as TC  # noqa: E402

STATE_PATH = os.path.join(ROOT, "data", "records", "etf_forward_t_state.json")
# 2026-12-28 修：短T出场写的是 data/_short_t_plan.json（short_t_exit.PLAN），
# 原此处写成 data/short_t_plan.json（文件从不存在）→ 计划永远读不到、正T从未入场。
PLAN_PATH = os.path.join(ROOT, "data", "_short_t_plan.json")
MINUTE_PATH = os.path.join(ROOT, "data", "qmt_bridge", "minute_export.json")
HOLDINGS_PATH = os.path.join(ROOT, "data", "holdings.json")
ORDERS_PATH = os.path.join(ROOT, "data", "qmt_bridge", "orders.json")
FILLS_PATH = os.path.join(ROOT, "data", "qmt_bridge", "fills.json")

ENTRY_FROM = TC.FWD_ENTRY_FROM
ENTRY_TO = TC.FWD_ENTRY_TO
MID_ENTRY_FROM = TC.FWD_MID_ENTRY_FROM
MID_ENTRY_TO = TC.FWD_MID_ENTRY_TO
MID_BUY_OFFSET_TICKS = TC.FWD_MID_BUY_OFFSET_TICKS
MID_STOP_DOWN_PCT = TC.FWD_MID_STOP_DOWN_PCT
MID_TAKE_UP_PCT = TC.FWD_MID_TAKE_UP_PCT
BUY_OFFSET_TICKS = TC.FWD_BUY_OFFSET_TICKS
BUY_WAIT_MIN = TC.FWD_BUY_WAIT_MIN
STOP_DOWN_PCT = TC.FWD_STOP_DOWN_PCT
TAKE_UP_PCT = TC.FWD_TAKE_UP_PCT
CUTOFF_HM = TC.reverse_t_cutoff_time()   # 14:45


def _load(p, default):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _dump(p, doc):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _now_hms():
    return time.strftime("%H:%M")


def _minute_close(code):
    """09:31 首根 1m 收盘价（实时分钟桥；无则返回 None）。"""
    bars = (_load(MINUTE_PATH, {}).get("bars") or {})
    for k in (str(code) + ".SH", str(code), "sh" + str(code)):
        bs = bars.get(k)
        if bs and len(bs) >= 2:
            try:
                return float(bs[-1].get("c") or 0) or float(bs[-2].get("c") or 0)
            except Exception:  # noqa: BLE001
                pass
    return 0.0


def _quote(code, overrides=None):
    if overrides and code in overrides:
        return float(overrides[code] or 0)
    return _minute_close(code)


DEAL_STATUS = ("DEAL", "FILLED", "TRADED", "PART_FILLED")
END_STATUS = ("CANCELLED", "FAILED", "BLOCKED", "REJECTED", "EXPIRED", "INVALID")


def _id_to_remark():
    """订单 id → QMT user_order_id（B|/S|/BS|/SS|），用于成交/撤单匹配。"""
    out = {}
    try:
        from live import qmt_bridge_order as QBO
        od = QBO._load(QBO.ORDERS_PATH, {})
        for o in (od.get("orders") or []):
            oid = str(o.get("id") or "")
            if oid:
                out[oid] = QBO.remark_for_order(oid) or ""
    except Exception:  # noqa: BLE001
        pass
    return out


def _as_remark(x, id2rm=None):
    """撤单只接受 remark（user_order_id），传订单 id 时自动换算。"""
    s = str(x or "")
    if not s or s.startswith(("B|", "S|", "BS|", "SS|")):
        return s
    m = id2rm if id2rm is not None else _id_to_remark()
    return m.get(s) or s


def _filled_ids(fills=None, id2rm=None):
    """返回 (已成交集合, 终态失败集合)，同时兼容 PC 订单 id 与 QMT remark。

    QMT WBO.py 真实成交写 `status='DEAL'` + `remark='B|...'/'S|...'`；
    `status='SENT'` 只是已报单，**不能**当作买入成交去挂卖单。
    """
    doc = fills if fills is not None else _load(FILLS_PATH, {})
    rows = doc.get("fills") if isinstance(doc, dict) else doc
    m = id2rm if id2rm is not None else _id_to_remark()
    rm2id = {v: k for k, v in m.items() if v}
    traded, terminal = set(), set()
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        st = str(r.get("status") or "").upper()
        qty = int(r.get("qty") or 0)
        keys = {str(r.get(k) or "") for k in ("id", "remark")} - {""}
        for k in list(keys):
            if m.get(k):
                keys.add(m[k])
            if rm2id.get(k):
                keys.add(rm2id[k])
        # 兼容离线模拟（id+FILLED）与真实 QMT（remark+DEAL）；SENT 无 qty 不算成交
        if st in DEAL_STATUS or qty > 0:
            traded.update(keys)
        if st in END_STATUS:
            terminal.update(keys)
    return traded, terminal


def _new_order(code, name, side, qty, price, reason, sim=None):
    """构造一条低开正T桥接订单，统一交由 qmt_bridge_order.build_order 生成 id/remark。

    tag_prefix='FWD_T' 使监控器能区分正T腿与反T REVT 腿；sim 非 None 时走模拟标记，
    不污染实盘 fills.json。
    """
    from live import qmt_bridge_order as QBO
    return QBO.build_order(str(code)[-6:], name, side, qty, price,
                           reason=reason, sim=sim, tag_prefix="FWD_T")


def _submit(orders, dry=False, reason="低开正T"):
    """按买卖方向把订单写进共享文件桥 orders.json（唯一入口在 qmt_bridge_order）。

    买单走 submit_buy_orders、卖单走 submit_sell_orders；dry=True 只做演算不落盘。
    """
    if not orders or dry:
        return {"ok": True, "submitted": 0, "dry": True}
    from live import qmt_bridge_order as QBO
    if any(str(o.get("side") or "").lower() == "buy" for o in orders):
        return QBO.submit_buy_orders(orders, reason=reason)
    return QBO.submit_sell_orders(orders, reason=reason)


def _cancel(remarks, dry=False, reason="低开正T超时/止损"):
    """按 remark（user_order_id）撤单；QMT 侧只认 remark，故调用方须先做 id→remark 换算。"""
    if not remarks or dry:
        return {"ok": True, "dry": True}
    from live import qmt_bridge_order as QBO
    return QBO.submit_cancels(remarks, reason=reason)


def decide_entry(row, px, now_hms, state, dry=False, fills=None):
    """从短T计划 ETF_FWD 行生成买单 + 初始状态；不满足返回 None。"""
    if not row or row.get("action") != "ETF_FWD":
        return None
    if str(row.get("account") or "") != "qmt_live":
        return None
    c6 = str(row.get("code") or "")[-6:]
    today = time.strftime("%Y-%m-%d")
    if state.get("date") != today:
        state.clear()
        state["date"], state["done"], state["legs"] = today, {}, {}
    if c6 in state.get("done", {}) or c6 in state.get("legs", {}):
        return None
    hms = str(now_hms)
    mid_win = MID_ENTRY_FROM <= hms <= MID_ENTRY_TO
    if not (ENTRY_FROM <= hms <= ENTRY_TO or mid_win):
        return None
    # 2026-12-30：定稿方案票盘中用「当日实时分时」参数为单一事实源，昨收日线仅作参考
    live_auto = False
    try:
        from t import t_auto_params as _AP
        _eff = _AP.effective(c6)
        live_auto = str(_eff.get("calc_mode") or "") == "intraday_live"
        prof = _eff.get("auto") if live_auto else STP.profile(c6)
    except Exception:  # noqa: BLE001
        prof = STP.profile(c6)
    trig = float(prof.get("fwd_buy_below") or 0)
    if trig <= 0 or px <= 0 or px >= trig:
        return None
    tgt_cap = float(prof.get("fwd_sell_price") or 0)
    qr = prof.get("sell_qty_range") or [20000, 40000]
    dmax = int(prof.get("daily_max_sell_qty") or 0)
    qty = int(row.get("fwd_qty") or prof.get("fwd_qty") or qr[0] or 20000)
    if dmax > 0:
        qty = min(qty, dmax)
    qty = min(qty, int(qr[1] or 40000))
    qty = (qty // 100) * 100
    if qty < 100:
        return None
    # 2026-12-28 §272 用户口径：「0.70 以下可以买，但要在低点买，给的是一个范围」
    # 统计（t_588170_fwd_limit_ab_20261228.json，87 低开日）：09:31 直接追买 net=+3599/胜58.6%；
    # 按首根价再下浮 3~4 tick 被动限价挂到 09:40 最优（k=3 net=+6533/胜64.4%，深低开胜70.7%）。
    # 故不追现价，挂 min(触发价, 当前价)-3tick 的低吸限价单，09:40 未成交撤单。
    try:
        from t import t_volume_profile as _VP
        _vr = _VP.intraday_vr(c6, n=int(TC.FWD_VR_WINDOW))
        _off, _vol_note = _VP.adjust_offset(MID_BUY_OFFSET_TICKS if mid_win else BUY_OFFSET_TICKS, _vr)
        _amt = _VP.live_snapshot(c6).get("amount_yi") or 0.0
    except Exception:  # noqa: BLE001
        _vr, _off, _vol_note, _amt = 1.0, (MID_BUY_OFFSET_TICKS if mid_win else BUY_OFFSET_TICKS), "", 0.0
    buy_px = round(min(trig, px) - _off * 0.001, 3)
    # 静态旧参数（昨收锚点）用 -0.010 保守过滤；当日实时分时参数只需确保卖价高于买价
    _min_gap = 0.0 if live_auto else 0.010
    if buy_px <= 0 or (tgt_cap > 0 and buy_px >= tgt_cap - _min_gap):
        return None
    _early = None
    if not mid_win and "0930" <= time.strftime("%H%M") <= "1000":
        try:
            from t import early_absorb as _EA
            _early = _EA.confirm(c6)
        except Exception:  # noqa: BLE001
            _early = None
    if _early and _early.get("ok"):
        # §315 网格最优：09:30~10:00 承接确认正T → +0.8% 止盈 / -0.5% 止损
        sell_px = round(buy_px * (1.0 + float(_early.get("take_profit_pct") or 0.8) / 100.0), 3)
        if tgt_cap > 0:
            sell_px = min(sell_px, tgt_cap)
        stop_px = round(buy_px * (1.0 + float(_early.get("stop_pct") or -0.5) / 100.0), 3)
        win_tag = "早盘承接豁免9:30~10:00"
    elif mid_win:
        # §301 午前窗：下午 +0.3~+0.5% 即高抛（0.004 元@0.683≈+0.59%），不沿用低开窗的 +0.010
        sell_px = round(buy_px + MID_TAKE_UP_PCT, 3)
        if tgt_cap > 0:
            sell_px = min(sell_px, tgt_cap)
        stop_px = round(buy_px * (1.0 - MID_STOP_DOWN_PCT), 3)
    else:
        sell_px = round(max(buy_px + TAKE_UP_PCT, (tgt_cap - 0.002) if tgt_cap > 0 else 0), 3)
        if tgt_cap > 0:
            sell_px = min(sell_px, tgt_cap)
        stop_px = round(buy_px * (1.0 - STOP_DOWN_PCT), 3)
    win_tag = "午前高胜率窗11:10~11:30" if mid_win else "低开窗"
    one = _new_order(c6, row.get("name"), "buy", qty, buy_px,
                     "FWD_T|%s|%.3f<%.3f 低吸限价%.3f %s 额%.2f亿" % (
                         win_tag, px, trig, buy_px, _vol_note, _amt),
                     sim=row.get("live") is False)
    if not one:
        return None
    res = _submit([one], dry=dry, reason="低开正T低吸限价买入")
    print("[低开正T] %s %s 低吸挂买 %d 股 @%.3f（低开%.3f<%.3f，卖%.3f/止损%.3f，%s，额%.2f亿，%s前未成撤单，dry=%s，桥=%s）" % (
        c6, win_tag, qty, buy_px, px, trig, sell_px, stop_px, _vol_note, _amt,
        (MID_ENTRY_TO if mid_win else ENTRY_TO), dry,
        (res or {}).get("route", "?") if isinstance(res, dict) else "?"), flush=True)
    state.setdefault("legs", {})[c6] = {
        "status": "WAIT_BUY", "buy_id": one["id"], "buy_px": buy_px,
        "sell_px": sell_px, "stop_px": stop_px, "qty": qty,
        "trigger": trig, "vr_1m": _vr, "offset_ticks": _off, "amount_yi": _amt,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "ts_epoch": time.time(), "dry": bool(dry),
    }
    return state["legs"][c6]


def live_plan_rows():
    """入场窗口内按最新实时价+2min斜率现算 ETF_FWD 行（不依赖 10 分钟一轮的短T出场）。"""
    holds = _load(HOLDINGS_PATH, []) or []
    if not isinstance(holds, list):
        holds = []
    # 2026-12-30：PC 手工仓清空后，qmt_live 真实持仓事实源为 _qmt_live_positions.json
    # （与 trade_params.build_rows 同源）；否则 live_plan_rows 恒空，正T信号不再按实时价重算。
    if not any(str(h.get("account") or "") == "qmt_live" for h in holds if isinstance(h, dict)):
        try:
            from qmt import qmt_live as _QL
            for _p in (_QL.load() or []):
                holds.append({"code": str(_p.get("code") or "")[-6:],
                              "name": _p.get("name") or "",
                              "qty": int(_p.get("qty") or 0),
                              "can_use": int(_p.get("can_use") or 0),
                              "account": "qmt_live"})
        except Exception:  # noqa: BLE001
            pass
    try:
        from t import rolling_t as _RT
    except Exception:  # noqa: BLE001
        return []
    rows = []
    for h in holds:
        if not isinstance(h, dict):
            continue
        c6 = str(h.get("code") or "")[-6:]
        if len(c6) != 6:
            continue
        if str(h.get("account") or "") != "qmt_live" or h.get("live") is False:
            continue
        if str(h.get("mode") or "").strip().lower() not in ("", "tt", "t"):
            continue
        note = str(h.get("note") or "")
        if h.get("core") or "锁仓" in note or "核心" in note:
            continue
        try:
            fp = _RT.plan_forward_t(h)
        except Exception:  # noqa: BLE001
            continue
        if not fp:
            continue
        rows.append({"code": c6, "name": h.get("name"), "action": "ETF_FWD",
                     "account": "qmt_live", "live": True,
                     "price": fp["price"], "sell_price": fp["sell_price"],
                     "buy_limit": fp.get("buy_limit"),
                     "vr_1m": fp.get("vr_1m"), "offset_ticks": fp.get("offset_ticks"),
                     "amount_yi": fp.get("amount_yi"), "vol_note": fp.get("vol_note"),
                     "fwd_qty": fp["qty"], "user_gate": fp.get("user_gate"),
                     "why": fp["why"]})
    return rows


def _plan_rows(now_hms):
    """入场窗口内优先实时现算，再并入当日短T出场计划文件（去重，实时优先）。"""
    out, seen = [], set()
    hms = str(now_hms)
    if (ENTRY_FROM <= hms <= ENTRY_TO or MID_ENTRY_FROM <= hms <= MID_ENTRY_TO):
        out = live_plan_rows()
        seen = {str(r.get("code") or "")[-6:] for r in out}
    doc = _load(PLAN_PATH, {}) or {}
    ts = str(doc.get("ts") or "")
    if ts[:10] != time.strftime("%Y-%m-%d"):
        return out
    for r in (doc.get("rows") or []):
        if r.get("action") != "ETF_FWD":
            continue
        c6 = str(r.get("code") or "")[-6:]
        if c6 not in seen:
            # 2026-12-31 1m 量价方向分流：无量/上冲段不发正T买单（与 t_signal_push 同源）
            try:
                from t import t_timing_split as _TS
                if _TS.judge(c6).get("action") != "ETF_FWD":
                    continue
            except Exception:  # noqa: BLE001
                pass
            out.append(r)
            seen.add(c6)
    return out


def run_once(dry=False, now_hms=None, quotes=None, fills=None, plan_rows=None, state=None):
    """守护每轮调用：新开正T买单 + 推进已有腿状态。"""
    now_hms = now_hms or _now_hms()
    state = state if state is not None else _load(STATE_PATH, {})
    today = time.strftime("%Y-%m-%d")
    if state.get("date") != today:
        state = {"date": today, "done": {}, "legs": {}}
    state.setdefault("done", {})
    state.setdefault("legs", {})
    id2rm = _id_to_remark()
    filled_ids, failed_ids = _filled_ids(fills, id2rm=id2rm)
    changed = False
    # ① 推进已有腿
    for c6, leg in list(state["legs"].items()):
        st = leg.get("status")
        if st == "WAIT_BUY":
            if leg.get("buy_id") in filled_ids:
                # 买单真实成交（DEAL/FILLED，非 SENT）→ 挂止盈卖单（T+0 ETF 当日可卖）
                _so = _new_order(c6, "", "sell", leg["qty"], leg["sell_px"],
                                 "FWD_T|SELL|买%.3f止盈%.3f止损%.3f" % (
                                     leg["buy_px"], leg["sell_px"], leg["stop_px"]),
                                 sim=leg.get("dry"))
                if _so:
                    leg["sell_id"] = _so["id"]
                    _submit([_so], dry=dry or leg.get("dry"), reason="低开正T止盈卖出")
                leg["status"] = "WAIT_SELL"
                changed = True
            elif leg.get("buy_id") in failed_ids:
                leg["status"] = "DONE"; leg["end"] = "buy_failed"
                state["done"][c6] = leg["end"]
                changed = True
            elif time.time() - float(leg.get("ts_epoch") or time.time()) > BUY_WAIT_MIN * 60:
                _cancel([_as_remark(leg.get("buy_id"), id2rm)],
                        dry=dry or leg.get("dry"), reason="低开正T买单%.0f分钟未成交" % BUY_WAIT_MIN)
                leg["status"] = "DONE"; leg["end"] = "buy_timeout"
                state["done"][c6] = leg["end"]
                changed = True
        elif st == "WAIT_SELL":
            if leg.get("sell_id") in filled_ids:
                leg["status"] = "DONE"; leg["end"] = "take_profit"
                state["done"][c6] = leg["end"]
                changed = True
                continue
            px = _quote(c6, quotes)
            hit_stop = px > 0 and px <= float(leg.get("stop_px") or 0)
            hit_cutoff = now_hms >= CUTOFF_HM
            sell_failed = leg.get("sell_id") in failed_ids
            if hit_stop or hit_cutoff or sell_failed:
                if hit_stop or hit_cutoff:
                    _cancel([_as_remark(leg.get("sell_id"), id2rm)], dry=dry or leg.get("dry"),
                            reason="低开正T止损" if hit_stop else "低开正T截止")
                exit_px = TC.sell_replace_price(px, tick=0.001) if px > 0 else 0.0
                _eo = _new_order(c6, "", "sell", leg["qty"], exit_px,
                                 "FWD_T|%s|%.3f" % (
                                     "止损" if hit_stop else ("挂单失败重挂" if sell_failed else "截止"),
                                     exit_px),
                                 sim=leg.get("dry")) if exit_px > 0 else None
                _sub = _submit([_eo], dry=dry or leg.get("dry"), reason="低开正T止损/截止离场") if _eo else None
                _sub_rejected = isinstance(_sub, dict) and isinstance(_sub.get("ok"), list) \
                    and not _sub["ok"] and bool(_sub.get("rejected"))
                if _eo and not _sub_rejected:
                    leg["sell_id"] = _eo["id"]
                    if sell_failed and not hit_stop and not hit_cutoff:
                        leg["sell_retry"] = int(leg.get("sell_retry") or 0) + 1
                        if leg["sell_retry"] <= 2:
                            leg["status"] = "WAIT_SELL"
                            changed = True
                            continue
                else:
                    # 边界：无实时价或离场单被拒时不能标 DONE（否则持仓无人管），保留 WAIT_SELL 重试
                    leg["exit_retry"] = int(leg.get("exit_retry") or 0) + 1
                    if leg["exit_retry"] <= 3:
                        leg["status"] = "WAIT_SELL"
                        changed = True
                        continue
                leg["status"] = "DONE"
                leg["end"] = "stop_loss" if hit_stop else ("cutoff" if hit_cutoff else "sell_failed")
                state["done"][c6] = leg["end"]
                changed = True
    # ② 新开（仅 09:31~09:35）
    if plan_rows is None:
        plan_rows = _plan_rows(now_hms)
    for row in plan_rows:
        if row.get("action") != "ETF_FWD":
            continue
        c6 = str(row.get("code") or "")[-6:]
        if c6 in state["done"] or c6 in state["legs"]:
            continue
        px = _quote(c6, quotes)
        if decide_entry(row, px, now_hms, state, dry=dry, fills=fills):
            changed = True
    if changed:
        _dump(STATE_PATH, state)
    return state


def simulate():
    """离线全场景模拟（不写真实桥/生产状态）：入场 / 止盈 / 止损 / 买单超时 / 截止 / 每日一次。"""
    global PLAN_PATH, STATE_PATH
    _old_state, _old_plan = STATE_PATH, PLAN_PATH
    from live import short_t_exit as _STE
    assert os.path.basename(_old_plan) == os.path.basename(_STE.PLAN), "计划文件口径不一致"
    _sim_state = os.path.join(ROOT, "data", "_sim_fwd_state.json")
    STATE_PATH, PLAN_PATH = _sim_state, os.path.join(ROOT, "data", "_sim_fwd_plan.json")
    try:
        return _simulate_inner()
    finally:
        STATE_PATH, PLAN_PATH = _old_state, _old_plan
        for _p in (_sim_state, PLAN_PATH):
            try:
                os.remove(_p)
            except OSError:
                pass


def _simulate_inner():
    row = {"code": "588170", "name": "科创半导体ETF华夏", "action": "ETF_FWD",
           "account": "qmt_live", "fwd_qty": 20000, "live": True}
    # 场景1：09:31 低开 0.695 → 低吸限价 0.692 → 成交 → 止盈卖 0.702
    st = {"date": "2026-12-28", "done": {}, "legs": {}}
    leg = decide_entry(row, 0.695, "09:31", st, dry=True)
    assert leg and leg["status"] == "WAIT_BUY" and leg["qty"] == 20000
    leg["ts_epoch"] = time.time()
    s2 = run_once(dry=True, now_hms="09:32", quotes={"588170": 0.700},
                  fills={"fills": [{"id": leg["buy_id"], "status": "FILLED", "qty": 20000}]},
                  plan_rows=[], state=st)
    assert s2["legs"]["588170"]["status"] == "WAIT_SELL"
    s3 = run_once(dry=True, now_hms="10:00", quotes={"588170": 0.712},
                  fills={"fills": [{"id": leg["buy_id"], "status": "FILLED", "qty": 20000},
                                   {"id": leg["sell_id"], "status": "FILLED", "qty": 20000}]},
                  plan_rows=[], state=s2)
    assert s3["legs"]["588170"]["end"] == "take_profit"
    # 场景2：当日二次触发被拒
    assert decide_entry(row, 0.690, "09:32", s3, dry=True) is None
    # 场景3：止损离场
    s4 = {"date": "2026-12-28", "done": {}, "legs": {}}
    l4 = decide_entry(row, 0.695, "09:31", s4, dry=True)
    l4["ts_epoch"] = time.time()
    s4 = run_once(dry=True, now_hms="09:33", quotes={"588170": 0.690},
                  fills={"fills": [{"id": l4["buy_id"], "status": "FILLED", "qty": 20000}]},
                  plan_rows=[], state=s4)
    _stop4 = float(l4["stop_px"])
    s5 = run_once(dry=True, now_hms="09:34", quotes={"588170": round(_stop4 - 0.001, 3)},
                  fills={"fills": [{"id": l4["buy_id"], "status": "FILLED", "qty": 20000}]},
                  plan_rows=[], state=s4)
    assert s5["legs"]["588170"]["end"] == "stop_loss"
    # 场景4：买单 2 分钟未成交 → 撤单
    s6 = {"date": "2026-12-28", "done": {}, "legs": {}}
    l6 = decide_entry(row, 0.695, "09:31", s6, dry=True)
    l6["ts_epoch"] = time.time() - (BUY_WAIT_MIN * 60 + 1)
    s7 = run_once(dry=True, now_hms="09:34", quotes={"588170": 0.695},
                  fills={"fills": []}, plan_rows=[], state=s6)
    assert s7["legs"]["588170"]["end"] == "buy_timeout"
    # 场景5：14:45 截止强制了结
    s8 = {"date": "2026-12-28", "done": {}, "legs": {}}
    l8 = decide_entry(row, 0.695, "09:31", s8, dry=True)
    l8["ts_epoch"] = time.time()
    s8 = run_once(dry=True, now_hms="09:32", quotes={"588170": 0.700},
                  fills={"fills": [{"id": l8["buy_id"], "status": "FILLED", "qty": 20000}]},
                  plan_rows=[], state=s8)
    s9 = run_once(dry=True, now_hms="14:45", quotes={"588170": 0.705},
                  fills={"fills": []}, plan_rows=[], state=s8)
    assert s9["legs"]["588170"]["end"] == "cutoff"
    # 场景6：真实 QMT 口径（SENT 无 qty 不触发卖单；DEAL + remark 才推进）
    s10 = {"date": "2026-12-28", "done": {}, "legs": {}}
    l10 = decide_entry(row, 0.695, "09:31", s10, dry=True)
    l10["ts_epoch"] = time.time()
    s11 = run_once(dry=True, now_hms="09:31", quotes={"588170": 0.696},
                   fills={"fills": [{"status": "SENT", "id": l10["buy_id"]}]},
                   plan_rows=[], state=s10)
    assert s11["legs"]["588170"]["status"] == "WAIT_BUY"   # 仅 SENT，不能提前挂卖
    rm10 = _as_remark(l10["buy_id"])
    s12 = run_once(dry=True, now_hms="09:32", quotes={"588170": 0.700},
                   fills={"fills": [{"status": "SENT", "id": l10["buy_id"]},
                                    {"status": "DEAL", "remark": rm10,
                                     "qty": 20000, "side": "buy"}]},
                   plan_rows=[], state=s11)
    assert s12["legs"]["588170"]["status"] == "WAIT_SELL"
    # 场景7：计划文件能读到当日 ETF_FWD 行（路径一致性在 simulate() 入口断言）
    _dump(PLAN_PATH, {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                      "rows": [row, {"code": "600000", "action": "HOLD"}]})
    _pr = _plan_rows("09:32")
    assert any(r.get("code") == "588170" and r.get("action") == "ETF_FWD" for r in _pr)
    print("=== 低开正T闭环离线模拟 7/7 通过 ===")
    print("  低吸限价挂买 min(触发价,09:31价)-%dtick → 卖 +%.3f / 止损 -%.1f%%（20000股，每日1次，%s~%s挂单，14:45截止）" % (
        BUY_OFFSET_TICKS, TAKE_UP_PCT, 100 * STOP_DOWN_PCT, ENTRY_FROM, ENTRY_TO))
    print("  真实桥口径：SENT 不推进；DEAL+remark 推进；撤单自动 id→remark；失败终态重挂")
    print("  计划口径：与 short_t_exit.PLAN 同文件 + 入场窗口实时现算，读到当日 ETF_FWD")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真实写桥（默认仅 dry 模拟）")
    ap.add_argument("--sim", action="store_true", help="跑离线全场景模拟")
    a = ap.parse_args()
    if a.sim or not a.apply:
        sys.exit(simulate())
    sys.exit(0 if run_once(dry=False) else 1)
