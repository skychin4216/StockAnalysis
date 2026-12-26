# -*- coding: utf-8 -*-
"""三类买点单一事实源（2026-12-26）：恐慌性买点 / 左侧共振买点 / 右侧确认买点。

口径（全部只用信号日及之前数据，无未来函数）：
  · 四大指数 = 上证 sh000001 / 深证成指 sz399001 / 创业板 sz399006 / 科创50 sh000688；
    某个指数上市不足 10 根 K 线时视为「尚未可用」，只对可用指数判定（至少 2 个）。
  · 恐慌性买点 panic：
      跌停家数 A = 今日跌停家数进入近 60 交易日 TOP3，且 >= 前 20 交易日均值 × 2（成倍增大）；
      调整幅度 B = 今日全池等权平均跌幅进入近 60 交易日 TOP3（跌得最深），
                   且跌幅 >= 前 20 交易日平均跌幅（仅负值日）× 2（成倍增大）；
      A 与 B 同时满足 → 恐慌性买点（跌停板按板块：主板 -9.8%、双创 -19.6%、ST -4.9%）。
  · 左侧共振买点 left：
      每个可用指数最近 3 日最低价不创新低（low 逐日抬高：low[t-2] <= low[t-1] <= low[t]），
      且当日止跌信号 = 收阳（close > open）且最低价 >= 前一日最低价；全部可用指数同时满足。
  · 右侧确认买点 right：
      近 5 个交易日内（含当日）出现过左侧买点，且今日上证指数「中阳线」
      （涨幅 >= 1.0% 且 close > open）并「放量」：上证成交量 >= 前5日均量×1.0，
      且可用指数中多数（4个中至少3个 / 3个中至少2个 / 2个全部）量比 >= 1.2。
  · 右侧入场确认 right_confirm（2026-12-27 新增，中阳线之后的交易日入场）：
      前一日任一指数出现中阳线（近5日内有左侧买点），当日满足以下形态之一：
      A 缩量小阴冲高回落：阴线实体 <= 0.8%、量 <= 中阳量×0.85、high > 中阳收盘；
      B 放量低开探底回升（暴力洗盘）：平开/低开、无冲高、盘中下探后拉回、量 >= 中阳量。

回测结论（2008-2026，详见 data/stats_archive/three_buy_points_2008.json / 手册 §256）：
  · 恐慌买点：上证 D+1 胜率约 6 成、D+5 均值 +1~2%、盈亏比 1.2~2.1（跌得越极端越偏后段反弹）；
  · 左侧共振：pool D+3/D+5 胜率 66~68%、均值 +0.8/+1.1%，明显强于「四指数≥3 UP」旧闸；
  · 右侧确认：上证 D+1 胜率 ~6 成 / pool D+1 胜率 ~7 成、D+5 均值 +1~2%、盈亏比 1.4~1.9，
    是三类里胜率与盈亏比综合最好的一类（适合作为选股/抄底前置闸的主信号）。
"""
from __future__ import annotations

import bisect
import math
import os
import statistics
import sys
from datetime import datetime

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

INDEX_CODES = ("sh000001", "sz399001", "sz399006", "sh000688")
INDEX_LABELS = {
    "sh000001": "上证", "sz399001": "深证成指", "sz399006": "创业板", "sh000688": "科创50",
}
INDEX_MIN_BARS = 25

PANIC_WIN = 60
PANIC_BASE = 20
PANIC_TOP_K = 3
PANIC_MULT = 2.0
PANIC_MIN_DROP = 1.0          # 今日全池等权跌幅至少 >=1.0%（过滤无意义的微小 B）
PANIC_LOOKBACK = PANIC_WIN + PANIC_BASE + 5

LEFT_LOW_DAYS = 3
RIGHT_WINDOW = 5
MID_YANG_PCT = 1.0            # 上证中阳阈值（%）
VOL_RATIO_MIN = 1.2           # 上证放量阈值（相对前 5 日均量）
VOL_BASE_DAYS = 5
# 2026-12-27 中阳后次日入场确认（A 缩量小阴冲高回落 / B 放量低开探底回升暴力洗盘）
RIGHT_CONFIRM_A_ENTITY_MAX = 0.8     # 阴线实体 ≤ 中阳收盘的 0.8%
RIGHT_CONFIRM_A_VOL_MAX = 0.85       # 量 ≤ 中阳线量 × 0.85
RIGHT_CONFIRM_B_OPEN_MAX = 1.003     # 平开或低开（≤ 中阳收盘 × 1.003）
RIGHT_CONFIRM_B_HIGH_MAX = 1.015     # 没有冲高（high ≤ 中阳收盘 × 1.015）
RIGHT_CONFIRM_B_LOW_MAX = 0.990      # 盘中下探（low < 开盘 × 0.990）
RIGHT_CONFIRM_B_REBOUND_MIN = 1.003  # 探底回升（close > low × 1.003）
RIGHT_CONFIRM_B_VOL_MIN = 1.0        # 放量（量 ≥ 中阳线量 × 1.0）

LAST_LABELS = ("右侧确认买点", "左侧共振买点", "恐慌性买点")
EVAL_CACHE = {"key": None, "state": None}


def read_store():
    from kline import kline_store as KS
    return KS.load_store()


def snaps_of(store, code):
    item = (store or {}).get(code)
    if not item:
        return []
    if isinstance(item, dict):
        snaps = item.get("snaps")
    else:
        snaps = item
    return snaps or []


def is_stock(code):
    """A 股个股（剔除指数/ETF/B 股/北交）。"""
    c = str(code or "")
    if c.startswith("sh"):
        return c.startswith(("sh60", "sh688"))
    if c.startswith("sz"):
        return c.startswith(("sz00", "sz30"))
    return False


def limit_down_threshold(name, code):
    """跌停阈值（%）：ST 4.9 / 双创 19.6 / 主板 9.8（按 98% 折让兼容四舍五入）。"""
    if "ST" in str(name or "").upper():
        return 4.9
    if str(code).startswith(("sz30", "sh688")):
        return 19.6
    return 9.8


def market_daily_stats(store, date_lo=None, date_hi=None):
    """逐日全池统计：{date: {n, avg(等权平均涨跌%), ld(跌停家数), up_ratio}}。"""
    buckets = {}
    for code, item in (store or {}).items():
        if not is_stock(code):
            continue
        snaps = snaps_of(store, code)
        if len(snaps) < 2:
            continue
        name = item.get("name", "") if isinstance(item, dict) else ""
        thr = limit_down_threshold(name, code)
        dates = [str(s.get("date") or "")[:10] for s in snaps]
        i0 = 1
        i1 = len(snaps)
        if date_lo:
            pos = bisect.bisect_left(dates, date_lo)
            i0 = max(1, pos)
        if date_hi:
            pos = bisect.bisect_right(dates, date_hi)
            i1 = min(len(snaps), pos)
        for i in range(i0, i1):
            day = dates[i]
            if date_lo and day < date_lo:
                continue
            try:
                prev = float(snaps[i - 1].get("close") or 0)
                cur = float(snaps[i].get("close") or 0)
            except (TypeError, ValueError):
                continue
            if prev <= 0 or cur <= 0:
                continue
            chg = (cur / prev - 1.0) * 100.0
            if abs(chg) > 25.0:
                continue
            rec = buckets.get(day)
            if rec is None:
                rec = {"n": 0, "sum": 0.0, "ld": 0, "up": 0}
                buckets[day] = rec
            rec["n"] += 1
            rec["sum"] += chg
            if chg > 0:
                rec["up"] += 1
            if chg <= -thr:
                rec["ld"] += 1
    out = {}
    for day, rec in buckets.items():
        n = rec["n"]
        if n <= 0:
            continue
        out[day] = {"n": n, "avg": rec["sum"] / n, "ld": rec["ld"],
                    "up_ratio": rec["up"] * 100.0 / n}
    return out


def index_features(store, asof=None, max_bars=None):
    """每个指数的逐日特征：{code: {date: {...}}}，只含 asof 及之前。"""
    out = {}
    for code in INDEX_CODES:
        snaps = snaps_of(store, code)
        snaps = [s for s in snaps if s.get("date") and (not asof or str(s.get("date"))[:10] <= asof)]
        if max_bars:
            snaps = snaps[-max_bars:]
        dates = [str(s.get("date"))[:10] for s in snaps]
        cmap = {}
        for i, s in enumerate(snaps):
            try:
                o = float(s.get("open") or 0)
                h = float(s.get("high") or 0)
                l = float(s.get("low") or 0)
                c = float(s.get("close") or 0)
                v = float(s.get("volume") or 0)
            except (TypeError, ValueError):
                continue
            if c <= 0 or l <= 0 or l > h:
                continue
            prev_close = float(snaps[i - 1].get("close") or 0) if i > 0 else 0.0
            prev_low = float(snaps[i - 1].get("low") or 0) if i > 0 else 0.0
            chg = (c / prev_close - 1.0) * 100.0 if prev_close > 0 else 0.0
            vr5 = None
            if i >= VOL_BASE_DAYS:
                vols = [float(snaps[k].get("volume") or 0) for k in range(i - VOL_BASE_DAYS, i)]
                base = sum(vols) / len(vols) if vols else 0.0
                if base > 0:
                    vr5 = v / base
            low_asc3 = False
            if i >= 2:
                lows = [float(snaps[k].get("low") or 0) for k in range(i - 2, i + 1)]
                low_asc3 = lows[0] <= lows[1] <= lows[2]
            stop_fall = bool(c > o and prev_low > 0 and l >= prev_low)
            cmap[dates[i]] = {
                "i": i, "date": dates[i], "open": o, "high": h, "low": l, "close": c,
                "vol": v, "chg": chg, "vr5": vr5, "low_asc3": low_asc3,
                "stop_fall": stop_fall, "mid_yang": bool(chg >= MID_YANG_PCT and c > o),
                "nth": i + 1,
            }
        out[code] = {"dates": dates, "map": cmap}
    return out


def index_calendar(store, asof=None, max_bars=None):
    snaps = snaps_of(store, "sh000001")
    dates = [str(s.get("date"))[:10] for s in snaps if s.get("date")]
    if asof:
        dates = [d for d in dates if d <= asof]
    if max_bars:
        dates = dates[-max_bars:]
    return dates


def left_detail_at(features, day):
    detail = {}
    avail = 0
    ok_all = True
    for code in INDEX_CODES:
        row = ((features.get(code) or {}).get("map") or {}).get(day)
        if not row or row.get("nth", 0) < INDEX_MIN_BARS:
            continue
        avail += 1
        one = bool(row.get("low_asc3") and row.get("stop_fall"))
        detail[INDEX_LABELS[code]] = {
            "no_new_low3": bool(row.get("low_asc3")),
            "stop_fall": bool(row.get("stop_fall")),
            "ok": one,
        }
        if not one:
            ok_all = False
    ok = avail >= 2 and ok_all
    return ok, avail, detail


def left_map(features, dates):
    out = {}
    for day in dates:
        ok, avail, detail = left_detail_at(features, day)
        out[day] = {"ok": ok, "avail": avail, "detail": detail}
    return out


def right_detail_at(features, day, lefts, calendar, window=RIGHT_WINDOW):
    try:
        pos = calendar.index(day)
    except ValueError:
        return {"ok": False, "reason": "非交易日"}
    recent = calendar[max(0, pos - window + 1):pos + 1]
    left_days = [d for d in recent if (lefts.get(d) or {}).get("ok")]
    row = ((features.get("sh000001") or {}).get("map") or {}).get(day) or {}
    mid = bool(row.get("mid_yang"))
    vr = row.get("vr5")
    avail = []
    for code in INDEX_CODES:
        r = ((features.get(code) or {}).get("map") or {}).get(day)
        if r and r.get("nth", 0) >= INDEX_MIN_BARS:
            avail.append(code)
    need = max(2, len(avail) - 1)
    vol_cnt = 0
    for code in avail:
        r = ((features.get(code) or {}).get("map") or {}).get(day) or {}
        rv = r.get("vr5")
        if rv is not None and rv >= VOL_RATIO_MIN:
            vol_cnt += 1
    vol_ok = bool(vr is not None and vr >= 1.0 and vol_cnt >= need)
    ok = bool(left_days and mid and vol_ok)
    return {
        "ok": ok, "left_within": bool(left_days), "left_days": left_days,
        "mid_yang": mid, "chg": round(float(row.get("chg") or 0.0), 2),
        "vol_ratio": round(float(vr), 2) if vr is not None else None,
        "vol_count": vol_cnt, "vol_need": need, "vol_ok": vol_ok,
    }


def right_map(features, lefts, calendar, window=RIGHT_WINDOW):
    return {day: right_detail_at(features, day, lefts, calendar, window) for day in calendar}


def right_confirm_detail_at(features, day, lefts, calendar, window=RIGHT_WINDOW):
    """中阳线后次日入场确认：A 缩量小阴冲高回落 / B 放量低开探底回升暴力洗盘。

    只用 day 及之前数据；中阳线取前一交易日，且中阳前 window 日内出现过左侧买点。
    四大指数任一满足即成立（上证或对应大盘均可）。
    """
    try:
        pos = calendar.index(day)
    except ValueError:
        return {"ok": False, "reason": "非交易日"}
    if pos < 1:
        return {"ok": False, "reason": "无前一日"}
    d0 = calendar[pos - 1]
    left_days = [d for d in calendar[max(0, pos - window):pos] if (lefts.get(d) or {}).get("ok")]
    hits, detail = [], {}
    for code in INDEX_CODES:
        mp = (features.get(code) or {}).get("map") or {}
        y, c = mp.get(d0), mp.get(day)
        if not y or not c or not y.get("mid_yang"):
            continue
        yv, cv = float(y.get("vol") or 0), float(c.get("vol") or 0)
        if yv <= 0 or cv <= 0 or y.get("close", 0) <= 0:
            continue
        entity = (c["open"] - c["close"]) / y["close"] * 100.0 if c["close"] < c["open"] else 0.0
        a_ok = bool(c["close"] < c["open"] and entity <= RIGHT_CONFIRM_A_ENTITY_MAX
                    and cv <= yv * RIGHT_CONFIRM_A_VOL_MAX and c["high"] > y["close"])
        b_ok = bool(c["close"] < c["open"] and c["open"] <= y["close"] * RIGHT_CONFIRM_B_OPEN_MAX
                    and c["high"] <= y["close"] * RIGHT_CONFIRM_B_HIGH_MAX
                    and c["low"] < c["open"] * RIGHT_CONFIRM_B_LOW_MAX
                    and c["close"] > c["low"] * RIGHT_CONFIRM_B_REBOUND_MIN
                    and cv >= yv * RIGHT_CONFIRM_B_VOL_MIN)
        if not (a_ok or b_ok):
            continue
        kind = "A缩量冲高回落" if a_ok else "B放量探底回升"
        hits.append(kind)
        detail[INDEX_LABELS[code]] = {"kind": kind, "entity_pct": round(entity, 2),
                                      "vol_ratio_yang": round(cv / yv, 2)}
    return {"ok": bool(hits and left_days), "kinds": sorted(set(hits)),
            "left_days": left_days, "yang_day": d0, "detail": detail}


def right_confirm_map(features, lefts, calendar, window=RIGHT_WINDOW):
    return {day: right_confirm_detail_at(features, day, lefts, calendar, window) for day in calendar}


def panic_series(dates, market):
    """逐日恐慌状态：{date: {ok, a, b, ld, ld_base, avg, avg_base, ...}}。"""
    out = {}
    for i, day in enumerate(dates):
        rec = market.get(day)
        if not rec or i < PANIC_BASE:
            continue
        win_days = dates[max(0, i - PANIC_WIN + 1):i + 1]
        win_ld = []
        win_avg = []
        for d in win_days:
            r = market.get(d)
            if r:
                win_ld.append(r["ld"])
                win_avg.append(r["avg"])
        if len(win_ld) < 10:
            continue
        topk = min(PANIC_TOP_K, len(win_ld))
        ld_thr = sorted(win_ld, reverse=True)[topk - 1]
        avg_thr = sorted(win_avg)[topk - 1]
        base_days = dates[max(0, i - PANIC_BASE):i]
        base_ld_vals = [market[d]["ld"] for d in base_days if d in market]
        base_avg_vals = [market[d]["avg"] for d in base_days if d in market]
        base_ld = statistics.mean(base_ld_vals) if base_ld_vals else 0.0
        negs = [-x for x in base_avg_vals if x < 0]
        base_drop = statistics.mean(negs) if negs else 0.0
        a = bool(rec["ld"] > 0 and rec["ld"] >= ld_thr and rec["ld"] >= PANIC_MULT * base_ld)
        b = bool(rec["avg"] <= -PANIC_MIN_DROP and rec["avg"] <= avg_thr
                 and (base_drop <= 0 or -rec["avg"] >= PANIC_MULT * base_drop))
        out[day] = {
            "ok": bool(a and b), "a": a, "b": b,
            "ld": int(rec["ld"]), "ld_thr": int(ld_thr),
            "ld_base": round(base_ld, 1),
            "avg": round(rec["avg"], 2), "avg_thr": round(avg_thr, 2),
            "avg_base": round(base_drop, 2),
            "n_stock": int(rec["n"]),
        }
    return out


def compute_flags(store, asof=None, recent_bars=0, window_days=0):
    """计算 [asof 或全历史] 的逐日三类买点标记。

    recent_bars=0 → 全历史（用于回测落盘）；recent_bars=N → 只取近 N 根指数日线（估值当日闸门快用）。
    """
    calendar = index_calendar(store, asof=asof, max_bars=(recent_bars or None))
    if not calendar:
        return {"calendar": [], "features": {}, "left": {}, "right": {},
                "right_confirm": {}, "panic": {}, "market": {}}
    date_lo = calendar[0]
    if recent_bars:
        date_lo = calendar[0]
    features = index_features(store, asof=asof, max_bars=(recent_bars or None))
    market = market_daily_stats(store, date_lo=date_lo, date_hi=asof)
    lefts = left_map(features, calendar)
    rights = right_map(features, lefts, calendar)
    confirms = right_confirm_map(features, lefts, calendar)
    panic = panic_series(calendar, market)
    return {"calendar": calendar, "features": features, "left": lefts, "right": rights,
            "right_confirm": confirms, "panic": panic, "market": market}


def state_on(flags, day):
    """把某日的三类标记组装为可展示的状态 dict。"""
    cal = flags.get("calendar") or []
    if day not in cal:
        # 周末/节假日：沿用 <= asof 的最后一个交易日
        prev = [d for d in cal if d <= str(day or "")]
        if not prev:
            return {"ok": False, "date": day, "any_ok": False, "types": [], "primary": "",
                    "label": "无数据", "note": "指数日线数据不足"}
        day = prev[-1]
    panic = (flags.get("panic") or {}).get(day) or {"ok": False, "a": False, "b": False}
    left = (flags.get("left") or {}).get(day) or {"ok": False, "avail": 0, "detail": {}}
    right = (flags.get("right") or {}).get(day) or {"ok": False}
    rc = (flags.get("right_confirm") or {}).get(day) or {"ok": False}
    types = []
    if panic.get("ok"):
        types.append("恐慌性买点")
    if left.get("ok"):
        types.append("左侧共振买点")
    if right.get("ok"):
        types.append("右侧确认买点")
    if rc.get("ok"):
        types.append("右侧入场确认")
    primary = ""
    for name in LAST_LABELS:
        if name in types:
            primary = name
            break
    notes = []
    if rc.get("ok"):
        notes.append("右侧入场: %s中阳后 %s" % (rc.get("yang_day"),
            ", ".join("%s %s(实体%.2f%%/量比%.2f)" % (k, v.get("kind"),
                      v.get("entity_pct") or 0, v.get("vol_ratio_yang") or 0)
                      for k, v in (rc.get("detail") or {}).items())))
    if right.get("ok"):
        notes.append("右侧确认: 上证中阳%.2f%%/量比%.2f/左信号%s" % (
            right.get("chg") or 0, right.get("vol_ratio") or 0,
            ",".join(right.get("left_days") or [])))
    if left.get("ok"):
        notes.append("左侧共振: %d指数3日不新低+收阳止跌" % left.get("avail", 0))
    if panic.get("ok"):
        notes.append("恐慌: 跌停%d(前20均%.1f)/全池均%+.2f%%(前20均跌%.2f)" % (
            panic.get("ld", 0), panic.get("ld_base", 0),
            panic.get("avg", 0), panic.get("avg_base", 0)))
    if not types:
        notes.append("无买点(恐慌A%s/B%s, 左侧%s, 右侧左信号%s)" % (
            "✓" if panic.get("a") else "✗", "✓" if panic.get("b") else "✗",
            "✓" if left.get("ok") else "✗", "✓" if right.get("left_within") else "✗"))
    return {
        "ok": True, "date": day, "any_ok": bool(types), "types": types,
        "primary": primary, "label": "+".join(types) if types else "无买点",
        "note": " | ".join(notes), "panic": panic, "left": left, "right": right,
        "right_confirm": rc,
    }


def evaluate(store=None, asof=None, recent_bars=110, window_days=0):
    """当日（或 asof 当日）三类买点状态。默认只算近 110 根指数日线（快，适合闸门）。"""
    if store is None:
        store = read_store()
    day = str(asof or "")[:10]
    if not day:
        day = datetime.now().strftime("%Y-%m-%d")
    sh_snaps = snaps_of(store, "sh000001")
    tail = ()
    if sh_snaps:
        last = sh_snaps[-1]
        tail = (len(sh_snaps), str(last.get("date")), last.get("close"), last.get("volume"))
    key = (day, recent_bars, len(store or ()), tail)
    if EVAL_CACHE.get("key") == key and EVAL_CACHE.get("state") is not None:
        return EVAL_CACHE["state"]
    flags = compute_flags(store, asof=(day if day else None), recent_bars=recent_bars)
    cal = flags.get("calendar") or []
    if not cal:
        state = {"ok": False, "date": day, "any_ok": False, "types": [], "primary": "",
                 "label": "无数据", "note": "指数日线数据不足"}
    else:
        use_day = day if day in cal else next((d for d in reversed(cal) if d <= day), cal[-1])
        state = state_on(flags, use_day)
    EVAL_CACHE["key"] = key
    EVAL_CACHE["state"] = state
    return state


def gate_ok(store=None, asof=None):
    """闸门接口：任一类买点出现 → (True, state)，否则 (False, state)。数据不足 false。"""
    try:
        st = evaluate(store=store, asof=asof)
        return bool(st.get("any_ok")), st
    except Exception as exc:  # noqa: BLE001
        return False, {"ok": False, "any_ok": False, "types": [], "label": "无数据",
                       "note": "买点判定失败: %s" % str(exc)[:80]}


def current_summary(store=None, asof=None):
    st = evaluate(store=store, asof=asof)
    return st.get("note") or st.get("label") or ""


if __name__ == "__main__":
    st = evaluate()
    print("日期:", st.get("date"), "| 买点:", st.get("label"), "| any:", st.get("any_ok"))
    print("说明:", st.get("note"))
    print("恐慌:", st.get("panic"))
    print("左侧:", st.get("left"))
    print("右侧:", st.get("right"))
