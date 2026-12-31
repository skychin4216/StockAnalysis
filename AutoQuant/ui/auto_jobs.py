# -*- coding: utf-8 -*-
"""自动化交易引擎（Auto Trading Desk，2026-10-26）

设计参考（业界条件单/智能委托的通用范式）：
    富途/老虎的「条件单」= 触发条件 + 委托方式 + 数量上限 + 有效期 + 每日次数；
    券商的「智能条件单」= 价格/涨跌幅/回踩均线 触发 → 限价或市价 下单；
    网格做T = 底仓不动，区间分档低吸高抛，日内往返次数上限，尾盘归位；
    策略任务 = 选股结果 → 组合规则（每轮只数 / 单票金额 / 大盘闸门）。

本模块只做**规则判定 + 调网关**，不下重注：
    - 交易通道统一走 `smalltools/trade/trade_gateway.py`（paper=模拟盘落盘，qmt=实盘）
    - 风控由网关内置（单票 30% / 前2大 55% / 组合浮亏禁开仓）+ 交易闸门（trade_guard）
    - 任务持久化 `data/auto_jobs.json`，流水 `data/auto_jobs_log.jsonl`
    - 默认 paper；实盘必须网关 dry_run=False 且 TRADE_LIVE=1（双重确认）

四类任务模板：
    single_buy  单票条件买入（价格/涨跌幅/回踩MA20 → 买入，限数量金额）
    stop_take   持仓止盈止损（止损/止盈/移动止盈，可分批）
    t_grid      持仓 T+0 网格（区间分档低吸高抛，尾盘归位）
    pick_auto   选股方案自动执行（账本 Top N → 按金额买入，带大盘闸门）
"""
import io
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta

from ui.paths import app_path

# ── 路径 ──────────────────────────────────────────────────────────────
JOBS_PATH = app_path(os.path.join("data", "auto_jobs.json"))
LOG_PATH = app_path(os.path.join("data", "auto_jobs_log.jsonl"))
# 2026-12-25：任务执行通道（默认 paper 模拟盘；qmt=实盘，须二次确认 + 逐任务白名单）
CHANNEL_PATH = app_path(os.path.join("data", "auto_jobs_channel.json"))
RISK_PATH = app_path(os.path.join("data", "auto_jobs_risk.json"))
PAPER_ORDERS_PATH = app_path(os.path.join("data", "auto_jobs_paper_orders.json"))
LIVE_ALLOWED_TEMPLATES = ("single_buy",)   # 最小风险默认：仅「单票条件买入」可进实盘


def live_allowed_templates():
    """实盘允许模板白名单（data/auto_jobs_channel.json 的 live_templates 可覆盖）。"""
    try:
        cfg = load_channel()
        v = cfg.get("live_templates")
        if isinstance(v, (list, tuple)) and v:
            return tuple(str(x) for x in v)
        if isinstance(v, str) and v.strip():
            return tuple(x.strip() for x in v.split(",") if x.strip())
    except Exception:  # noqa: BLE001
        pass
    return LIVE_ALLOWED_TEMPLATES
DEFAULT_CHANNEL = {"channel": "paper", "live_daily_max": 1, "daily_loss_limit": 1000.0}  # 实盘单日最多1笔；日亏损熔断1000元
_INJECTED_LIVE_ENV = False


def load_channel():
    cfg = dict(DEFAULT_CHANNEL)
    try:
        with open(CHANNEL_PATH, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            if d.get("channel") in ("paper", "qmt"):
                cfg["channel"] = d.get("channel")
            try:
                cfg["live_daily_max"] = max(1, int(d.get("live_daily_max") or 1))
            except (TypeError, ValueError):
                pass
            try:
                cfg["daily_loss_limit"] = max(0.0, float(d.get("daily_loss_limit") or 0))
            except (TypeError, ValueError):
                pass
    except Exception:  # noqa: BLE001
        pass
    return cfg


def save_channel(patch):
    cfg = load_channel()
    for k, v in (patch or {}).items():
        if k == "channel" and v in ("paper", "qmt"):
            cfg["channel"] = v
        elif k == "live_daily_max":
            try:
                cfg["live_daily_max"] = max(1, min(50, int(v)))
            except (TypeError, ValueError):
                pass
        elif k == "daily_loss_limit":
            try:
                cfg["daily_loss_limit"] = max(0.0, min(1000000.0, float(v)))
            except (TypeError, ValueError):
                pass
    try:
        os.makedirs(os.path.dirname(CHANNEL_PATH), exist_ok=True)
        tmp = CHANNEL_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CHANNEL_PATH)
    except Exception:  # noqa: BLE001
        pass
    return cfg


def _ensure_live_env():
    """进程内把 TRADE_LIVE 置 1（仅限本进程显式创建实盘引擎时；文件总闸须已开）。"""
    global _INJECTED_LIVE_ENV
    v = (os.environ.get("TRADE_LIVE") or "").strip().lower()
    if v in ("1", "true", "yes"):
        return
    os.environ["TRADE_LIVE"] = "1"
    _INJECTED_LIVE_ENV = True


def release_live_env():
    """撤销本进程注入的 TRADE_LIVE（切回 paper / 急停时调用）。"""
    global _INJECTED_LIVE_ENV
    if _INJECTED_LIVE_ENV:
        os.environ.pop("TRADE_LIVE", None)
        _INJECTED_LIVE_ENV = False

TEMPLATES = {
    "single_buy": {
        "label": "单票条件买入",
        "desc": "价格/涨跌幅/回踩均线触发 → 自动买入，可限股数与金额",
    },
    "stop_take": {
        "label": "持仓止盈止损",
        "desc": "止损 / 止盈 / 移动止盈 → 自动卖出（可分批）",
    },
    "t_grid": {
        "label": "持仓 T+0 网格",
        "desc": "底仓不动，区间分档低吸高抛，尾盘归位，日内限往返次数",
    },
    "pick_auto": {
        "label": "选股方案自动执行",
        "desc": "选股账本 Top N → 按单票金额自动买入，可带大盘闸门",
    },
}


# ── smalltools 依赖（源码模式补 sys.path；frozen 已打包进 exe）────────────
def _ensure_smalltools():
    if getattr(sys, "frozen", False):
        return
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    p = os.path.join(root, "smalltools")
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)


_ensure_smalltools()


def _gateway_cls():
    try:
        from trade import trade_gateway as tg # noqa: PLC0415
        return tg
    except Exception:  # noqa: BLE001
        return None


def _rt_quote(codes):
    """paper 实时行情：QMT 快照优先，连不上才回落腾讯（2026-12-29 用户口径）。"""
    try:
        from t import paper_data_source as PDS  # noqa: PLC0415
        q, _src = PDS.preferred_quotes(codes)
        return q
    except Exception as e:  # noqa: BLE001
        return {"_err": str(e)}


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PAPER_PICK_SIGNALS = os.path.join(REPO_ROOT, "data", "records", "paper_pick_signals.jsonl")


def record_paper_pick_signals(rows, asof, quotes=None):
    """手工/自动选股结果按周期落 paper 巡诊台账（不写 PC 账户）。

    rows: [(period, code, name, score, price, reason), ...]
    """
    if not rows:
        return 0
    quotes = quotes or {}
    seen = set()
    if os.path.isfile(PAPER_PICK_SIGNALS):
        try:
            with open(PAPER_PICK_SIGNALS, encoding="utf-8") as f:
                for ln in f.readlines()[-3000:]:
                    try:
                        d = json.loads(ln)
                        seen.add((str(d.get("asof") or ""), str(d.get("period") or ""),
                                  str(d.get("code") or "")[-6:]))
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass
    add = []
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for period, code, name, score, _p, reason in rows:
        c6 = str(code or "")[-6:]
        if not c6:
            continue
        key = (str(asof or ""), str(period or ""), c6)
        if key in seen:
            continue
        seen.add(key)
        q = quotes.get(c6) or {}
        add.append({"ts": ts, "date": ts[:10], "asof": str(asof or ""),
                    "period": str(period or ""), "code": c6, "name": name or "",
                    "price": float(q.get("price") or 0),
                    "score": score, "reason": str(reason or "")[:120],
                    "source": "paper选股"})
    if add:
        os.makedirs(os.path.dirname(PAPER_PICK_SIGNALS), exist_ok=True)
        with open(PAPER_PICK_SIGNALS, "a", encoding="utf-8") as f:
            for r in add:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return len(add)


def _ma20(code):
    """取 20 日均线（K 线来自 kline_store，缺失返回 0）。"""
    try:
        from t.t_range import snaps_of  # noqa: PLC0415
        snaps = snaps_of(code, 40)
        closes = [float(s["close"]) for s in snaps[-20:] if s.get("close")]
        return sum(closes) / len(closes) if len(closes) >= 20 else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def _build_t_plan(code):
    """T-1 做T计划（预测区间 + 分档），引擎与表单「自动填充」共用。"""
    try:
        from t.t_range import build_plan  # noqa: PLC0415
        return build_plan(code) or {}
    except Exception as e:  # noqa: BLE001
        return {"error": "%s: %s" % (type(e).__name__, e)}


# ── 时间 ──────────────────────────────────────────────────────────────
def is_trading_time(now=None):
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 100 + now.minute
    return (930 <= hm <= 1130) or (1300 <= hm <= 1500)


def _hm(now=None):
    now = now or datetime.now()
    return now.hour * 100 + now.minute


def _today():
    return datetime.now().strftime("%Y-%m-%d")


# ── 任务存取 ───────────────────────────────────────────────────────────
def new_job(template, name="", symbol="", params=None):
    return {
        # 2026-12-09：原「秒级时间戳 + 毫秒后4位」在批量导入时会碰撞
        # （实测 21 个任务只有 3 个唯一 id，选中一行会同时改/删一批），改 uuid4。
        "id": "j_%s_%s" % (datetime.now().strftime("%Y%m%d%H%M%S"), uuid.uuid4().hex[:8]),
        "name": name or TEMPLATES.get(template, {}).get("label", template),
        "template": template,
        "symbol": symbol,
        "enabled": False,
        # 2026-12-25：实盘白名单（默认 False；仅 single_buy 可勾，在 QMT 实盘通道下才下真单）
        "allow_live": False,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "params": params or default_params(template),
        "state": {"day": "", "fired_today": 0, "bought_today": 0, "rounds_today": 0,
                  "last_fire_ts": "", "last_action": "", "peak": 0.0,
                  "plan_date": "", "plan": {}},
        "stats": {"fires": 0, "buys": 0, "sells": 0},
    }


def default_params(template):
    if template == "single_buy":
        return {"trigger": "price_le", "target": 0.0, "order_type": "limit",
                "slippage_pct": 0.2, "max_qty": 500, "max_amount": 20000.0,
                "allow_add": False, "valid_days": 5, "max_per_day": 1,
                "cooldown_min": 30, "note": ""}
    if template == "stop_take":
        return {"cost": 0.0, "stop_loss_pct": -6.0, "take_profit_pct": 10.0,
                "trailing_pct": 0.0, "sell_frac": 1.0, "pause_after": True}
    if template == "t_grid":
        return {"mode": "auto", "low": 0.0, "high": 0.0, "tiers": 3,
                "qty_per_tier": 200, "max_rounds": 2, "min_amp_pct": 2.0,
                "eod_flat": True, "eod_time": "14:50", "auto_refresh": True}
    return {"source": "ledger", "periods": ["短线", "中线", "长线"], "top_n": 3,
            "amount_per": 10000.0, "max_qty": 500, "require_market_ok": True,
            "market_thr": -1.0, "window_from": "09:35", "window_to": "14:50",
            "once_per_day": True}


def ensure_daily_pick_paper_job():
    """2026-12-27 用户口径：模拟盘跑每日选股策略，QMT 持仓跑做T/条件单。

    幂等创建/启用一条 `pick_auto` 任务（「模拟盘每日选股」），恒走 paper 网关、
    `allow_live=False`，且每交易日只触发一次。不会改动用户的其它任务。
    """
    jobs = load_jobs()
    job = next((j for j in jobs if j.get("template") == "pick_auto"
                and "模拟盘每日选股" in str(j.get("name") or "")), None)
    if job is None:
        job = new_job("pick_auto", "模拟盘每日选股",
                      params=dict(default_params("pick_auto"), note="模拟盘每日选股（paper）"))
        job["enabled"] = True
        job["allow_live"] = False
        jobs.append(job)
        save_jobs(jobs)
        return job, "created"
    changed = False
    if not job.get("enabled"):
        job["enabled"] = True
        changed = True
    if job.get("allow_live"):
        job["allow_live"] = False
        changed = True
    if changed:
        save_jobs(jobs)
    return job, ("updated" if changed else "exists")


def load_jobs():
    try:
        with open(JOBS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        jobs = data.get("jobs") if isinstance(data, dict) else data
        jobs = [j for j in (jobs or []) if isinstance(j, dict) and j.get("template")]
        # 历史台账里已有碰撞 id：加载时无感修复（不改参数/状态），否则按 id 的
        # 启用/复制/删除会一次误操作一批任务。下次 save_jobs 会写回新 id。
        seen = set()
        for j in jobs:
            jid = j.get("id") or ""
            if not jid or jid in seen:
                j["id"] = "j_%s_%s" % (datetime.now().strftime("%Y%m%d%H%M%S"),
                                       uuid.uuid4().hex[:8])
            seen.add(j["id"])
            j["allow_live"] = bool(j.get("allow_live")) and j.get("template") in live_allowed_templates()
        return jobs
    except Exception:  # noqa: BLE001
        return []


def save_jobs(jobs):
    try:
        os.makedirs(os.path.dirname(JOBS_PATH), exist_ok=True)
        with open(JOBS_PATH, "w", encoding="utf-8") as f:
            json.dump({"updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                       "jobs": jobs}, f, ensure_ascii=False, indent=1)
        return True
    except Exception:  # noqa: BLE001
        return False


def append_log(rec):
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def read_log(n=200):
    out = []
    try:
        with open(LOG_PATH, encoding="utf-8") as f:
            for line in f.readlines()[-n:]:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    except Exception:  # noqa: BLE001
        pass
    return out


def live_orders_today():
    """今日已提交的实盘单数（result=submitted/filled 且 live=True）。"""
    today = _today()
    n = 0
    try:
        if not os.path.isfile(LOG_PATH):
            return 0
        with open(LOG_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("live") and str(r.get("ts") or "")[:10] == today \
                        and r.get("result") in ("submitted", "filled"):
                    n += 1
    except Exception:  # noqa: BLE001
        pass
    return n


# ── 2026-12-27：日亏损熔断 / 撤单改单 / 按任务绩效归因 ─────────────────
def _all_logs():
    try:
        if not os.path.isfile(LOG_PATH):
            return []
        with open(LOG_PATH, encoding="utf-8") as f:
            out = []
            for ln in f:
                ln = ln.strip()
                if ln:
                    try:
                        out.append(json.loads(ln))
                    except ValueError:
                        pass
            return out
    except Exception:  # noqa: BLE001
        return []


def daily_pnl(today=None):
    """按 FIFO 配对当日已实现卖出盈亏（仅任务管理流水范围，不含 QMT 手动成交）。"""
    today = today or _today()
    fifo = {}
    pnl = 0.0
    for r in _all_logs():
        if r.get("result") not in ("filled", "submitted"):
            continue
        sym = r.get("symbol")
        qty = int(r.get("qty") or 0)
        px = float(r.get("price") or 0)
        if not sym or qty <= 0 or px <= 0:
            continue
        side = r.get("side")
        q = fifo.setdefault(sym, [])
        if side == "buy":
            q.append([qty, px])
        elif side == "sell":
            left = qty
            while left > 0 and q:
                bq, bpx = q[0]
                take = min(left, bq)
                if str(r.get("ts") or "")[:10] == today:
                    pnl += (px - bpx) * take
                left -= take
                bq -= take
                if bq <= 0:
                    q.pop(0)
                else:
                    q[0][0] = bq
    return round(pnl, 2)


def _load_risk():
    try:
        with open(RISK_PATH, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {}


def _save_risk(st):
    try:
        os.makedirs(os.path.dirname(RISK_PATH), exist_ok=True)
        tmp = RISK_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        os.replace(tmp, RISK_PATH)
    except Exception:  # noqa: BLE001
        pass


def risk_status():
    """日亏损熔断状态：limit<=0=关闭；tripped=True 时禁止一切任务下单。"""
    cfg = load_channel()
    limit = float(cfg.get("daily_loss_limit") or 0)
    st = _load_risk()
    today = _today()
    if st.get("date") != today:
        st = {"date": today, "tripped": False, "pnl": 0.0, "limit": limit,
              "reason": "", "ts": ""}
        _save_risk(st)
    pnl = daily_pnl(today)
    st["pnl"] = pnl
    st["limit"] = limit
    if limit > 0 and pnl <= -limit and not st.get("tripped"):
        st["tripped"] = True
        st["reason"] = "今日已实现亏损 %.2f 元 ≤ -%.2f 元熔断线" % (pnl, limit)
        st["ts"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _save_risk(st)
    return st


def check_daily_loss():
    """下单前调用：返回 (是否允许, 拦截原因)。"""
    st = risk_status()
    if st.get("tripped"):
        return False, "🛑 日亏损熔断：%s（到次日或手动解除后恢复）" % st.get("reason")
    return True, ""


def trip_daily_loss(reason="人工熔断"):
    st = risk_status()
    st["tripped"] = True
    st["reason"] = reason
    st["ts"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _save_risk(st)
    return st


def reset_daily_loss():
    st = risk_status()
    st["tripped"] = False
    st["reason"] = ""
    st["ts"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _save_risk(st)
    return st


def _load_paper_orders():
    try:
        with open(PAPER_ORDERS_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return list(d.get("orders") or []) if isinstance(d, dict) else []
    except Exception:  # noqa: BLE001
        return []


def _save_paper_orders(rows):
    try:
        os.makedirs(os.path.dirname(PAPER_ORDERS_PATH), exist_ok=True)
        tmp = PAPER_ORDERS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"orders": rows}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PAPER_ORDERS_PATH)
    except Exception:  # noqa: BLE001
        pass


def _quote_px(quote):
    if isinstance(quote, dict):
        for k in ("last", "price", "close", "last_price"):
            try:
                v = float(quote.get(k) or 0)
                if v > 0:
                    return v
            except (TypeError, ValueError):
                continue
    try:
        return float(quote or 0)
    except (TypeError, ValueError):
        return 0.0


def _marketable(side, limit_px, quote):
    q = _quote_px(quote)
    if q <= 0 or not limit_px:
        return True       # 无实时价时按原即时成交口径，保证离线/测试可用
    return (q <= limit_px) if side == "buy" else (q >= limit_px)


def pending_orders():
    """在途委托：paper 在途单簿 + 实盘 submitted 流水（排除已撤/已改）。"""
    closed = set()
    logs = _all_logs()
    for r in logs:
        if r.get("cancels_order"):
            closed.add(str(r["cancels_order"]))
    out = []
    for po in _load_paper_orders():
        if po.get("status") == "pending":
            item = dict(po)
            item["result"] = "submitted"
            item["paper_order_id"] = po.get("order_id")
            out.append(item)
    for idx, r in enumerate(logs):
        if r.get("result") == "submitted" and str(r.get("ts")) not in closed \
                and not r.get("paper_order_id"):
            item = dict(r)
            item["_log_idx"] = idx
            out.append(item)
    return out


def cancel_order(rec, reason="人工撤单"):
    """撤单：paper 撤在途单簿；实盘按 order_id 写 QMT 桥 cancel_orders.json。"""
    rec = rec or {}
    ans = {"ok": False, "reason": ""}
    order_id = str(rec.get("paper_order_id") or rec.get("order_id") or "")
    symbol = rec.get("symbol") or ""
    try:
        from qmt import request_id as _RID
        rid = _RID.extract(rec.get("request_id") or order_id)
    except Exception:  # noqa: BLE001
        rid = ""
    rows = _load_paper_orders()
    hit = [p for p in rows if p.get("order_id") == order_id and p.get("status") == "pending"]
    if hit:
        for p in hit:
            p["status"] = "cancelled"
            p["cancel_ts"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _save_paper_orders(rows)
        ans = {"ok": True, "reason": "模拟盘在途单已撤销：%s（%s %s）"
               % (order_id, symbol, hit[0].get("side"))}
    elif rec.get("live"):
        bridge = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), "data", "qmt_bridge", "orders.json")
        if (order_id or rid) and os.path.isfile(bridge):
            try:
                from live import qmt_bridge_order as _QBO  # noqa: PLC0415
                from qmt import cancel_sync as _CS
                from qmt import manual_takeover as _MT
                from qmt import qmt_order_monitor as _QM
                remark = _QM._remark_for(order_id) or rid or ""
                with _CS.cancel_lock() as got:
                    if not got:
                        ans = {"ok": False, "reason": "撤单同步锁被占用，请稍后重试"}
                    else:
                        allow, why, row = _CS.precheck(remark=remark, order_id=order_id)
                        if not allow:
                            ans = {"ok": False, "reason": why}
                        else:
                            r = _QBO.submit_cancel_by_order_id([order_id], reason=reason)
                            ans = {"ok": True, "reason": "已写 QMT 撤单桥接：%s / %s（%s）"
                                   % (order_id or rid, rid or "-", str(r)[:80])}
                            # 人工撤销策略单 → 抑制自动重挂 600s
                            try:
                                if _QM._is_strategy_order(row or {"remark": remark}):
                                    _MT.record(symbol, rec.get("side"), rec.get("price"),
                                               request_id=rid)
                            except Exception:  # noqa: BLE001
                                pass
            except Exception as e:  # noqa: BLE001
                ans = {"ok": False, "reason": "撤单桥接失败：%s" % str(e)[:100]}
        else:
            ans = {"ok": False, "reason": "无 order_id/request_id，无法定位 QMT 在途单"}
    else:
        ans = {"ok": False, "reason": "该模拟单已即时成交或无在途单（可在任务设置改参数重新触发）"}
    if ans["ok"]:
        append_log({"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "job_id": rec.get("job_id"), "job": rec.get("job"),
                    "symbol": symbol, "side": rec.get("side"),
                    "result": "cancelled", "cancels_order": str(rec.get("ts") or ""),
                    "order_id": order_id, "reason": ans["reason"]})
    return ans


def amend_order(rec, price=None, qty=None, reason="人工改单"):
    """改单 = 撤原单 + 改价/量：paper 直接改在途单簿；实盘撤原单并记新参数。"""
    rec = rec or {}
    new_px = float(price) if price is not None else float(rec.get("price") or 0)
    new_qty = int(qty) if qty is not None else int(rec.get("qty") or 0)
    order_id = str(rec.get("paper_order_id") or rec.get("order_id") or "")
    rows = _load_paper_orders()
    hit = [p for p in rows if p.get("order_id") == order_id and p.get("status") == "pending"]
    if hit:
        for p in hit:
            p["price"] = new_px
            p["qty"] = new_qty
            p["amend_ts"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _save_paper_orders(rows)
        c = {"ok": True, "reason": "模拟盘在途单已改价/改量"}
    else:
        c = cancel_order(rec, reason=reason + "（撤原单）") \
            if rec.get("result") == "submitted" else {"ok": True, "reason": "无在途单"}
    append_log({"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "job_id": rec.get("job_id"), "job": rec.get("job"),
                "symbol": rec.get("symbol"), "side": rec.get("side"),
                "price": new_px, "qty": new_qty,
                "result": "amended", "cancels_order": str(rec.get("ts") or ""),
                "reason": "%s：价 %.3f → 量 %d；%s"
                          % (reason, new_px, new_qty, c.get("reason") or "")})
    return {"ok": True, "price": new_px, "qty": new_qty, "cancel": c}


def job_attribution(limit=5000):
    """按任务绩效归因：每任务触发数、已实现盈亏、胜率、最近触发（2026-12-29 修）。

    修复旧版三个失真：
      1. FIFO 队列原来跨任务共用（A 任务买的会被 B 任务卖冲抵并算到 B 名下）→ 改为按
         (通道, 标的) 分队列；
      2. 原来只取最后 200 条日志 → 默认全量 5000 条；
      3. 原来 paper / QMT 混算且不计费用 → 每任务带 channel 字段并扣双边佣金万1(最低5元)。
    """
    jobs = {}
    for j in load_jobs():
        ch = "⚡QMT" if str(j.get("channel") or "") == "qmt" or j.get("allow_live") else "🧪paper"
        jobs[str(j.get("id"))] = {"name": j.get("name") or "", "template": j.get("template") or "",
                                  "channel": ch, "fires": 0, "closed": 0, "win": 0,
                                  "pnl": 0.0, "last": ""}
    fifo = {}
    for r in _all_logs()[-limit:]:
        jid = str(r.get("job_id") or "")
        if r.get("result") not in ("filled", "submitted"):
            continue
        ch = "⚡QMT" if r.get("live") or str(r.get("channel") or "") == "qmt" else "🧪paper"
        if jid and jid not in jobs:
            jobs[jid] = {"name": r.get("job") or jid, "template": r.get("template") or "",
                         "channel": ch, "fires": 0, "closed": 0, "win": 0,
                         "pnl": 0.0, "last": ""}
        st = jobs.get(jid)
        if not st:
            continue
        st["fires"] += 1
        st["last"] = max(st["last"], str(r.get("ts") or ""))
        sym = r.get("symbol")
        qty = int(r.get("qty") or 0)
        px = float(r.get("price") or 0)
        if not sym or qty <= 0 or px <= 0:
            continue
        key = (ch, sym)
        q = fifo.setdefault(key, [])
        _fee = lambda n: max(5.0, n * 0.0001)
        if r.get("side") == "buy":
            q.append([qty, px])
            st["pnl"] = round(st["pnl"] - _fee(qty * px), 2)
        elif r.get("side") == "sell":
            left, pnl = qty, -_fee(qty * px)
            while left > 0 and q:
                bq, bpx = q[0]
                take = min(left, bq)
                pnl += (px - bpx) * take
                left -= take
                bq -= take
                if bq <= 0:
                    q.pop(0)
                else:
                    q[0][0] = bq
            st["closed"] += 1
            st["win"] += 1 if pnl > 0 else 0
            st["pnl"] = round(st["pnl"] + pnl, 2)
    return [(jid, st) for jid, st in jobs.items()
            if st["fires"] or st["closed"] or st["pnl"]]


# ── 小工具 ────────────────────────────────────────────────────────────
def _lot(qty):
    """整手（100 股）向下取整。"""
    try:
        return int(float(qty) // 100 * 100)
    except (TypeError, ValueError):
        return 0


def _alive(job):
    """有效期检查（single_buy）。"""
    days = int(job["params"].get("valid_days") or 0)
    if days <= 0:
        return True
    try:
        created = datetime.strptime(job.get("created_at", ""), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True
    return datetime.now() <= created + timedelta(days=days)


def _roll_state(job):
    """跨日重置日内计数。"""
    st = job.setdefault("state", {})
    if st.get("day") != _today():
        st.update({"day": _today(), "fired_today": 0, "bought_today": 0,
                   "rounds_today": 0})
    return st


def _quota_ok(job):
    st = _roll_state(job)
    p = job["params"]
    max_day = int(p.get("max_per_day") or 1)
    if st.get("fired_today", 0) >= max_day:
        return False
    cd = int(p.get("cooldown_min") or 0)
    last = st.get("last_fire_ts") or ""
    if cd > 0 and last:
        try:
            dt = datetime.strptime(last, "%Y-%m-%d %H:%M:%S")
            if datetime.now() < dt + timedelta(minutes=cd):
                return False
        except ValueError:
            pass
    return True


def _mark_fire(job, action, qty=0, side=""):
    st = _roll_state(job)
    st["fired_today"] = st.get("fired_today", 0) + 1
    st["last_fire_ts"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    st["last_action"] = action
    if side == "buy":
        st["bought_today"] = st.get("bought_today", 0) + qty
        job.setdefault("stats", {})["buys"] = job.get("stats", {}).get("buys", 0) + 1
    elif side == "sell":
        st["rounds_today"] = st.get("rounds_today", 0) + 1
        job.setdefault("stats", {})["sells"] = job.get("stats", {}).get("sells", 0) + 1


# ── 选股账本 ──────────────────────────────────────────────────────────
def _read_jsonl(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except Exception:  # noqa: BLE001
        pass
    return rows


def _ledger_picks(periods=None, limit=50):
    """只取**当日**候选，绝不静默用隔夜数据。

    取数优先级（2026-12-09 修正）：
      1. pick_round_ledger.jsonl 最后一行（asof=今天，随手选书每轮刷新）
      2. pick_ledger.jsonl 最后一行（asof=今天，15:00 自检日账本）
      3. data/push_latest.json（asof=今天，PC 刚推送的候选）
      4. 都没有 → 返回空并记日志，自动买入本轮 noop。

    原实现在第 2 步不看 asof：昨天的日账本会在今天被当成当日候选买进去。
    """
    base = os.path.join(os.path.dirname(app_path()), "data", "selection_records", "engine_live")
    if not os.path.isdir(base):
        base = app_path(os.path.join("data", "selection_records", "engine_live"))
    today = datetime.now().strftime("%Y-%m-%d")
    round_path, day_path = (os.path.join(base, "pick_round_ledger.jsonl"),
                            os.path.join(base, "pick_ledger.jsonl"))
    last, source = None, ""

    rows = _read_jsonl(round_path) if os.path.isfile(round_path) else []
    if rows and str(rows[-1].get("asof") or "") == today and (rows[-1].get("picks") or []):
        last, source = rows[-1], "round"

    if last is None:
        rows = _read_jsonl(day_path) if os.path.isfile(day_path) else []
        if rows and str(rows[-1].get("asof") or "") == today and (rows[-1].get("picks") or []):
            last, source = rows[-1], "day_ledger"

    if last is None:
        push_path = os.path.join(os.path.dirname(app_path()), "data", "push_latest.json")
        try:
            doc = json.load(io.open(push_path, encoding="utf-8"))
            if str(doc.get("asof") or "") == today:
                picks = ((doc.get("items") or {}).get("picks") or {}).get("rows") or []
                if picks:
                    last, source = {"asof": today, "picks": [
                        {"code": r[1], "name": r[0], "period": r[4] if len(r) > 4 else "",
                         "price": r[10] if len(r) > 10 else 0} for r in picks]}, "push_latest"
        except Exception:  # noqa: BLE001
            pass

    if last is None:
        print("⚠ 今日(%s)没有候选台账/推送包，自动执行跳过（不使用隔夜数据）" % today)
        return []

    out = []
    for item in (last.get("picks") or []):
        period = item.get("period") or ""
        if periods and period and period not in periods:
            continue
        code = item.get("secid") or item.get("symbol") or item.get("code") or ""
        if code and str(code).isdigit():
            code = ("sh" if str(code).startswith("6") else "sz") + str(code)
        if not code:
            continue
        out.append({"code": code, "name": item.get("name", ""), "period": period,
                    "ratio": item.get("ratio") or 0, "pass": item.get("pass") or 0,
                    "price": float(item.get("price") or 0),
                    "asof": last.get("asof", ""), "source": source})
    if source == "round":
        # 轮次台账没有 ratio/pass，按轮次顺序即可（最新轮内已按档位排好）。
        return out[:limit]
    out.sort(key=lambda x: (x["ratio"], x["pass"]), reverse=True)
    return out[:limit]

# ── 各模板判定 ────────────────────────────────────────────────────────
def _eval_single_buy(job, quotes, positions, now):
    p = job["params"]
    sym = job.get("symbol") or ""
    q = quotes.get(sym)
    if not q or not q.get("price"):
        return []
    if not _alive(job) or not _quota_ok(job):
        return []
    price = float(q["price"])
    chg = float(q.get("chg_pct") or 0)
    trig = p.get("trigger") or "price_le"
    target = float(p.get("target") or 0)
    hit, why = False, ""
    if trig == "price_le":
        hit, why = (target > 0 and price <= target), "现价 %.2f ≤ %.2f" % (price, target)
    elif trig == "price_ge":
        hit, why = (target > 0 and price >= target), "现价 %.2f ≥ %.2f" % (price, target)
    elif trig == "chg_pct_le":
        hit, why = (chg <= target), "日内涨幅 %.2f%% ≤ %.2f%%" % (chg, target)
    elif trig == "ma20_pullback":
        ma = _ma20(sym)
        hit = bool(ma) and price <= ma * (1 + target / 100.0)
        why = "现价 %.2f 贴近 MA20 %.2f（容差 %.1f%%）" % (price, ma, target)
    if not hit:
        return []
    pos = positions.get(sym) or {}
    if pos.get("qty", 0) > 0 and not p.get("allow_add"):
        return []
    cap_qty = int(p.get("max_qty") or 0)
    amt_qty = int(float(p.get("max_amount") or 0) // max(price, 0.01)) if p.get("max_amount") else 0
    qty = _lot(min([x for x in (cap_qty, amt_qty) if x > 0] or [0]))
    if qty <= 0:
        return []
    if p.get("order_type") == "market":
        oprice = price
    else:
        oprice = round(price * (1 + float(p.get("slippage_pct") or 0) / 100.0), 2)
    return [{"side": "buy", "qty": qty, "price": oprice,
             "note": "条件买入：%s" % why}]


def _eval_stop_take(job, quotes, positions, now):
    p = job["params"]
    sym = job.get("symbol") or ""
    pos = positions.get(sym) or {}
    qty = int(pos.get("qty") or 0)
    if qty <= 0:
        return []
    q = quotes.get(sym)
    if not q or not q.get("price"):
        return []
    price = float(q["price"])
    cost = float(p.get("cost") or pos.get("cost") or 0)
    if cost <= 0:
        return []
    st = _roll_state(job)
    peak = max(float(st.get("peak") or 0), price)
    st["peak"] = peak
    pnl = (price / cost - 1) * 100.0
    action = ""
    if pnl <= float(p.get("stop_loss_pct") or -6):
        action = "止损"
    elif float(p.get("take_profit_pct") or 0) > 0 and pnl >= float(p.get("take_profit_pct")):
        action = "止盈"
    elif float(p.get("trailing_pct") or 0) > 0 and peak > 0 and pnl > 0 \
            and price <= peak * (1 - float(p.get("trailing_pct")) / 100.0):
        action = "移动止盈"
    if not action:
        return []
    frac = float(p.get("sell_frac") or 1.0)
    sell_qty = qty if frac >= 0.999 else (_lot(qty * frac) or qty)
    return [{"side": "sell", "qty": sell_qty, "price": price,
             "note": "%s：成本 %.2f 现价 %.2f 盈亏 %+.2f%%（峰值 %.2f）"
                     % (action, cost, price, pnl, peak)}]


def _grid_tiers(job):
    """网格档位：auto=T-1 预测，manual=用户填的区间。"""
    p = job["params"]
    st = _roll_state(job)
    if (p.get("mode") or "auto") == "manual":
        low, high = float(p.get("low") or 0), float(p.get("high") or 0)
        if low <= 0 or high <= low:
            return None
        try:
            from t.t_range import tiers  # noqa: PLC0415
            return tiers({"pred_low": low, "pred_high": high},
                         int(p.get("tiers") or 3))
        except Exception:  # noqa: BLE001
            mid = (low + high) / 2.0
            n = int(p.get("tiers") or 3)
            return {"buy_tiers": [round(low + (mid - low) * (i + 1) / (n + 1), 3) for i in range(n)],
                    "sell_tiers": [round(mid + (high - mid) * (i + 1) / (n + 1), 3) for i in range(n)]}
    plan = st.get("plan") or {}
    if st.get("plan_date") != _today() or not plan.get("buy_tiers"):
        if p.get("auto_refresh", True):
            plan = _build_t_plan(job.get("symbol") or "")
            st["plan"] = plan
            st["plan_date"] = _today()
    return {"buy_tiers": plan.get("buy_tiers") or [],
            "sell_tiers": plan.get("sell_tiers") or [],
            "amp_pct": plan.get("amp_pct"), "pred_low": plan.get("pred_low"),
            "pred_high": plan.get("pred_high"), "error": plan.get("error")}


def _eval_t_grid(job, quotes, positions, now):
    p = job["params"]
    sym = job.get("symbol") or ""
    q = quotes.get(sym)
    if not q or not q.get("price"):
        return []
    price = float(q["price"])
    tiers = _grid_tiers(job)
    if not tiers:
        return []
    st = _roll_state(job)
    qty_tier = _lot(p.get("qty_per_tier") or 0)
    if qty_tier <= 0:
        # 2026-12-29：paper 模拟做T默认沿用后台动态股数（588170 磨底2万/放量4万）
        try:
            from t import holding_plan_params as HPP
            qty_tier = _lot(HPP.effective_lot(sym)[0])
        except Exception:  # noqa: BLE001
            qty_tier = 0
    if qty_tier <= 0:
        return []
    # 2026-12-29：QMT 1m 分时确认（连不上 QMT 则跳过确认，仅用日线预测区间）
    _mtag = ""
    try:
        from t import paper_data_source as PDS
        _mb = PDS.preferred_minute_bars(sym, min_bars=20)
        _bars = _mb.get("bars") or []
        if _bars:
            _cs = [float(b.get("c") or 0) for b in _bars]
            _vs = [float(b.get("v") or 0) for b in _bars]
            _sv = sum(_vs)
            _vwap = (sum(_cs[k] * _vs[k] for k in range(len(_cs))) / _sv) if _sv > 0 else price
            if _vwap > 0:
                _bias = (price / _vwap - 1) * 100
                _mtag = "｜QMT1m VWAP%+.2f%%" % _bias
                # 不追高买、不杀跌卖（与 t_direction_gate._minute_confirm 同口径 ±1.5%）
                if _bias > 1.5:
                    return []
    except Exception:  # noqa: BLE001
        pass
    # 尾盘归位：卖出当日买入的部分（A股 T+1，卖出的是底仓）
    if p.get("eod_flat", True) and _hm(now) >= int(str(p.get("eod_time") or "14:50").replace(":", "")):
        bought = int(st.get("bought_today") or 0)
        pos_qty = int((positions.get(sym) or {}).get("qty") or 0)
        if bought > 0 and pos_qty >= bought:
            return [{"side": "sell", "qty": bought, "price": price,
                     "note": "尾盘归位：卖出今日买入 %d 股" % bought}]
    amp = tiers.get("amp_pct")
    if amp is not None and amp < float(p.get("min_amp_pct") or 0):
        return []
    max_rounds = int(p.get("max_rounds") or 0)
    if max_rounds and int(st.get("rounds_today") or 0) >= max_rounds:
        return []
    buy_tiers = tiers.get("buy_tiers") or []
    sell_tiers = tiers.get("sell_tiers") or []
    pos_qty = int((positions.get(sym) or {}).get("qty") or 0)
    lo = tiers.get("pred_low") or p.get("low")
    hi = tiers.get("pred_high") or p.get("high")
    if buy_tiers and price <= min(buy_tiers):
        return [{"side": "buy", "qty": qty_tier, "price": price,
                 "note": "网格低吸：现价 %.2f ≤ 低吸档 %.2f（区间 %s~%s）%s"
                         % (price, min(buy_tiers), lo, hi, _mtag)}]
    avail = pos_qty - int(st.get("bought_today") or 0)
    if sell_tiers and price >= max(sell_tiers) and avail >= qty_tier:
        return [{"side": "sell", "qty": qty_tier, "price": price,
                 "note": "网格高抛：现价 %.2f ≥ 高抛档 %.2f（区间 %s~%s，可卖底仓 %d）%s"
                         % (price, max(sell_tiers), lo, hi, avail, _mtag)}]
    return []


def _eval_pick_auto(job, quotes, positions, now):
    p = job["params"]
    st = _roll_state(job)
    if p.get("once_per_day", True) and int(st.get("fired_today") or 0) > 0:
        return []
    wf = int(str(p.get("window_from") or "09:35").replace(":", ""))
    wt = int(str(p.get("window_to") or "14:50").replace(":", ""))
    if not (wf <= _hm(now) <= wt):
        return []
    if p.get("require_market_ok", True):
        idx = quotes.get("sh000001") or {}
        chg = float(idx.get("chg_pct") or 0)
        thr = float(p.get("market_thr") or -1.0)
        if chg < thr:
            return []
    picks = _ledger_picks(p.get("periods"), limit=50)
    if not picks:
        return []
    top_n = int(p.get("top_n") or 3)
    amount = float(p.get("amount_per") or 0)
    cap_qty = int(p.get("max_qty") or 0)
    out = []
    for pk in picks:
        if len(out) >= top_n:
            break
        sym = pk["code"]
        if int((positions.get(sym) or {}).get("qty") or 0) > 0:
            continue
        price = float((quotes.get(sym) or {}).get("price") or 0)
        if price <= 0:
            continue
        amt_qty = int(amount // price) if amount > 0 else 0
        qty = _lot(min([x for x in (cap_qty, amt_qty) if x > 0] or [0]))
        if qty <= 0:
            continue
        out.append({"side": "buy", "qty": qty, "price": price,
                    "note": "选股自动：%s %s 评分%.2f" % (pk["name"], sym, pk["ratio"]),
                    "symbol": sym})
    return out


_EVALUATORS = {
    "single_buy": _eval_single_buy,
    "stop_take": _eval_stop_take,
    "t_grid": _eval_t_grid,
    "pick_auto": _eval_pick_auto,
}


# ── 引擎 ──────────────────────────────────────────────────────────────
class JobEngine(object):
    """任务引擎：一次 tick = 读行情 → 逐任务判定 → 走网关下单 → 记流水。"""

    def __init__(self, gateway="paper", dry_run=True, jobs=None):
        tg = _gateway_cls()
        if tg is None:
            raise RuntimeError("交易网关不可用（smalltools/trade/trade_gateway.py 未找到）")
        self._tg = tg
        self.gateway_name = gateway
        if gateway == "qmt" and not dry_run:
            # 2026-12-25 实盘通道（最小风险）：必须总闸 TRADE_LIVE=1，
            # 且 gateway 最终确认 dry_run=False（否则拒绝创建实盘引擎，fail-closed）。
            try:
                from live import live_trade_switch as _lts  # noqa: PLC0415
                st = _lts.status()
            except Exception as e:  # noqa: BLE001
                raise RuntimeError("实盘开关模块不可用：%s" % e)
            if not st.get("TRADE_LIVE"):
                raise RuntimeError("实盘总闸 TRADE_LIVE 未开启（data/live_trade_flags.json TRADE_LIVE=false）")
            _ensure_live_env()
        self.gw = tg.build(gateway, dry_run=dry_run)
        if gateway == "qmt" and not dry_run and getattr(self.gw, "dry_run", True):
            raise RuntimeError("网关仍为 dry_run（TRADE_LIVE 未生效）：拒绝创建实盘引擎")
        self.live = bool(gateway == "qmt" and not getattr(self.gw, "dry_run", True))
        # 2026-12-27：选股策略恒走 paper 模拟盘，即使当前交易通道切到 QMT（做T/条件单），
        # pick_auto 也绝不会写 QMT 桥 orders.json。撮合在途单同样只能用 paper 网关。
        self.paper_gw = (self.gw if gateway == "paper" and dry_run
                         else tg.build("paper", dry_run=True))
        self.jobs = load_jobs() if jobs is None else jobs
        self.last_quotes = {}
        self.last_ts = ""

    # ── 状态 ──
    def account(self):
        try:
            return self.gw.account()
        except Exception as e:  # noqa: BLE001
            return {"total_value": 0, "cash": 0, "drawdown": 0, "_err": str(e)}

    def positions(self):
        try:
            return {p["symbol"]: p for p in (self.gw.positions() or [])}
        except Exception:  # noqa: BLE001
            return {}

    def save(self):
        return save_jobs(self.jobs)

    def add(self, job):
        self.jobs.append(job)
        self.save()
        return job

    def remove(self, job_id):
        self.jobs = [j for j in self.jobs if j.get("id") != job_id]
        self.save()

    def set_enabled(self, job_id, on):
        for j in self.jobs:
            if j.get("id") == job_id:
                j["enabled"] = bool(on)
        self.save()

    def pause_all(self):
        for j in self.jobs:
            j["enabled"] = False
        self.save()

    # ── 主循环 ──
    def _codes(self):
        codes = set()
        for j in self.jobs:
            if not j.get("enabled"):
                continue
            t, sym = j.get("template"), j.get("symbol")
            if t == "pick_auto":
                picks = _ledger_picks(j["params"].get("periods"), limit=30)
                codes.update(p["code"] for p in picks)
                codes.add("sh000001")
            elif t in ("single_buy", "t_grid", "stop_take"):
                if sym:
                    codes.add(sym)
            elif sym:
                codes.add(sym)
        return [c for c in codes if c]

    def tick(self, force=False, now=None):
        """跑一轮。返回 {"ok":bool, "orders":[...], "skipped":str, "ts":...}。"""
        now = now or datetime.now()
        self.last_ts = now.strftime("%Y-%m-%d %H:%M:%S")
        if not force and not is_trading_time(now):
            return {"ok": True, "skipped": "非交易时段（仅记录，不下单）",
                    "orders": [], "ts": self.last_ts}
        jobs = [j for j in self.jobs if j.get("enabled")]
        if not jobs:
            return {"ok": True, "skipped": "无启用中的任务", "orders": [], "ts": self.last_ts}
        ok_loss, why_loss = check_daily_loss()
        if not ok_loss:
            return {"ok": False, "skipped": why_loss, "orders": [], "ts": self.last_ts}
        codes = self._codes()
        quotes = _rt_quote(codes) if codes else {}
        if quotes.get("_err"):
            return {"ok": False, "skipped": "行情不可用：%s" % quotes["_err"],
                    "orders": [], "ts": self.last_ts}
        self.last_quotes = quotes
        self._match_paper_orders(quotes)
        positions = self.positions()
        done = []
        for job in jobs:
            fn = _EVALUATORS.get(job.get("template"))
            if fn is None:
                continue
            try:
                intents = fn(job, quotes, positions, now) or []
            except Exception as e:  # noqa: BLE001
                append_log({"ts": self.last_ts, "job_id": job.get("id"),
                            "job": job.get("name"), "error": "%s: %s" % (type(e).__name__, e)})
                continue
            for it in intents:
                sym = it.get("symbol") or job.get("symbol")
                if not sym:
                    continue
                rec = self._place(job, sym, it, done)
                # 一轮内更新持仓快照，避免同 tick 重复买入（挂在途单未成交不计持仓）
                if rec and rec.get("result") == "filled":
                    pos = positions.setdefault(sym, {"symbol": sym, "qty": 0, "cost": 0})
                    if it["side"] == "buy":
                        pos["qty"] = int(pos.get("qty") or 0) + int(it["qty"])
                    else:
                        pos["qty"] = max(0, int(pos.get("qty") or 0) - int(it["qty"]))
        self.save()
        return {"ok": True, "orders": done, "ts": self.last_ts, "quotes": len(quotes),
                "live": bool(self.live), "gateway": self.gateway_name}

    def _live_block_reason(self, job):
        """实盘通道下单前的逐任务闸：返回非空=拦截原因。fail-closed。"""
        try:
            from live import live_trade_switch as _lts  # noqa: PLC0415
            st = _lts.status()
            if not st.get("TRADE_LIVE"):
                return "TRADE_LIVE 总闸已关闭"
            ok, why = _lts.should_live_non_period()
            if not ok:
                return why
        except Exception as e:  # noqa: BLE001
            return "实盘开关不可用：%s" % e
        tpl = job.get("template")
        if tpl not in live_allowed_templates():
            return "模板 %s 不在实盘白名单（当前白名单：%s）" % (
                tpl, "/".join(live_allowed_templates()))
        # 2026-12-29 双轨：删除逐任务「允许实盘」开关，实盘权限由
        # TRADE_LIVE 总闸 + LIVE_* 周期放行 + 上述模板白名单 + 单日上限共同决定。
        cap = int(load_channel().get("live_daily_max") or 1)
        used = live_orders_today()
        if used >= cap:
            return "实盘单日上限已达（%d/%d 笔）" % (used, cap)
        return ""

    def _match_paper_orders(self, quotes):
        """模拟盘在途单按实时价撮合：买价≥限价 / 卖价≤限价即成交。"""
        rows = _load_paper_orders()
        if not rows:
            return
        changed = False
        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for p in rows:
            if p.get("status") != "pending":
                continue
            q = (quotes or {}).get(p.get("symbol"))
            if not _marketable(p.get("side"), float(p.get("price") or 0), q):
                continue
            o = self._tg.Order(p["symbol"], p["side"], int(p["qty"]),
                               float(p.get("price") or 0), "limit", reason=p.get("note") or "paper挂单成交")
            res = self.paper_gw.place([o], reason="auto_job_paper_match")
            if res.get("ok"):
                p["status"] = "filled"
                p["fill_ts"] = now_ts
                changed = True
                append_log({"ts": now_ts, "job_id": p.get("job_id"), "job": p.get("job"),
                            "template": p.get("template"), "symbol": p.get("symbol"),
                            "side": p.get("side"), "qty": p.get("qty"), "price": p.get("price"),
                            "note": "模拟盘在途单触发成交", "result": "filled",
                            "paper_order_id": p.get("order_id"), "fills_order": p.get("ts")})
        if changed:
            _save_paper_orders(rows)

    def _place(self, job, symbol, intent, done):
        # 2026-12-27 分工：选股策略恒走 paper 模拟盘；QMT 通道只做持仓做T/条件单
        paper_only = (job.get("template") == "pick_auto")
        use_live = bool(self.live and not paper_only)
        gw = self.paper_gw if paper_only else self.gw
        ok_loss, why_loss = check_daily_loss()
        if not ok_loss:
            rec = {"ts": self.last_ts, "job_id": job.get("id"), "job": job.get("name"),
                   "template": job.get("template"), "symbol": symbol,
                   "side": intent["side"], "qty": intent["qty"],
                   "price": intent.get("price"), "result": "blocked", "reason": why_loss}
            append_log(rec)
            done.append(rec)
            return rec
        if use_live:
            why = self._live_block_reason(job)
            if why:
                rec = {"ts": self.last_ts, "job_id": job.get("id"), "job": job.get("name"),
                       "template": job.get("template"), "symbol": symbol,
                       "side": intent["side"], "qty": intent["qty"],
                       "price": intent.get("price"), "note": intent.get("note"),
                       "dry_run": False, "live": True,
                       "result": "blocked", "reason": why}
                append_log(rec)
                done.append(rec)
                return rec
        order = self._tg.Order(symbol, intent["side"], intent["qty"],
                               intent.get("price") or 0.0, "limit",
                               reason="[%s] %s" % (job.get("name") or job.get("id"),
                                                   intent.get("note") or ""))
        # 模拟盘限价单：触发价已过限价即时成交，否则进在途单簿（可撤/改，下轮按实时价撮合）
        if not use_live and not _marketable(intent["side"], float(intent.get("price") or 0),
                                            (self.last_quotes or {}).get(symbol)):
            oid = "P%s_%s" % (datetime.now().strftime("%Y%m%d%H%M%S"), uuid.uuid4().hex[:6])
            rows = _load_paper_orders()
            rows = [p for p in rows if p.get("status") == "pending"][-199:]
            rows.append({"order_id": oid, "ts": self.last_ts, "job_id": job.get("id"),
                         "job": job.get("name"), "template": job.get("template"),
                         "symbol": symbol, "side": intent["side"], "qty": intent["qty"],
                         "price": float(intent.get("price") or 0),
                         "note": intent.get("note") or "", "status": "pending"})
            _save_paper_orders(rows)
            rec = {"ts": self.last_ts, "job_id": job.get("id"), "job": job.get("name"),
                   "template": job.get("template"), "symbol": symbol, "side": intent["side"],
                   "qty": intent["qty"], "price": intent.get("price"),
                   "note": intent.get("note"), "dry_run": True, "live": False,
                   "request_id": getattr(order, "request_id", ""),
                   "paper_order_id": oid, "order_id": oid, "result": "submitted"}
            append_log(rec)
            done.append(rec)
            return rec
        res = gw.place([order], reason="auto_job")
        route, order_id, req_id = "", "", ""
        try:
            _r0 = ((res.get("ok") or [{}])[0]).get("result") or {}
            route = _r0.get("route") or ""
            order_id = _r0.get("order_id") or ""
            req_id = _r0.get("request_id") or getattr(order, "request_id", "")
        except Exception:  # noqa: BLE001
            pass
            rec = {"ts": self.last_ts, "job_id": job.get("id"), "job": job.get("name"),
                   "template": job.get("template"), "symbol": symbol, "side": intent["side"],
                   "qty": intent["qty"], "price": intent.get("price"),
                   "note": intent.get("note"), "dry_run": res.get("dry_run"),
                   "live": bool(use_live and not res.get("dry_run")),
                   "request_id": req_id,
                   "channel": "paper_pick" if paper_only else ("qmt" if use_live else "paper")}
        if res.get("ok"):
            if res.get("dry_run"):
                rec["result"] = "filled"
            else:
                rec["result"] = "submitted"
                rec["route"] = route or "direct"
                if order_id:
                    rec["order_id"] = order_id
            _mark_fire(job, intent.get("note") or intent["side"], int(intent["qty"]),
                       intent["side"])
            job.setdefault("stats", {})["fires"] = job.get("stats", {}).get("fires", 0) + 1
            if job.get("template") == "stop_take" and job["params"].get("pause_after"):
                job["enabled"] = False
        elif res.get("rejected"):
            rec["result"] = "rejected"
            rec["reason"] = res["rejected"][0][1] if res["rejected"] else ""
        else:
            rec["result"] = "noop"
        append_log(rec)
        done.append(rec)
        return rec


# ── CLI（便于命令行/守护调用与自测）────────────────────────────────────
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="自动化交易引擎（任务模板 + 模拟盘）")
    ap.add_argument("--list", action="store_true", help="列出任务")
    ap.add_argument("--tick", action="store_true", help="跑一轮（非交易时段自动跳过）")
    ap.add_argument("--loop", type=int, default=0,
                    help="每隔 N 秒循环跑（无人值守模拟盘，Ctrl+C 退出），0=只跑一次")
    ap.add_argument("--force", action="store_true", help="非交易时段也强制执行（测试用）")
    ap.add_argument("--status", action="store_true", help="账户/持仓")
    ap.add_argument("--log", type=int, default=0, help="最近 N 条流水")
    ap.add_argument("--gateway", default="paper", choices=["paper", "qmt"])
    ap.add_argument("--live", action="store_true", help="实盘（需 TRADE_LIVE=1）")
    a = ap.parse_args(argv)

    if a.status:
        eng = JobEngine(a.gateway, dry_run=not a.live)
        print(json.dumps({"account": eng.account(),
                          "positions": list(eng.positions().values())},
                         ensure_ascii=False, indent=1))
        return 0
    if a.list:
        for j in load_jobs():
            print("%-24s %-12s %-10s %-8s" % (j.get("name"), j.get("template"),
                                              j.get("symbol") or "—",
                                              "ON" if j.get("enabled") else "off"))
        return 0
    if a.log:
        for r in read_log(a.log):
            print(json.dumps(r, ensure_ascii=False))
    if a.loop and a.loop > 0:
        eng = JobEngine(a.gateway, dry_run=not a.live)
        print("⏱ 无人值守模式：每 %d 秒一轮（网关=%s，dry_run=%s，非交易时段自动跳过）"
              % (a.loop, a.gateway, eng.gw.dry_run))
        try:
            while True:
                r = eng.tick(force=a.force)
                stamp = r.get("ts") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if r.get("orders"):
                    print("%s 触发 %d 单：%s" % (
                        stamp, len(r["orders"]),
                        "；".join("%s %s %s股@%s" % (o.get("symbol"), o.get("side"),
                                                    o.get("qty"), o.get("price"))
                                 for o in r["orders"])))
                else:
                    print("%s %s" % (stamp, r.get("skipped") or "无触发"))
                time.sleep(max(5, int(a.loop)))
        except KeyboardInterrupt:
            print("\n已退出循环模式")
        return 0
    if a.tick:
        eng = JobEngine(a.gateway, dry_run=not a.live)
        print(json.dumps(eng.tick(force=a.force), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
