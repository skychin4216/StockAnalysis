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

from t import t_common as TC  # noqa: E402  做T公共制度参数单一事实源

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
    "interval_sec": TC.MONITOR_INTERVAL_SEC,
    "allow_place": TC.ALLOW_PLACE,
    # 2026-12-23 用户口径：卖飞不追高；概率统计显示次日开盘>当日尾盘仅38%，
    # 改为记录观察（若预测次日高开则由 next_open_buys 次日开盘买回）
    "allow_chase_rebuy": TC.ALLOW_CHASE_REBUY,
    "cancel_on_breakdown": TC.CANCEL_ON_BREAKDOWN,
    "cancel_on_timeout": TC.CANCEL_ON_TIMEOUT,
    "buy_timeout_min": TC.BUY_TIMEOUT_MIN,
    "sell_timeout_min": TC.SELL_TIMEOUT_MIN,
    "close_cancel_time": TC.CLOSE_CANCEL_TIME,
    "breakdown_day_pct": TC.BREAKDOWN_DAY_PCT,
    "breakdown_below_ma10_pct": TC.BREAKDOWN_BELOW_MA10_PCT,
    "breakdown_below_ma20_pct": TC.BREAKDOWN_BELOW_MA20_PCT,
    "stale_surge_pct": TC.STALE_SURGE_PCT,
    "reverse_t_pullback_pct": TC.REVERSE_T_PULLBACK_PCT,
    "reverse_t_chase_pct": TC.REVERSE_T_CHASE_PCT,
    "reverse_t_timeout_min": TC.REVERSE_T_TIMEOUT_MIN,
    # 2026-12-23 备选：卖飞后按「卖价 - 1~5 tick（按价格/手续费动态算）」近价买回；
    # 默认关（需用户确认后才写 data/qmt_order_monitor.json 开启）
    "reverse_t_near_rebuy": TC.REVERSE_T_NEAR_REBUY,
    "reverse_t_near_rebuy_max_ticks": TC.REVERSE_T_NEAR_REBUY_MAX_TICKS,
    "reverse_t_near_rebuy_min_profit_yuan": TC.REVERSE_T_NEAR_REBUY_MIN_PROFIT_YUAN,
    # 2026-12-24 用户口径：不用「50元」拍脑袋，改用「卖价上方最多允许上浮%」+ 次日上涨预测双闸；
    # 默认 0.0 = 绝不高于卖价买回（只做盈利滚动T）；若开启需同时满足预测次日涨概率高。
    "reverse_t_max_chase_pct": TC.REVERSE_T_MAX_CHASE_PCT,  # 总闸：<=0 禁止高于卖价买回
    "reverse_t_chase_fee_buffer_pct": TC.REVERSE_T_CHASE_FEE_BUFFER_PCT,  # 双边费盈亏平衡上浮后再留 0.05 个点
    "reverse_t_chase_require_p_up": TC.REVERSE_T_CHASE_REQUIRE_P_UP,
    "reverse_t_defer_on_fly": TC.REVERSE_T_DEFER_ON_FLY,
    # 2026-12-21 用户口径：14:45 后不再新开/继续反T（先卖后买），尾盘少做、当日T当日了结
    # 2026-12-27：收敛到 t.t_common.REVERSE_T_CUTOFF_HM（与 PC 回测、APK 同一事实源）
    "reverse_t_cutoff_time": TC.reverse_t_cutoff_time(),
    # 2026-12-22 T仓纪律闸（公开做T铁律落地）：单票每日上限 / 预期差价<1.5%不触发 / 单日亏损后停手
    "t_max_per_stock_day": TC.REVERSE_T_MAX_ROUNDS,
    "t_min_spread_pct": TC.T_MIN_SPREAD_PCT,
    "t_daily_loss_stop": TC.T_DAILY_LOSS_STOP,
    # 2026-12-27 满仓滚动尾盘放弃买回（默认关：588170 实测放弃会暴露隔夜跳空，
    # 尾部亏损 -2000~-8000 元/笔，远劣于 +0.5% 认错买回；仅作可选兜底）。
    # 阈值按 tick/元差价/近20日振幅自适应（低价 ETF 1%≈7tick 过高），支持按票覆盖：
    #   mode: off / auto / ticks / pct；by_code: {"588170": {"mode":"ticks","ticks":4,"cap_ticks":1}}
    "full_roll_abandon_mode": TC.FULL_ROLL_ABANDON_MODE,
    "full_roll_abandon_ticks": TC.FULL_ROLL_ABANDON_TICKS,
    "full_roll_abandon_pct": TC.FULL_ROLL_ABANDON_PCT,
    "full_roll_abandon_by_code": dict(TC.FULL_ROLL_ABANDON_BY_CODE),
    "full_roll_defer_cap_ticks": TC.FULL_ROLL_DEFER_CAP_TICKS,   # 0=自动(≈放弃阈值的1/4，至少1tick)
    "full_roll_defer_cap_pct": TC.FULL_ROLL_DEFER_CAP_PCT,       # 兼容旧百分比口径
    "full_roll_defer_max_wait": TC.FULL_ROLL_DEFER_MAX_WAIT,
    "vp_quadrant_gate": TC.VP_QUADRANT_GATE,
    "max_cancel_retry_sec": TC.MAX_CANCEL_RETRY_SEC,
    "export_stale_sec": TC.EXPORT_STALE_SEC,
    # 2026-12-27：未成交挂单的「价格斜率」持续方向判断（逐轮采样价序列，不依赖额外数据源）
    # 全部收口到 t.t_common（2min 窗口 / 0.30% / 70% 一致性 / 卖单下移 1tick）
    # 买单斜率向上=低吸越来越远→撤单放弃（不追高）；斜率向下=正在接近挂价→继续等回踩；
    # 卖单斜率向下=离挂价越来越远→下移改价保离场；斜率向上=即将触及挂价→保持挂单不降价。
    "slope_enabled": TC.SLOPE_ENABLED,
    "slope_window_min": TC.SLOPE_WINDOW_MIN,
    "slope_min_samples": TC.SLOPE_MIN_SAMPLES,
    "slope_min_span_sec": TC.SLOPE_MIN_SPAN_SEC,
    "slope_min_pct": TC.SLOPE_MIN_PCT,
    "slope_min_consistency": TC.SLOPE_MIN_CONSISTENCY,
    "slope_buy_up_cancel": TC.SLOPE_BUY_UP_CANCEL,
    "slope_sell_down_replace": TC.SLOPE_SELL_DOWN_REPLACE,
    "sell_replace_mode": TC.SELL_REPLACE_MODE,
    "sell_replace_ticks": TC.SELL_REPLACE_TICKS,
    "sell_replace_max_pct": TC.SELL_REPLACE_MAX_PCT,
    "close_sell_replace_pct": TC.CLOSE_SELL_REPLACE_PCT,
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
    # 用户可在「做T参数 → 全局参数」覆盖统计自动结论（data/t_timing_config.json）
    _tm = TC.effective_timing()
    cfg["reverse_t_cutoff_time"] = _tm["cutoff_time"]
    for _k in ("slope_window_min", "slope_min_pct", "slope_min_consistency",
               "slope_min_span_sec", "sell_replace_mode", "sell_replace_ticks",
               "sell_replace_max_pct"):
        cfg[_k] = _tm[_k]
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
    # 2026-12-25 修：588170/510300 等 5 开头 ETF 属上交所，原落 sz 导致行情/分片查不到
    if c6.startswith(("5", "6", "9")):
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


def tick_of(code):
    """A股最小变动价位：ETF/LOF 0.001 元，股票 0.01 元。"""
    c = str(code or "")[-6:]
    return 0.001 if c[:2] in ("51", "52", "56", "58", "15", "16") else 0.01


def amp20_yuan_of(code, sell_px=0.0, bars=None):
    """近 20 日日内（高-低）中位振幅（元），取不到按卖价 2% 兜底。"""
    arr = bars if bars is not None else get_bars(code)
    amps = []
    for s in (arr or [])[-20:]:
        h = float(s.get("high") or 0)
        l = float(s.get("low") or 0)
        if h > l > 0:
            amps.append(h - l)
    if amps:
        amps.sort()
        return amps[len(amps) // 2]
    return round(float(sell_px or 0) * 0.02, 4)


def adaptive_abandon_threshold(code, sell_px, cfg=None, bars=None):
    """满仓滚动尾盘放弃买回阈值：tick / 元差价优先，按近20日振幅自适应。

    precedence: by_code 单票覆盖 > 全局 mode > 兼容旧 full_roll_abandon_pct。
    返回 dict(enabled, ticks, yuan, pct, cap_ticks, cap_price, amp20, tick, source)。
    """
    cfg = cfg or {}
    c6 = str(code or "")[-6:]
    tick = tick_of(c6)
    sell_px = float(sell_px or 0)
    nd = 3 if tick < 0.01 else 2
    amp20 = amp20_yuan_of(c6, sell_px=sell_px, bars=bars)
    ov = ((cfg.get("full_roll_abandon_by_code") or {}).get(c6) or {})
    if not isinstance(ov, dict):
        ov = {}
    mode = str(ov.get("mode") or cfg.get("full_roll_abandon_mode") or "off").strip().lower()
    ticks = float(ov.get("ticks") if ov.get("ticks") is not None else
                  (cfg.get("full_roll_abandon_ticks") or 0.0))
    pct = float(ov.get("pct") if ov.get("pct") is not None else
                (cfg.get("full_roll_abandon_pct") or 0.0))
    source = "global"
    if ov:
        source = "by_code"
    if mode == "off" or (mode not in ("auto", "ticks", "pct") and ticks <= 0 and pct <= 0):
        return {"enabled": False, "ticks": 0.0, "yuan": 0.0, "pct": 0.0,
                "cap_ticks": 0.0, "cap_price": 0.0,
                "amp20": amp20, "tick": tick, "source": source}
    if mode == "ticks" or ticks > 0:
        t = max(1.0, ticks)
        yuan = round(t * tick, 4)
        pct = (yuan / sell_px * 100.0) if sell_px > 0 else 0.0
        src = "manual_ticks"
    elif mode == "pct" or pct > 0:
        yuan = round(sell_px * pct / 100.0, 4)
        t = max(1.0, round(yuan / tick))
        yuan = round(t * tick, 4)
        pct = (yuan / sell_px * 100.0) if sell_px > 0 else 0.0
        src = "manual_pct"
    else:
        # auto：放弃阈值 ≈ 近20日振幅中位的 12%，下限 2 tick、上限卖价 1%；
        # 低价 ETF 自然落在 3~5 tick，高价股按振幅同比例缩放（不被 8tick 上限压扁）
        _auto_yuan = max(2 * tick, min(amp20 * 0.12, sell_px * 0.01))
        t = float(max(1, int(round(_auto_yuan / tick))))
        yuan = round(t * tick, 4)
        pct = (yuan / sell_px * 100.0) if sell_px > 0 else 0.0
        src = "auto_amp20"
    cap_ticks = float(ov.get("cap_ticks") if ov.get("cap_ticks") is not None else
                      (cfg.get("full_roll_defer_cap_ticks") or 0.0))
    if cap_ticks <= 0:
        cap_ticks = float(max(1, int(round(t * 0.25))))
    cap_price = round(sell_px + cap_ticks * tick, nd)
    return {"enabled": True, "ticks": t, "yuan": yuan, "pct": pct,
            "cap_ticks": cap_ticks, "cap_price": cap_price,
            "amp20": amp20, "tick": tick, "source": src + "/" + source}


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
    # 关联 orders.json 的 id/tag/reason（便于日志/撤单回查 + 反T截止撤单识别）
    # 2026-12-29 bug 修复：orders_export.json 并不带 remark/tag/reason，
    # 导致 _is_reverse_t_order 恒 False、14:45 未成交反T卖单误入「改价·重挂上限」
    # 而反复撤单刷屏；这里按 remark 或 (code6, side, price, qty) 回填标记。
    od = _load(ORDERS_JSON, {})
    for r in rows:
        rm = str(r.get("remark") or "")
        for o in (od.get("orders") or []):
            oid = str(o.get("id") or "")
            by_rm = bool(rm and (_remark_for(oid) == rm or oid == rm))
            by_px = (not r.get("id") and
                     str(o.get("code") or "")[-6:] == str(r.get("code") or "")[-6:] and
                     str(o.get("side") or "").lower() == str(r.get("side") or "").lower() and
                     abs(float(o.get("price") or 0) - float(r.get("price") or 0)) < 1e-6 and
                     int(o.get("qty") or 0) == int(r.get("qty") or 0))
            if by_rm or by_px:
                if not r.get("id"):
                    r["id"] = oid
                for k in ("tag", "reason", "source", "remark"):
                    if not r.get(k) and o.get(k):
                        r[k] = o[k]
                break
    return rows


def _is_fwd_t_order(order):
    """低开正T（FWD_T）订单由 t.etf_forward_t 状态机单独管辖，监控器不重复撤改。"""
    txt = " ".join(str((order or {}).get(k) or "") for k in ("remark", "tag", "reason", "id", "source"))
    return "FWD_T" in txt


def _is_reverse_t_order(order):
    """是否带反T标记的订单（remark/tag/reason/id 含 REVT / 反T / |T|；正T FWD_T 归正T状态机）。"""
    if _is_fwd_t_order(order):
        return False
    txt = " ".join(str((order or {}).get(k) or "") for k in ("remark", "tag", "reason", "id", "source"))
    return ("REVT" in txt) or ("反T" in txt) or ("|T|" in txt) or ("_T|" in txt)


_STRATEGY_MARKERS = (
    "STEXIT|", "ORDMON|", "FWD_T|", "REVT", "AUTO|", "BS|", "SS|", "B|", "S|",
    "WBO_AUTO", "WBO|", "CB|", "FORCE|", "PICK_", "策略", "条件单",
    "做T", "反T", "短T", "滚动T", "解套", "波段", "auto_orders", "qmt_strategy",
)


def _is_strategy_order(order):
    """仅策略信号挂单才允许自动撤改/过期；无标记的用户手工单一律不碰。"""
    txt = " ".join(str((order or {}).get(k) or "") for k in
                   ("remark", "tag", "reason", "id", "source", "order_id"))
    return any(m in txt for m in _STRATEGY_MARKERS)


def price_slope(st_row, cur, now_ts, cfg):
    """用状态机逐轮采样的价格序列算近 N 分钟斜率（%）与方向一致性。

    不读全量行情库、不需要分钟线文件：每轮 run_once 把 (now_ts, cur) 追加到
    st_row['px_hist']，只保留 slope_window_min 分钟内的样本（上限 30 个）。
    返回 None 表示样本不足，否则 {pct, consistency, n, dir}。
    """
    win = float(cfg.get("slope_window_min") or TC.SLOPE_WINDOW_MIN)
    min_n = int(cfg.get("slope_min_samples") or TC.SLOPE_MIN_SAMPLES)
    min_span = float(cfg.get("slope_min_span_sec", TC.SLOPE_MIN_SPAN_SEC))
    hist = [h for h in (st_row.get("px_hist") or [])
            if isinstance(h, (list, tuple)) and len(h) >= 2]
    hist = [h for h in hist if now_ts - float(h[0]) <= win * 60 + 1]
    hist.append([now_ts, cur])
    st_row["px_hist"] = hist[-30:]
    if len(hist) < min_n or now_ts - float(hist[0][0]) < min_span:
        return None
    p0, p1 = float(hist[0][1]), float(hist[-1][1])
    if p0 <= 0:
        return None
    pct = (p1 / p0 - 1.0) * 100.0
    if abs(pct) < 1e-9:
        return {"pct": 0.0, "consistency": 0.0, "n": len(hist), "dir": "flat"}
    diffs = [float(hist[i][1]) - float(hist[i - 1][1]) for i in range(1, len(hist))]
    up = pct > 0
    same = sum(1 for d in diffs if (d > 0) == up and abs(d) > 1e-9)
    return {"pct": pct, "consistency": same / max(1, len(diffs)),
            "n": len(hist), "dir": "up" if up else "down"}


def _sustained_slope(sl, cfg):
    """是否构成「持续上涨/持续下跌」：幅度 + 方向一致性双闸。"""
    if not sl or sl["dir"] == "flat":
        return None
    if abs(sl["pct"]) < float(cfg.get("slope_min_pct", TC.SLOPE_MIN_PCT)):
        return None
    if sl["consistency"] < float(cfg.get("slope_min_consistency", TC.SLOPE_MIN_CONSISTENCY)):
        return None
    return sl["dir"]


def _tail_oscillation_decision(code, cur, quote, now_hms):
    """震荡行情尾盘量价+情绪判定（放量停卖 / 缩量适当减仓）。"""
    try:
        from market import oscillation_timing as OT
        osc = OT.is_oscillation()
        if not osc.get("oscillation"):
            return None
        q = quote or {}
        vr = q.get("tail_vr") or q.get("vr20")
        if vr is None:
            try:
                from t import t_order_gate as G
                vr = (G.regime_of(code) or {}).get("vr20")
            except Exception:  # noqa: BLE001
                vr = None
        ref = q.get("ref_1430") or q.get("pre_close") or 0
        return OT.tail_action(cur=cur, ref_px=ref, tail_vr=vr,
                              sent=OT.breadth_sentiment(), osc=osc, has_position=True)
    except Exception:  # noqa: BLE001
        return None


def _tail_trend_continue_sell(code, cur, met, cfg):
    """尾盘趋势例外：下跌趋势 + 预测次日续跌 + 非磨底地量/冰点 → 允许保留卖单。

    2026-12-29 用户口径：14:45 未成交默认撤单平局，除非处于明确下跌趋势且预测次日继续跌；
    当前震荡 + 低振幅 + 历史地量不属例外，用 market.etf_volume_regime_stats 动态判定。
    """
    try:
        from t import t_order_gate as G
        if G.is_bottom_grind():
            return False, "磨底地量/冰点（动态量能口径），尾盘不追卖"
    except Exception:  # noqa: BLE001
        pass
    if not cfg.get("tail_trend_allow_sell", True):
        return False, "tail_trend_allow_sell=false"
    ma20 = float((met or {}).get("ma20") or 0)
    ma20_prev = float((met or {}).get("ma20_prev") or 0)
    chg5 = float((met or {}).get("chg5") or 0)
    down = (ma20 > 0 and cur < ma20 * 0.99 and ma20_prev > 0 and ma20 < ma20_prev) or chg5 <= -3.0
    if not down:
        return False, "非下跌趋势（MA20/5日不满足）"
    try:
        from t import stock_t_profile as STP
        pred = STP.predict_next_open() or {}
        p_up = float(pred.get("p_up") or 50)
        if str(pred.get("pred") or "").lower() != "down" or p_up >= 45:
            return False, "次日未预测续跌（p_up=%.1f%%）" % p_up
        return True, "下跌趋势且次日预测续跌（p_up=%.1f%%）" % p_up
    except Exception:  # noqa: BLE001
        return False, "次日预测不可用，保守撤单"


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
    rt_cutoff = str(cfg.get("reverse_t_cutoff_time") or "14:45")
    is_revt = _is_reverse_t_order(order)
    mode = str(cfg.get("mode") or "auto_cancel").lower()
    sl = price_slope(st_row, cur, now_ts, cfg) if cfg.get("slope_enabled", True) else None
    sdir = _sustained_slope(sl, cfg)
    slope_note = ""
    if sdir == "down":
        slope_note = "斜率持续下行(%+.2f%%,一致%.0f%%)" % (sl["pct"], sl["consistency"] * 100)
    elif sdir == "up":
        slope_note = "斜率持续上行(%+.2f%%,一致%.0f%%)" % (sl["pct"], sl["consistency"] * 100)

    # 2026-12-29 用户口径 + 245 日 QMT 1m 回测：14:45 未成交卖单一律撤单平局，
    # 不降价改价、不尾盘追卖（14:45主动卖再买回均 -87.36 元/笔，胜率 34.1%）。
    if side == "sell" and str(now_hms) >= rt_cutoff:
        _code = _norm_code(order.get("code") or "")
        # 2026-12-29 震荡行情尾盘量价+情绪：放量拉升停止卖出；缩量拉升适当减仓
        _os = _tail_oscillation_decision(_code, cur, quote, now_hms)
        if _os and _os["action"] == "stop_sell":
            return {"action": "cancel",
                    "reason": "震荡尾盘放量拉升·停止卖出(%s)" % _os["detail"]}
        if _os and _os["action"] == "reduce_some":
            return {"action": "hold",
                    "reason": "震荡尾盘缩量拉升·适当减仓(%s)" % _os["detail"]}
        # 趋势例外：下跌趋势 + 预测次日续跌 + 非磨底地量/冰点 → 尾盘可继续卖出
        _trend_ok, _trend_why = _tail_trend_continue_sell(_code, cur, met, cfg)
        if _trend_ok:
            return {"action": "hold", "reason": "尾盘趋势例外保留卖单：%s" % _trend_why}
        return {"action": "cancel",
                "reason": "%s截止(%s)未成交撤单·尾盘不做T(回测撤单优于主动卖再买回；%s)"
                          % ("反T" if is_revt else "卖出挂单", rt_cutoff, _trend_why)}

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
        # 斜率向上 = 价格越走越远离低吸挂价：提前撤单放弃（不追高）
        if cfg.get("slope_buy_up_cancel", True) and sdir == "up":
            return {"action": "cancel",
                    "reason": "买入挂单·%s 低吸单失效不追高" % slope_note}
        if day_chg >= float(cfg.get("stale_surge_pct") or 6.0) and price > 0 and price < cur * 0.95:
            return {"action": "cancel",
                    "reason": "买入挂单·标的已大涨日%+.1f%% 低吸单失效" % day_chg}
        if near_close:
            return {"action": "cancel", "reason": "买入挂单·临近收盘(%s)未成交撤单" % now_hms}
        if cfg.get("cancel_on_timeout", True) and mins >= float(cfg.get("buy_timeout_min") or 30):
            return {"action": "cancel",
                    "reason": "买入挂单·超时%.0f分钟未成交" % mins}
        # 斜率向下 = 正向挂价靠拢：不撤，等回踩成交（仅超时/收盘/破位才撤）
        if sdir == "down":
            return {"action": "hold", "reason": "买入挂单·%s 接近挂价等回踩(日%+.1f%%,%.0f分)"
                    % (slope_note, day_chg, mins)}
        return {"action": "hold", "reason": "买入挂单持有等待(日%+.1f%%,%.0f分)" % (day_chg, mins)}

    # sell：改价统一走 t.t_common.sell_replace_price（1 tick，不再是 cur*0.995）
    below_ma10 = ma10 > 0 and cur < ma10 * 0.99
    weak = day_chg <= -3.0 or (below_ma10 and day_chg < 0)
    _tick = tick_of(order.get("code"))
    new_price = TC.sell_replace_price(
        cur, tick=_tick, mode=cfg.get("sell_replace_mode"),
        ticks=cfg.get("sell_replace_ticks"), max_pct=cfg.get("sell_replace_max_pct"))
    if near_close:
        _cp = float(cfg.get("close_sell_replace_pct", TC.CLOSE_SELL_REPLACE_PCT))
        return {"action": "replace", "new_price": round(cur * (1.0 - _cp), 3 if cur < 10 else 2),
                "reason": "卖出挂单·临近收盘(%s)未成交改价确保离场" % now_hms}
    # 斜率向下 = 离卖价越来越远：提前下移改价保离场（比日跌 -3% 更早）
    if cfg.get("slope_sell_down_replace", True) and sdir == "down":
        return {"action": "replace", "new_price": new_price,
                "reason": "卖出挂单·%s 改价下移保离场" % slope_note}
    if weak:
        return {"action": "replace", "new_price": new_price,
                "reason": "卖出挂单·趋势转弱/大跌(日%+.1f%%)改价下移" % day_chg}
    if mins >= float(cfg.get("sell_timeout_min") or 20) and price > cur * 1.03:
        return {"action": "replace", "new_price": new_price,
                "reason": "卖出挂单·超时%.0f分钟未成交且挂价高于现价3%%→改价" % mins}
    # 斜率向上 = 正在接近卖价：保持挂单不降价、不追卖
    if sdir == "up":
        return {"action": "hold", "reason": "卖出挂单·%s 接近挂价保持不降价(日%+.1f%%,%.0f分)"
                % (slope_note, day_chg, mins)}
    return {"action": "hold", "reason": "卖出挂单持有等待(日%+.1f%%,%.0f分)" % (day_chg, mins)}


def _t_day_state(state, today):
    """当日 T 纪律状态（跨日自动清零）：counts(每票开仓次数) / loss_stop(当日已亏损停手)。"""
    td = state.get("t_day") or {}
    if td.get("date") != today:
        td = {"date": today, "counts": {}, "loss_stop": False}
        state["t_day"] = td
    td.setdefault("counts", {})
    return td


def _strong_next_now(code):
    """2026-12-26：该票当前是否处于「强次日」 regime（T-1 板块涨>+0.3% / 齐涨/K涨S跌）。
    只读 T-1 已知日线（t_preflight 单一事实源）；异常保守返回 False。"""
    try:
        from t import t_preflight as TPF
        pre = TPF.analyze(TPF._norm(code))
        return bool(pre.get("strong_next"))
    except Exception:  # noqa: BLE001
        return False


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
    rt_cutoff = str(cfg.get("reverse_t_cutoff_time") or "14:45")
    near_cutoff = str(now_hms) >= rt_cutoff
    chg = (cur / sell_px - 1.0) * 100.0
    _nd = 3 if sell_px < 1 else 2
    # 2026-12-26 满仓滚动 mode（ETF/高息股）：总股数不变，只在当天找高低点做差价；
    # 卖出后等回落到低吸目标买回，涨破卖价+0.5%认错买回，截止/超时当天市价买回，绝不 defer/expire。
    # 可选兜底：full_roll_abandon_pct>0 时，尾盘高于卖价达该阈值可放弃当天买回，
    # 登记 FULL_ROLL_DEFER 并在后续 max_wait 日内按 cap_price 限价补回（默认关，见 §257.5）。
    if bool(entry.get("full_roll")):
        _stop_pct = float(entry.get("stop_up_pct") or (cfg.get("strong_next_stop_up_pct") or 0.5)) or 0.5
        _cut = near_cutoff or mins >= float(cfg.get("reverse_t_timeout_min") or 90)
        _ab = adaptive_abandon_threshold(entry.get("code"), sell_px, cfg)
        if _ab["enabled"] and _cut and (cur - sell_px) >= _ab["yuan"] - 1e-9:
            _cap = _ab["cap_price"]
            _cap_pct = (_cap / sell_px - 1.0) * 100.0 if sell_px > 0 else 0.0
            return {"action": "defer_full_roll", "cap_price": _cap,
                    "cap_pct": _cap_pct, "cap_ticks": _ab["cap_ticks"],
                    "abandon_ticks": _ab["ticks"], "abandon_yuan": _ab["yuan"],
                    "abandon_pct": _ab["pct"], "abandon_source": _ab["source"],
                    "max_wait": int(cfg.get("full_roll_defer_max_wait") or 5),
                    "reason": "满仓滚动·尾盘高于卖价%.3f元(%+.1f%%≥%.0ftick/%.3f元)→放弃当天买回，"
                              "标记FULL_ROLL_DEFER；后续≤%.3f(卖价+%.0ftick/+%.1f%%)低点补回，超期强制补回"
                              % (cur - sell_px, chg, _ab["ticks"], _ab["yuan"],
                                 _cap, _ab["cap_ticks"], _cap_pct)}
        if chg >= _stop_pct:
            # 2026-12-29 用户口径：高开尽量找高点减仓，早盘/尾盘不追高买回；
            # 仅竞价龙头 / 右侧启动确认 / 次日高开>55% 才允许追回。
            _q = quote or {}
            _pre = float(_q.get("pre_close") or 0)
            _gap = (sell_px / _pre - 1.0) * 100 if _pre > 0 else 0.0
            try:
                from t import t_order_gate as G
                _ok_chase, _why_chase = G.chase_buy_allowed()
            except Exception:  # noqa: BLE001
                _ok_chase, _why_chase = True, "追高闸不可用"
            if _ok_chase and not (_gap >= 0.2 and _q.get("pre_close")):
                _np = round(max(sell_px * (1.0 + _stop_pct / 100.0), cur * 1.002), _nd)
                return {"action": "buyback", "new_price": _np,
                        "reason": "满仓滚动·涨破卖价%+.1f%%(≥%.1f%%)→提前认错买回保总股数"
                                  % (chg, _stop_pct)}
            return {"action": "expire",
                    "reason": "高开找高点减仓·不追高买回(高开%+.2f%% 涨破卖价%+.1f%%；%s)"
                              % (_gap, chg, _why_chase)}
        if _cut:
            # 2026-12-29 用户口径 + 245 日 QMT 1m 回测（§285）：尾盘高于卖价时
            # 强制 14:45 市价追回均亏 -2164 元/笔（0% 正收益），次日择机补回
            # 均亏 -1363 元/笔且 53.4% 更优；尾盘拉升多为诱多（次日低开 54.1%）。
            # 截止/超时改为不追回、只记录卖飞，避免尾盘追高。
            if cfg.get("full_roll_cutoff_force_buyback", False):
                _np = round(cur * 1.003, _nd)
                return {"action": "buyback", "new_price": _np,
                        "reason": "满仓滚动·截止/超时(%s)→当天市价买回保总股数(现价%.3f→买%.3f)"
                                  % (rt_cutoff, cur, _np)}
            return {"action": "expire",
                    "reason": "满仓滚动·截止/超时(%s)未达买回条件→不尾盘追高，"
                              "撤补单只记录(现价%.3f 卖价%.3f %+.1f%%)"
                              % (rt_cutoff, cur, sell_px, chg)}
        _step = float(entry.get("step") or 0.0)
        _target = round(sell_px - (_step / 2.0 if _step > 0 else max(0.003, sell_px * 0.005)), _nd)
        if cur <= _target:
            _np = round(min(_target, cur * 1.002), _nd)
            return {"action": "buyback", "new_price": _np,
                    "reason": "满仓滚动·回落到低吸目标%.3f(现价%.3f %+.1f%%)→买回保总股数"
                              % (_target, cur, chg)}
        return {"action": "hold", "reason": "满仓滚动·等回落至%.3f(现价%.3f %+.1f%%)；截止%s必买回"
                                            % (_target, cur, chg, rt_cutoff)}
    # 2026-12-26 强次日（T-1 板块/上证偏强）买回规则：卖价上方 +0.5% 提前认错买回；
    # 超时/截止不再延后到次日开盘，必须当天买回（否则次日偏强易卖飞）。
    _strong = bool(entry.get("strong_next"))
    _stop_pct = float(entry.get("stop_up_pct") or (cfg.get("strong_next_stop_up_pct") or 0.0))
    if _strong and _stop_pct > 0 and chg >= _stop_pct:
        _np = round(max(sell_px * (1.0 + _stop_pct / 100.0), cur * 1.002), _nd)
        return {"action": "buyback", "new_price": _np,
                "reason": "反T·强次日涨破卖价%+.1f%%(≥%.1f%%)→提前认错买回防卖飞(卖%.3f→买%.3f)"
                          % (chg, _stop_pct, sell_px, _np)}
    if near_cutoff or mins >= float(cfg.get("reverse_t_timeout_min") or 90):
        reason = "反T截止/超时(卖价%.2f 现价%.2f %+.1f%% 截止%s)" % (sell_px, cur, chg, rt_cutoff)
        if _strong:
            _np = round(cur * 1.003, _nd)
            return {"action": "buyback", "new_price": _np,
                    "reason": reason + "｜强次日(板块涨)·不延后到次日·强制当天市价买回(现价%.3f→买%.3f)"
                              % (cur, _np)}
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
            pr = STP.predict_next_open(code=entry.get("code"))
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

    # 2026-12-24：量价四象限软闸（默认 off；开 cfg.vp_quadrant_gate=true 才拦买回）
    if cfg.get("vp_quadrant_gate"):
        try:
            from t import vp_quadrant_gate as VQ
            _vq = VQ.check_buyback(entry.get("code"))
            if _vq and _vq.get("block"):
                return {"action": "defer", "reason": "量价四象限闸：%s→不买回并记录" % _vq["reason"]}
        except Exception:  # noqa: BLE001
            pass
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
    # 2026-12-30：跨进程撤单锁 + 撤单前复查最新券商场；人工已撤/已成直接跳过，绝不并发重复撤
    try:
        from qmt import cancel_sync as CS
        with CS.cancel_lock() as got:
            if not got:
                return {"ok": False, "skipped": True, "why": "撤单同步锁被其它进程占用，本轮跳过"}
            allow, why, _row = CS.precheck(remark=remark, order_id=order.get("order_id"),
                                           code=order.get("code"))
            if not allow:
                return {"ok": False, "skipped": True, "why": why}
            return _do_cancel_locked(order, st_row, reason, now_ts, remark)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "why": str(e)[:120]}


def _do_cancel_locked(order, st_row, reason, now_ts, remark):
    """已持跨进程锁且复查通过后的实际投递（内部函数，请勿直接调用）。"""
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
            # 2026-12-29：data/trade_guard.json 的 maxOrderQty=500 是给选股小单用的，
            # ETF 做T/回补单常为 2~4 万股，不能被误拦；此类单改由
            # qmt_bridge_order.submit_sell_orders → t_order_gate.filter_orders 统一把关
            # （大幅减仓→发通知、溢价、整仓、磨底脉冲），不放行任何未过闸的单。
            _rt = str(reason or "") + " " + str(tag or "")
            _is_t = any(k in _rt for k in ("反T", "回补", "做T", "短T", "ETF", "REVT",
                                           "ORDMON", "FULL_ROLL", "满仓滚动"))
            if not (_is_t and "超过单笔最大股数" in str(chk.get("reason") or "")):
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


def _trading_days_between(d0, d1):
    """估算两日期之间经过的工作日数（不含节假日历，仅用于 FULL_ROLL_DEFER 超期判定）。"""
    try:
        a = datetime.datetime.strptime(str(d0)[:10], "%Y-%m-%d").date()
        b = datetime.datetime.strptime(str(d1)[:10], "%Y-%m-%d").date()
        n, cur = 0, a
        while cur < b:
            cur += datetime.timedelta(days=1)
            if cur.weekday() < 5:
                n += 1
        return n
    except Exception:  # noqa: BLE001
        try:
            return max(0, (datetime.datetime.strptime(str(d1)[:10], "%Y-%m-%d").date() -
                           datetime.datetime.strptime(str(d0)[:10], "%Y-%m-%d").date()).days)
        except Exception:
            return 0


def _full_roll_code(code):
    """ETF/高息股默认满仓滚动（有卖必买回，总股数不变）；档案显式优先。"""
    try:
        from t import stock_t_profile as STP
        return STP.roll_mode(code) == "full_roll"
    except Exception:  # noqa: BLE001
        return False


def net_reduce_rebuy_allowed(code, sell_px=0.0, cfg=None):
    """2026-12-26 改版（用户口径：用三类买点替换「冰点+四指数≥3UP」）：

    NET_REDUCE 默认**不买回**（趋势向下/近5日≤-3% → 净减仓、不强制当天买回）；
    **仅当**三类买点任一成立才允许登记回补（需要买回）：
      ① 恐慌性买点：跌停家数 TOP3 且 >=前20日均值×2 + 全池跌幅 TOP3 且 >=前20日均值×2；
      ② 左侧共振买点：四指数连续3日不创新低（low 逐日抬高）+ 收阳止跌；
      ③ 右侧确认买点：左侧后5日内上证中阳(>=1.0%) + 多数指数放量(>=1.2×前5日均量)。
    单一事实源 `market.buy_point_signal`（APK 镜像 BuyPointGate.kt）。
    EXIT_CAP（逐票清仓上限）仍绝不回补。回补数量按 cfg['net_reduce_rebuy_ratio']
    （默认 0.5）减半，仍受 decide_reverse_t 回落价差与亏损闸约束。
    """
    cfg = cfg or {}
    if str(cfg.get("net_reduce_rebuy", "1")).strip().lower() in ("0", "false", "no", "off"):
        return False, "net_reduce_rebuy=false"
    try:
        from market import buy_point_signal as BPS
        ok, st = BPS.gate_ok()
    except Exception as e:  # noqa: BLE001
        return False, "三类买点读取失败:%s" % e
    if ok:
        return True, "买点闸通过(%s %s: %s) → 允许登记回补" % (
            (st or {}).get("date") or "", (st or {}).get("label") or "",
            (st or {}).get("note") or "")
    return False, "无三类买点(%s)" % ((st or {}).get("note") or (st or {}).get("label") or "无买点")


def _detect_sell_fills(fills_doc, deals_doc, state, now_ts, cutoff="14:45", cfg=None):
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
            continue   # 14:45 后成交的卖单不登记反T（尾盘不做T）
        remark = str(f.get("remark") or "")
        # 2026-12-30：用户手工卖出不得触发自动反T回补，避免自动交易与手工操作交叉
        if not _is_strategy_order(f):
            continue
        side = str(f.get("side") or "").lower()
        if side != "sell" and not remark.startswith(("S|", "SS|", "STEXIT|")):
            continue
        # 2026-12-24：EXIT_CAP（逐票清仓上限）绝不回补，避免把刚清掉的仓位买回来；
        # 2026-12-26 改版：NET_REDUCE 仅「三类买点任一成立（恐慌/左侧共振/右侧确认）」时允许回补。
        if "EXIT_CAP" in remark or "FWD_T" in remark:
            continue   # FWD_T 正T止盈卖单由 etf_forward_t 闭环管辖，不登记反T回补
        net_reduce = "NET_REDUCE" in remark
        code = _norm_code(f.get("code") or "")
        px = float(f.get("price") or 0)
        qty = int(f.get("qty") or 0)
        if not code or px <= 0 or qty <= 0:
            continue
        full_roll = ("FULL_ROLL" in remark) or _full_roll_code(code)
        if full_roll:
            net_reduce = False   # 满仓滚动有卖必买回，不转净减仓
        if net_reduce:
            ok_nr, why_nr = net_reduce_rebuy_allowed(code, px, cfg)
            if not ok_nr:
                continue
        key = "F|%s|%.3f|%d|%s|%s" % (code, px, qty, remark, ts[:19])
        if key in seen:
            continue
        seen.add(key)
        import re as _re
        _m = _re.search(r"低吸\s*([0-9.]+)", remark)
        _buy = float(_m.group(1)) if _m else 0.0
        out.append({"code": code, "sell_price": px, "qty": qty, "key": key,
                    "source": "fills", "remark": remark, "net_reduce": net_reduce,
                    "full_roll": full_roll,
                    "step": round(px - _buy, 3) if px > _buy > 0 else 0.0})
    for d in (deals_doc.get("deals") or []):
        if str(d.get("side") or "").lower() != "sell":
            continue
        code = _norm_code(d.get("code") or "")
        px = float(d.get("price") or 0)
        qty = int(d.get("qty") or 0)
        tm = str(d.get("time") or "")
        oid = str(d.get("order_id") or "")
        if "EXIT_CAP" in oid or "FWD_T" in oid:
            continue   # 清仓上限/正T闭环不登记反T（与 fills 分支同口径）
        net_reduce = "NET_REDUCE" in oid
        if not code or px <= 0 or qty <= 0:
            continue
        if _full_roll_code(code):
            net_reduce = False
        if net_reduce:
            ok_nr, why_nr = net_reduce_rebuy_allowed(code, px, cfg)
            if not ok_nr:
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
                    "source": "deals", "remark": "", "net_reduce": net_reduce,
                    "full_roll": _full_roll_code(code)})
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
    # 2026-12-30：检测「人工撤销策略单」→ 抑制自动重挂，人工加价重卖的新单以 MANUAL 归属进入同一限额池
    try:
        from qmt import manual_takeover as _MT
        _exp_doc = _load(ORDERS_EXPORT, {})
        for _ev in _MT.detect_from_exports(_exp_doc, fills_doc):
            summary["alerts"].append(_ev)
            if not dry_log:
                log_event(_ev)
    except Exception:  # noqa: BLE001
        pass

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

    max_wait_ticks = int(cfg.get("max_cancel_wait_ticks") or 24)  # 5s×24=2min

    def _cancel_waiting(res):
        txt = str(res.get("why") or "") + " " + " ".join(str(x) for x in (res.get("reasons") or []))
        return ("冷却中" in txt or "已在撤单队列" in txt)

    for o in pending:
        if _is_fwd_t_order(o):
            continue   # 正T买卖闭环由 t.etf_forward_t 单独管辖，避免双主体撤改同一张单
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
        # 2026-12-30：只管策略信号挂单，用户手工挂单不参与自动撤改/过期（仅展示）
        if not _is_strategy_order(o):
            st_row["source_kind"] = "user_manual"
            continue
        st_row["source_kind"] = "strategy"
        # 冷却等待超过上限：标记失效，静默停止重试（直到该单消失/次日清状态）
        if st_row.get("cancel_give_up"):
            continue
        q = (quotes or {}).get(code) or {}
        if bars_override is not None:
            bars = bars_override.get(code) or []
        else:
            bars = get_bars(code)
        met = trend_metrics(bars, float(q.get("price") or 0))
        dec = decide_order(o, q, met, st_row, cfg, now_ts=now_ts, now_hms=now_hms)
        st_row["last_decision"] = dec.get("action")
        st_row["last_reason"] = dec.get("reason")

        def _handle_cancel_wait(res):
            """冷却/未消费撤单：静默等待，超限则标记失效并只报一次。"""
            if not _cancel_waiting(res):
                st_row["cancel_wait_ticks"] = 0
                return False
            n = int(st_row.get("cancel_wait_ticks") or 0) + 1
            st_row["cancel_wait_ticks"] = n
            if n >= max_wait_ticks:
                st_row["cancel_give_up"] = True
                rec = {"event": "cancel_give_up", "code": code, "side": o.get("side"),
                       "price": o.get("price"),
                       "reason": "撤单冷却/未消费重试%d次超限，标记不可控停止重试" % n}
                summary["alerts"].append(rec)
                if not dry_log:
                    log_event(rec)
            return True

        if dec["action"] == "cancel":
            res = _do_cancel(o, st_row, dec["reason"], cfg, now_ts)
            if _handle_cancel_wait(res):
                continue
            rec = {"event": "cancel", "code": code, "side": o.get("side"),
                   "price": o.get("price"), "reason": dec["reason"], "res": res}
            summary["cancels"].append(rec)
            if not dry_log:
                log_event(rec)
        elif dec["action"] == "replace":
            nrep = int(st_row.get("replace_count") or 0)
            if nrep < 2:
                cres = _do_cancel(o, st_row, dec["reason"], cfg, now_ts)
                if _handle_cancel_wait(cres):
                    continue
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
                if _handle_cancel_wait(res):
                    continue
                rec = {"event": "cancel", "code": code,
                       "reason": dec["reason"] + "·重挂上限", "res": res}
                summary["cancels"].append(rec)
                if not dry_log:
                    log_event(rec)
        elif dec["action"] == "alert":
            summary["alerts"].append({"code": code, "reason": dec["reason"]})
            if not dry_log:
                log_event({"event": "alert", "code": code, "reason": dec["reason"]})
        if dry_log is False and dec["action"] == "hold":
            pass

    # 新卖成交 → 登记反T（report 模式只读不写状态）
    if cfg.get("allow_place", True) and str(cfg.get("mode") or "").lower() != "report":
        for nf in _detect_sell_fills(fills_doc, deals_doc, state, now_ts,
                                     cutoff=str(cfg.get("reverse_t_cutoff_time") or "14:45"), cfg=cfg):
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
            _sn = _strong_next_now(_code)
            _fr = bool(nf.get("full_roll")) or _full_roll_code(_code)
            if _fr and any(x.get("status") == "pending" and _norm_code(x.get("code")) == _code
                           for x in (state.get("full_roll_defers") or [])):
                _a = {"event": "full_roll_defer_block", "code": _code,
                      "reason": "满仓滚动已有FULL_ROLL_DEFER待补回标记→暂停新开卖单避免叠加空头敞口"}
                summary["alerts"].append({"code": _code, "reason": _a["reason"]})
                if not dry_log:
                    log_event(_a)
                continue
            rt[rk] = {"code": nf["code"], "sell_price": nf["sell_price"],
                      "qty": nf["qty"], "created_ts": now_ts,
                      "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts)),
                      "status": "wait", "source": nf.get("source"),
                      "net_reduce": bool(nf.get("net_reduce")),
                      "full_roll": _fr,
                      "step": nf.get("step") or 0.0,
                      "strong_next": _sn,
                      "stop_up_pct": (float(cfg.get("strong_next_stop_up_pct") or 0.5)
                                      if (_sn or _fr) else 0.0)}
            tday["counts"][_code] = int(tday["counts"].get(_code) or 0) + 1
            summary["reverse_t"].append({"event": "register", "code": nf["code"],
                                         "sell_price": nf["sell_price"], "qty": nf["qty"],
                                         "day_count": tday["counts"][_code]})
            if not dry_log:
                log_event(summary["reverse_t"][-1])
    # 2026-12-26 满仓滚动 FULL_ROLL_DEFER 标记补回：后续交易日低点触及 cap_price 限价补回；
    # 超 max_wait 交易日未补回 → 按现价强制补回并告警（避免无限期裸空敞口）。
    defers = state.setdefault("full_roll_defers", [])
    _hms_num = int(now_hms.replace(":", ""))
    for df in list(defers):
        if df.get("status") != "pending":
            continue
        _dc = _norm_code(df.get("code"))
        _dq = float(((quotes or {}).get(_dc) or {}).get("price") or 0)
        _cap = float(df.get("cap_price") or 0)
        if not _dc or _dq <= 0 or _cap <= 0:
            continue
        _nd = 3 if _cap < 1 else 2
        _mw = int(df.get("max_wait") or cfg.get("full_roll_defer_max_wait") or 5)
        _age = _trading_days_between(df.get("date") or today, today)
        _forced = _age >= _mw
        _cut_hms = str(cfg.get("reverse_t_cutoff_time") or "14:45").replace(":", "")
        _cut_num = int(_cut_hms) if _cut_hms.isdigit() else 1445
        if not _forced and (_dq > _cap or not (930 <= _hms_num <= _cut_num)):
            continue
        _bp = round(_cap if not _forced else _dq * 1.003, _nd)
        _res = _do_place(_dc, "buy", int(df.get("qty") or 0), _bp,
                         "满仓滚动超期强制补回·FULL_ROLL_DEFER" if _forced else
                         "满仓滚动标记补回·FULL_ROLL_DEFER", cfg, tag="REVT_DEFER")
        df["status"] = "placed" if _res.get("ok") else ("pending" if not _forced else "forced_failed")
        df["placed_price"] = _bp
        df["placed_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts))
        _rec = {"event": "full_roll_defer_forced" if _forced else "full_roll_defer_fill",
                "code": _dc, "qty": df.get("qty"), "sell_price": df.get("sell_price"),
                "cap_price": _cap, "buy_price": _bp, "wait_days": _age, "res": _res}
        summary["reverse_t"].append(_rec)
        if not dry_log:
            log_event(_rec)
    # 反T决策
    for rk, ent in list(rt.items()):
        if ent.get("status") not in ("wait", "buyback_pending"):
            continue
        code = _norm_code(ent.get("code"))
        q = (quotes or {}).get(code) or {}
        dec = decide_reverse_t(ent, q, cfg, now_ts=now_ts, now_hms=now_hms)
        if dec["action"] == "buyback":
            buy_qty = int(ent.get("qty") or 0)
            if ent.get("net_reduce") and not ent.get("full_roll"):
                ratio = float(cfg.get("net_reduce_rebuy_ratio") or 0.5)
                ratio = max(0.1, min(1.0, ratio))
                buy_qty = max(100, min(buy_qty, int(buy_qty * ratio // 100) * 100))
            _remark = ("满仓滚动回补·保总股数" if ent.get("full_roll") else
                       ("反T回补·NET_REDUCE三类买点" if ent.get("net_reduce") else "反T回补"))
            res = _do_place(code, "buy", buy_qty, dec.get("new_price"), _remark, cfg, tag="REVT")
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
        elif dec["action"] == "defer_full_roll":
            # 2026-12-26 满仓滚动尾盘放弃买回（可选）：标记 FULL_ROLL_DEFER，后续低点补回；
            # 未补回期间禁止同票新开满仓滚动卖单。
            if ent.get("buyback_order_id"):
                try:
                    _do_cancel({"id": ent.get("buyback_order_id"), "code": code},
                               {"first_seen": now_ts}, "满仓滚动放弃当天买回·撤回补单", cfg, now_ts)
                except Exception:
                    pass
            ent["status"] = "deferred"
            ent["last_action"] = dec["reason"]
            state.setdefault("full_roll_defers", []).append({
                "code": code, "qty": int(ent.get("qty") or 0),
                "sell_price": ent.get("sell_price"), "cap_price": dec.get("cap_price"),
                "cap_ticks": dec.get("cap_ticks"), "abandon_ticks": dec.get("abandon_ticks"),
                "abandon_yuan": dec.get("abandon_yuan"), "abandon_pct": dec.get("abandon_pct"),
                "abandon_source": dec.get("abandon_source"),
                "max_wait": dec.get("max_wait"), "date": today,
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts)),
                "status": "pending", "mark": "FULL_ROLL_DEFER", "reason": dec["reason"]})
            rec = {"event": "full_roll_defer", "code": code, "date": today,
                   "sell_price": ent.get("sell_price"), "cap_price": dec.get("cap_price"),
                   "cap_ticks": dec.get("cap_ticks"), "abandon_ticks": dec.get("abandon_ticks"),
                   "abandon_yuan": dec.get("abandon_yuan"), "abandon_pct": dec.get("abandon_pct"),
                   "abandon_source": dec.get("abandon_source"),
                   "max_wait": dec.get("max_wait"), "reason": dec["reason"]}
            summary["reverse_t"].append(rec)
            if not dry_log:
                log_event(rec)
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
