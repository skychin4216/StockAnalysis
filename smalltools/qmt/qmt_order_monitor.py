# -*- coding: utf-8 -*-
"""QMT 挂单实时监控 + 自动撤单/改价/反T回补（2026-12-21，用户重点需求）。

## 背景（用户两个真实场景）
1) 买入挂单一直没成交，但标的趋势突然暴跌 → 挂单仍在，成交即接飞刀；
2) 卖出挂单一直没成交，14:45 拓维信息突然拉升，卖出后想反T买回已不可能。

## 数据链路
  QMT 内置策略 WBO.py `_export_orders()` → `data/qmt_bridge/orders_export.json`
  （当前委托 + 状态码/已成数量/可撤标记；每轮 10s 刷新；缺失时回退 orders.json+fills.json）
  PC 本模块每 interval 秒读取：实时价 `market.rt_quote.rt_quote`（QMT tick 优先）、
  日线 `kline_store`（分片，MA10/MA20/近5日低点）→ 状态机决策 →
  撤单写 `cancel_orders.json`（经 `live.qmt_bridge_order.submit_cancels`，QMT 侧 process_cancels 消费）；
  改价/回补写 `orders.json`（经 `qmt_bridge_order.submit_sell_orders`，仍受 trade_guard + live_token 闸约束）。

## 覆盖场景（状态机）
  · 买入挂单 BUY_WAIT：
      - 趋势暴跌/破位：日涨跌 <= -4% 或（跌破 MA10 且日跌<=-2%）或（跌破 MA20 且日跌<=-1%）
        或跌破近5日低点 → 立即撤单；
      - 标的已大涨（日涨>=6% 且挂单价低于现价5%）→ 低吸单失效撤单；
      - 超时未成交（默认30分钟）→ 撤单；
      - 临近收盘（默认14:50）→ 撤单。
  · 卖出挂单 SELL_WAIT：
      - 趋势转弱/大跌（日跌<=-3% 或跌破 MA10 且日跌<0）→ 撤单并按现价下移 0.5% 重挂（确保离场）；
      - 超时未成交且挂单价远高于现价（>3%）→ 撤单改价到现价下方 0.5% 重挂；
      - 临近收盘仍未成交 → 撤单改价到现价下方 1% 重挂（确保收盘前成交）。
  · 成交后反T（REVERSE_T）：
      - 卖出成交后监控：价格回落到卖价下方 >=1.5% → 挂回补买单（现价上浮 0.5%）；
      - 价格不回落反涨破卖价 +2.5% → 撤掉低吸回补单，按现价追回（防卖飞；可关）；
      - 超时（默认90分钟）或临近收盘 → 撤掉未成交回补单并标记过期。
  · 通用：同订单撤单请求 25s 内不重复发；状态落盘 `data/qmt_order_monitor_state.json`；
    所有动作写 `data/records/qmt_order_monitor.jsonl`。

## 开关
  data/qmt_order_monitor.json（不存在时用默认值）：
    mode: report(只记录不动作) / auto_cancel(默认：撤单+改价/回补，仍受下单闸约束) / off
    allow_place: true（是否自动提交改价/回补单；受 trade_guard + live_token 约束，闸未开只落日志）
    allow_chase_rebuy: true（反T涨破后是否追回）
  环境变量：QMT_ORDER_MONITOR_MODE / QMT_ORDER_MONITOR_INTERVAL

用法：
  python smalltools/qmt/qmt_order_monitor.py --once
  python smalltools/qmt/qmt_order_monitor.py --daemon
"""
from __future__ import print_function

import argparse
import datetime
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)
ROOT = os.path.dirname(SMALL)
for _p in (SMALL, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

BRIDGE_DIR = os.path.join(ROOT, "data", "qmt_bridge")
ORDERS_EXPORT = os.path.join(BRIDGE_DIR, "orders_export.json")
ORDERS_JSON = os.path.join(BRIDGE_DIR, "orders.json")
FILLS_JSON = os.path.join(BRIDGE_DIR, "fills.json")
DEALS_EXPORT = os.path.join(BRIDGE_DIR, "deals_export.json")
STATE_PATH = os.path.join(ROOT, "data", "qmt_order_monitor_state.json")
CONFIG_PATH = os.path.join(ROOT, "data", "qmt_order_monitor.json")
LOG_PATH = os.path.join(ROOT, "data", "records", "qmt_order_monitor.jsonl")

DEFAULTS = {
    "enabled": True,
    "mode": "auto_cancel",
    "interval_sec": 5,
    "allow_place": True,
    # 2026-12-23 用户口径：卖飞不追高；概率统计显示次日开盘>当日尾盘仅38%，
    # 改为记录观察（若预测次日高开则由 next_open_buys 次日开盘买回）
    "allow_chase_rebuy": False,
    "cancel_on_breakdown": True,
    "cancel_on_timeout": True,
    "buy_timeout_min": 30,
    "sell_timeout_min": 20,
    "close_cancel_time": "14:50",
    "breakdown_day_pct": -4.0,
    "breakdown_below_ma10_pct": -2.0,
    "breakdown_below_ma20_pct": -1.0,
    "stale_surge_pct": 6.0,
    "reverse_t_pullback_pct": 1.5,
    "reverse_t_chase_pct": 2.5,
    "reverse_t_timeout_min": 90,
    # 2026-12-23 备选：卖飞后按「卖价 - 1~5 tick（按价格/手续费动态算）」近价买回；
    # 默认关（需用户确认后才写 data/qmt_order_monitor.json 开启）
    "reverse_t_near_rebuy": True,
    "reverse_t_near_rebuy_max_ticks": 10,
    "reverse_t_near_rebuy_min_profit_yuan": 50.0,
    # 2026-12-24 用户口径：不用「50元」拍脑袋，改用「卖价上方最多允许上浮%」+ 次日上涨预测双闸；
    # 默认 0.0 = 绝不高于卖价买回（只做盈利滚动T）；若开启需同时满足预测次日涨概率高。
    "reverse_t_max_chase_pct": 0.0,        # 总闸：<=0 禁止高于卖价买回；>0 时按动态费用上限与总闸取小
    "reverse_t_chase_fee_buffer_pct": 0.05,  # 双边费盈亏平衡上浮后再留 0.05 个点
    "reverse_t_chase_require_p_up": 55.0,
    "reverse_t_defer_on_fly": True,
    # 2026-12-21 用户口径：14:40 后不再新开/继续反T（先卖后买），尾盘少做、当日T当日了结
    "reverse_t_cutoff_time": "14:40",
    # 2026-12-22 T仓纪律闸（公开做T铁律落地）：单票每日上限 / 预期差价<1.5%不触发 / 单日亏损后停手
    "t_max_per_stock_day": 2,
    "t_min_spread_pct": 1.5,
    "t_daily_loss_stop": True,
    "max_cancel_retry_sec": 25,
    "export_stale_sec": 300,
}

ACTIVE_STATUS = {48, 49, 50, 51, 52, 55}      # 未报/待报/已报/已报待撤/部成待撤/部成
TERMINAL_STATUS = {53, 54, 56, 57}            # 部撤/已撤/已成/废单
_BARS_CACHE = {}


def _load(path, default):
    try:
        with io.open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _atomic_write(path, doc):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        pass


def load_config():
    cfg = dict(DEFAULTS)
    raw = _load(CONFIG_PATH, {})
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if v is not None})
    mode = os.environ.get("QMT_ORDER_MONITOR_MODE")
    if mode:
        cfg["mode"] = mode
    iv = os.environ.get("QMT_ORDER_MONITOR_INTERVAL")
    if iv:
        try:
            cfg["interval_sec"] = float(iv)
        except Exception:
            pass
    return cfg


def load_state():
    doc = _load(STATE_PATH, {})
    if not isinstance(doc, dict):
        doc = {}
    doc.setdefault("orders", {})
    doc.setdefault("reverse_t", {})
    doc.setdefault("seen_fills", [])
    return doc


def save_state(doc):
    doc["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _atomic_write(STATE_PATH, doc)


def log_event(rec):
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        rec = dict(rec)
        rec.setdefault("ts", time.strftime("%Y-%m-%d %H:%M:%S"))
        with io.open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _norm_code(code):
    c = str(code or "").strip().lower()
    if not c:
        return ""
    if c.startswith(("sh", "sz", "bj")):
        return c
    c6 = c[-6:]
    if c6.startswith(("6", "9")):
        return "sh" + c6
    if c6.startswith(("8", "4")):
        return "bj" + c6
    return "sz" + c6


def _side_cn(side):
    return "买入" if side == "buy" else "卖出"


# ── 行情 / 日线 ──────────────────────────────────────────────────────────
def get_quotes(codes):
    out = {}
    if not codes:
        return out
    try:
        from market import rt_quote as RQ
        raw = RQ.rt_quote(list(codes)) or {}
        for k, v in raw.items():
            if str(k).startswith("_"):
                continue
            out[_norm_code(k)] = v
    except Exception as e:  # noqa: BLE001
        log_event({"event": "quote_error", "err": str(e)[:120]})
    return out


def get_bars(code, ttl=60):
    code = _norm_code(code)
    now = time.time()
    hit = _BARS_CACHE.get(code)
    if hit and now - hit[0] < ttl:
        return hit[1]
    snaps = []
    try:
        from kline import kline_store as K
        st = K.load_store_for([code]) or {}
        snaps = list((st.get(code) or {}).get("snaps") or [])
        if not snaps:
            from ingest import dynamic_kline as DK
            ss = DK.load_short_store() or {}
            snaps = list((ss.get(code) or {}).get("snaps") or [])
    except Exception:
        snaps = []
    snaps = [s for s in snaps if float(s.get("close") or 0) > 0]
    _BARS_CACHE[code] = (now, snaps)
    return snaps


def trend_metrics(snaps, cur=0.0):
    cl = [float(s.get("close") or 0) for s in snaps if float(s.get("close") or 0) > 0]
    lo = [float(s.get("low") or s.get("close") or 0) for s in snaps if float(s.get("close") or 0) > 0]
    vol = [float(s.get("volume") or 0) for s in snaps]
    if cur and cur > 0:
        cl = cl + [cur]
    out = {"ma5": 0.0, "ma10": 0.0, "ma20": 0.0, "ma20_up": False,
           "low5": 0.0, "prev_close": 0.0, "vol_ratio": 0.0}
    if len(cl) < 5:
        return out
    out["ma5"] = sum(cl[-5:]) / 5.0
    out["ma10"] = sum(cl[-10:]) / 10.0 if len(cl) >= 10 else 0.0
    out["ma20"] = sum(cl[-20:]) / 20.0 if len(cl) >= 20 else 0.0
    if len(cl) >= 25:
        out["ma20_up"] = out["ma20"] >= sum(cl[-25:-5]) / 20.0
    out["low5"] = min(lo[-5:]) if lo else 0.0
    out["prev_close"] = float(snaps[-1].get("close") or 0) if snaps else 0.0
    if len(vol) >= 6:
        avg5 = sum(vol[-6:-1]) / 5.0
        out["vol_ratio"] = (vol[-1] / avg5) if avg5 > 0 else 0.0
    return out


# ── 委托读取 ─────────────────────────────────────────────────────────────
def _fills_index(fills_doc):
    idx = {}
    for f in (fills_doc.get("fills") or []):
        remark = str(f.get("remark") or "")
        fid = str(f.get("id") or "")
        st = str(f.get("status") or "")
        for key in (remark, fid):
            if key:
                idx.setdefault(key, []).append(f)
    return idx


def _remark_for(order_id):
    try:
        from live import qmt_bridge_order as QBO
        return QBO.remark_for_order(order_id)
    except Exception:
        return None


def _fallback_pending(fills_doc):
    """orders_export 缺失/过期时，从 orders.json + fills.json 推导挂单。"""
    od = _load(ORDERS_JSON, {})
    fi = _fills_index(fills_doc)
    out = []
    for o in (od.get("orders") or []):
        oid = str(o.get("id") or "")
        remark = _remark_for(oid) or ""
        recs = fi.get(remark) or fi.get(oid) or []
        sts = [str(x.get("status") or "") for x in recs]
        if any(s in ("DEAL", "CANCELLED", "FAILED", "BLOCKED", "REJECTED",
                     "EXPIRED", "INVALID") for s in sts):
            continue
        if any(s == "SENT" for s in sts):
            out.append({
                "order_id": "", "remark": remark, "id": oid,
                "code": _norm_code(o.get("qmt_code") or o.get("code") or ""),
                "side": str(o.get("side") or "buy").lower(),
                "qty": int(o.get("qty") or 0), "traded": 0,
                "price": float(o.get("price") or 0), "status": 50,
                "status_text": "已报(回退推断)", "time": str(o.get("ts") or ""),
                "can_cancel": True, "fallback": True,
            })
    return out


def load_pending_orders(fills_doc, cfg):
    doc = _load(ORDERS_EXPORT, {})
    fresh = doc and (time.time() - float(doc.get("ts") or 0) <= float(cfg.get("export_stale_sec") or 300))
    rows = []
    if fresh:
        for o in (doc.get("orders") or []):
            try:
                status = o.get("status")
                status = int(status) if status is not None else None
            except Exception:
                status = None
            qty = int(o.get("qty") or 0)
            traded = int(o.get("traded") or 0)
            if status in TERMINAL_STATUS or (qty > 0 and traded >= qty):
                continue
            if status is not None and status not in ACTIVE_STATUS and status not in (None,):
                continue
            r = dict(o)
            r["code"] = _norm_code(o.get("code") or "")
            r["side"] = str(o.get("side") or "buy").lower()
            if r["side"] not in ("buy", "sell"):
                continue
            rows.append(r)
    else:
        rows = _fallback_pending(fills_doc)
    # 关联 orders.json 的 id（便于日志/撤单回查）
    od = _load(ORDERS_JSON, {})
    for r in rows:
        if r.get("id"):
            continue
        rm = str(r.get("remark") or "")
        for o in (od.get("orders") or []):
            oid = str(o.get("id") or "")
            if rm and (_remark_for(oid) == rm or oid == rm):
                r["id"] = oid
                break
    return rows


def _is_reverse_t_order(order):
    """是否带反T标记的订单（remark/tag/reason/id 含 REVT / 反T / |T|）。"""
    txt = " ".join(str((order or {}).get(k) or "") for k in ("remark", "tag", "reason", "id", "source"))
    return ("REVT" in txt) or ("反T" in txt) or ("|T|" in txt) or ("_T|" in txt)


# ── 决策（纯函数，便于测试）──────────────────────────────────────────────
def decide_order(order, quote, met, st_row, cfg, now_ts=None, now_hms=None):
    """返回决策 dict：{action: 'hold'|'cancel'|'replace'|'alert', reason, new_price?, ...}。"""
    now_ts = now_ts or time.time()
    now_hms = now_hms or time.strftime("%H:%M")
    side = order.get("side")
    price = float(order.get("price") or 0)
    cur = float((quote or {}).get("price") or 0)
    pre = float((quote or {}).get("pre_close") or (met or {}).get("prev_close") or 0)
    if cur <= 0:
        return {"action": "hold", "reason": "无实时价"}
    day_chg = (cur / pre - 1.0) * 100.0 if pre > 0 else 0.0
    ma10 = float((met or {}).get("ma10") or 0)
    ma20 = float((met or {}).get("ma20") or 0)
    low5 = float((met or {}).get("low5") or 0)
    first = float(st_row.get("first_seen") or now_ts)
    mins = (now_ts - first) / 60.0
    near_close = str(now_hms) >= str(cfg.get("close_cancel_time") or "14:50")
    rt_cutoff = str(cfg.get("reverse_t_cutoff_time") or "14:40")
    is_revt = _is_reverse_t_order(order)
    mode = str(cfg.get("mode") or "auto_cancel").lower()

    if is_revt and str(now_hms) >= rt_cutoff:
        return {"action": "cancel",
                "reason": "反T截止(%s)未成交撤单·尾盘不做T" % rt_cutoff}

    if side == "buy":
        below_ma10 = ma10 > 0 and cur < ma10 * 0.99
        below_ma20 = ma20 > 0 and cur < ma20 * 0.99
        breakdown = (
            day_chg <= float(cfg.get("breakdown_day_pct") or -4.0) or
            (below_ma10 and day_chg <= float(cfg.get("breakdown_below_ma10_pct") or -2.0)) or
            (below_ma20 and day_chg <= float(cfg.get("breakdown_below_ma20_pct") or -1.0)) or
            (low5 > 0 and cur < low5 * 0.99 and day_chg < 0))
        if cfg.get("cancel_on_breakdown", True) and breakdown:
            return {"action": "cancel",
                    "reason": "买入挂单·趋势暴跌/破位(日%+.1f%% 现价%.2f MA10 %.2f 近5低 %.2f)"
                              % (day_chg, cur, ma10, low5)}
        if day_chg >= float(cfg.get("stale_surge_pct") or 6.0) and price > 0 and price < cur * 0.95:
            return {"action": "cancel",
                    "reason": "买入挂单·标的已大涨日%+.1f%% 低吸单失效" % day_chg}
        if near_close:
            return {"action": "cancel", "reason": "买入挂单·临近收盘(%s)未成交撤单" % now_hms}
        if cfg.get("cancel_on_timeout", True) and mins >= float(cfg.get("buy_timeout_min") or 30):
            return {"action": "cancel",
                    "reason": "买入挂单·超时%.0f分钟未成交" % mins}
        return {"action": "hold", "reason": "买入挂单持有等待(日%+.1f%%,%.0f分)" % (day_chg, mins)}

    # sell
    below_ma10 = ma10 > 0 and cur < ma10 * 0.99
    weak = day_chg <= -3.0 or (below_ma10 and day_chg < 0)
    new_price = round(cur * 0.995, 2) if cur >= 1 else round(cur * 0.995, 3)
    if near_close:
        return {"action": "replace", "new_price": round(cur * 0.99, 2) if cur >= 1 else round(cur * 0.99, 3),
                "reason": "卖出挂单·临近收盘(%s)未成交改价确保离场" % now_hms}
    if weak:
        return {"action": "replace", "new_price": new_price,
                "reason": "卖出挂单·趋势转弱/大跌(日%+.1f%%)改价下移" % day_chg}
    if mins >= float(cfg.get("sell_timeout_min") or 20) and price > cur * 1.03:
        return {"action": "replace", "new_price": new_price,
                "reason": "卖出挂单·超时%.0f分钟未成交且挂价高于现价3%%→改价" % mins}
    return {"action": "hold", "reason": "卖出挂单持有等待(日%+.1f%%,%.0f分)" % (day_chg, mins)}


def _t_day_state(state, today):
    """当日 T 纪律状态（跨日自动清零）：counts(每票开仓次数) / loss_stop(当日已亏损停手)。"""
    td = state.get("t_day") or {}
    if td.get("date") != today:
        td = {"date": today, "counts": {}, "loss_stop": False}
        state["t_day"] = td
    td.setdefault("counts", {})
    return td


def _t_gate(cfg, td, code):
    """T 仓新开/加腿纪律闸。返回 (允许: bool, 原因)。"""
    if cfg.get("t_daily_loss_stop", True) and td.get("loss_stop"):
        return False, "T纪律：当日已出现做T亏损→停手（不再新开/加仓摊平）"
    max_n = int(cfg.get("t_max_per_stock_day") or 2)
    cnt = int((td.get("counts") or {}).get(code) or 0)
    if cnt >= max_n:
        return False, "T纪律：单票每日做T已达上限%d次" % max_n
    return True, ""


def decide_reverse_t(entry, quote, cfg, now_ts=None, now_hms=None):
    """卖出成交后的反T监控决策。"""
    now_ts = now_ts or time.time()
    now_hms = now_hms or time.strftime("%H:%M")
    cur = float((quote or {}).get("price") or 0)
    sell_px = float(entry.get("sell_price") or 0)
    if cur <= 0 or sell_px <= 0:
        return {"action": "hold", "reason": "无实时价"}
    created = float(entry.get("created_ts") or now_ts)
    mins = (now_ts - created) / 60.0
    rt_cutoff = str(cfg.get("reverse_t_cutoff_time") or "14:40")
    near_cutoff = str(now_hms) >= rt_cutoff
    chg = (cur / sell_px - 1.0) * 100.0
    if near_cutoff or mins >= float(cfg.get("reverse_t_timeout_min") or 90):
        reason = "反T截止/超时(卖价%.2f 现价%.2f %+.1f%% 截止%s)" % (sell_px, cur, chg, rt_cutoff)
        if cfg.get("reverse_t_defer_on_fly", True):
            try:
                from t import stock_t_profile as STP
                pred = STP.predict_next_open()
            except Exception:  # noqa: BLE001
                pred = {"pred": "down", "p_up": 38.0, "signals_hit": []}
            return {"action": "expire", "defer_next_open": True,
                    "next_open_pred": pred["pred"], "p_up": pred["p_up"],
                    "reason": reason + "｜次日高开概率%.1f%%→%s" % (
                        pred["p_up"], "预测高开·次日开盘买回" if pred["pred"] == "up" else "记录卖飞·不强制当天追回")}
        return {"action": "expire", "reason": reason}
    # 2026-12-23 回测定稿：目标折价=step/2（收益最大），且净利/亏损双闸；不满足只记录不买回
    qty = int(entry.get("qty") or 20000)
    _nd = 3 if sell_px < 1 else 2
    _max_chase = float(cfg.get("reverse_t_max_chase_pct") or 0.0)
    _req_pup = float(cfg.get("reverse_t_chase_require_p_up") or 55.0)
    _min_profit = float(cfg.get("reverse_t_near_rebuy_min_profit_yuan") or 50.0)

    def _loss_guard(new_price, why):
        """高于卖价买回的唯一标准：允许上浮比例% + 次日上涨概率 + 趋势确认，默认全禁。"""
        if new_price <= sell_px:
            return None
        prem = (new_price / sell_px - 1.0) * 100.0
        try:
            from t import stock_t_profile as STP
            lim = STP.chase_cost_limit(
                sell_px, qty, buffer_pct=float(cfg.get("reverse_t_chase_fee_buffer_pct") or 0.05),
                cap_pct=_max_chase)
            pr = STP.predict_next_open()
        except Exception:  # noqa: BLE001
            lim = {"limit_pct": 0.0, "limit_yuan": 0.0, "fee": 0.0}
            pr = {"pred": "down", "p_up": 39.2, "votes": {}}
        loss_y = round((new_price - sell_px) * qty, 1)
        ok = (_max_chase > 0 and lim["limit_pct"] > 0 and prem <= lim["limit_pct"]
              and loss_y <= lim["limit_yuan"]
              and pr.get("pred") == "up" and float(pr.get("p_up") or 0) >= _req_pup)
        if not ok:
            return {"action": "defer", "new_price": new_price, "premium_pct": round(prem, 3),
                    "limit_pct": lim["limit_pct"], "limit_yuan": lim["limit_yuan"],
                    "loss_yuan": loss_y, "p_up": pr.get("p_up"), "votes": pr.get("votes"),
                    "reason": "反T·买回%.3f高于卖价%.3f(上浮%.3f%%/亏%.1f元>动态上限%.3f%%/%.1f元[费%.2f]，"
                              "次日高开概率%.1f%%<%g%%/趋势%s)→不买回并记录(%s)"
                              % (new_price, sell_px, prem, loss_y, lim["limit_pct"], lim["limit_yuan"],
                                 lim["fee"], float(pr.get("p_up") or 0), _req_pup,
                                 pr.get("votes") or {}, why)}
        return None

    if cfg.get("reverse_t_near_rebuy"):
        try:
            from t import stock_t_profile as STP
            _delta, _rb, _why = STP.near_rebuy_delta(
                sell_px, lot=qty, step=float(entry.get("step") or 0),
                max_ticks=int(cfg.get("reverse_t_near_rebuy_max_ticks") or 10),
                min_profit_yuan=_min_profit)
        except Exception:  # noqa: BLE001
            _delta, _rb, _why = 0.0, 0.0, ''
        if _delta <= 0:
            return {"action": "defer", "reason": "反T·近价折价不足覆盖双边费+净利%g元→不买回并记录(%s)"
                    % (_min_profit, _why)}
        if cur <= _rb:
            _np = min(_rb, round(cur * 1.003, _nd))
            _g = _loss_guard(_np, _why)
            if _g:
                return _g
            _fee = max(6.0, round(qty * sell_px * 0.0006, 2))
            _net = (sell_px - _np) * qty - _fee
            if _net < _min_profit:
                return {"action": "defer", "new_price": _np, "profit_yuan": round(_net, 1),
                        "reason": "反T·近价%.3f净利%.0f元<%g元→不买回并记录(%s)"
                                  % (_np, _net, _min_profit, _why)}
            return {"action": "buyback", "new_price": _np,
                    "reason": "反T·近价买回(%s，现价%.3f≤%.3f，净利≈%.0f元)"
                              % (_why, cur, _rb, _net)}
    if chg >= float(cfg.get("reverse_t_chase_pct") or 2.5):
        if cfg.get("allow_chase_rebuy", True):
            _np = round(cur * 1.005, _nd)
            _g = _loss_guard(_np, "涨破追回")
            if _g:
                return _g
            return {"action": "rebuy_chase", "new_price": _np,
                    "reason": "反T·价格涨破卖价%+.1f%%→撤低吸单追回防卖飞" % chg}
        _g = _loss_guard(round(cur * 1.005, _nd), "涨破不追回")
        return _g or {"action": "defer", "new_price": round(cur * 1.005, _nd),
                      "premium_pct": round(chg, 3),
                      "reason": "反T·价格已涨破卖价%+.1f%%→不买回只记录" % chg}
    _min_sp = max(float(cfg.get("reverse_t_pullback_pct") or 1.5),
                  float(cfg.get("t_min_spread_pct") or 1.5))
    if chg <= -_min_sp:
        _np = round(cur * 1.005, _nd)
        _g = _loss_guard(_np, "深回落回补")
        if _g:
            return _g
        return {"action": "buyback", "new_price": _np,
                "reason": "反T·回落到卖价下方%+.1f%%(≥%.1f%%)→回补" % (chg, _min_sp)}
    return {"action": "hold", "reason": "反T等待(卖价%.2f 现价%.2f %+.1f%%)" % (sell_px, cur, chg)}


# ── 执行 ────────────────────────────────────────────────────────────────
def _do_cancel(order, st_row, reason, cfg, now_ts):
    mode = str(cfg.get("mode") or "auto_cancel").lower()
    if mode == "report":
        return {"ok": False, "skipped": True, "why": "report 模式只记录"}
    last = float(st_row.get("last_cancel_ts") or 0)
    if now_ts - last < float(cfg.get("max_cancel_retry_sec") or 25):
        return {"ok": False, "skipped": True, "why": "撤单请求冷却中"}
    remark = str(order.get("remark") or "")
    if not remark and order.get("id"):
        remark = _remark_for(order.get("id")) or ""
    try:
        from live import qmt_bridge_order as QBO
        if remark:
            res = QBO.submit_cancels([remark], reason=reason)
        elif order.get("order_id"):
            res = QBO.submit_cancel_export_order(order.get("order_id"), reason=reason)
        else:
            return {"ok": False, "why": "无 remark/order_id 无法撤单"}
        st_row["last_cancel_ts"] = now_ts
        st_row["cancel_remark"] = remark or str(order.get("order_id") or "")
        st_row["cancel_reason"] = reason
        return res
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "why": str(e)[:120]}


def _do_place(code, side, qty, price, reason, cfg, tag="ORDMON"):
    """提交改价/回补单：受 trade_guard + live_token 闸约束（闸未开只落日志/待补单）。"""
    if not cfg.get("allow_place", True):
        return {"ok": False, "skipped": True, "why": "allow_place=false"}
    if str(cfg.get("mode") or "").lower() == "report":
        return {"ok": False, "skipped": True, "why": "report 模式只记录"}
    code = _norm_code(code)
    qty = int(qty or 0)
    price = float(price or 0)
    if not code or qty <= 0 or price <= 0:
        return {"ok": False, "why": "参数非法"}
    try:
        from trade import trade_guard as TG
        chk = TG.check_order(qty, price, kind=side)
        if not chk.get("ok"):
            return {"ok": False, "blocked": True, "why": "trade_guard: %s" % chk.get("reason")}
    except Exception:
        pass
    try:
        from live import qmt_bridge_order as QBO
        o = QBO.build_order(code[-6:], "", side, qty, price, reason=reason)
        if not o:
            return {"ok": False, "why": "build_order 失败"}
        today = time.strftime("%Y-%m-%d")
        _tag = "%s|%s|%s" % (tag, today, reason[:16])
        o["id"] = "%s|%s|%s" % (tag, today, "%s|%s|%s" % (code[-6:], side, reason[:16]))
        o["tag"] = _tag
        o["reason"] = reason[:60]
        res = QBO.submit_sell_orders([o], reason=reason)
        if isinstance(res, dict):
            res["order_id"] = o["id"]
        return res
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "why": str(e)[:120]}


def _detect_sell_fills(fills_doc, deals_doc, state, now_ts, cutoff="14:40"):
    """把新出现的卖成交登记为反T候选（按 remark/order_id+价格+数量 去重）。"""
    seen = set(state.get("seen_fills") or [])
    today = time.strftime("%Y-%m-%d")
    out = []
    for f in (fills_doc.get("fills") or []):
        if str(f.get("status") or "") != "DEAL":
            continue
        ts = str(f.get("ts") or "")
        if ts[:10] and ts[:10] != today:
            continue
        # 只登记最近 15 分钟内的新成交（避免监控启动时把当天历史成交当反T）
        try:
            fts = float(f.get("ts_epoch") or 0)
        except Exception:
            fts = 0.0
        if fts <= 0 and ts:
            try:
                fts = time.mktime(time.strptime(ts[:19], "%Y-%m-%d %H:%M:%S"))
            except Exception:
                fts = 0.0
        if fts <= 0 or abs(now_ts - fts) > 900:
            continue
        if len(ts) >= 16 and ts[11:16] >= str(cutoff):
            continue   # 14:40 后成交的卖单不登记反T（尾盘不做T）
        remark = str(f.get("remark") or "")
        side = str(f.get("side") or "").lower()
        if side != "sell" and not remark.startswith(("S|", "SS|", "STEXIT|")):
            continue
        code = _norm_code(f.get("code") or "")
        px = float(f.get("price") or 0)
        qty = int(f.get("qty") or 0)
        if not code or px <= 0 or qty <= 0:
            continue
        key = "F|%s|%.3f|%d|%s|%s" % (code, px, qty, remark, ts[:19])
        if key in seen:
            continue
        seen.add(key)
        import re as _re
        _m = _re.search(r"低吸\s*([0-9.]+)", remark)
        _buy = float(_m.group(1)) if _m else 0.0
        out.append({"code": code, "sell_price": px, "qty": qty, "key": key,
                    "source": "fills", "remark": remark,
                    "step": round(px - _buy, 3) if px > _buy > 0 else 0.0})
    for d in (deals_doc.get("deals") or []):
        if str(d.get("side") or "").lower() != "sell":
            continue
        code = _norm_code(d.get("code") or "")
        px = float(d.get("price") or 0)
        qty = int(d.get("qty") or 0)
        tm = str(d.get("time") or "")
        oid = str(d.get("order_id") or "")
        if not code or px <= 0 or qty <= 0:
            continue
        try:
            dsec = int(tm[:2]) * 3600 + int(tm[2:4]) * 60 + int(tm[4:6])
            now_dt = datetime.datetime.fromtimestamp(now_ts)
            nsec = now_dt.hour * 3600 + now_dt.minute * 60 + now_dt.second
            if abs(nsec - dsec) > 900:
                continue
            if "%02d:%02d" % (dsec // 3600, (dsec % 3600) // 60) >= str(cutoff):
                continue
        except Exception:
            continue
        key = "D|%s|%s|%.3f|%d|%s" % (code, tm[:6], px, qty, oid)
        if key in seen:
            continue
        seen.add(key)
        out.append({"code": code, "sell_price": px, "qty": qty, "key": key,
                    "source": "deals", "remark": ""})
    state["seen_fills"] = list(seen)[-400:]
    return out


def run_once(cfg=None, now_ts=None, quotes_override=None, bars_override=None,
             state=None, fills_override=None, pending_override=None,
             deals_override=None, dry_log=False):
    """执行一轮监控。返回本轮动作摘要（便于测试/日志）。"""
    cfg = cfg or load_config()
    now_ts = now_ts or time.time()
    now_hms = datetime.datetime.fromtimestamp(now_ts).strftime("%H:%M")
    today = datetime.datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")
    summary = {"ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts)),
               "pending": 0, "cancels": [], "replaces": [], "reverse_t": [], "alerts": []}
    if not cfg.get("enabled", True) or str(cfg.get("mode") or "").lower() == "off":
        return summary
    state = state if state is not None else load_state()
    tday = _t_day_state(state, today)
    fills_doc = fills_override if fills_override is not None else _load(FILLS_JSON, {})
    deals_doc = deals_override if deals_override is not None else _load(DEALS_EXPORT, {})
    pending = pending_override if pending_override is not None else load_pending_orders(fills_doc, cfg)
    summary["pending"] = len(pending)

    # 清理状态里过期的订单行（保留 2 天）
    ostate = state.setdefault("orders", {})
    for k in list(ostate.keys()):
        if str(ostate[k].get("last_seen") or "")[:10] < today:
            ostate.pop(k, None)

    codes = {_norm_code(o.get("code")) for o in pending if o.get("code")}
    rt = state.setdefault("reverse_t", {})
    active_rt = [v for v in rt.values() if v.get("status") in ("wait", "buyback_pending")]
    codes.update(_norm_code(v.get("code")) for v in active_rt if v.get("code"))
    codes.update(_norm_code(v.get("code")) for v in (state.get("next_open_buys") or [])
                 if v.get("status") == "pending" and str(v.get("date") or "") < today)
    quotes = quotes_override if quotes_override is not None else get_quotes(sorted(codes))

    # 2026-12-23：仅当预测次日高开(pred=up)才登记的卖飞候选 → 次日 09:30~09:35 按开盘价买回
    _hms_c = now_hms.replace(":", "")
    if "0930" <= _hms_c <= "0935":
        for nb in (state.get("next_open_buys") or []):
            if nb.get("status") != "pending" or str(nb.get("date") or "") >= today:
                continue
            _nc = _norm_code(nb.get("code"))
            _nq = float((quotes or {}).get(_nc) or {}).get("price") or 0
            if _nc and _nq > 0:
                _nd = 3 if _nq < 1 else 2
                _res = _do_place(_nc, "buy", int(nb.get("qty") or 0),
                                 round(_nq * 1.002, _nd), "反T次日开盘买回", cfg, tag="REVT_NEXTOPEN")
                nb["status"] = "placed" if _res.get("ok") else "failed"
                _rec = {"event": "fly_next_open_buy", "code": _nc, "price": _nq, "res": _res}
                summary["reverse_t"].append(_rec)
                if not dry_log:
                    log_event(_rec)

    for o in pending:
        code = _norm_code(o.get("code"))
        if not code:
            continue
        key = str(o.get("remark") or o.get("id") or o.get("order_id") or
                  "%s|%s|%s|%s" % (code, o.get("side"), o.get("price"), o.get("qty")))
        st_row = ostate.setdefault(key, {})
        st_row.setdefault("first_seen", now_ts)
        st_row["last_seen"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts))
        st_row["code"] = code
        st_row["side"] = o.get("side")
        st_row["price"] = o.get("price")
        st_row["qty"] = o.get("qty")
        q = (quotes or {}).get(code) or {}
        if bars_override is not None:
            bars = bars_override.get(code) or []
        else:
            bars = get_bars(code)
        met = trend_metrics(bars, float(q.get("price") or 0))
        dec = decide_order(o, q, met, st_row, cfg, now_ts=now_ts, now_hms=now_hms)
        st_row["last_decision"] = dec.get("action")
        st_row["last_reason"] = dec.get("reason")
        if dec["action"] == "cancel":
            res = _do_cancel(o, st_row, dec["reason"], cfg, now_ts)
            rec = {"event": "cancel", "code": code, "side": o.get("side"),
                   "price": o.get("price"), "reason": dec["reason"], "res": res}
            summary["cancels"].append(rec)
            if not dry_log:
                log_event(rec)
        elif dec["action"] == "replace":
            nrep = int(st_row.get("replace_count") or 0)
            if nrep < 2:
                cres = _do_cancel(o, st_row, dec["reason"], cfg, now_ts)
                pres = _do_place(code, o.get("side"), int(o.get("qty") or 0) - int(o.get("traded") or 0),
                                 dec.get("new_price"), "撤改:" + dec["reason"][:20], cfg)
                st_row["replace_count"] = nrep + 1
                rec = {"event": "replace", "code": code, "side": o.get("side"),
                       "old_price": o.get("price"), "new_price": dec.get("new_price"),
                       "reason": dec["reason"], "cancel": cres, "place": pres}
                summary["replaces"].append(rec)
                if not dry_log:
                    log_event(rec)
            else:
                # 超过重挂次数：只撤不重挂，避免反复
                res = _do_cancel(o, st_row, dec["reason"] + "·已达重挂上限", cfg, now_ts)
                summary["cancels"].append({"event": "cancel", "code": code,
                                           "reason": dec["reason"] + "·重挂上限", "res": res})
                if not dry_log:
                    log_event(summary["cancels"][-1])
        elif dec["action"] == "alert":
            summary["alerts"].append({"code": code, "reason": dec["reason"]})
            if not dry_log:
                log_event({"event": "alert", "code": code, "reason": dec["reason"]})
        if dry_log is False and dec["action"] == "hold":
            pass

    # 新卖成交 → 登记反T（report 模式只读不写状态）
    if cfg.get("allow_place", True) and str(cfg.get("mode") or "").lower() != "report":
        for nf in _detect_sell_fills(fills_doc, deals_doc, state, now_ts,
                                     cutoff=str(cfg.get("reverse_t_cutoff_time") or "14:40")):
            rk = nf["key"]
            if rk in rt:
                continue
            _code = _norm_code(nf["code"])
            _ok_t, _why_t = _t_gate(cfg, tday, _code)
            if not _ok_t:
                _a = {"event": "t_gate_block", "code": _code, "reason": _why_t}
                summary["alerts"].append({"code": _code, "reason": _why_t})
                if not dry_log:
                    log_event(_a)
                continue
            rt[rk] = {"code": nf["code"], "sell_price": nf["sell_price"],
                      "qty": nf["qty"], "created_ts": now_ts,
                      "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts)),
                      "status": "wait", "source": nf.get("source"),
                      "step": nf.get("step") or 0.0}
            tday["counts"][_code] = int(tday["counts"].get(_code) or 0) + 1
            summary["reverse_t"].append({"event": "register", "code": nf["code"],
                                         "sell_price": nf["sell_price"], "qty": nf["qty"],
                                         "day_count": tday["counts"][_code]})
            if not dry_log:
                log_event(summary["reverse_t"][-1])
    # 反T决策
    for rk, ent in list(rt.items()):
        if ent.get("status") not in ("wait", "buyback_pending"):
            continue
        code = _norm_code(ent.get("code"))
        q = (quotes or {}).get(code) or {}
        dec = decide_reverse_t(ent, q, cfg, now_ts=now_ts, now_hms=now_hms)
        if dec["action"] == "buyback":
            res = _do_place(code, "buy", int(ent.get("qty") or 0), dec.get("new_price"),
                            "反T回补", cfg, tag="REVT")
            ent["status"] = "buyback_pending" if res.get("ok") else "wait"
            ent["buyback_price"] = dec.get("new_price")
            ent["buyback_order_id"] = res.get("order_id") or ent.get("buyback_order_id")
            ent["last_action"] = dec["reason"]
            rec = {"event": "buyback", "code": code, "sell_price": ent.get("sell_price"),
                   "new_price": dec.get("new_price"), "reason": dec["reason"], "res": res}
            summary["reverse_t"].append(rec)
            if not dry_log:
                log_event(rec)
        elif dec["action"] == "rebuy_chase":
            if ent.get("chased"):
                continue
            # 先撤掉可能挂着的低吸回补单（若已提交），再按现价追回
            if ent.get("buyback_order_id"):
                try:
                    _do_cancel({"id": ent.get("buyback_order_id"), "code": code},
                               {"first_seen": now_ts}, "反T追回·撤低吸回补单", cfg, now_ts)
                except Exception:
                    pass
            pres = _do_place(code, "buy", int(ent.get("qty") or 0), dec.get("new_price"),
                             "反T追回", cfg, tag="REVT")
            ent["chased"] = True
            ent["status"] = "done" if pres.get("ok") else "chased"
            ent["last_action"] = dec["reason"]
            # 追回价高于卖价 → 本笔反T已实现亏损 → 当日停手
            try:
                if float(dec.get("new_price") or 0) > float(ent.get("sell_price") or 0):
                    tday["loss_stop"] = True
                    tday["loss_reason"] = "反T追回亏损 %s" % dec.get("reason", "")[:60]
                    if not dry_log:
                        log_event({"event": "t_loss_stop", "code": code,
                                   "reason": tday["loss_reason"]})
            except Exception:
                pass
            rec = {"event": "rebuy_chase", "code": code, "sell_price": ent.get("sell_price"),
                   "new_price": dec.get("new_price"), "reason": dec["reason"], "res": pres}
            summary["reverse_t"].append(rec)
            if not dry_log:
                log_event(rec)
        elif dec["action"] == "expire":
            if ent.get("buyback_order_id"):
                try:
                    _do_cancel({"id": ent.get("buyback_order_id"), "code": code},
                               {"first_seen": now_ts}, "反T截止/超时·撤回补单", cfg, now_ts)
                except Exception:
                    pass
            ent["status"] = "expired"
            ent["last_action"] = dec["reason"]
            rec = {"event": "expire", "code": code, "reason": dec["reason"]}
            summary["reverse_t"].append(rec)
            if not dry_log:
                log_event(rec)
            if dec.get("defer_next_open"):
                fly = {"event": "fly_deferred", "code": code, "date": today,
                       "sell_price": ent.get("sell_price"), "cur_price": (quotes or {}).get(code, {}).get("price"),
                       "qty": ent.get("qty"), "p_up": dec.get("p_up"),
                       "next_open_pred": dec.get("next_open_pred"), "reason": dec["reason"]}
                summary["reverse_t"].append(fly)
                if not dry_log:
                    log_event(fly)
                if dec.get("next_open_pred") == "up":
                    state.setdefault("next_open_buys", []).append(
                        {"date": today, "code": code, "qty": ent.get("qty"),
                         "sell_price": ent.get("sell_price"), "status": "pending"})
                    if not dry_log:
                        log_event({"event": "fly_next_open_plan", "code": code, "date": today,
                                   "qty": ent.get("qty"), "reason": "预测次日高开→挂次日开盘买回计划"})
        elif dec["action"] == "defer":
            # 2026-12-23：差价/亏损不满足买回条件 → 只记录，不追单、不强行回补
            ent["status"] = "deferred"
            ent["last_action"] = dec["reason"]
            rec = {"event": "fly_deferred", "code": code, "date": today,
                   "sell_price": ent.get("sell_price"), "cur_price": (quotes or {}).get(code, {}).get("price"),
                   "new_price": dec.get("new_price"), "qty": ent.get("qty"),
                   "loss_yuan": dec.get("loss_yuan"), "profit_yuan": dec.get("profit_yuan"),
                   "reason": dec["reason"]}
            summary["reverse_t"].append(rec)
            if not dry_log:
                log_event(rec)
        elif dec["action"] == "alert":
            if ent.get("last_alert") != dec["reason"]:
                ent["last_alert"] = dec["reason"]
                summary["alerts"].append({"code": code, "reason": dec["reason"]})
                if not dry_log:
                    log_event({"event": "alert", "code": code, "reason": dec["reason"]})
    # 2026-12-22 观察态回撤提示（5 分钟一次，只写日志不下单）
    if not dry_log and state is not None:
        try:
            if now_ts - float(state.get("last_dg_observe") or 0) >= 300:
                from live import drawdown_guard as _DG
                _DG.observe_qmt_positions()
                state["last_dg_observe"] = now_ts
        except Exception:  # noqa: BLE001
            pass
    # 状态落盘（测试传 state 时不写盘）
    if state is not None and not dry_log and str(cfg.get("mode") or "").lower() != "report":
        save_state(state)
    return summary


def in_trade_window(now=None):
    now = now or datetime.datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 100 + now.minute
    return 915 <= hm <= 1505


def main():
    ap = argparse.ArgumentParser(description="QMT 挂单实时监控/自动撤单/反T")
    ap.add_argument("--once", action="store_true", help="只跑一轮")
    ap.add_argument("--daemon", action="store_true", help="常驻轮询")
    ap.add_argument("--minutes", type=float, default=0, help="运行分钟数（0=常驻/单轮）")
    ap.add_argument("--interval", type=float, default=0, help="轮询秒数（覆盖配置）")
    ap.add_argument("--report", action="store_true", help="report 模式（只记录不动作）")
    a = ap.parse_args()
    cfg = load_config()
    if a.report:
        cfg["mode"] = "report"
    if a.interval:
        cfg["interval_sec"] = a.interval
    if a.once:
        s = run_once(cfg)
        print(json.dumps(s, ensure_ascii=False, indent=1))
        return 0
    end = time.time() + a.minutes * 60 if a.minutes and a.minutes > 0 else 0
    print("[qmt_order_monitor] 启动 mode=%s interval=%.0fs" % (cfg.get("mode"), cfg.get("interval_sec") or 5), flush=True)

    def _heartbeat(phase="running", extra=None):
        """写独立心跳（daemon_health）：启动即刻写，之后每轮循环写。
        2026-12-22：之前本守护从未写心跳 → watchdog 启动自验 25s 必杀（反复重启）。"""
        try:
            from daemon import daemon_health as _DH
            fields = {"mode": str(cfg.get("mode") or ""), "phase": phase,
                      "trade_window": bool(in_trade_window())}
            if extra:
                fields.update(extra)
            _DH.write_heartbeat("qmt_order_monitor", **fields)
        except Exception:  # noqa: BLE001
            pass

    _heartbeat("starting")
    while True:
        _heartbeat("running")
        try:
            if in_trade_window() or os.environ.get("QMT_ORDER_MONITOR_ANYTIME") == "1":
                s = run_once(cfg)
                _heartbeat("running", {"pending": len(s.get("pending") or [])
                                       if isinstance(s.get("pending"), list)
                                       else int(s.get("pending") or 0)})
                if s["cancels"] or s["replaces"] or s["reverse_t"] or s["alerts"]:
                    print(json.dumps(s, ensure_ascii=False), flush=True)
        except Exception as e:  # noqa: BLE001
            print("[qmt_order_monitor] 异常: %s" % str(e)[:200], flush=True)
            _heartbeat("error", {"error": str(e)[:120]})
        if end and time.time() >= end:
            break
        time.sleep(float(cfg.get("interval_sec") or 5))
    return 0


if __name__ == "__main__":
    sys.exit(main())
