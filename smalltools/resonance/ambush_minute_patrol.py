# -*- coding: utf-8 -*-
"""PC 备选池埋伏「分时数据计算 + 巡诊」（2026-12-31 用户口径）。

分工：
  · APK 备选池埋伏仍保留本机自己算（日线共振）；
  · PC 远程下载与 exe「备选埋伏巡诊」改用**1m 分时数据**计算买点与 D+1~D+5 巡诊；
  · 巡诊只按「最高价 − 买入价」口径（不统计收盘价），保留 +2%/+5% 止盈价位参考。

买点（全因果，不用未来最低点）：
  优先 D+1 09:30~10:00 分时承接确认（VWAP 下探承接/ VWAP 上方动量，不追高）后下一根 1m 收盘；
  否则按展示信号价（扫描日收盘）挂限价，D+1 最低≤信号价才算成交（min(开盘, 信号价)）。
输出 data/picks/resonance_ambush_minute.json（与 resonance_ambush.json 同 groups 结构，
每条 hit 附 minute 字典），供 exe 巡诊与 PC 远程下载。
"""
from __future__ import annotations

import glob
import json
import os
import statistics
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

AMBUSH = os.path.join(ROOT, "data", "picks", "resonance_ambush.json")
HIST_DIR = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "picks", "resonance_ambush_minute.json")
HOLD_DAYS = 5


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _dump(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _minute_days():
    return sorted(os.path.basename(p)[:8] for p in glob.glob(os.path.join(HIST_DIR, "20??????.json")))


def _bars(day8, full_code, cache):
    if day8 not in cache:
        cache[day8] = (_load(os.path.join(HIST_DIR, day8 + ".json"), {}) or {}).get("bars") or {}
    return cache[day8].get(full_code) or []


def _confirm(day_bars, ref_px):
    """D+1 09:30~10:00 因果承接确认 → (买价, 需跳过的 bar 数, 类型)。"""
    bars = day_bars[0][1]
    early = [b for b in bars if "0930" <= str(b.get("t") or "")[8:12] <= "1000"]
    cv = cpv = 0.0
    for j, b in enumerate(early):
        c, v, lo = float(b.get("c") or 0), float(b.get("v") or 0), float(b.get("l") or 0)
        cv += v
        cpv += c * v
        vwap = cpv / cv if cv > 0 else c
        if j < 5 or j + 1 >= len(early) or c <= 0 or ref_px <= 0 or c > ref_px * 1.005:
            continue
        buf = [float(x.get("v") or 0) for x in early[max(0, j - 20):j]]
        med = statistics.median(buf) if len(buf) >= 10 else 0
        pulse = (v / med) if med and med > 0 else 0
        dip = lo <= vwap and float(early[j + 1].get("c") or 0) > lo
        up = c >= vwap and pulse >= 1.2
        if dip or up:
            entry = float(early[j + 1].get("c") or 0)
            if 0 < entry <= ref_px * 1.01:
                return entry, j + 2, ("承接低吸" if dip else "VWAP动量")
    return None


def _context(code):
    try:
        from t import t_sector_gate as SG
        from t import combo_t_engine as CE
        return SG.sector_info(code).get("trend"), CE._index_day_chg()
    except Exception:  # noqa: BLE001
        return None, None


def compute(doc=None, save=True):
    doc = doc if doc is not None else _load(AMBUSH, {}) or {}
    days = _minute_days()
    cache = {}
    out_groups, stat = [], {"hits": 0, "minute_covered": 0, "filled": 0,
                            "hi_days": [], "max_hi": [], "ge2": 0, "ge5": 0}
    for g in (doc.get("groups") or []):
        day = str(g.get("date") or "")[:10]
        try:
            gi = days.index(day.replace("-", ""))
            fwd = days[gi + 1: gi + 1 + HOLD_DAYS]
        except ValueError:
            fwd = []
        hits_out = []
        for h in (g.get("hits") or []):
            raw_code = str(h.get("code") or "")
            c6 = raw_code[-6:]
            try:
                from qmt import qmt_minute_reader as _MR
                full = _MR._qmt_key(raw_code)
            except Exception:  # noqa: BLE001
                full = c6 + (".SH" if c6[0] in "569" else ".SZ")
            ref = float(h.get("price") or 0)
            day_bars = [(d, _bars(d, full, cache)) for d in fwd]
            day_bars = [(d, b) for d, b in day_bars if b]
            m = {"minute_days": len(day_bars), "buy_mode": "", "fill": False,
                 "buy_px": None, "d1~d5_hi_pct": ["—"] * HOLD_DAYS,
                 "max_hi_pct": None, "tp2_px": None, "tp5_px": None,
                 "vwap": None, "slope20_pct": None, "sector_trend": None, "idx_chg_pct": None}
            stat["hits"] += 1
            if ref > 0:
                m["tp2_px"] = round(ref * 1.02, 3)
                m["tp5_px"] = round(ref * 1.05, 3)
            sec, idx = _context(c6)
            m["sector_trend"], m["idx_chg_pct"] = sec, (round(idx, 2) if idx is not None else None)
            if day_bars and ref > 0:
                stat["minute_covered"] += 1
                cf = _confirm(day_bars, ref)
                if cf:
                    buy, skip, kind = cf
                    src_bars = [(day_bars[0][0], day_bars[0][1][skip:])] + day_bars[1:]
                    m.update({"fill": True, "buy_mode": "分时承接:" + kind, "buy_px": round(buy, 3)})
                    stat["filled"] += 1
                else:
                    first = day_bars[0][1]
                    op = float(first[0].get("o") or first[0].get("c") or 0)
                    lo1 = min(float(b.get("l") or 0) for b in first if float(b.get("l") or 0) > 0)
                    if op > 0 and lo1 <= ref:
                        buy = min(op, ref)
                        m.update({"fill": True, "buy_mode": "信号价限价", "buy_px": round(buy, 3)})
                        stat["filled"] += 1
                        src_bars = [(day_bars[0][0], first[1:])] + day_bars[1:]
                    else:
                        src_bars = day_bars
                if m["fill"]:
                    buy = m["buy_px"]
                    m["tp2_px"], m["tp5_px"] = round(buy * 1.02, 3), round(buy * 1.05, 3)
                    hi_pcts = []
                    for d, bars in src_bars:
                        hi = max(float(b.get("h") or 0) for b in bars if float(b.get("h") or 0) > 0) if bars else 0
                        hi_pcts.append(round((hi / buy - 1.0) * 100, 2) if hi > 0 else None)
                        stat["hi_days"].append(hi_pcts[-1])
                    hi_pcts += [None] * (HOLD_DAYS - len(hi_pcts))
                    m["d1~d5_hi_pct"] = [("—" if v is None else v) for v in hi_pcts]
                    valid = [v for v in hi_pcts if v is not None]
                    if valid:
                        mx = max(valid)
                        m["max_hi_pct"] = mx
                        stat["max_hi"].append(mx)
                        if mx >= 2:
                            stat["ge2"] += 1
                        if mx >= 5:
                            stat["ge5"] += 1
                    # 当日分时 VWAP / 20 根斜率（因果）
                    cv = cpv = 0.0
                    for b in day_bars[0][1]:
                        c, v = float(b.get("c") or 0), float(b.get("v") or 0)
                        cv += v
                        cpv += c * v
                    m["vwap"] = round(cpv / cv, 3) if cv > 0 else None
                    bb = day_bars[0][1]
                    if len(bb) >= 21:
                        r0 = float(bb[-21].get("c") or 0)
                        m["slope20_pct"] = round((float(bb[-1].get("c") or 0) / r0 - 1.0) * 100, 2) if r0 > 0 else None
            hits_out.append(dict(h, minute=dict(
                m, close_only=bool(h.get("close_only")),
                executable_from=h.get("executable_from") or "next_open")))
        out_groups.append(dict(g, hits=hits_out))
    hi = stat["max_hi"]
    summary = {"hits": stat["hits"], "minute_covered": stat["minute_covered"],
               "filled": stat["filled"],
               "fill_rate%": round(stat["filled"] * 100.0 / max(1, stat["minute_covered"]), 1),
               "max_hi_win%": round(sum(1 for x in hi if x > 0) * 100.0 / len(hi), 1) if hi else None,
               "max_hi_avg%": round(sum(hi) / len(hi), 2) if hi else None,
               "ge2%": round(stat["ge2"] * 100.0 / len(hi), 1) if hi else None,
               "ge5%": round(stat["ge5"] * 100.0 / len(hi), 1) if hi else None,
               "caliber": "只统计 D+1~D+5 最高价相对买入价，不含收盘价"}
    res = {"updated": time.strftime("%Y-%m-%d %H:%M:%S"),
           "source": "resonance_ambush.json + data/minute_history 1m",
           "summary": summary, "groups": out_groups}
    if save:
        _dump(OUT, res)
    return res


def main():
    r = compute()
    print(json.dumps(r["summary"], ensure_ascii=False, indent=1))
    print("写出", OUT)


if __name__ == "__main__":
    main()
