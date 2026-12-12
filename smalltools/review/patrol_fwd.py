# -*- coding: utf-8 -*-
"""D+1~D+5 巡诊公共口径（2026-12-11，exe「竞价龙头巡诊」「股池埋伏巡诊」共用）。

口径（与 APK `ResonanceAmbushKit` / `DownloadResultView` 一致，勿各写一份）：
  · 信号价 = 信号日收盘（竞价龙头优先 auction_price，由 push_bundle._auction_fwd 负责）
  · D+k   = 信号日之后第 k 根日线的高/低/收，相对信号价的百分比
  · 后5最高/最低 = 信号日后 5 根内的最高 high / 最低 low，相对信号价
判定阈值与 APK 相同：最高 ≥5% 达标 / ≥1% 尚可 / 否则未保本。

本模块只读 kline_store，不改任何选股/埋算算法。
"""
from __future__ import print_function

import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_STORE = None


def load_store():
    """进程内单例加载 kline_store（失败返回空 dict，不抛）。

    ⚠ 2026-12-13：保留此接口给确实需要整库的调用方（回测/统计脚本）。
    UI「巡诊」页已改走 `load_store_for_codes()`，不再用它——
    原实现为几只票的首领票解析 400MB 全库（实测 +807MB / 卡 20 秒）。
    """
    global _STORE
    if _STORE is not None:
        return _STORE
    try:
        from kline import kline_store as K
        _STORE = K.load_store() or {}
    except Exception:  # noqa: BLE001
        _STORE = {}
    return _STORE


def load_store_for_codes(codes):
    """按票分片读取巡诊需要的日线（2026-12-13）。

    返回与 `load_store()` 同构的 {secid: {snaps:[...]}}，故 `snaps_of(store, code)`
    无需改动。分片走 `kline.kline_store.load_store_for`（毫秒级 / 几 MB），
    缺票返回空而不是解析全库（与 12-12 内存修复同口径）。
    """
    want, seen = [], set()
    for c in (codes or []):
        fc = full_code(c)
        if fc and fc not in seen:
            seen.add(fc)
            want.append(fc)
    if not want:
        return {}
    try:
        from kline import kline_store as K
        return K.load_store_for(want, bars=350) or {}
    except Exception:  # noqa: BLE001
        return {}


def full_code(code):
    """裸码/带前缀码 → sh/sz/bj 前缀（与 kline_store 键同口径）。"""
    s = str(code or "").strip().lower()
    d = "".join(ch for ch in s if ch.isdigit())
    if len(d) != 6:
        return s
    if d[0] in "659":
        return "sh" + d
    if d[0] == "8":
        return "bj" + d
    return "sz" + d


def snaps_of(store, code):
    c = full_code(code)
    ent = store.get(c) or store.get(str(code or "")) or {}
    if isinstance(ent, dict):
        return ent.get("snaps") or []
    return ent or []


def _d(s):
    return str((s or {}).get("date") or "")[:10]


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def dn_range(snaps, signal_date, n=5, base_price=0.0):
    """信号日之后 n 根日线的高/低/收（相对信号价）。

    返回 {sig_date, base, days:[None|{date,hi%,lo%,close%}]*n, days_n,
          max_hi%, min_lo%, close%}；找不到信号日/价格≤0 返回 None。
    """
    sig = str(signal_date or "")[:10]
    if not sig or not snaps:
        return None
    idx = next((i for i, s in enumerate(snaps) if _d(s) == sig), None)
    if idx is None:
        idx = next((i for i, s in enumerate(snaps) if _d(s) >= sig), None)
    if idx is None:
        return None
    base = _f(base_price) or _f(snaps[idx].get("close"))
    if base <= 0:
        return None
    days = []
    his, los, closes = [], [], []
    for k in range(1, n + 1):
        j = idx + k
        if j >= len(snaps):
            days.append(None)
            continue
        s = snaps[j]
        hi = _f(s.get("high")) or _f(s.get("close"))
        lo = _f(s.get("low")) or _f(s.get("close"))
        cl = _f(s.get("close"))
        day = {
            "date": _d(s),
            "hi%": round((hi / base - 1.0) * 100, 2) if hi > 0 else None,
            "lo%": round((lo / base - 1.0) * 100, 2) if lo > 0 else None,
            "close%": round((cl / base - 1.0) * 100, 2) if cl > 0 else None,
        }
        days.append(day)
        if day["hi%"] is not None:
            his.append(day["hi%"])
        if day["lo%"] is not None:
            los.append(day["lo%"])
        if day["close%"] is not None:
            closes.append(day["close%"])
    return {
        "sig_date": _d(snaps[idx]),
        "base": round(base, 3),
        "days": days,
        "days_n": sum(1 for x in days if x),
        "max_hi%": max(his) if his else None,
        "min_lo%": min(los) if los else None,
        "close%": closes[-1] if closes else None,
    }


def verdict(max_hi):
    if max_hi is None:
        return "观察中"
    if max_hi >= 5:
        return "达标"
    if max_hi >= 1:
        return "尚可"
    return "未保本"


def summarize(dn_list, hi1=1.0, hi3=3.0, hi5=5.0, lo3=-3.0, lo5=-5.0):
    """逐票 D+1~D+5 结果 → 汇总（只统计有后续数据的行）。"""
    rows = [d for d in dn_list if d and d.get("days_n")]
    hi = [d["max_hi%"] for d in rows if d.get("max_hi%") is not None]
    lo = [d["min_lo%"] for d in rows if d.get("min_lo%") is not None]
    cl = [d["close%"] for d in rows if d.get("close%") is not None]
    n = len(hi)
    if not n:
        return {"n": 0}
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None  # noqa: E731
    pct = lambda xs, pred: round(sum(1 for x in xs if pred(x)) * 100.0 / len(xs), 1)  # noqa: E731
    return {
        "n": n,
        "full5": sum(1 for d in rows if (d.get("days_n") or 0) >= 5),
        "high_win%": pct(hi, lambda x: x > 0),
        "ge1%": pct(hi, lambda x: x >= hi1),
        "ge3%": pct(hi, lambda x: x >= hi3),
        "ge5%": pct(hi, lambda x: x >= hi5),
        "high_avg%": avg(hi),
        "lo_le3%": pct(lo, lambda x: x <= lo3) if lo else None,
        "lo_le5%": pct(lo, lambda x: x <= lo5) if lo else None,
        "low_avg%": avg(lo),
        "close_win%": pct(cl, lambda x: x > 0) if cl else None,
        "close_avg%": avg(cl),
    }


def summarize_fwd(items, key="fwd"):
    """竞价龙头（push_bundle._auction_fwd 产物）汇总。"""
    rows = []
    for it in items or []:
        f = it.get(key) or {}
        if not f or not f.get("days"):
            continue
        hi, lo, cl = [], [], []
        for k in range(1, int(f.get("days") or 0) + 1):
            day = f.get("d%d" % k) or {}
            if day.get("hi%") is not None:
                hi.append(day["hi%"])
            if day.get("lo%") is not None:
                lo.append(day["lo%"])
            if day.get("close%") is not None:
                cl.append(day["close%"])
        if not hi:
            continue
        rows.append({
            "max_hi%": max(hi),
            "min_lo%": min(lo) if lo else None,
            "close%": cl[-1] if cl else None,
            "days_n": len(hi),
        })
    out = summarize(rows)
    out["total"] = len(items or [])
    return out


def auction_history(path, by_year=True):
    """竞价龙头历史台账（data/_auction_leaders/leaders_history.jsonl，收盘口径 r1/r3/r5）。

    返回 [{bucket, n, r1_win%, r1_avg%, r3_win%, r3_avg%, r5_win%, r5_avg%}]，
    按年份倒序；末尾追加 bucket='合计'。
    """
    if not os.path.isfile(path):
        return []
    buckets = {}
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if not isinstance(r, dict):
                    continue
                fwd = r.get("fwd") or {}
                vals = {}
                for k in ("r1", "r3", "r5"):
                    v = fwd.get(k)
                    if isinstance(v, (int, float)):
                        vals[k] = float(v)
                if not vals:
                    continue
                key = str(r.get("asof") or "")[:4] if by_year else "合计"
                if not key:
                    continue
                buckets.setdefault(key, []).append(vals)
    except OSError:
        return []
    if not buckets:
        return []
    items = list(buckets.items())
    if by_year:
        items.sort(key=lambda kv: kv[0], reverse=True)
        items.append(("合计", [v for _, rows in buckets.items() for v in rows]))
    out = []
    for key, rows in items:
        rec = {"bucket": key, "n": len(rows)}
        for k in ("r1", "r3", "r5"):
            xs = [r[k] for r in rows if k in r]
            if xs:
                rec[k + "_win%"] = round(sum(1 for x in xs if x > 0) * 100.0 / len(xs), 1)
                rec[k + "_avg%"] = round(sum(xs) / len(xs), 2)
            else:
                rec[k + "_win%"] = None
                rec[k + "_avg%"] = None
        out.append(rec)
    return out
