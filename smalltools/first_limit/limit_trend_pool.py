# -*- coding: utf-8 -*-
"""涨停强趋势候选池 + 趋势龙头打分（2026-12-21 升级，规则4 + 趋势龙头四点/补充清单）。

选股硬条件（全部只用截至 asof 的历史日线，无未来函数）：
  1) 近 5~10 个交易日内至少出现过一次涨停（主板 9.5% / 双创 19.0% / 北交 29.0%）；
  2) 趋势向上：MA5 > MA10 > MA20 且 MA20 >= 5 日前 MA20；
  3) 未破 10 日线：最新收盘与最低均 >= MA10 * 0.99。

买点标记（buy_signal）：
  · 回踩缩量不破 MA10：涨停后回撤 2%~15% + 5日均量<10日均量*0.95（原口径）；
  · 放量V反：近 5 日出现放量下跌（跌>=3%或大振幅阴线且量>=前5日均量1.5倍），
    随后 1~3 日阳线收回阴线收盘价上方、低点不破阴线低点（用户口径：放量下杀后 V 起）；
  · 放量回踩企稳：回撤 2%~15%、未缩量（v5>=v10*0.95）、末日阳线/收涨守 MA10。

趋势龙头四点（a~d，2026-12-21 用户口径）：
  a 近5~10日涨停且尾盘没炸板（日线代理：涨停日收盘>=涨停价*0.995 且上影<=1.5%，
    次日未跌破涨停实体 1/2）；
  b 长阴线放量洗盘（跌>=5%或大振幅阴线，量>=前5日均量1.5倍，收盘不破 MA20/涨停低点）；
  c 连续阳线或大振幅阴阳交叉（>=3连阳重心上移；或近5日振幅>5%阴阳交替且低点抬高）；
  d 长阴后大红阳且阳线低点高于阴线最低（阴线次日阳线>=3%/大实体，low 严格抬高，站回 MA5）。

补充清单打分：封板质量代理、涨停日量比、换手率（market_data.db）、板块联动
（data/board_members.json）、四大指数状态（sh000001/sh000688/sz399006/sz399001）、
量价背离、放量滞涨、破位放量、pos60 高位、次新。

输出: data/limit_trend_pool.json + APK 资产
      app/src/main/assets/data/limit_trend_pool.json
用法:
  python smalltools/first_limit/limit_trend_pool.py [--asof YYYY-MM-DD] [--json]
"""
from __future__ import print_function

import argparse
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)
ROOT = os.path.dirname(SMALL)
for _p in (SMALL, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = os.path.join(ROOT, "data", "limit_trend_pool.json")
APK_ASSET = os.path.join(ROOT, "app", "src", "main", "assets", "data",
                         "limit_trend_pool.json")
BOARD_FILE = os.path.join(ROOT, "data", "board_members.json")
MARKET_DB = os.path.join(ROOT, "data", "market_data.db")
INDEX_CODES = ("sh000001", "sh000688", "sz399006", "sz399001")
LU_WIN = 10          # 近 10 个交易日内有涨停
MIN_BARS = 25


def _thr(code, name=""):
    c = str(code or "")[-6:]
    nm = str(name or "").upper().replace("*", "")
    # 2026-12-27：ST/*ST/PT/退 一律不管理、不进涨停池（原按 4.8% 算涨停会漏进 *ST泉为）
    try:
        from tools.name_filter import is_excluded_code
        if is_excluded_code(code, name):
            return None
    except Exception:  # noqa: BLE001
        if nm.startswith("ST") or "退" in str(name or ""):
            return None
    if c.startswith(("30", "68")):
        return 19.0
    if c.startswith(("8", "4")):
        return 29.0
    return 9.5


def _is_etf(code):
    c = str(code or "")[-6:]
    return c[:2] in ("51", "56", "58", "15", "16", "18")


def _f(x, k):
    try:
        return float(x.get(k) or 0)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def _mean(xs):
    xs = [float(x) for x in (xs or [])]
    return sum(xs) / len(xs) if xs else 0.0


# ── 上下文（换手率 / 板块联动 / 四大指数状态）────────────────────────────
def _load_boards():
    """返回 (code_boards, board_members)：code->[板块], 板块->set(codes)。"""
    try:
        raw = json.load(io.open(BOARD_FILE, encoding="utf-8"))
    except Exception:
        raw = {}
    members = {}
    code_boards = {}
    for b, codes in (raw or {}).items():
        ss = set(str(c) for c in (codes or []))
        if not ss:
            continue
        members[b] = ss
        for c in ss:
            code_boards.setdefault(c, []).append(b)
    return code_boards, members


def _load_turnover(codes=None, start=None):
    """从 market_data.db 读换手率：{secid: {date: turnover}}。失败返回 {}。"""
    if not os.path.exists(MARKET_DB):
        return {}
    try:
        import sqlite3
        con = sqlite3.connect(MARKET_DB)
        q = "SELECT secid, date, turnover FROM kline WHERE turnover > 0"
        args = []
        if start:
            q += " AND date >= ?"
            args.append(str(start))
        out = {}
        if codes is None:
            for secid, date, tv in con.execute(q, args):
                out.setdefault(secid, {})[str(date)] = float(tv)
        else:
            codes = list(codes)
            if not codes:
                con.close()
                return {}
            # 分块查询，避免 SQLite 变量个数上限（>999 票时会失败）
            for k in range(0, len(codes), 500):
                part = codes[k:k + 500]
                qq = q + " AND secid IN (%s)" % ",".join("?" for _ in part)
                for secid, date, tv in con.execute(qq, args + part):
                    out.setdefault(secid, {})[str(date)] = float(tv)
        con.close()
        return out
    except Exception:
        return {}


def _index_states(store, start=None):
    """逐交易日四大指数 UP 数（close>MA20 且 MA20>5日前MA20）：{date: up_count}。"""
    series = {}
    dates = set()
    for ic in INDEX_CODES:
        snaps = [s for s in ((store.get(ic) or {}).get("snaps") or [])
                 if _f(s, "close") > 0]
        cl = [_f(s, "close") for s in snaps]
        dt = [str(s.get("date") or "") for s in snaps]
        ma20 = [0.0] * len(cl)
        s = 0.0
        for k in range(len(cl)):
            s += cl[k]
            if k >= 20:
                s -= cl[k - 20]
            if k >= 19:
                ma20[k] = s / 20.0
        up = {}
        for k in range(24, len(cl)):
            if start and dt[k] < start:
                continue
            up[dt[k]] = 1 if (cl[k] > ma20[k] and ma20[k] > ma20[k - 5]) else 0
        series[ic] = up
        dates.update(up.keys())
    out = {}
    for d in dates:
        vals = [series[ic].get(d, 0) for ic in INDEX_CODES if d in series[ic]]
        out[d] = sum(vals) if vals else 2
    return out


def build_context(store, asof=None, start=None, with_turnover=True, codes=None):
    """构建 eval_code 需要的上下文。"""
    code_boards, members = _load_boards()
    limit_by_date = {}
    for code, ent in (store or {}).items():
        if str(code).startswith(("sh000", "sz399")) or _is_etf(code):
            continue
        snaps = (ent or {}).get("snaps") or []
        name = (ent or {}).get("name") or ""
        thr = _thr(code, name)
        if thr is None:
            continue
        prev_c = 0.0
        prev_d = ""
        for s in snaps:
            d = str(s.get("date") or "")
            if asof is not None and d > str(asof):
                break
            if start and d < start:
                prev_c = _f(s, "close")
                prev_d = d
                continue
            c = _f(s, "close")
            if c > 0 and prev_c > 0 and (c / prev_c - 1.0) * 100.0 >= thr:
                limit_by_date.setdefault(d, set()).add(code)
            prev_c = c
            prev_d = d
    ctx = {
        "code_boards": code_boards,
        "board_members": members,
        "limit_by_date": limit_by_date,
        "index_up": _index_states(store, start=start),
    }
    if with_turnover:
        ctx["turnover"] = _load_turnover(codes=codes, start=start)
    return ctx


def _sector_peers(code, date, ctx):
    """同板块在 date 涨停的其它成员数（板块联动）。"""
    if not ctx:
        return 0
    boards = (ctx.get("code_boards") or {}).get(code) or []
    if not boards:
        return 0
    lu = (ctx.get("limit_by_date") or {}).get(str(date)) or set()
    if not lu:
        return 0
    members = ctx.get("board_members") or {}
    peers = set()
    for b in boards:
        peers.update((members.get(b) or set()) & lu)
    peers.discard(code)
    return len(peers)


# ── 单票评估 ─────────────────────────────────────────────────────────────
def eval_code(code, name, snaps, asof=None, i=None, ctx=None):
    """单票评估；返回候选 dict 或 None（硬条件不满足）。"""
    if _is_etf(code):
        return None
    rows = [s for s in (snaps or []) if _f(s, "close") > 0 and
            (asof is None or str(s.get("date") or "") <= str(asof))]
    n = len(rows)
    if n < MIN_BARS:
        return None
    if i is None:
        i = n - 1
    if i >= n or i < MIN_BARS - 1:
        return None
    cl = [_f(s, "close") for s in rows]
    op = [_f(s, "open") or _f(s, "close") for s in rows]
    hi = [_f(s, "high") or _f(s, "close") for s in rows]
    lo = [_f(s, "low") or _f(s, "close") for s in rows]
    vol = [_f(s, "volume") for s in rows]
    dt = [str(s.get("date") or "") for s in rows]
    thr = _thr(code, name)
    if thr is None:
        return None

    # 近 10 日最后一次涨停
    lu = None
    for j in range(max(1, i - LU_WIN + 1), i + 1):
        if cl[j - 1] > 0 and (cl[j] / cl[j - 1] - 1.0) * 100.0 >= thr:
            lu = j
    if lu is None:
        return None

    ma5 = sum(cl[i - 4:i + 1]) / 5.0
    ma10 = sum(cl[i - 9:i + 1]) / 10.0
    ma20 = sum(cl[i - 19:i + 1]) / 20.0
    ma20p = sum(cl[i - 24:i - 4]) / 20.0
    if not (ma5 > ma10 > ma20 and ma20 >= ma20p):
        return None
    px = cl[i]
    if px < ma10 * 0.99 or lo[i] < ma10 * 0.99:
        return None

    # 历史 MA5/MA10/MA20（供形态判定用）
    def _ma(arr, end, w):
        s = 0.0
        c0 = 0
        for k in range(max(0, end - w + 1), end + 1):
            s += arr[k]
            c0 += 1
        return s / c0 if c0 else 0.0

    post_hi = max(hi[lu:i + 1]) if hi[lu:i + 1] else hi[i]
    pullback_pct = (px / post_hi - 1.0) * 100.0 if post_hi > 0 else 0.0
    v5 = sum(vol[max(0, i - 4):i + 1]) / max(1, len(vol[max(0, i - 4):i + 1]))
    v10 = sum(vol[max(0, i - 9):i + 1]) / max(1, len(vol[max(0, i - 9):i + 1]))
    v20 = sum(vol[max(0, i - 19):i + 1]) / max(1, len(vol[max(0, i - 19):i + 1]))
    shrink = bool(v10 > 0 and v5 < v10 * 0.95)
    pullback_ok = bool(-15.0 <= pullback_pct <= -2.0 and shrink and i > lu)

    # 涨停日 / 封板质量（a）
    prev_c = cl[lu - 1] if lu >= 1 else 0.0
    limit_px = prev_c * (1.0 + thr / 100.0) if prev_c > 0 else 0.0
    lu_upper_shadow = (hi[lu] - cl[lu]) / cl[lu] if cl[lu] > 0 else 0.0
    limit_close_ok = bool(limit_px > 0 and cl[lu] >= limit_px * 0.995)
    not_broken_board = bool(limit_close_ok and lu_upper_shadow <= 0.015)
    hold_next = True
    if lu + 1 <= i and prev_c > 0:
        body_mid = prev_c + 0.5 * (cl[lu] - prev_c)
        hold_next = bool(cl[lu + 1] >= body_mid)
    a_no_broken = bool(not_broken_board and hold_next)
    lu_vol_ratio = (vol[lu] / _mean(vol[max(0, lu - 5):lu])) if _mean(vol[max(0, lu - 5):lu]) > 0 else 0.0
    turnover_map = ((ctx or {}).get("turnover") or {}).get(code) or {}
    lu_turnover = float(turnover_map.get(dt[lu]) or _f(rows[lu], "turnover") or 0.0)
    today_turnover = float(turnover_map.get(dt[i]) or _f(rows[i], "turnover") or 0.0)

    # 放量下跌日 & 放量V反
    vol_down = [False] * (i + 1)
    for k in range(1, i + 1):
        prev5 = _mean(vol[max(0, k - 5):k])
        chg_k = (cl[k] / cl[k - 1] - 1.0) * 100.0 if cl[k - 1] > 0 else 0.0
        amp_k = ((hi[k] - lo[k]) / cl[k - 1] * 100.0) if cl[k - 1] > 0 else 0.0
        big_bear = (chg_k <= -3.0) or (cl[k] < op[k] and amp_k >= 5.0)
        vol_down[k] = bool(big_bear and prev5 > 0 and vol[k] >= prev5 * 1.5)
    vol_v_rebound = False
    for k in range(max(1, i - 4), i):
        if not vol_down[k]:
            continue
        # k 放量下杀，k+1..i 收回阴线收盘上方、低点不破阴线低点
        if min(lo[k + 1:i + 1]) < lo[k] * 0.99:
            continue
        if cl[i] >= cl[k] and (cl[i] >= ma5 or cl[i] >= (op[k] + cl[k]) / 2.0):
            if k + 1 >= n or vol[k + 1] >= vol[k] * 0.6:
                vol_v_rebound = True
                break
    vol_pullback_ok = bool(
        -15.0 <= pullback_pct <= -2.0 and i > lu and not shrink and v10 > 0 and
        v5 >= v10 * 0.95 and (cl[i] > op[i] or cl[i] > cl[i - 1]) and
        vol[i] >= v10 * 0.9)

    # b 长阴线放量洗盘
    b_vol_wash = False
    lu_low = min(lo[max(0, lu - 1):min(n, lu + 2)])
    for k in range(max(lu, i - 6), i + 1):
        if k < 1:
            continue
        prev5 = _mean(vol[max(0, k - 5):k])
        chg_k = (cl[k] / cl[k - 1] - 1.0) * 100.0 if cl[k - 1] > 0 else 0.0
        amp_k = ((hi[k] - lo[k]) / cl[k - 1] * 100.0) if cl[k - 1] > 0 else 0.0
        long_bear = (chg_k <= -5.0) or (cl[k] < op[k] and amp_k >= 7.0)
        if not long_bear or prev5 <= 0 or vol[k] < prev5 * 1.5:
            continue
        ma20_k = _ma(cl, k, 20)
        if cl[k] >= ma20_k * 0.98 or lo[k] >= lu_low * 0.99:
            b_vol_wash = True
            break

    # c 连续阳线或大振幅阴阳交叉
    yang = [cl[k] > op[k] and cl[k] >= cl[k - 1] for k in range(max(1, i - 4), i + 1)]
    consec_yang = False
    run = 0
    for k in range(max(1, i - 4), i + 1):
        if cl[k] > op[k] and cl[k] > cl[k - 1]:
            run += 1
        else:
            run = 0
    if run >= 3:
        consec_yang = True
    amps = [((hi[k] - lo[k]) / cl[k - 1] * 100.0) if cl[k - 1] > 0 else 0.0
            for k in range(max(1, i - 4), i + 1)]
    yangs = [1 if cl[k] >= op[k] else 0 for k in range(max(1, i - 4), i + 1)]
    big_amp_cross = bool(
        amps and _mean(amps) >= 5.0 and (0 in yangs and 1 in yangs) and
        (min(lo[max(0, i - 2):i + 1]) >= min(lo[max(0, i - 5):max(1, i - 2)]) * 0.99) and
        cl[i] >= ma5 * 0.99)
    c_strong_rhythm = bool(consec_yang or big_amp_cross)

    # d 长阴后大红阳且阳线低点高于阴线最低
    d_reversal_yang = False
    for k in range(max(1, i - 5), i):
        chg_k = (cl[k] / cl[k - 1] - 1.0) * 100.0 if cl[k - 1] > 0 else 0.0
        body_k = (op[k] - cl[k]) / cl[k - 1] * 100.0 if cl[k - 1] > 0 else 0.0
        long_yin = (chg_k <= -3.0) or (cl[k] < op[k] and body_k >= 4.0)
        if not long_yin or k + 1 > i:
            continue
        chg_n = (cl[k + 1] / cl[k] - 1.0) * 100.0 if cl[k] > 0 else 0.0
        body_n = (cl[k + 1] - op[k + 1]) / cl[k] * 100.0 if cl[k] > 0 else 0.0
        big_yang = (chg_n >= 3.0) or (cl[k + 1] > op[k + 1] and body_n >= 4.0)
        if big_yang and lo[k + 1] > lo[k] and cl[k + 1] >= _ma(cl, k + 1, 5) * 0.99:
            d_reversal_yang = True
            break

    # 量价背离 / 放量滞涨 / 破位放量 / pos60 / 次新
    hi60 = max(hi[max(0, i - 59):i + 1])
    lo60 = min(lo[max(0, i - 59):i + 1])
    pos60 = ((px - lo60) / (hi60 - lo60)) if hi60 > lo60 else 0.5
    vol_price_diverge = bool(pos60 >= 0.85 and v20 > 0 and v5 < v20 * 0.7)
    vol_ratio_today = (vol[i] / _mean(vol[max(0, i - 5):i])) if _mean(vol[max(0, i - 5):i]) > 0 else 0.0
    chg_today = (cl[i] / cl[i - 1] - 1.0) * 100.0 if cl[i - 1] > 0 else 0.0
    upper_shadow = (hi[i] - max(cl[i], op[i])) / cl[i - 1] * 100.0 if cl[i - 1] > 0 else 0.0
    vol_climax_stall = bool(
        (vol_ratio_today >= 1.8 and abs(chg_today) <= 1.0) or
        (vol_ratio_today >= 1.5 and chg_today < 2.0 and upper_shadow >= 2.0))
    break_vol_down = bool(chg_today <= -3.0 and vol_ratio_today >= 1.5 and px < ma10 * 0.99)
    bars_total = ((ctx or {}).get("bars_total") or {}).get(code) or n
    is_new = bool(bars_total < 120)

    peers = _sector_peers(code, dt[lu], ctx)
    sector_link = bool(peers >= 2)
    market_up = int(((ctx or {}).get("index_up") or {}).get(dt[i], 2))
    market_label = "强势" if market_up >= 3 else ("弱势" if market_up <= 1 else "中性")

    # 打分（2026-12-21 按 3 年回测证据校准：d_reversal/大盘强势/换手5-15 为正，
    # 放量滞涨/放量V反/放量回踩/长阴洗盘/连阳 在 2023-2026 全样本为负 → 降权或扣分）
    score = 50.0
    if i == lu:
        score += 15
    elif i == lu + 1:
        score += 8
    if pullback_ok:
        score += 0
    if vol_v_rebound:
        score -= 3
    if vol_pullback_ok:
        score -= 3
    if b_vol_wash:
        score -= 4
    if c_strong_rhythm:
        score -= 3
    if d_reversal_yang:
        score += 10
    if peers >= 2:
        score += 2
    if 5.0 <= lu_turnover <= 15.0:
        score += 6
    elif lu_turnover > 20.0:
        score -= 8
    if lu_vol_ratio > 5.0:
        score -= 6
    if market_up >= 3:
        score += 8
    elif market_up <= 1:
        score -= 8
    if vol_climax_stall:
        score -= 12
    if break_vol_down:
        score -= 12
    if pos60 >= 0.9:
        score += 3
    if is_new:
        score -= 5
    score = round(max(0.0, min(100.0, score)), 1)

    if pullback_ok:
        kind = "回踩缩量不破MA10"
    elif vol_v_rebound:
        kind = "放量V反"
    elif vol_pullback_ok:
        kind = "放量回踩企稳"
    elif i <= lu:
        kind = "涨停强趋势(不追高)"
    else:
        kind = "涨停后整理"
    buy_signal = bool(pullback_ok or vol_v_rebound or vol_pullback_ok)

    return {
        "code": code, "name": name or code, "asof": dt[i],
        "close": round(px, 3), "limit_date": dt[lu],
        "limit_gain": round((cl[lu] / cl[lu - 1] - 1.0) * 100.0, 2) if cl[lu - 1] > 0 else 0.0,
        "ma5": round(ma5, 3), "ma10": round(ma10, 3), "ma20": round(ma20, 3),
        "pullback_pct": round(pullback_pct, 2), "vol5_10": round(v5 / v10, 2) if v10 > 0 else 0.0,
        "shrink": shrink, "pullback_ok": pullback_ok, "vol_pullback_ok": vol_pullback_ok,
        "vol_v_rebound": vol_v_rebound, "buy_signal": buy_signal,
        "buy_type": kind, "score": score,
        "lu_low": round(lu_low, 3), "lu_vol_ratio": round(lu_vol_ratio, 2),
        "lu_turnover": round(lu_turnover, 2), "today_turnover": round(today_turnover, 2),
        "pos60": round(pos60, 3), "vol_ratio_today": round(vol_ratio_today, 2),
        "sector_peers_lu": peers, "market_up": market_up, "market_label": market_label,
        "factors": {
            "a_no_broken": a_no_broken, "b_vol_wash": b_vol_wash,
            "c_strong_rhythm": c_strong_rhythm, "d_reversal_yang": d_reversal_yang,
            "sector_link": sector_link, "vol_v_rebound": vol_v_rebound,
            "vol_pullback_ok": vol_pullback_ok, "pullback_ok": pullback_ok,
            "vol_price_diverge": vol_price_diverge,
            "vol_climax_stall": vol_climax_stall, "break_vol_down": break_vol_down,
            "is_new": is_new,
        },
        "reason": "%s 涨停(%s)+趋势向上(MA5>MA10>MA20 且MA20上行)+守MA10 %.2f%s｜评分%.0f"
                  % (kind, dt[lu], ma10,
                     "，回撤%.1f%%量比5/10=%.2f" % (pullback_pct, v5 / v10 if v10 > 0 else 0),
                     score),
    }


def scan(store, asof=None, ctx=None):
    if ctx is None:
        ctx = build_context(store, asof=asof, codes=store.keys())
    out = []
    for code, ent in (store or {}).items():
        try:
            r = eval_code(code, (ent or {}).get("name") or code,
                          (ent or {}).get("snaps") or [], asof=asof, ctx=ctx)
        except Exception:
            r = None
        if r:
            out.append(r)
    out.sort(key=lambda x: (not x.get("buy_signal"), not x.get("pullback_ok"),
                            -float(x.get("score") or 0), x.get("asof") or "", x["code"]))
    return out


def merge_items(items, rows, asof=None, max_add=None, min_score=None):
    """把候选池里达标行并入短线 items（usecase_screen / quad_refresh / publish 共用）。

    开关 LIMIT_TREND_GATE=on(默认)/report/off；门槛 LIMIT_TREND_MIN_SCORE(默认 75)；
    最多并入 LIMIT_TREND_MAX_ADD(默认 5) 只；已存在的同代码不重复添加。
    返回 (items, added_codes)。
    """
    mode = str(os.environ.get("LIMIT_TREND_GATE", "on")).strip().lower()
    if mode in ("0", "off", "false", "no"):
        return items, []
    if min_score is None:
        try:
            min_score = float(os.environ.get("LIMIT_TREND_MIN_SCORE", "70"))
        except Exception:
            min_score = 70.0
    if max_add is None:
        try:
            max_add = int(os.environ.get("LIMIT_TREND_MAX_ADD", "5"))
        except Exception:
            max_add = 5
    if mode == "report":
        return items, []
    have = {str(it.get("code") or "") for it in items}
    added = []
    for r in rows or []:
        # 买点（回踩缩量/放量V反/放量回踩企稳）无条件纳入；非买点需评分达标
        if not r.get("buy_signal") and float(r.get("score") or 0) < min_score:
            continue
        code = str(r.get("code") or "")
        if not code or code in have:
            continue
        items.append({
            "code": code, "name": r.get("name") or code,
            "score": float(r.get("score") or 0),
            "reason": "涨停强趋势 %s 涨停日%s 分%.0f%s" % (
                r.get("buy_type") or "", r.get("limit_date") or "",
                float(r.get("score") or 0),
                "（买点）" if r.get("buy_signal") else ""),
            "extra": {
                "wbo_scheme": "LT", "wbo_flag": "涨停强趋势",
                "main_flag": "涨停强趋势", "main_scheme": "LT",
                "src": "limit_trend_pool",
                "ltp_buy_type": r.get("buy_type"),
                "ltp_score": r.get("score"),
                "ltp_buy_signal": bool(r.get("buy_signal")),
                "ltp_factors": r.get("factors") or {},
            },
            "limit_up": False,
        })
        have.add(code)
        added.append(code)
        if len(added) >= max_add:
            break
    return items, added


def save(rows, asof=None):
    doc = {"asof": asof or (rows[0]["asof"] if rows else ""), "n": len(rows),
           "rule": "近5~10交易日有涨停 + MA5>MA10>MA20 且 MA20 上行 + 守MA10；"
                   "买点=回踩缩量/放量V反/放量回踩企稳；趋势龙头 a~d + 封板/换手/板块/量价背离/情绪打分",
           "buy_signals": sum(1 for r in rows if r.get("buy_signal")),
           "rows": rows}
    for p in (OUT, APK_ASSET):
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with io.open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=1)
            os.replace(tmp, p)
        except Exception:
            pass
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    from kline.kline_store import load_store
    store = load_store()
    try:
        from ingest import dynamic_kline as DK
        for sc, se in (DK.load_short_store() or {}).items():
            store.setdefault(sc, se)
    except Exception:
        pass
    rows = scan(store, asof=a.asof)
    doc = save(rows, a.asof)
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
    else:
        print("涨停强趋势候选 %d 只（其中买点 %d 只，asof %s）"
              % (len(rows), doc.get("buy_signals"), doc.get("asof")))
        for r in rows[:40]:
            print("  %-8s %-6s %-8s 分%5.1f 收%.2f 回撤%6.1f%% 量比%.2f %-12s %s"
                  % (r["code"], r["name"], r["limit_date"], r["score"], r["close"],
                     r["pullback_pct"], r["vol5_10"], r["buy_type"],
                     "".join(k[0] for k, v in (r.get("factors") or {}).items()
                             if k in ("a_no_broken", "b_vol_wash", "c_strong_rhythm",
                                      "d_reversal_yang") and v)))
        print("落盘 %s ｜ %s" % (OUT, APK_ASSET))


if __name__ == "__main__":
    main()
