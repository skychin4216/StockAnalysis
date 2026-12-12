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
    try:
        from market.rt_quote import rt_quote  # noqa: PLC0415
        return rt_quote(codes) or {}
    except Exception as e:  # noqa: BLE001
        return {"_err": str(e)}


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
      2. _pick_ledger.jsonl 最后一行（asof=今天，15:00 自检日账本）
      3. data/push_latest.json（asof=今天，PC 刚推送的候选）
      4. 都没有 → 返回空并记日志，自动买入本轮 noop。

    原实现在第 2 步不看 asof：昨天的日账本会在今天被当成当日候选买进去。
    """
    base = os.path.join(os.path.dirname(app_path()), "data", "selection_records", "engine_live")
    if not os.path.isdir(base):
        base = app_path(os.path.join("data", "selection_records", "engine_live"))
    today = datetime.now().strftime("%Y-%m-%d")
    round_path, day_path = (os.path.join(base, "pick_round_ledger.jsonl"),
                            os.path.join(base, "_pick_ledger.jsonl"))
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
        return []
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
                 "note": "网格低吸：现价 %.2f ≤ 低吸档 %.2f（区间 %s~%s）"
                         % (price, min(buy_tiers), lo, hi)}]
    avail = pos_qty - int(st.get("bought_today") or 0)
    if sell_tiers and price >= max(sell_tiers) and avail >= qty_tier:
        return [{"side": "sell", "qty": qty_tier, "price": price,
                 "note": "网格高抛：现价 %.2f ≥ 高抛档 %.2f（区间 %s~%s，可卖底仓 %d）"
                         % (price, max(sell_tiers), lo, hi, avail)}]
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
        self.gw = tg.build(gateway, dry_run=dry_run)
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
        codes = self._codes()
        quotes = _rt_quote(codes) if codes else {}
        if quotes.get("_err"):
            return {"ok": False, "skipped": "行情不可用：%s" % quotes["_err"],
                    "orders": [], "ts": self.last_ts}
        self.last_quotes = quotes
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
                self._place(job, sym, it, done)
                # 一轮内更新持仓快照，避免同 tick 重复买入
                pos = positions.setdefault(sym, {"symbol": sym, "qty": 0, "cost": 0})
                if it["side"] == "buy":
                    pos["qty"] = int(pos.get("qty") or 0) + int(it["qty"])
                else:
                    pos["qty"] = max(0, int(pos.get("qty") or 0) - int(it["qty"]))
        self.save()
        return {"ok": True, "orders": done, "ts": self.last_ts, "quotes": len(quotes)}

    def _place(self, job, symbol, intent, done):
        order = self._tg.Order(symbol, intent["side"], intent["qty"],
                               intent.get("price") or 0.0, "limit",
                               reason="[%s] %s" % (job.get("name") or job.get("id"),
                                                   intent.get("note") or ""))
        res = self.gw.place([order], reason="auto_job")
        rec = {"ts": self.last_ts, "job_id": job.get("id"), "job": job.get("name"),
               "template": job.get("template"), "symbol": symbol, "side": intent["side"],
               "qty": intent["qty"], "price": intent.get("price"),
               "note": intent.get("note"), "dry_run": res.get("dry_run")}
        if res.get("ok"):
            rec["result"] = "filled"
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
