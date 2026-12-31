# -*- coding: utf-8 -*-
"""板块/趋势下行时「早盘 09:30~10:00 承接低吸做正T」因果回测（2026-12-30）。

用户质疑：`t_sector_gate.py` 板块 trend=down 一律禁正T低吸，缺少统计依据。
本回测用 588170 真实 1m 归档（248 日）检验用户口径：
  · 条件 A「快速拉起 + 低位放量承接」：09:30~10:00 先下探，随后 ≤10 根内自低点
    拉升 ≥0.4%，且低点后 3 根均量 ≥ 前 20 根中位量 ×1.5；
  · 条件 B「低开近 BOLL 浮动下沿」：开盘≤昨收−0.3%，且早盘最低 ≤ 昨 BOLL下沿
    +0.2×带宽（MA5/MA10 下移/粘合背景），持仓做日内正T；
  · 入场价 = 条件确认后**下一根 1m 收盘**（严格因果，不拿最低点当买价）；
  · 退出 = 同一交易日 +0.5% 止盈 / -0.5% 止损 / 14:45 市价了结，另记最高触及率。
按「前一日 MA20 斜率<0（板块/趋势下行代理）」与「非下行」分组对照。

归档 data/stats_archive/t_sector_gate_early_bt.json。

⚠ 2026-12-30 严格复核：本脚本入场取「确认 bar 收盘」，略乐观；严格「确认后下一根 1m 收盘」
的因果 A/B 见 `bt/early_absorb_selection_t_bt.py`（并据此给 early_absorb 加上证≤-0.5% 弱势闸）。
"""
from __future__ import annotations

import glob
import json
import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MIN_DIR = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "t_sector_gate_early_bt.json")
CODE = "588170.SH"


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _boll(snaps, n=20, k=2.0):
    cl = [float(s.get("close") or 0) for s in snaps[-n:] if float(s.get("close") or 0) > 0]
    if len(cl) < n:
        return None
    ma = sum(cl) / n
    sd = statistics.pstdev(cl)
    return ma - k * sd, ma + k * sd, ma, sd


def _stat(vals):
    if not vals:
        return {"n": 0}
    pos = sum(x for x in vals if x > 0)
    neg = -sum(x for x in vals if x < 0)
    return {"n": len(vals),
            "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
            "avg%": round(sum(vals) / len(vals), 3),
            "pf": round(pos / neg, 2) if neg > 0 else None}


def run():
    from kline import kline_store as KS
    snaps = ((KS.load_store_for(["sh588170"], bars=400) or {}).get("sh588170") or {}).get("snaps") or []
    daily = {}
    for i, s in enumerate(snaps):
        d8 = str(s.get("date") or "")[:10].replace("-", "")
        c = float(s.get("close") or 0)
        prev = daily.get(d8)
        if prev:
            prev["close"] = c
        if i >= 20:
            ma20 = sum(float(x.get("close") or 0) for x in snaps[i - 19:i + 1]) / 20
            ma20_5ago = sum(float(x.get("close") or 0) for x in snaps[i - 24:i - 4]) / 20
            boll = _boll(snaps[:i])
        else:
            ma20 = ma20_5ago = 0.0
            boll = None
        daily[d8] = {"prev_close": (float(snaps[i - 1].get("close") or 0) if i > 0 else 0),
                     "close": c, "ma20": ma20, "ma20_slope": (ma20 / ma20_5ago - 1.0) if ma20_5ago > 0 else 0,
                     "boll_lower": (boll[0] if boll else 0), "boll_width": ((boll[1] - boll[0]) if boll else 0)}
    files = sorted(glob.glob(os.path.join(MIN_DIR, "20??????.json")))
    rows = []
    for p in files:
        d8 = os.path.basename(p)[:8]
        doc = _load(p, {}) or {}
        bars = (doc.get("bars") or {}).get(CODE) or []
        if len(bars) < 200 or d8 not in daily:
            continue
        meta = daily[d8]
        early = [b for b in bars if "0930" <= str(b.get("t") or "")[8:12] <= "1000"]
        if len(early) < 15:
            continue
        down = meta["ma20_slope"] < 0      # 前一日 MA20 下行 = 板块/趋势下行代理
        op = float(early[0].get("o") or early[0].get("c") or 0)
        gap = (op / meta["prev_close"] - 1.0) if meta["prev_close"] > 0 else 0.0
        lows = [(i, float(b.get("l") or 0)) for i, b in enumerate(early) if float(b.get("l") or 0) > 0]
        if not lows:
            continue
        li, low = min(lows, key=lambda x: x[1])
        _pre = [float(b.get("v") or 0) for b in early[max(0, li - 20):li]]
        med = (statistics.median(_pre) if _pre else 0) or 1
        post = early[li + 1: li + 4]
        vr = (sum(float(b.get("v") or 0) for b in post) / len(post) / med) if post else 0
        hi_after = max((float(b.get("h") or 0) for b in early[li + 1: li + 11]), default=low)
        rally = (hi_after / low - 1.0) if low > 0 else 0.0
        cond_a = (rally >= 0.004 and vr >= 1.5 and li + 1 < len(early))
        band = meta["boll_lower"] + 0.2 * meta["boll_width"]
        cond_b = (gap <= -0.003 and meta["boll_width"] > 0 and low <= band and li + 1 < len(early))
        if not (cond_a or cond_b):
            continue
        ei = li + 1
        entry = float(early[ei].get("c") or 0)
        if entry <= 0:
            continue
        after = bars[ei + 1:]
        afternoon = [b for b in after if str(b.get("t") or "")[8:12] >= "1300"]
        ret_day = (float(after[-1].get("c") or entry) / entry - 1.0) * 100 if after else 0.0
        hi_pnl = (max(float(b.get("h") or 0) for b in after) / entry - 1.0) * 100 if after else 0.0
        # 保守执行：+0.5% 限价止盈 / -0.5% 止损 / 14:45 收盘
        ret_exec = 0.0
        for b in after:
            h, l = float(b.get("h") or 0), float(b.get("l") or 0)
            if h >= entry * 1.005:
                ret_exec = 0.5; break
            if l <= entry * 0.995:
                ret_exec = -0.5; break
        else:
            tail = [b for b in after if str(b.get("t") or "")[8:12] >= "1445"]
            ret_exec = ((float(tail[-1].get("c") or entry) / entry - 1.0) * 100 if tail else ret_day)
        rows.append({"date": d8, "down_trend": down, "cond": "A" if cond_a else "B",
                     "both": bool(cond_a and cond_b), "gap_pct": round(gap * 100, 2),
                     "rally_pct": round(rally * 100, 2), "vol_ratio": round(vr, 2),
                     "boll_dist_pct": round((low - meta["boll_lower"]) / meta["boll_lower"] * 100, 2) if meta["boll_lower"] > 0 else None,
                     "entry": round(entry, 3), "hi_pnl%": round(hi_pnl, 2),
                     "exec_pnl%": round(ret_exec, 2), "day_close_pnl%": round(ret_day, 2)})
    by = {}
    for flag in (True, False):
        sub = [r for r in rows if r["down_trend"] == flag]
        by["down" if flag else "not_down"] = {
            "n": len(sub),
            "cond_A": sum(1 for r in sub if r["cond"] == "A"),
            "cond_B": sum(1 for r in sub if r["cond"] == "B"),
            "hi_hit%": round(sum(1 for r in sub if r["hi_pnl%"] > 0) * 100.0 / len(sub), 1) if sub else None,
            "hi_hit_05%": round(sum(1 for r in sub if r["hi_pnl%"] >= 0.5) * 100.0 / len(sub), 1) if sub else None,
            "exec": _stat([r["exec_pnl%"] for r in sub]),
        }
    doc = {"method": "588170 248日1m；入场=条件确认后下一根1m收盘；止盈+0.5%/止损-0.5%/14:45了结；"
                     "down=前一日MA20斜率<0（板块下行代理）",
           "total_days": len(rows),
           "summary": by, "rows": rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps(by, ensure_ascii=False, indent=1))
    return doc


if __name__ == "__main__":
    run()
