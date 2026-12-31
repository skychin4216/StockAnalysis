# -*- coding: utf-8 -*-
"""备选池埋伏「展示信号价能否买入 + 1m 分时动态高抛」实证（2026-12-30）。

回答三个问题：
  1) §300 的 98.7% 用日线最高价、入选价=信号日收盘；但 JSON 里展示的
     `price` 是**扫描当日收盘**（信号可能早 1~5 日），两者偏离多少？
  2) 以展示信号价挂限价单，D+1（分组日次交易日）能否成交、滑点多少？
  3) 参考做T算法（1m VWAP + 20根斜率 + 量能脉冲 + 大盘趋势），
     能否比固定 +2%/+5% 日线阶梯「在稍高价格卖出，不格局 D+1~D+5」？

全因果：只用分组日次交易日起已发生的 1m bar；不读未来日线。
归档 data/stats_archive/ambush_signal_minute_bt.json。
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

SOURCES = [os.path.join(ROOT, "data", "picks", "resonance_ambush.json"),
           os.path.join(ROOT, "data", "picks", "_resonance_ambush.json")]
MIN_DIR = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "ambush_signal_minute_bt.json")
HOLD_DAYS = 5
STRATS = ("hold5_close", "ladder25_1m", "momentum_high", "vwap_pulse")


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _picks():
    out, seen = [], set()
    for p in SOURCES:
        doc = _load(p, {}) or {}
        for g in (doc.get("groups") or []):
            day = str(g.get("date") or "")[:10]
            for h in (g.get("hits") or []):
                c6 = str(h.get("code") or "")[-6:]
                if len(c6) != 6 or not day:
                    continue
                key = (c6, day)
                if key in seen:
                    continue
                seen.add(key)
                out.append({"date": day, "signal_date": str(h.get("signal_date") or "")[:10],
                            "code": h.get("code"), "c6": c6, "name": h.get("name") or "",
                            "display_px": float(h.get("price") or 0),
                            "buy_count": int(h.get("buy_count") or 0)})
    return sorted(out, key=lambda r: (r["date"], r["c6"]))


def _stat(vals):
    if not vals:
        return {"n": 0}
    pos = sum(x for x in vals if x > 0)
    neg = -sum(x for x in vals if x < 0)
    return {"n": len(vals),
            "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
            "avg%": round(sum(vals) / len(vals), 2),
            "pf": round(pos / neg, 2) if neg > 0 else None}


def _simulate(day_bars, fill):
    """按 1m 逐根因果模拟四种退出，返回每笔净收益%（含半仓加权）。"""
    out = {k: None for k in STRATS}
    if fill <= 0:
        return out
    # A: D+5 最后一根收盘
    last_c = float(day_bars[-1][1][-1].get("c") or 0)
    out["hold5_close"] = (last_c / fill - 1.0) * 100
    # B/C/D 三套分档：维护 remaining / realized
    for k in STRATS[1:]:
        rem, realized, half = 1.0, 0.0, False
        for di, (d, bars) in enumerate(day_bars):
            last_bar = (di == len(day_bars) - 1)
            cv = cpv = 0.0
            buf = []
            for j, b in enumerate(bars):
                c, v = float(b.get("c") or 0), float(b.get("v") or 0)
                cv += v
                cpv += c * v
                vwap = cpv / cv if cv > 0 else c
                buf.append((c, v))
                pnl = (c / fill - 1.0) * 100
                slope = (c / buf[-21][0] - 1.0) * 100 if len(buf) >= 21 and buf[-21][0] > 0 else 0.0
                med = statistics.median([x[1] for x in buf[-21:-1]]) if len(buf) >= 21 else 0.0
                vr = (v / med) if med > 0 else 0.0
                if rem <= 0:
                    break
                if pnl <= -3.0:
                    realized += rem * pnl; rem = 0.0
                    break
                if k == "ladder25_1m":
                    if not half and pnl >= 2.0:
                        realized += 0.5 * pnl; rem = 0.5; half = True
                        if pnl >= 5.0:
                            realized += 0.5 * pnl; rem = 0.0; break
                    elif half and pnl >= 5.0:
                        realized += rem * pnl; rem = 0.0; break
                elif k == "momentum_high":
                    # +2% 触发时若斜率向上且放量承接 → 不急卖，等斜率转负或跌破 VWAP 再高抛
                    if not half and pnl >= 2.0:
                        if slope >= 0 and vr >= 1.2 and c >= vwap and not last_bar:
                            continue
                        realized += 0.5 * pnl; rem = 0.5; half = True
                    elif half and pnl >= 5.0:
                        realized += rem * pnl; rem = 0.0; break
                elif k == "vwap_pulse":
                    # 参考做T算法：VWAP 上方 + 斜率向上 + 量能脉冲即先兑现半仓
                    if not half and pnl >= 1.5 and slope >= 0 and c >= vwap and vr >= 1.2:
                        realized += 0.5 * pnl; rem = 0.5; half = True
                    elif half and pnl >= 5.0:
                        realized += rem * pnl; rem = 0.0; break
                if last_bar and j == len(bars) - 1 and rem > 0:
                    realized += rem * pnl; rem = 0.0
        if rem > 0:
            realized += rem * (last_c / fill - 1.0) * 100
        out[k] = round(realized, 3)
    return out


def _intraday_confirm(day_bars, ref_px):
    """D+1 09:30~10:00 因果分时买点确认：不追高 + VWAP 下探承接/上方动量 → 下一根 1m 入场。"""
    first, bars = day_bars[0]
    early = [b for b in bars if "0930" <= str(b.get("t") or "")[8:12] <= "1000"]
    cv = cpv = 0.0
    for j, b in enumerate(early):
        c, v, lo = float(b.get("c") or 0), float(b.get("v") or 0), float(b.get("l") or 0)
        cv += v
        cpv += c * v
        vwap = cpv / cv if cv > 0 else c
        if j < 5 or j + 1 >= len(early) or c <= 0 or ref_px <= 0:
            continue
        if c > ref_px * 1.005:
            continue          # 不追高
        buf = [float(x.get("v") or 0) for x in early[max(0, j - 20):j]]
        med = statistics.median(buf) if len(buf) >= 10 else 0
        pulse = (v / med) if med and med > 0 else 0
        slope = (c / float(early[max(0, j - 20)].get("c") or c) - 1.0) * 100 if j >= 20 else 0.0
        dip_absorb = lo <= vwap and float(early[j + 1].get("c") or 0) > lo
        above_vwap = c >= vwap and (slope >= -0.1 or pulse >= 1.2)
        if dip_absorb or above_vwap:
            entry = float(early[j + 1].get("c") or 0)
            if 0 < entry <= ref_px * 1.01:
                return entry, j + 2, ("承接低吸" if dip_absorb else "VWAP上方动量")
    return None


def run():
    from kline import kline_store as KS
    picks = _picks()
    store = KS.load_store_for(sorted({r["code"] for r in picks})) or {}
    idx_store = KS.load_store_for(["sh000001"], bars=400) or {}
    idx_snaps = (idx_store.get("sh000001") or {}).get("snaps") or []
    idx_chg = {}
    for i in range(1, len(idx_snaps)):
        c0, c1 = float(idx_snaps[i - 1].get("close") or 0), float(idx_snaps[i].get("close") or 0)
        if c0 > 0:
            idx_chg[str(idx_snaps[i].get("date") or "")[:10]] = (c1 / c0 - 1.0) * 100
    dates = sorted({os.path.basename(p)[:8] for p in glob.glob(os.path.join(MIN_DIR, "20??????.json"))})
    cache = {}
    results, per_day = [], {}
    for r in picks:
        signal_snaps = (store.get(r["code"]) or {}).get("snaps") or []
        sig_close = next((float(s.get("close") or 0) for s in signal_snaps
                          if str(s.get("date") or "")[:10] == r["signal_date"]), 0.0)
        gap_pct = ((r["display_px"] / sig_close - 1.0) * 100 if sig_close > 0 else None)
        try:
            gi = dates.index(r["date"].replace("-", ""))
            fwd_days = dates[gi + 1: gi + 1 + HOLD_DAYS]
        except ValueError:
            fwd_days = []
        b = lambda d: cache.setdefault(d, (_load(os.path.join(MIN_DIR, d + ".json"), {}) or {}).get("bars") or {})
        mkey = r["c6"] + ("." + r["code"][:2].upper())
        day_bars = [(d, b(d).get(mkey) or []) for d in fwd_days]
        day_bars = [(d, bars) for d, bars in day_bars if bars]
        if not day_bars or r["display_px"] <= 0:
            continue
        px = r["display_px"]
        first = day_bars[0][1]
        op = float(first[0].get("o") or first[0].get("c") or 0)
        lo1 = min(float(x.get("l") or 0) for x in first if float(x.get("l") or 0) > 0)
        filled = bool(op > 0 and lo1 <= px)
        fill = min(op, px) if filled else (op or px)
        exits = _simulate(day_bars, fill)
        cf = _intraday_confirm(day_bars, px)
        conf_exits, cf_px, cf_kind = None, None, ""
        if cf:
            cf_px, skip, cf_kind = cf
            sliced = [(day_bars[0][0], day_bars[0][1][skip:])] + day_bars[1:]
            conf_exits = _simulate(sliced, cf_px)
        rec = {"date": r["date"], "signal_date": r["signal_date"], "c6": r["c6"],
               "name": r["name"], "display_px": px, "signal_close": sig_close,
               "staleness_pct": round(gap_pct, 2) if gap_pct is not None else None,
               "d1_open": round(op, 3), "d1_low": round(lo1, 3),
               "limit_filled": filled, "fill_px": round(fill, 3),
               "slippage_pct": round((fill / px - 1.0) * 100, 2),
               "idx_chg_d1": round(idx_chg.get(fwd_days[0], 0), 2) if fwd_days else None,
               "exits": exits,
               "confirm_fill": bool(cf), "confirm_px": round(cf_px, 3) if cf_px else None,
               "confirm_kind": cf_kind, "confirm_exits": conf_exits}
        results.append(rec)
        per_day.setdefault(r["date"], []).append(rec)
    summary = {
        "n_picks": len(results),
        "n_picks_total": len(picks),
        "days": len(per_day),
        "avg_per_day": round(len(results) / max(1, len(per_day)), 1),
        "avg_per_day_all_sources": round(len(picks) / max(1, len({r["date"] for r in picks})), 1),
        "minute_days_covered": len(dates),
        "per_day": {k: len(v) for k, v in sorted(per_day.items())},
        "staleness_pct_med": round(statistics.median([r["staleness_pct"] for r in results
                                                      if r["staleness_pct"] is not None]), 2) if results else None,
        "staleness_pct_abs_med": round(statistics.median([abs(r["staleness_pct"]) for r in results
                                                          if r["staleness_pct"] is not None]), 2) if results else None,
        "buy_limit_fill%": round(sum(1 for r in results if r["limit_filled"]) * 100.0 / len(results), 1) if results else None,
        "d1_open_le_px%": round(sum(1 for r in results if r["d1_open"] > 0 and r["d1_open"] <= r["display_px"]) * 100.0 / len(results), 1) if results else None,
        "slippage_avg_pct": round(statistics.mean([r["slippage_pct"] for r in results]), 2) if results else None,
        "exits": {k: _stat([r["exits"][k] for r in results if r["exits"][k] is not None]) for k in STRATS},
        "intraday_confirm_fill%": round(sum(1 for r in results if r["confirm_fill"]) * 100.0 / len(results), 1) if results else None,
        "confirm_exits": {k: _stat([r["confirm_exits"][k] for r in results
                                    if r.get("confirm_exits") and r["confirm_exits"][k] is not None])
                          for k in STRATS},
    }
    doc = {"method": "展示信号价=分组日收盘；D+1 限价成交=当日1m最低≤展示价；"
                     "另对照09:30~10:00因果分时承接确认后下一根1m入场（不追高）；1m逐根分档退出",
           "summary": summary, "rows": results}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return doc


if __name__ == "__main__":
    run()
