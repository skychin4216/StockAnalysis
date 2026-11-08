# -*- coding: utf-8 -*-
"""
多周期完整回溯 + 大盘状态矩阵拟合（无未来函数）。

覆盖用户需求（工作台「回溯+拟合」的 Python 侧验证版）：
- 短线：隔日卖（T+1 次日收盘卖）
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
INDEXES = ["sh000001", "sz399001", "sz399006", "sh000688"]  # 上证/深证/创业板/科创50(2019前无数据→UNKNOWN)
TODAY = "2026-08-20"  # 数据末端（随 data/kline_store.json 增量更新自动前进）

# 各周期选股窗口（保证持仓完全走完，不借未来数据）
WINDOWS = {
    "短线":   ("2025-08-15", "2026-07-15", PARAMS["短线"]),
    "中线":   ("2025-08-15", "2026-05-15", PARAMS["中线"]),
    "长线":   ("2025-08-15", "2026-02-15", PARAMS["长线"]),
}

# 周期默认卖出参数（代码模板仅作兜底；优先读 APK 共享的 backtest_params.json）
# 豆包体系(2026-08): 3日/短线15日/中线45日/长线180日；止损止盈按豆包风控
SELL_RULES = {
    "短线": dict(style="nextday", maxHold=3, tp=0.0, sl=0.0),
    "短线":   dict(style="streak", streakDays=3, maBreak=5, maxHold=5, tp=0.0, sl=0.0),
    "中线":   dict(style="hold", maxHold=45, tp=20.0, sl=-10.0, tRatio=0.4),
    "长线":   dict(style="hold", maxHold=180, tp=40.0, sl=-25.0, tRatio=0.4),
}

# ── 单一事实源：从 APK 共享的 backtest_params.json 读取 9 格卖出参数 ──────────
# smalltools / exe(AutoQuant) / APK 共用同一份参数文件，拟合一次三端生效。
APK_PARAMS_JSON = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "app", "src", "main", "assets", "backtest_params.json"))

# backtest_params.json 周期 key → 本文件 SELL_RULES key
_JSON_PERIOD_ALIAS = {"": "短线", "短线": "短线", "中线": "中线", "长线": "长线"}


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


def _load_fee_from_json():
    """从 backtest_params.json 读取费率（fee 节）。缺失时返回 None（交由调用方回退默认）。"""
    try:
        with open(APK_PARAMS_JSON, "r", encoding="utf-8") as f:
            root = json.load(f)
        fee = root.get("fee")
        if isinstance(fee, dict):
            return fee
    except (OSError, ValueError):
        pass
    return None


SELL_RULES, SELL_RULES_BY_STATE, LOWVOL_CFG = _load_sell_rules_from_json()

# 周期别名 → SELL_RULES 规范名（矩阵/JSON 用""，SELL_RULES 用"短线"）
_PERIOD_ALIAS_TO_CANON = {"": "短线"}


def sell_rule_for(period_key, state=None, tier="standard"):
    """按周期×大盘状态×资产档取卖出规则。

    - period_key 支持 SELL_RULES 规范名（短线/中线/长线）或别名（）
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
        cache = json.load(f)
    # 2026-11-04 修 bug：kline_store 有 125 只票的复权段拼接不连续
    # （汾酒 2010-11-11 单日 +796%、兖矿 2021-07 连续 +41%/+49%…），
    # 直接拿来算前向收益会出现假收益，把胜率/盈亏比/回归系数全带偏。
    # 这里统一走消费端消毒（异常根压回前一根收盘），不改 240MB 源文件；
    # 关掉：KLINE_SANITIZE=0。
    try:
        from _kline_store import sanitize_snaps
        for v in cache.values():
            if isinstance(v, dict) and v.get("snaps"):
                v["snaps"] = sanitize_snaps(v["snaps"])
    except Exception:
        pass
    return cache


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


def collect_signals(cache, all_dates, date_to_idx, period, window=None):
    start, end, p = WINDOWS[period]
    if window:
        start, end = window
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


def _simulate_trade_raw(cache, all_dates, sig, rule):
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

    # ---------- 短线：持有 maxHold 日（隔日卖语义扩展，参考网上算法：让利润奔跑+截断亏损） ----------
    if style == "nextday":
        sl = rule.get("sl", 0.0)
        tp = rule.get("tp", 0.0)
        trail_act = rule.get("trail_act", 0.0)
        trail_pct = rule.get("trail_pct", 0.0)
        peak = entry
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
            # 移动止盈（吃右尾）：盈利达 trail_act% 后，跟踪峰值回撤 trail_pct% 即离场
            if trail_act > 0 and trail_pct > 0:
                if day["high"] > peak:
                    peak = day["high"]
                if peak / entry - 1 >= trail_act / 100.0:
                    trail_stop = peak * (1 - trail_pct / 100.0)
                    if day["low"] <= trail_stop:
                        exit_px = day["open"] if day["open"] <= trail_stop else trail_stop
                        ret = (exit_px / entry - 1) * 100
                        return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                                    sell=d, entry=entry, exit=exit_px, ret=ret,
                                    reason="移动止盈", state=state)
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
        trail_act = rule.get("trail_act", 0.0)
        trail_pct = rule.get("trail_pct", 0.0)
        peak = entry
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
            # 移动止盈（吃右尾）：盈利达 trail_act% 后，跟踪峰值回撤 trail_pct% 即离场
            if trail_act > 0 and trail_pct > 0:
                if day["high"] > peak:
                    peak = day["high"]
                if peak / entry - 1 >= trail_act / 100.0:
                    trail_stop = peak * (1 - trail_pct / 100.0)
                    if day["low"] <= trail_stop:
                        exit_px = day["open"] if day["open"] <= trail_stop else trail_stop
                        ret = (exit_px / entry - 1) * 100
                        return dict(code=code, name=name, sig=sig_date, buy=buy_date,
                                    sell=d, entry=entry, exit=exit_px, ret=ret,
                                    reason="移动止盈", state=state)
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
        peak_pnl = 0.0
        trail_act = rule.get("trail_act", 0.0)
        trail_pct = rule.get("trail_pct", 0.0)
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
            # 移动止盈（吃右尾）：组合市值盈利达 trail_act% 后，自峰值回撤 trail_pct% 即离场
            if trail_act > 0 and trail_pct > 0 and pnl_pct >= trail_act:
                if pnl_pct > peak_pnl:
                    peak_pnl = pnl_pct
                elif pnl_pct <= peak_pnl - trail_pct:
                    exit_price, exit_date, reason = day["close"], d, "移动止盈"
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


# ── 成交可行性 + 成本模型（qlib Exchange 口径，实现见 smalltools/_exchange.py）──
# 2026-10-28：原实现"任意价都能成交、不计费用"，回测偏乐观。这里统一包一层：
#   ① 买入日开盘涨停/停牌 → 不成交（该笔作废，计入 _SKIP）
#   ② 卖出日开盘跌停/停牌 → 顺延到下一可成交日，按当日收盘价卖
#   ③ 滑点 0.1%/边 + 佣金万2.5(低5元) + 印花税0.05% + 过户费0.001%
# 关掉（复现旧口径）：环境变量 BT_EXCHANGE=0
try:
    import _exchange as EX
except Exception:  # noqa: BLE001
    EX = None

_SKIP = {}          # {不可成交原因: 次数}，供调用方报告
_DATE_IX = {}       # id(all_dates) -> {date: idx}
EXTEND_MAX = 20     # 卖出顺延上限（交易日）


def _dix(all_dates):
    ix = _DATE_IX.get(id(all_dates))
    if ix is None or len(ix) != len(all_dates):
        ix = {d: i for i, d in enumerate(all_dates)}
        _DATE_IX[id(all_dates)] = ix
    return ix


def exchange_enabled():
    return bool(EX and EX.ENABLED)


def simulate_trade(cache, all_dates, sig, rule):
    """`_simulate_trade_raw` 的现实版：加涨跌停/停牌可成交性 + 交易成本。"""
    if not exchange_enabled():
        return _simulate_trade_raw(cache, all_dates, sig, rule)

    code, name, sig_date, buy_idx, state = sig
    snaps = cache.get(code, {}).get("snaps") or []
    if buy_idx >= len(all_dates):
        return None
    buy_date = all_dates[buy_idx]
    buy_day = get_day(snaps, buy_date)
    if not buy_day:
        return None
    hist = _days_before(snaps, buy_date, 1)
    prev_close = float(hist[-1].get("close") or 0) if hist else 0.0
    ok, why = EX.buyable(buy_day, prev_close, code)
    if not ok:
        _SKIP[why] = _SKIP.get(why, 0) + 1
        return None

    tr = _simulate_trade_raw(cache, all_dates, sig, rule)
    if not tr:
        return None

    # 卖出侧：跌停/停牌顺延
    sell_date, exit_px = tr.get("sell"), tr.get("exit")
    ext = 0
    if sell_date and exit_px:
        ix = _dix(all_dates)
        si = ix.get(sell_date)
        if si is not None:
            k = si
            while k < len(all_dates) - 1 and ext < EXTEND_MAX:
                d = all_dates[k]
                day = get_day(snaps, d)
                h = _days_before(snaps, d, 1)
                pc = float(h[-1].get("close") or 0) if h else 0.0
                rok, _r = EX.sellable(day, pc, code)
                if rok:
                    break
                k += 1
                ext += 1
            if ext:
                d = all_dates[k]
                day = get_day(snaps, d)
                if day and float(day.get("close") or 0) > 0:
                    sell_date, exit_px = d, float(day["close"])
                    tr["reason"] = "%s(顺延%d日)" % (tr.get("reason") or "", ext)
                    _SKIP["卖出顺延"] = _SKIP.get("卖出顺延", 0) + 1

    gross = tr.get("ret")
    net, cost = EX.apply(tr.get("entry"), exit_px, code,
                         qty=1000, gross_ret=gross)
    tr["ret_gross"] = None if gross is None else round(gross, 4)
    if net is not None:
        tr["ret"] = round(net, 4)
        tr["cost_pct"] = cost
    tr["exit"] = exit_px
    tr["sell"] = sell_date
    return tr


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


# ── 真实账户净值仿真参数（费率默认读 backtest_params.json 的 fee 节；CLI 可覆盖）──
_FEE_CFG = _load_fee_from_json()
COMMISSION_RATE = (_FEE_CFG.get("commission_rate", 0.00025) if _FEE_CFG else 0.00025)
COMMISSION_MIN = (_FEE_CFG.get("commission_min", 5.0) if _FEE_CFG else 5.0)
STAMP_TAX = (_FEE_CFG.get("stamp_tax", 0.001) if _FEE_CFG else 0.001)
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


def _crash_bottom_flags(all_dates, cache, bottom_thr=-0.08):
    """崩盘日/见底日标记（与 _golden_pit_trigger 同源口径）。
    崩盘日：三宽基(沪/深/创业板)任一 6 日累计跌幅 ≤ -4%（滞后确认崩盘进行中，用于迅速减仓）。
    见底日：优先 科创50(无则用上证) 收盘相对 MA20 偏离 ≤ bottom_thr 且 3 日斜率由降转平/升（用于慢慢加仓）。
    """
    broad = ["sh000001", "sz399001", "sz399006"]
    bmap = {sec: {s["date"]: s["close"] for s in cache.get(sec, {}).get("snaps") or []} for sec in broad}
    bm = "sh000688" if "sh000688" in cache else "sh000001"
    snaps = cache.get(bm, {}).get("snaps") or []
    dmap = {s["date"]: s["close"] for s in snaps}
    n = len(all_dates)
    closes = [dmap.get(d) for d in all_dates]
    dev = [None] * n
    slope = [None] * n
    for i in range(n):
        if i >= 20 and closes[i] and all(closes[i - 20:i + 1]):
            ma20 = sum(closes[i - 19:i + 1]) / 20.0
            dev[i] = closes[i] / ma20 - 1.0
        if i >= 3 and closes[i] and closes[i - 3]:
            slope[i] = closes[i] / closes[i - 3] - 1.0
    crash = set()
    bottom = set()
    for i, d in enumerate(all_dates):
        cr = False
        for sec in broad:
            cl = [bmap[sec].get(all_dates[j]) for j in range(max(0, i - 5), i + 1)]
            if i >= 6 and all(cl):
                d6 = sum(cl[j] / cl[j - 1] - 1.0 for j in range(1, 6)) / 5.0
                if d6 <= -0.04:
                    cr = True
                    break
        if cr:
            crash.add(d)
        if dev[i] is not None and slope[i] is not None and slope[i - 1] is not None:
            if dev[i] <= bottom_thr and slope[i] >= slope[i - 1]:
                bottom.add(d)
    return crash, bottom


def nav_batch(trades, capital=300_000.0, batch_cap=20_000.0, max_pos=None, normal_cap=None, crash_cap=None,
              all_dates=None, cache=None, crash_trailing=0.08, crash_max_hold=20,
              crash_keep=None, scale_in=False, bottom_thr=-0.08, scale_step=3):
    """底仓分批净值法（多仓并行）：初始资金 [capital]，每只候选单笔底仓上限 [batch_cap]（如 1-3 万）。

    真实小账户约束（2026-10-03 新增）：
    - max_pos：同时持仓上限（如 5万账户最多 3 只、100万最多 5 只），非资金容量上限。
    - normal_cap / crash_cap：常态部署上限 / 黄金坑(CRASH 状态)可部署上限；CRASH 状态买入可动用 reserve 突破 normal_cap。
    - 黄金坑快进快出(2026-10-03)：CRASH 状态买入的仓位，持有期按每日收盘价做回撤 trailing(crash_trailing)
      或最长持有(crash_max_hold) 天即走；常态仓位仍按原周期退出。cache 提供逐日收盘才能生效。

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
    normal_cap = normal_cap if normal_cap is not None else capital
    crash_cap = crash_cap if crash_cap is not None else capital
    deployed = 0.0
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

    cal = all_dates if all_dates else days
    snap_map = {}

    def _snap_of(code, d):
        m = snap_map.get(code)
        if m is None:
            snaps = (cache.get(code, {}).get("snaps") or []) if cache else []
            m = {s["date"]: s["close"] for s in snaps}
            snap_map[code] = m
        return m.get(d)

    crash_days = set()
    bottom_days = set()
    if (crash_keep is not None or scale_in) and cache and all_dates:
        crash_days, bottom_days = _crash_bottom_flags(all_dates, cache, bottom_thr)
    recovery = False
    recover_days = 0

    for d in cal:
        # 防御：崩盘减仓只留 crash_keep / 见底后 scale_in 慢慢加回
        pos_cap = max_pos
        if d in crash_days:
            pos_cap = crash_keep
            recovery = False
        elif scale_in and d in bottom_days:
            if not recovery:
                recovery = True
                recover_days = 0
            else:
                recover_days += 1
            base = crash_keep if crash_keep is not None else 1
            pos_cap = min(max_pos, base + recover_days // scale_step)
        else:
            recovery = False
        while pos_cap is not None and len(pos) > pos_cap:
            worst_code = min(pos.keys(),
                             key=lambda c: (_snap_of(c, d) or pos[c]["entry"]) / pos[c]["entry"])
            e = pos.pop(worst_code)
            close = _snap_of(worst_code, d) or e["entry"]
            qty = e["qty"]
            fee = _sell_fee(close * qty)
            cash += close * qty - fee
            total_fee += fee
            deployed -= close * qty
        # ① 黄金坑持仓：快进快出（CRASH 买入 → 回撤触及 trailing 或超最长持有期即走）
        for code in list(pos.keys()):
            e = pos[code]
            if not e.get("crash"):
                continue
            close = _snap_of(code, d)
            if close is None:
                continue
            e["peak"] = max(e.get("peak", e["entry"]), close)
            e["hold"] = e.get("hold", 0) + 1
            dd = (e["peak"] - close) / e["peak"] if e["peak"] > 0 else 0
            if dd >= crash_trailing or e["hold"] >= crash_max_hold:
                qty = e["qty"]
                fee = _sell_fee(close * qty)
                cash += close * qty - fee
                total_fee += fee
                deployed -= close * qty
                pos.pop(code)
        # ② 先平当日到期仓
        for t in by_day.get(d, {}).get("sell", []):
            code = t.get("code", "")
            e = pos.pop(code, None)
            if e is None:
                # 该笔未曾买入(资金不足跳过) → 无仓可平
                continue
            qty = e["qty"]
            fee = _sell_fee(t["exit"] * qty)
            cash += t["exit"] * qty - fee
            total_fee += fee
            deployed -= t["exit"] * qty
        # ③ 用可用现金开新仓
        for t in by_day.get(d, {}).get("buy", []):
            code = t.get("code", "")
            if code in pos:                     # 同标的已有持仓 → 不重复开
                n_skip += 1
                continue
            entry = t["entry"]
            if entry <= 0:
                n_skip += 1
                continue
            if pos_cap is not None and len(pos) >= pos_cap:
                n_skip += 1
                continue
            avail = min(batch_cap, cash)
            qty = int(avail / entry / LOT_SIZE) * LOT_SIZE
            fee = _buy_fee(entry * qty)
            if qty < LOT_SIZE or cash < entry * qty + fee:
                n_skip += 1                     # 底仓都不够一手
                continue
            st = t.get("state", "")
            ceiling = crash_cap if st == "CRASH" else normal_cap
            if deployed + entry * qty > ceiling:
                n_skip += 1
                continue
            cash -= entry * qty + fee
            total_fee += fee
            n_exec += 1
            deployed += entry * qty
            pos[code] = {"qty": qty, "buy": d, "entry": entry, "exit": t["exit"],
                         "crash": st == "CRASH", "peak": entry, "hold": 0}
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
                capital=float(capital), batch_cap=batch_cap,
                normal_cap=float(normal_cap), crash_cap=float(crash_cap), max_pos=max_pos)


def run_period(cache, all_dates, date_to_idx, period, rule=None, capital=100_000.0, tier_auto=False,
               nav_mode="single", batch_cap=20_000.0, max_pos=None, normal_cap=None, crash_cap=None,
               top_stock=None, min_stock_wr=None, crash_trailing=0.08, crash_max_hold=20, window=None,
               crash_keep=None, scale_in=False, bottom_thr=-0.08, scale_step=3):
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
    sigs, state_counter = collect_signals(cache, all_dates, date_to_idx, period, window=window)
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
    # 个股精选（2026-10-03：偏向高胜率个股 / 锁定 Top-N 高胜率票做 hold-and-T、不常换票）
    from collections import defaultdict
    _cnt, _win = defaultdict(int), defaultdict(int)
    for t in trades:
        _cnt[t["code"]] += 1
        if t["ret"] > 0:
            _win[t["code"]] += 1
    _wr = {c: _win[c] / _cnt[c] for c in _cnt}
    if min_stock_wr is not None:
        _kept = [t for t in trades if _wr.get(t["code"], 0) >= min_stock_wr]
        print(f"  个股胜率筛选(阈值≥{min_stock_wr:.0%}): 信号 {len(trades)} → 保留 {len(_kept)}")
        trades = _kept
    if top_stock is not None:
        _rank = sorted(_wr.keys(), key=lambda c: (_wr[c], _cnt[c]), reverse=True)[:top_stock]
        _kept = [t for t in trades if t["code"] in set(_rank)]
        print(f"  锁定 Top{top_stock} 高胜率票: 信号 {len(trades)} → 保留 {len(_kept)} "
              f"({', '.join(_rank)})")
        trades = _kept
    if not trades:
        return None
    rets = [t["ret"] for t in trades]
    n, avg, wr, cum, pf, mdd = stats(rets)
    print(f"  已实现: {len(rets)}")
    print(f"  平均(每笔期望): {avg:+.2f}%   胜率: {wr:.1f}%   固定本金累计: {cum:+.2f}%   "
          f"盈亏因子: {'∞' if pf==float('inf') else f'{pf:.2f}'}   最大回撤(固定本金): {mdd:.2f}%")
    if rets:
        print(f"  最大单笔: +{max(rets):.2f}% / {min(rets):+.2f}%")
    # ── 真实账户净值法（含手续费与失败单）──
    if nav_mode == "batch":
        nav = nav_batch(trades, capital=capital, batch_cap=batch_cap,
                        max_pos=max_pos, normal_cap=normal_cap, crash_cap=crash_cap,
                        all_dates=all_dates, cache=cache,
                        crash_trailing=crash_trailing, crash_max_hold=crash_max_hold,
                        crash_keep=crash_keep, scale_in=scale_in, bottom_thr=bottom_thr,
                        scale_step=scale_step)
        cap_note = f"·常态上限{nav['normal_cap']:.0f}" if nav['normal_cap'] != nav['capital'] else ""
        crash_note = f"·黄金坑上限{nav['crash_cap']:.0f}" if nav['crash_cap'] != nav['capital'] else ""
        mpos_note = f"·最多{nav['max_pos']}只" if nav['max_pos'] else ""
        print(f"  ── 分批净值法(账户{nav['capital']:.0f}元·单仓上限{nav['batch_cap']:.0f}元{mpos_note}{cap_note}{crash_note}·多仓并行·含手续费) ──")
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
    ap.add_argument("--periods", default="短线,短线,中线,长线",
                    help="要跑的周期，逗号分隔，如 短线,短线（默认全部）")
    ap.add_argument("--capital", type=float, default=1_000_000.0,
                    help="净值法初始本金（默认 1000000，即 100 万）")
    ap.add_argument("--no-fit", action="store_true", help="跳过中/长线按大盘状态拟合")
    ap.add_argument("--tier", action="store_true",
                    help="低波动资产自动分档（对配置了 lowVol 档的周期生效）")
    ap.add_argument("--no-batch", action="store_true",
                    help="净值法改用「满仓单仓滚动」(旧模式)；默认启用底仓分批·多仓并行")
    ap.add_argument("--batch-cap", type=float, default=50_000.0,
                    help="分批模式下每只单仓资金上限(默认 50000，甜点仓位)")
    ap.add_argument("--alloc", type=str, default="短线:1.3,短线:0.8,中线:0.8,长线:1.3",
                    help="每周期仓位上限加权(偏+长线)，格式 周期:倍数,...；乘以 batch-cap")
    ap.add_argument("--max-pos", type=int, default=None,
                    help="同时持仓上限(真实小账户约束，如 5万账户3只/100万5只)；默认不限")
    ap.add_argument("--normal-cap", type=float, default=None,
                    help="常态部署上限(默认=本金)；黄金坑前只在此额度内开仓")
    ap.add_argument("--crash-cap", type=float, default=None,
                    help="黄金坑(CRASH状态)可部署上限(默认=本金)；可突破 normal-cap 动用 reserve")
    ap.add_argument("--min-stock-wr", type=float, default=None,
                    help="个股胜率筛选阈值(如 0.8=只做回溯中胜率≥80%的票)；实现精选篮子、减少无效交易")
    ap.add_argument("--top-stock", type=int, default=None,
                    help="锁定 Top-N 高胜率票(如 1=只做回溯胜率最高的 1 只长线、hold-and-T、不常换票)")
    ap.add_argument("--crash-trailing", type=float, default=0.08,
                    help="黄金坑快进快出：CRASH 买入仓位从峰值回撤≥此比例即走(默认 0.08)")
    ap.add_argument("--crash-max-hold", type=int, default=20,
                    help="黄金坑快进快出：CRASH 买入仓位最长持有天数(默认 20)，到期即走")
    ap.add_argument("--window", nargs=2, metavar=("START", "END"), default=None,
                    help="覆盖各周期回测窗口(如 2015-01-01 2015-12-31 覆盖2015崩盘)；用于测黄金坑弹性")
    ap.add_argument("--crash-keep", type=int, default=None,
                    help="崩盘防御：CRASH 日持仓上限(如 1=迅速减仓只留1只)；None=不减仓")
    ap.add_argument("--scale-in", action="store_true",
                    help="见底后慢慢加仓：见底信号(科创50深偏离+斜率转升)触发后逐步放开持仓上限")
    ap.add_argument("--bottom-thr", type=float, default=-0.08,
                    help="见底判定偏离阈值(默认 -0.08=相对MA20跌超8%)")
    ap.add_argument("--scale-step", type=int, default=3,
                    help="见底后每 N 日加回 1 只仓位(默认 3)")
    ap.add_argument("--commission", type=float, default=None,
                    help="佣金费率(默认读 backtest_params.json fee 节；万1=0.0001)")
    ap.add_argument("--min-fee", type=float, default=None,
                    help="佣金最低消费(默认读 backtest_params.json fee 节；免5=0)")
    ap.add_argument("--stamp", type=float, default=None,
                    help="印花税(仅卖出，默认读 backtest_params.json fee 节；千1=0.001)")
    ap.add_argument("--trail-act", type=float, default=0.0,
                    help="移动止盈激活阈值(%%盈利)，如 8=盈利8%%后开启峰值跟踪；0=关闭(默认)")
    ap.add_argument("--trail-pct", type=float, default=0.0,
                    help="移动止盈回撤距离(%%)，如 5=自峰值回撤5%%离场；需配合 --trail-act")
    ap.add_argument("--sl", type=float, default=None,
                    help="覆盖短线止损(如 -3=止损-3%%)；用于测紧止损对左尾的改善")
    args = ap.parse_args(argv)

    # 注入移动止盈参数到全部卖出规则（默认/分状态/低波动档），0 即关闭、向后兼容
    if args.trail_act > 0 and args.trail_pct > 0:
        for r in SELL_RULES.values():
            r["trail_act"], r["trail_pct"] = args.trail_act, args.trail_pct
        for st_map in SELL_RULES_BY_STATE.values():
            for r in st_map.values():
                r["trail_act"], r["trail_pct"] = args.trail_act, args.trail_pct
        for lv in LOWVOL_CFG.values():
            lv.get("default", {})["trail_act"] = args.trail_act
            lv.get("default", {})["trail_pct"] = args.trail_pct
            for r in lv.get("by_state", {}).values():
                r["trail_act"], r["trail_pct"] = args.trail_act, args.trail_pct
    # 覆盖短线止损（仅 nextday/streak 风格），验证「对左尾收紧止损」方向
    if args.sl is not None:
        for r in SELL_RULES.values():
            if r.get("style") in ("nextday", "streak"):
                r["sl"] = args.sl
        for st_map in SELL_RULES_BY_STATE.values():
            for r in st_map.values():
                if r.get("style") in ("nextday", "streak"):
                    r["sl"] = args.sl

    global COMMISSION_RATE, COMMISSION_MIN, STAMP_TAX
    _fee = _load_fee_from_json()
    COMMISSION_RATE = args.commission if args.commission is not None else (_fee.get("commission_rate", 0.00025) if _fee else 0.00025)
    COMMISSION_MIN = args.min_fee if args.min_fee is not None else (_fee.get("commission_min", 5.0) if _fee else 5.0)
    STAMP_TAX = args.stamp if args.stamp is not None else (_fee.get("stamp_tax", 0.001) if _fee else 0.001)

    # 每周期仓位上限加权（默认偏+长线）
    alloc = {}
    for kv in (args.alloc or "").split(","):
        kv = kv.strip()
        if not kv or ":" not in kv:
            continue
        k, v = kv.split(":", 1)
        try:
            alloc[k.strip()] = float(v)
        except ValueError:
            pass

    cache = load_cache()
    dates = set()
    for code, ent in cache.items():
        for s in (ent.get("snaps") or []):
            dates.add(s["date"])
    all_dates = sorted(dates)
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    print(f"股票池: {len(cache) - 3} 只核心龙头 | K线: {all_dates[0]} ~ {all_dates[-1]} ({len(all_dates)} 交易日)")
    print("说明: 隔日卖 / 短线连跌卖 / 中长线做T降成本 + 大盘状态(牛/震荡/跌/暴跌)参数矩阵")
    if args.no_batch:
        print(f"净值法参数: 初始本金 {args.capital:.0f} 元 · 满仓单仓滚动 · 佣金万{COMMISSION_RATE*10000:.0f}(最低{COMMISSION_MIN:.0f}) + 卖出印花税千{STAMP_TAX*1000:.0f}")
    else:
        print(f"净值法参数: 账户 {args.capital:.0f} 元 · 底仓分批(单仓上限 {args.batch_cap:.0f} 元·多仓并行·每周期加权{alloc}) · 佣金万{COMMISSION_RATE*10000:.0f}(最低{COMMISSION_MIN:.0f}) + 卖出印花税千{STAMP_TAX*1000:.0f}")

    wanted = [p for p in args.periods.replace("，", ",").split(",") if p]
    summary = {}
    for period in ["短线", "短线", "中线", "长线"]:
        if period not in wanted:
            continue
        bc = args.batch_cap * alloc.get(period, 1.0)
        r = run_period(cache, all_dates, date_to_idx, period, capital=args.capital, tier_auto=args.tier,
                       nav_mode="single" if args.no_batch else "batch", batch_cap=bc,
                       max_pos=args.max_pos, normal_cap=args.normal_cap, crash_cap=args.crash_cap,
                       min_stock_wr=args.min_stock_wr, top_stock=args.top_stock,
                       crash_trailing=args.crash_trailing, crash_max_hold=args.crash_max_hold,
                      window=args.window, crash_keep=args.crash_keep, scale_in=args.scale_in,
                      bottom_thr=args.bottom_thr, scale_step=args.scale_step)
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
