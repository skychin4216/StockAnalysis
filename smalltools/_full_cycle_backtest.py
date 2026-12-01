# -*- coding: utf-8 -*-
"""
多周期完整回溯 + 大盘状态矩阵拟合（无未来函数）。

覆盖用户需求（工作台「回溯+拟合」的 Python 侧验证版）：
- 超短线：隔日卖（T+1 次日收盘卖）
- 短线：连续下跌就卖（连跌 N 日 或 跌破 5 日均线）
- 中线/长线：持仓期内不断做T降成本（高抛低吸 40% 比例）+ 到时间卖/止盈/止损
- 大盘状态：BULLISH(结构性牛) / OSCILLATION(震荡) / BEARISH(下跌) / CRASH(暴跌)
  —— 三指数 MA 排列 tripleVote + 近期跌幅检测（7月暴跌可被识别为 CRASH）
- 拟合：按大盘状态分组网格搜索（持有天数 × 止盈 × 止损），输出参数矩阵
- 统计口径 A：单笔口径（每笔 ret、胜率、平均、盈亏因子）——拟合验证用
- 统计口径 B：真实账户净值法（固定初始本金、按信号日期顺序买入/卖出、资金复用、
  含手续费与印花税）——累计收益 = (期末总资产/初始本金 - 1)，失败交易天然计入

数据：data/kline_store.json（111 只核心龙头 + 3 指数，末端日期随缓存自动更新）
"""
import json
import os
import sys
from bisect import bisect_left
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backtest_guangmo import analyze_snaps, PARAMS, get_index_dir, triple_vote
from _pool_filters import extra_filter
import _kline_store

CACHE = _kline_store.store_path()
INDEXES = ["sh000001", "sz399001", "sz399006"]
TODAY = "2026-08-20"  # 数据末端（随 data/kline_store.json 增量更新自动前进）

# 各周期选股窗口（保证持仓完全走完，不借未来数据）
WINDOWS = {
    "超短线": ("2025-08-15", "2026-08-01", PARAMS["超短"]),
    "短线":   ("2025-08-15", "2026-07-15", PARAMS["短线"]),
    "中线":   ("2025-08-15", "2026-05-15", PARAMS["中线"]),
    "长线":   ("2025-08-15", "2026-02-15", PARAMS["长线"]),
}

# 周期默认卖出参数（代码模板仅作兜底；优先读 APK 共享的 backtest_params.json）
# 豆包体系(2026-08): 超短3日/短线15日/中线45日/长线180日；止损止盈按豆包风控
SELL_RULES = {
    "超短线": dict(style="nextday", maxHold=3, tp=0.0, sl=0.0),
    "短线":   dict(style="streak", streakDays=3, maBreak=5, maxHold=15, tp=0.0, sl=0.0),
    "中线":   dict(style="hold", maxHold=45, tp=20.0, sl=-10.0, tRatio=0.4),
    "长线":   dict(style="hold", maxHold=180, tp=40.0, sl=-25.0, tRatio=0.4),
}

# ── 单一事实源：从 APK 共享的 backtest_params.json 读取 9 格卖出参数 ──────────
# smalltools / exe(AutoQuant) / APK 共用同一份参数文件，拟合一次三端生效。
APK_PARAMS_JSON = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "app", "src", "main", "assets", "backtest_params.json"))

# backtest_params.json 周期 key → 本文件 SELL_RULES key
_JSON_PERIOD_ALIAS = {"超短": "超短线", "短线": "短线", "中线": "中线", "长线": "长线"}


def _load_sell_rules_from_json():
    """从 backtest_params.json 加载卖出参数（default + by_state + 可选 lowVol 档）。
    文件缺失/损坏时回退代码模板 SELL_RULES。

    返回 (default_rules, by_state_rules, lowvol_cfg)，key 均为 SELL_RULES 的周期名。
    lowvol_cfg[period] = {"vol20_max": 买入日20日波动率阈值, "default": rule,
                          "by_state": {state: rule}}（结构与 9 格同款）"""
    default_rules = {k: dict(v) for k, v in SELL_RULES.items()}
    by_state_rules = {}
    lowvol_cfg = {}
    try:
        with open(APK_PARAMS_JSON, "r", encoding="utf-8") as f:
            root = json.load(f)
    except (OSError, ValueError):
        return default_rules, by_state_rules, lowvol_cfg
    sr = root.get("sell_rules") or {}
    for pkey, pobj in sr.items():
        alias = _JSON_PERIOD_ALIAS.get(pkey, pkey)
        if alias not in default_rules:
            continue
        merged = dict(default_rules[alias])
        merged.update(pobj.get("default") or {})
        default_rules[alias] = merged
        st_map = {}
        for st, st_rule in (pobj.get("by_state") or {}).items():
            r = dict(merged)
            r.update(st_rule)
            st_map[st] = r
        by_state_rules[alias] = st_map
        # 低波动分档（资产双轨）：仅对配置了 lowVol 档的周期生效
        lv = pobj.get("lowVol")
        if isinstance(lv, dict) and (lv.get("default") or lv.get("by_state")):
            try:
                vol_max = float(lv.get("vol20_max") or 0.0)
            except (TypeError, ValueError):
                vol_max = 0.0
            lv_default = dict(merged)
            lv_default.update(lv.get("default") or {})
            lv_st = {}
            for st, st_rule in (lv.get("by_state") or {}).items():
                r = dict(lv_default)
                r.update(st_rule)
                lv_st[st] = r
            lowvol_cfg[alias] = dict(vol20_max=vol_max, default=lv_default, by_state=lv_st)
    return default_rules, by_state_rules, lowvol_cfg


SELL_RULES, SELL_RULES_BY_STATE, LOWVOL_CFG = _load_sell_rules_from_json()

# 周期别名 → SELL_RULES 规范名（矩阵/JSON 用"超短"，SELL_RULES 用"超短线"）
_PERIOD_ALIAS_TO_CANON = {"超短": "超短线"}


def sell_rule_for(period_key, state=None, tier="standard"):
    """按周期×大盘状态×资产档取卖出规则。

    - period_key 支持 SELL_RULES 规范名（超短线/短线/中线/长线）或别名（超短）
    - state: BULLISH/OSCILLATION/BEARISH/CRASH；CRASH 回退 BEARISH；
      None/未知/该状态无样本 → 回退 default（JSON default 或代码模板）
    - tier: "standard"（默认，9 格矩阵）/ "lowVol"（低波动资产分档，慢牛持有型：
      放宽持有期/去止盈/放宽止损）。lowVol 档未配置该周期时回退 standard。
    """
    key = _PERIOD_ALIAS_TO_CANON.get(period_key, period_key)
    st = state or "default"
    if st == "CRASH":
        st = "BEARISH"
    if tier == "lowVol":
        lv = LOWVOL_CFG.get(key)
        if lv:
            st_map = lv["by_state"]
            if st != "default" and st_map and st in st_map:
                return st_map[st]
            return lv["default"]
        return SELL_RULES[key]   # 该周期未配置 lowVol 档 → 回退标准
    st_map = SELL_RULES_BY_STATE.get(key)
    if st != "default" and st_map and st in st_map:
        return st_map[st]
    return SELL_RULES[key]


def vol20_at(snaps, asof):
    """asof（含）前 20 个日收益的波动率（%·日，样本标准差）——低波动分档判定。
    数据不足 21 根或含无效价时返回 None。"""
    rows = [s for s in snaps if s["date"] <= asof]
    if len(rows) < 21:
        return None
    closes = [s["close"] for s in rows[-21:]]
    if any(c is None or c <= 0 for c in closes):
        return None
    rets = [(b / a - 1) * 100 for a, b in zip(closes[:-1], closes[1:])]
    if len(rets) < 4:
        return None
    from statistics import pstdev
    return pstdev(rets)


def sell_rule_auto(period_key, state, snaps, asof):
    """按买入标的波动率自动分档取卖出规则（资产双轨入口）。

    - 该周期配置了 lowVol 档，且标的 asof 前 20 日波动率 < vol20_max
      → 低波动档（慢牛持有型：放长持有/去止盈/宽止损）
    - 否则 → 标准 9 格矩阵
    数据不足以判波动率（次新股等）一律走 standard，不做激进延长。
    """
    key = _PERIOD_ALIAS_TO_CANON.get(period_key, period_key)
    lv = LOWVOL_CFG.get(key)
    if lv and lv.get("vol20_max"):
        v = vol20_at(snaps, asof)
        if v is not None and v < lv["vol20_max"]:
            return sell_rule_for(period_key, state, tier="lowVol")
    return sell_rule_for(period_key, state)

# 做T参数：涨≥0.5% 高抛 40%，跌≤-0.5% 低吸买回（对齐 Kotlin TTradeEngine 语义）
T_UP_PCT, T_DOWN_PCT = 0.5, -0.5


def limit_pct(code="", name=""):
    """个股当日涨停幅度(%)：ST5 / 创业·科创20 / 北交所30 / 主板10。"""
    c6 = (code or "")[-6:]
    if "ST" in (name or "").upper():
        return 5.0
    if c6[:3] in ("300", "301", "688"):
        return 20.0
    if c6[:2] in ("43", "83", "87") or c6[:3] == "920":
        return 30.0
    return 10.0


def limit_up_flag(snaps, code="", name="", asof=None):
    """该股在 asof 当日是否收盘涨停（基于日K changePct；无字段时用收盘价估算）。

    用途：候选/订单标注「涨停」(无法买入，展示置后、不占可买名额)。
    """
    if not snaps or len(snaps) < 2:
        return False
    last = snaps[-1]
    if asof and str(last.get("date")) != str(asof):
        return False
    pct = last.get("changePct")
    if pct is None:
        prev = snaps[-2]
        if not prev.get("close"):
            return False
        pct = (float(last.get("close", 0)) - float(prev["close"])) / float(prev["close"]) * 100
    try:
        return float(pct) >= limit_pct(code, name) - 0.6
    except (TypeError, ValueError):
        return False


def load_cache():
    with open(CACHE, "r", encoding="utf-8") as f:
        return json.load(f)


def filter_asof(snaps, asof):
    return [s for s in snaps if s["date"] <= asof]


def market_state(idx_snaps_map, asof, all_dates, date_to_idx):
    """大盘状态判定：先看近期是否暴跌(CRASH)，否则三指数 MA 排列"""
    idx_pos = date_to_idx.get(asof, 0)
    look = min(idx_pos + 1, 6)  # 最近 6 根（含当日）
    rec_dates = all_dates[max(0, idx_pos + 1 - look): idx_pos + 1]
    if len(rec_dates) >= 2:
        drops = []
        for secid in INDEXES:
            snaps = idx_snaps_map.get(secid, [])
            by_date = {s["date"]: s["close"] for s in snaps}
            closes = [by_date[d] for d in rec_dates if d in by_date]
            if len(closes) >= 2:
                drops.append((closes[-1] / closes[0] - 1) * 100)
        if drops:
            avg_drop = sum(drops) / len(drops)
            if avg_drop <= -4.0:
                return "CRASH"
    dirs = []
    for secid in INDEXES:
        snaps = idx_snaps_map.get(secid, [])
        sub = filter_asof(snaps, asof)
        if len(sub) < 20:
            dirs.append("UNKNOWN")
            continue
        dirs.append(get_index_dir(None, sub))
    tv = triple_vote(dirs)
    return {"BULLISH": "BULLISH", "BEARISH": "BEARISH"}.get(tv, "OSCILLATION")


def collect_signals(cache, all_dates, date_to_idx, period):
    start, end, p = WINDOWS[period]
    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}
    scan_dates = [d for d in all_dates if start <= d <= end]
    sigs = []
    state_counter = Counter()
    for asof in scan_dates:
        st = market_state(idx_snaps, asof, all_dates, date_to_idx)
        state_counter[st] += 1
        for code, ent in cache.items():
            if code.startswith("sh000") or code.startswith("sz399"):
                continue
            snaps = ent.get("snaps") or []
            sub = filter_asof(snaps, asof)
            if len(sub) < 20:
                continue
            name = ent.get("name") or code
            sub = [dict(s) for s in sub]
            sub[-1]["name"] = name
            # CRASH（暴跌期）视为 BEARISH 选股，用最保守参数
            sel_trend = st if st in ("BULLISH", "BEARISH") else ("BEARISH" if st == "CRASH" else "OSCILLATION")
            try:
                r = analyze_snaps(sub, p, sel_trend)
                ok = bool(r.get("passed"))
            except Exception:
                continue
            if not ok:
                continue
            # 股票池/信号硬过滤（ST、主板开关、粘合持续、短线关键项、板块代理）
            if not extra_filter(code, name, r, period, cache, all_dates, date_to_idx, asof):
                continue
            sigs.append((code, name, asof, date_to_idx.get(asof, 0) + 1, st))
    return sigs, state_counter


# ── 日K「日期→下标」索引（2026-09-25 提速，语义不变）─────────────────────
# get_day 原实现是对整段 snaps 做 O(n) 线性扫描。walk-forward 拟合每窗口要对
# 「全部历史信号 × 候选规则」逐笔回放（2020 起点实测单窗口 54 万次调用），
# 单窗口 2500s、80 个窗口 ≈ 66 小时，瓶颈就在这里。
# 这里按 snaps 列表 id 缓存一份日期序列，用二分定位；日期非升序（脏数据）时
# 自动回退原线性扫描，保证结果与原实现完全一致。
_SNAP_IX = {}


def _snap_dates(snaps):
    """返回 (dates, sorted_ok)。sorted_ok=False 时调用方须回退线性扫描。"""
    ix = _SNAP_IX.get(id(snaps))
    if ix is None:
        dates = [s.get("date") for s in snaps]
        ok = all(a is not None and b is not None and a <= b
                 for a, b in zip(dates, dates[1:]))
        ix = (dates, ok)
        _SNAP_IX[id(snaps)] = ix
    return ix


def get_day(snaps, d):
    dates, ok = _snap_dates(snaps)
    if not ok:
        return next((s for s in snaps if s["date"] == d), None)
    i = bisect_left(dates, d)
    return snaps[i] if i < len(snaps) and dates[i] == d else None


def _days_before(snaps, d, n):
    """取 d 之前（不含 d）的最后 n 根 K 线 —— 原 [s for s in snaps if s.date < d][-n:]"""
    dates, ok = _snap_dates(snaps)
    if not ok:
        return [s for s in snaps if s["date"] < d][-n:]
    j = bisect_left(dates, d)
    return snaps[max(0, j - n):j]


def simulate_trade(cache, all_dates, sig, rule):
    """按周期规则模拟单笔交易，返回 dict(收益%, 状态)"""
    code, name, sig_date, buy_idx, state = sig
    snaps = cache.get(code, {}).get("snaps") or []
    if buy_idx >= len(all_dates):
        return None
    buy_date = all_dates[buy_idx]
    buy_snap = get_day(snaps, buy_date)
    if not buy_snap or buy_snap["open"] <= 0:
        return None
    entry = buy_snap["open"]
    style = rule["style"]

    # ---------- 超短线：持有 maxHold 日（隔日卖语义扩展，参考网上算法：让利润奔跑+截断亏损） ----------
    if style == "nextday":
        sl = rule.get("sl", 0.0)
        tp = rule.get("tp", 0.0)
        last_day = None
        for k in range(1, rule["maxHold"] + 1):
            di = buy_idx + k
            if di >= len(all_dates):
                break
            d = all_dates[di]
            day = get_day(snaps, d)
            if not day:
                continue
            last_day = (d, day)
            # 止损：当日最低触及 entry*(1+sl/100) → 按止损价退出（跳空低开则按开盘，更保守）
            if sl < 0 and day.get("low", 1e9) <= entry * (1 + sl / 100.0):
                stop_px = entry * (1 + sl / 100.0)
                exit_px = day["open"] if day["open"] <= stop_px else stop_px
                ret = (exit_px / entry - 1) * 100
                return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                            sell=d, entry=entry, exit=exit_px, ret=ret, reason="止损", state=state)
            # 止盈：当日最高触及 entry*(1+tp/100)
            if tp > 0 and day.get("high", 0) >= entry * (1 + tp / 100.0):
                tp_px = entry * (1 + tp / 100.0)
                exit_px = day["open"] if day["open"] >= tp_px else tp_px
                ret = (exit_px / entry - 1) * 100
                return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                            sell=d, entry=entry, exit=exit_px, ret=ret, reason="止盈", state=state)
        # 持有到期 → 末根收盘卖
        if last_day:
            ret = (last_day[1]["close"] / entry - 1) * 100
            return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                        sell=last_day[0], entry=entry, exit=last_day[1]["close"],
                        ret=ret, reason="持有到期", state=state)
        return None

    # ---------- 短线：连续下跌就卖（纪律化止损/止盈，截断亏损） ----------
    if style == "streak":
        streak = 0
        prev_close = entry
        sl = rule.get("sl", 0.0)
        tp = rule.get("tp", 0.0)
        for k in range(1, rule["maxHold"] + 1):
            di = buy_idx + k
            if di >= len(all_dates):
                break
            d = all_dates[di]
            day = get_day(snaps, d)
            if not day:
                continue
            # 止损/止盈优先于形态卖点（网上算法：先保命）
            if sl < 0 and day.get("low", 1e9) <= entry * (1 + sl / 100.0):
                stop_px = entry * (1 + sl / 100.0)
                exit_px = day["open"] if day["open"] <= stop_px else stop_px
                ret = (exit_px / entry - 1) * 100
                return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                            sell=d, entry=entry, exit=exit_px, ret=ret, reason="止损", state=state)
            if tp > 0 and day.get("high", 0) >= entry * (1 + tp / 100.0):
                tp_px = entry * (1 + tp / 100.0)
                exit_px = day["open"] if day["open"] >= tp_px else tp_px
                ret = (exit_px / entry - 1) * 100
                return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                            sell=d, entry=entry, exit=exit_px, ret=ret, reason="止盈", state=state)
            streak = streak + 1 if day["close"] < prev_close else 0
            prev_close = day["close"]
            # 连跌 streakDays 日 → 卖
            if streak >= rule["streakDays"]:
                ret = (day["close"] / entry - 1) * 100
                return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                            sell=d, entry=entry, exit=day["close"], ret=ret,
                            reason=f"连跌{streak}日卖", state=state)
            # 跌破 5 日均线 → 卖（近似：收盘 < 前5日均值）
            hist = _days_before(snaps, d, rule["maBreak"])
            if len(hist) >= rule["maBreak"]:
                ma = sum(s["close"] for s in hist) / len(hist)
                if day["close"] < ma:
                    ret = (day["close"] / entry - 1) * 100
                    return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                                sell=d, entry=entry, exit=day["close"], ret=ret,
                                reason=f"跌破{rule['maBreak']}日线", state=state)
        # 到期未触发 → 期末收盘卖
        k = rule["maxHold"]
        di = buy_idx + k
        if di < len(all_dates):
            d = all_dates[di]
            day = get_day(snaps, d)
            if day:
                ret = (day["close"] / entry - 1) * 100
                return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                            sell=d, entry=entry, exit=day["close"], ret=ret,
                            reason="持有到期", state=state)
        return None

    # ---------- 中/长线：做T降成本 + 到时间卖/止盈/止损 ----------
    if style == "hold":
        qty = 1000                        # 底仓 10 手
        t_qty = int(qty * rule["tRatio"]) # 每次做T 400 股
        hold_qty = qty
        cash = 0.0                        # 做T现金账户（卖出+，买入-，初始0）
        exit_price = exit_date = reason = None
        last_day = None                   # 数据末端最后一根实际交易日（回放兜底）
        for k in range(1, rule["maxHold"] + 1):
            di = buy_idx + k
            if di >= len(all_dates):
                break
            d = all_dates[di]
            day = get_day(snaps, d)
            if not day:
                continue
            last_day = (d, day)
            # 止盈/止损（按持仓市值+现金 相对初始成本）
            cost = qty * entry
            value = hold_qty * day["close"] + cash
            pnl_pct = (value - cost) / cost * 100
            if rule["tp"] > 0 and pnl_pct >= rule["tp"]:
                exit_price, exit_date, reason = day["close"], d, "止盈"
                break
            if rule["sl"] < 0 and pnl_pct <= rule["sl"]:
                exit_price, exit_date, reason = day["close"], d, "止损"
                break
            # 做T（现金账户模型）：高抛（涨≥0.5% 且持仓充足）→ 低吸（跌≤-0.5% 买回）
            hi_pct = (day["high"] / entry - 1) * 100
            lo_pct = (day["low"] / entry - 1) * 100
            if hi_pct >= T_UP_PCT and hold_qty >= t_qty:
                cash += day["high"] * t_qty
                hold_qty -= t_qty
            if lo_pct <= T_DOWN_PCT and hold_qty < qty:
                buy_back = min(t_qty, qty - hold_qty)
                cash -= day["low"] * buy_back
                hold_qty += buy_back
        if exit_price is None:
            # 到期：按剩余持仓市值 + 做T现金账户结算。
            # 持有期超出数据末端（长持/低波动档常见）→ 用最后一根实际交易日
            # 收盘了结（reason 标注"数据末端"），避免窗口尾部信号被整笔丢弃。
            k = rule["maxHold"]
            di = buy_idx + k
            if di < len(all_dates):
                d = all_dates[di]
                day = get_day(snaps, d)
                if day:
                    exit_price, exit_date, reason = day["close"], d, "持有到期"
            if exit_price is None and last_day is not None:
                exit_price, exit_date, reason = last_day[1]["close"], last_day[0], "持有到期(数据末端)"
            if exit_price is None:
                return None
        value = hold_qty * exit_price + cash
        cost = qty * entry
        ret = (value / cost - 1) * 100
        # 做T净收益（相对不动持有）
        t_net = (cash + (hold_qty - qty) * exit_price) / cost * 100
        return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                    sell=exit_date, entry=entry, exit=exit_price, ret=ret,
                    reason=reason, state=state, tProfit=t_net, tCount=None)


def stats(rets):
    """统计口径：固定本金（每笔等额投入、收益累加不复利），避免等权复利指数失真。
    返回: (数量, 平均%, 胜率%, 固定本金累计%, 盈亏因子, 最大回撤%)"""
    if not rets:
        return (0, 0, 0, 0, 0, 0)
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    avg = sum(rets) / len(rets)
    wr = len(wins) / len(rets) * 100
    cum = sum(rets)  # 固定本金累计：每笔等额本金、收益直接相加（不复利）
    pf = sum(wins) / abs(sum(losses)) if losses and sum(losses) != 0 else float("inf")
    nav, peak, max_dd = 0.0, 0.0, 0.0  # 固定本金净值（起点 0，每笔 +r/100）
    for r in rets:
        nav += r / 100
        peak = max(peak, nav)
        max_dd = min(max_dd, nav - peak)
    return len(rets), avg, wr, cum, pf, max_dd * 100


# ── 真实账户净值仿真参数（A股默认费率）───────────────────────────────
COMMISSION_RATE = 0.00025     # 佣金 万2.5（双边，最低 5 元）
COMMISSION_MIN = 5.0          # 佣金最低 5 元
STAMP_TAX = 0.001             # 印花税（仅卖出，千1）
LOT_SIZE = 100                # A股一手 100 股


def _buy_fee(amount):
    return max(COMMISSION_MIN, amount * COMMISSION_RATE)


def _sell_fee(amount):
    return max(COMMISSION_MIN, amount * COMMISSION_RATE) + amount * STAMP_TAX


def nav_backtest(trades, capital=100_000.0):
    """真实账户净值法（用户要求的“((卖出-买入)-手续费)/本金”口径）：

    - 初始本金 [capital] 元；把交易按买入日期升序逐笔执行
    - 单账户**满仓单仓滚动**：同一时刻只持 1 只（资金占满），上一笔卖出回笼后才允许开下一仓；
      信号到来时前仓未平 → 资金被占用，该信号跳过（真实约束，与实盘一致）
    - 每笔：买入扣 佣金(万2.5 最低5)，卖出扣 佣金+印花税(千1)；数量按整手(100股)
    - 最终累计收益率 = (期末总资产 / 初始本金 - 1) × 100 —— 亏损单、手续费天然计入

    返回 dict: total_ret%, n_exec(实际成交), n_skip(资金不足/前仓未平), total_fee,
               max_dd%(按每笔平仓后净值), capital
    """
    if not trades:
        return dict(total_ret=0.0, n_exec=0, n_skip=0, total_fee=0.0, max_dd=0.0, capital=capital)
    order = sorted(trades, key=lambda t: t["buy"])          # 按买入日期推进
    cash = float(capital)
    n_exec = n_skip = 0
    total_fee = 0.0
    net_vals = [1.0]                                        # 每笔平仓后的净值(相对本金)
    position = None                                         # dict(qty, code, sell_date, exit)
    for t in order:
        # 若上一仓在本次买入日之后才平 → 资金仍被占用，跳过本信号
        if position is not None and position["sell_date"] > t["buy"]:
            n_skip += 1
            continue
        # 上一仓已平（或无仓）：按卖价回笼资金
        if position is not None:
            fee = _sell_fee(position["exit"] * position["qty"])
            cash += position["exit"] * position["qty"] - fee
            total_fee += fee
            net_vals.append(cash / float(capital))
            position = None
        # 买入：整手、满仓
        entry = t["entry"]
        qty = int(cash / entry / LOT_SIZE) * LOT_SIZE
        if qty < LOT_SIZE:                                  # 一手都买不起 → 跳过
            n_skip += 1
            continue
        fee = _buy_fee(entry * qty)
        if cash < entry * qty + fee:                        # 含费后现金不足 → 缩到能买的一手
            qty = LOT_SIZE
            fee = _buy_fee(entry * qty)
            if cash < entry * qty + fee:
                n_skip += 1
                continue
        cash -= entry * qty + fee
        total_fee += fee
        n_exec += 1
        position = dict(qty=qty, sell_date=t["sell"], exit=t["exit"])
    # 期末若仍有持仓（理论上所有交易都含卖出日；兜底按 exit 价平仓）
    if position is not None:
        fee = _sell_fee(position["exit"] * position["qty"])
        cash += position["exit"] * position["qty"] - fee
        total_fee += fee
        net_vals.append(cash / float(capital))
    total_ret = (cash / float(capital) - 1) * 100
    peak = 1.0
    max_dd = 0.0
    for v in net_vals:
        peak = max(peak, v)
        max_dd = min(max_dd, v - peak)
    return dict(total_ret=total_ret, n_exec=n_exec, n_skip=n_skip,
                total_fee=total_fee, max_dd=max_dd * 100, capital=float(capital))


def nav_batch(trades, capital=300_000.0, batch_cap=20_000.0):
    """底仓分批净值法（多仓并行）：初始资金 [capital]，每只候选单笔底仓上限 [batch_cap]（如 1-3 万）。

    与 nav_backtest(满仓单仓滚动) 的区别——贴近实盘"分批建仓"：
    - 同一时刻可持有多只（互不排斥），每只投入 min(batch_cap, 可用现金) 取整手
    - 事件按交易日推进：每交易日先按各笔 exit 价平仓回笼，再按可用现金逐笔开新仓
    - 可用现金不足/一手都买不起 → 该信号跳过(n_skip，真实资金约束)
    - 手续费：买佣金万2.5(最低5)，卖佣金+印花税千1

    返回 dict: total_ret%, n_exec, n_skip, total_fee, max_dd%, capital, batch_cap
    """
    if not trades:
        return dict(total_ret=0.0, n_exec=0, n_skip=0, total_fee=0.0, max_dd=0.0,
                    capital=capital, batch_cap=batch_cap)
    # 交易日历：所有 buy/sell 日期
    days = sorted({t["buy"] for t in trades} | {t["sell"] for t in trades})
    by_day = {d: {"buy": [], "sell": []} for d in days}
    for t in trades:
        if t["sell"] in by_day:
            by_day[t["sell"]]["sell"].append(t)
        if t["buy"] in by_day:
            by_day[t["buy"]]["buy"].append(t)

    cash = float(capital)
    n_exec = n_skip = 0
    total_fee = 0.0
    pos = {}            # code -> {"qty": int, "buy": date, "entry": float, "exit": float}
    net_vals = [1.0]    # 每交易日结束后净值(相对本金)
    last_net = 1.0

    def _mark():
        nonlocal last_net
        # 估值：持仓按开仓成本计(无逐日收盘数据，避免引入失真价格)
        held_cost = sum(e["qty"] * e["entry"] for e in pos.values())
        last_net = (cash + held_cost) / float(capital)
        net_vals.append(last_net)

    for d in days:
        # ① 先平当日到期仓
        for t in by_day[d]["sell"]:
            code = t.get("code", "")
            e = pos.pop(code, None)
            if e is None:
                # 该笔未曾买入(资金不足跳过) → 无仓可平
                continue
            qty = e["qty"]
            fee = _sell_fee(t["exit"] * qty)
            cash += t["exit"] * qty - fee
            total_fee += fee
        # ② 用可用现金开新仓
        for t in by_day[d]["buy"]:
            code = t.get("code", "")
            if code in pos:                     # 同标的已有持仓 → 不重复开
                n_skip += 1
                continue
            entry = t["entry"]
            if entry <= 0:
                n_skip += 1
                continue
            avail = min(batch_cap, cash)
            qty = int(avail / entry / LOT_SIZE) * LOT_SIZE
            fee = _buy_fee(entry * qty)
            if qty < LOT_SIZE or cash < entry * qty + fee:
                n_skip += 1                     # 底仓都不够一手
                continue
            cash -= entry * qty + fee
            total_fee += fee
            n_exec += 1
            pos[code] = {"qty": qty, "buy": d, "entry": entry, "exit": t["exit"]}
        _mark()
    # 期末仍有持仓：按各自 exit 价兜底平仓
    for e in list(pos.values()):
        fee = _sell_fee(e["exit"] * e["qty"])
        cash += e["exit"] * e["qty"] - fee
        total_fee += fee
    pos.clear()
    _mark()
    total_ret = (cash / float(capital) - 1) * 100
    peak = 1.0
    max_dd = 0.0
    for v in net_vals:
        peak = max(peak, v)
        max_dd = min(max_dd, v - peak)
    return dict(total_ret=total_ret, n_exec=n_exec, n_skip=n_skip,
                total_fee=total_fee, max_dd=max_dd * 100,
                capital=float(capital), batch_cap=batch_cap)


def run_period(cache, all_dates, date_to_idx, period, rule=None, capital=100_000.0, tier_auto=False,
               nav_mode="single", batch_cap=20_000.0):
    """period 全窗口回放。rule 为 None 时：tier_auto=True → 每笔信号按买入标的
    波动率自动分档（sell_rule_auto，资产双轨）；否则用该周期标准 9 格。"""
    rule = rule or SELL_RULES[period]
    start, end, _ = WINDOWS[period]
    tag = "（低波动自动分档）" if tier_auto else ""
    print(f"\n{'=' * 82}")
    print(f"【{period}】选股 {start} ~ {end} {tag}| 规则: {rule['style']} "
          f"{'' if rule.get('style')!='nextday' else '(隔日卖)'}"
          f"{'' if rule.get('style')!='streak' else f'(连跌{rule['streakDays']}日/破{rule['maBreak']}日线)'}"
          f"{'' if rule.get('style')!='hold' else f'(做T{int(rule['tRatio']*100)}% + 止盈{rule['tp']}% 止损{rule['sl']}% 持有{rule['maxHold']}天)'}")
    print("=" * 82)
    sigs, state_counter = collect_signals(cache, all_dates, date_to_idx, period)
    print(f"  总信号: {len(sigs)}  大盘状态分布: {dict(state_counter)}")
    if not sigs:
        return None
    trades = []
    for sig in sigs:
        if tier_auto:
            code, _, _, buy_idx, st = sig
            if buy_idx < len(all_dates):
                bd = all_dates[buy_idx]
                snaps = (cache.get(code) or {}).get("snaps") or []
                r = sell_rule_auto(period, st, snaps, bd)
            else:
                r = rule
        else:
            r = rule
        t = simulate_trade(cache, all_dates, sig, r)
        if t:
            trades.append(t)
    rets = [t["ret"] for t in trades]
    n, avg, wr, cum, pf, mdd = stats(rets)
    print(f"  已实现: {len(rets)}")
    print(f"  平均(每笔期望): {avg:+.2f}%   胜率: {wr:.1f}%   固定本金累计: {cum:+.2f}%   "
          f"盈亏因子: {'∞' if pf==float('inf') else f'{pf:.2f}'}   最大回撤(固定本金): {mdd:.2f}%")
    if rets:
        print(f"  最大单笔: +{max(rets):.2f}% / {min(rets):+.2f}%")
    # ── 真实账户净值法（含手续费与失败单）──
    if nav_mode == "batch":
        nav = nav_batch(trades, capital=capital, batch_cap=batch_cap)
        print(f"  ── 分批净值法(账户{nav['capital']:.0f}元·单仓上限{nav['batch_cap']:.0f}元·多仓并行·含手续费) ──")
    else:
        nav = nav_backtest(trades, capital=capital)
        print(f"  ── 净值法(账户{nav['capital']:.0f}元·满仓单仓滚动·含手续费) ──")
    print(f"  成交 {nav['n_exec']} 笔(资金占用跳过 {nav['n_skip']}) 手续费合计 {nav['total_fee']:.0f} 元")
    print(f"  真实累计收益(期末资产/本金-1): {nav['total_ret']:+.2f}%   "
          f"期间最大回撤: {nav['max_dd']:.2f}%")
    # 按大盘状态分组
    print("  按大盘状态分组:")
    by_state = {}
    for t in trades:
        by_state.setdefault(t["state"], []).append(t["ret"])
    for st in ["BULLISH", "OSCILLATION", "BEARISH", "CRASH"]:
        sub = by_state.get(st)
        if not sub:
            continue
        sn, savg, swr, scum, spf, _ = stats(sub)
        print(f"    {st:<12} 信号{len(sub):<4} 平均{savg:+.2f}%  胜率{swr:.1f}%  "
              f"固定本金累计{scum:+.2f}%  因子{'∞' if spf==float('inf') else f'{spf:.2f}'}")
    print("  明细 Top10:")
    for t in sorted(trades, key=lambda x: -x["ret"])[:10]:
        tp_extra = f" (做T利润{t['tProfit']:.0f})" if t.get("tProfit") else ""
        print(f"    {t['name']} 选{t['sig']} 买{t['buy']}@{t['entry']:.2f} 卖{t['sell']}@{t['exit']:.2f} "
              f"{t['ret']:+.1f}% [{t['reason']}]{tp_extra}")
    return dict(period=period, trades=trades, state_counter=state_counter, nav=nav)


def fit_by_state(cache, all_dates, date_to_idx, period):
    """按大盘状态分组拟合：搜索 maxHold × tp × sl 组合（仅对 hold 类周期）"""
    sigs, _ = collect_signals(cache, all_dates, date_to_idx, period)
    print(f"\n{'=' * 82}")
    print(f"【{period} 拟合】固定信号池 {len(sigs)} 个 → 按大盘状态网格搜索最优卖出参数")
    print("=" * 82)
    if not sigs:
        return
    by_state = {}
    for sig in sigs:
        by_state.setdefault(sig[4], []).append(sig)

    hold_cands = {"中线": [8, 10, 12, 15, 20], "长线": [15, 20, 25, 30, 40]}[period]
    tp_cands = {"中线": [15, 20, 25], "长线": [25, 30, 40, 50]}[period]
    sl_cands = {"中线": [-6, -8, -10], "长线": [-8, -10, -12]}[period]

    for st in ["BULLISH", "OSCILLATION", "BEARISH", "CRASH"]:
        sub = by_state.get(st)
        if not sub or len(sub) < 3:
            continue
        rows = []
        for hold in hold_cands:
            for tp in tp_cands:
                for sl in sl_cands:
                    rule = dict(style="hold", maxHold=hold, tp=tp, sl=sl, tRatio=0.4)
                    rets = []
                    for sig in sub:
                        t = simulate_trade(cache, all_dates, sig, rule)
                        if t:
                            rets.append(t["ret"])
                    n, avg, wr, cum, pf, mdd = stats(rets)
                    if n == 0:
                        continue
                    rows.append((cum, avg, wr, pf, n, hold, tp, sl))
        if not rows:
            continue
        rows.sort(key=lambda r: (-r[1], -r[2]))
        best = rows[0]
        print(f"\n  [{st}] 状态信号 {len(sub)} 个 → 最优: 持有{best[5]}天 止盈+{best[6]}% 止损{best[7]}%  "
              f"(平均{best[1]:+.2f}% 胜率{best[2]:.1f}% 固定本金累计{best[0]:+.2f}% 因子{best[3]:.2f})")
        print(f"    Top5:")
        for cum, avg, wr, pf, n, hold, tp, sl in rows[:5]:
            print(f"      持有{hold:<3} 止盈+{tp:<3} 止损{sl:<4} 平均{avg:+.2f}% 胜率{wr:.1f}% 固定本金累计{cum:+.2f}%")
    print(f"\n  → 矩阵结论: 震荡/牛市放宽持有与止盈；下跌/暴跌收紧止损并缩短持有（暴跌期应 <3 天离场）")


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="多周期完整回溯（单笔口径 + 真实账户净值法）")
    ap.add_argument("--periods", default="超短线,短线,中线,长线",
                    help="要跑的周期，逗号分隔，如 超短线,短线（默认全部）")
    ap.add_argument("--capital", type=float, default=100_000.0,
                    help="净值法初始本金（默认 100000）")
    ap.add_argument("--no-fit", action="store_true", help="跳过中/长线按大盘状态拟合")
    ap.add_argument("--tier", action="store_true",
                    help="低波动资产自动分档（对配置了 lowVol 档的周期生效）")
    ap.add_argument("--nav-batch", action="store_true",
                    help="净值法改为「底仓分批」(多仓并行，每只限 batch-cap) 而非满仓单仓滚动")
    ap.add_argument("--batch-cap", type=float, default=20_000.0,
                    help="分批模式下每只单仓资金上限(默认 20000，建议底仓 1-3 万)")
    args = ap.parse_args(argv)

    cache = load_cache()
    dates = set()
    for code, ent in cache.items():
        for s in (ent.get("snaps") or []):
            dates.add(s["date"])
    all_dates = sorted(dates)
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    print(f"股票池: {len(cache) - 3} 只核心龙头 | K线: {all_dates[0]} ~ {all_dates[-1]} ({len(all_dates)} 交易日)")
    print("说明: 超短隔日卖 / 短线连跌卖 / 中长线做T降成本 + 大盘状态(牛/震荡/跌/暴跌)参数矩阵")
    if args.nav_batch:
        print(f"净值法参数: 账户 {args.capital:.0f} 元 · 底仓分批(单仓上限 {args.batch_cap:.0f} 元·多仓并行) · 佣金万2.5(最低5) + 卖出印花税千1")
    else:
        print(f"净值法参数: 初始本金 {args.capital:.0f} 元 · 满仓单仓滚动 · 佣金万2.5(最低5) + 卖出印花税千1")

    wanted = [p for p in args.periods.replace("，", ",").split(",") if p]
    summary = {}
    for period in ["超短线", "短线", "中线", "长线"]:
        if period not in wanted:
            continue
        r = run_period(cache, all_dates, date_to_idx, period, capital=args.capital, tier_auto=args.tier,
                       nav_mode="batch" if args.nav_batch else "single", batch_cap=args.batch_cap)
        if r:
            summary[period] = r

    print("\n" + "=" * 110)
    print("汇总对比（单笔口径: 胜率/平均/固定本金累计；净值口径: 真实账户累计 = (期末资产/本金-1)）")
    print("=" * 110)
    print(f"{'周期':<6}{'信号':<6}{'成交':<6}{'平均':<9}{'胜率':<7}{'固定本金累计':<12}"
          f"{'净值法累计':<12}{'资金跳过':<8}{'净值回撤':<8}{'手续费'}")
    for period, r in summary.items():
        rets = [t["ret"] for t in r["trades"]]
        n, avg, wr, cum, pf, mdd = stats(rets)
        nav = r.get("nav") or {}
        print(f"{period:<6}{len(r['trades']):<6}{nav.get('n_exec', '-'):<8}"
              f"{avg:+.2f}%  {wr:<6.1f}{cum:+.2f}%   "
              f"{nav.get('total_ret', 0):+.2f}%    "
              f"{nav.get('n_skip', 0):<8}{nav.get('max_dd', 0):+.2f}%   "
              f"{nav.get('total_fee', 0):.0f}元")

    # 中/长线按大盘状态拟合（任务4核心：震荡/牛/跌/暴跌 → 参数矩阵）
    if not args.no_fit:
        if "中线" in summary:
            fit_by_state(cache, all_dates, date_to_idx, "中线")
        if "长线" in summary:
            fit_by_state(cache, all_dates, date_to_idx, "长线")


if __name__ == "__main__":
    main()
