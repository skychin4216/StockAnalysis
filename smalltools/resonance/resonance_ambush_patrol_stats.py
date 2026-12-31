# -*- coding: utf-8 -*-
"""PC 端「备选池埋伏」选股记录 D+1~D+5 前向统计（2026-12-30）。

数据源：PC 产出的备选池埋伏选股台账（与 APK 备选池→埋伏同一算法）
  · data/picks/resonance_ambush.json   （当前近5日滚动台账）
  · data/picks/_resonance_ambush.json  （2026-12-04 历史归档快照）
按 (code, signal_date) 去重；入选价=信号日收盘；D+1~D+5 取信号日之后 5 根日线
的最高价/最低价/收盘价相对入选价的涨跌幅（无未来函数，未来未走完的档留空）。

输出 data/stats_archive/resonance_ambush_patrol_stats.json。
"""
from __future__ import annotations

import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SOURCES = [
    os.path.join(ROOT, "data", "picks", "resonance_ambush.json"),
    os.path.join(ROOT, "data", "picks", "_resonance_ambush.json"),
]
OUT = os.path.join(ROOT, "data", "stats_archive", "resonance_ambush_patrol_stats.json")


def run():
    from review import patrol_fwd as PF
    picks, seen = [], set()
    for p in SOURCES:
        if not os.path.isfile(p):
            continue
        try:
            doc = json.load(open(p, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        for g in (doc.get("groups") or []):
            day = str(g.get("date") or "")[:10]
            for h in (g.get("hits") or []):
                code = str(h.get("code") or "")
                key = (code[-6:], day)
                if len(key[0]) != 6 or not day or key in seen:
                    continue
                seen.add(key)
                picks.append({"date": day, "code": code, "name": h.get("name") or "",
                              "buy_count": int(h.get("buy_count") or 0),
                              "six_ok": bool(h.get("six_ok")), "d_type": bool(h.get("d_type")),
                              "strong": bool(h.get("strong"))})
    codes = sorted({r["code"] for r in picks})
    store = PF.load_store_for_codes(codes) or {}
    try:
        from kline import kline_store as KS
        from market import market_env as ME
        idx_snaps = ((KS.load_store_for(["sh000001"], bars=400) or {}).get("sh000001") or {}).get("snaps") or []
    except Exception:  # noqa: BLE001
        idx_snaps, ME = [], None
    rows = []
    for r in picks:
        snaps = PF.snaps_of(store, r["code"])
        dn = PF.dn_range(snaps, r["date"])
        r2 = dict(r)
        r2["dn"] = dn
        # 信号日 as-of 大盘三态（中线=震荡），无未来函数
        asof = []
        if ME is not None and idx_snaps:
            for b in idx_snaps:
                if str(b.get("date") or "")[:10] <= r["date"]:
                    asof.append(b)
                else:
                    break
        r2["regime"] = (ME.state3(asof).get("label") if (ME is not None and asof) else "")
        rows.append(r2)
    fwd = [r["dn"] for r in rows if r["dn"] and r["dn"].get("days_n")]
    full5 = [d for d in fwd if d.get("days_n") >= 5]
    hi = [d["max_hi%"] for d in fwd if d.get("max_hi%") is not None]
    lo = [d["min_lo%"] for d in fwd if d.get("min_lo%") is not None]
    cl = [d["close%"] for d in full5 if d.get("close%") is not None]
    ratios = []
    for d in fwd:
        h, l = d.get("max_hi%"), d.get("min_lo%")
        if h is not None and l is not None and l < 0:
            ratios.append(h / abs(l))
    pos_close = sum(x for x in cl if x > 0)
    neg_close = -sum(x for x in cl if x < 0)
    daily = []
    for k in range(1, 6):
        hs = [d["days"][k - 1]["hi%"] for d in fwd
              if len(d.get("days") or []) >= k and d["days"][k - 1]
              and d["days"][k - 1].get("hi%") is not None]
        daily.append({"day": "D+%d" % k, "n": len(hs),
                      "hi_win%": round(sum(1 for x in hs if x > 0) * 100.0 / len(hs), 1) if hs else None,
                      "hi_avg%": round(sum(hs) / len(hs), 2) if hs else None})
    def _exit_pct(dn, mode):
        """按 D+1~D+5 日线高/低近似止盈退出收益（%）。"""
        days = [d for d in (dn or {}).get("days") or [] if d]
        if not days:
            return None
        last_cl = next((d.get("close%") for d in reversed(days)
                        if d.get("close%") is not None), None)
        if last_cl is None:
            return None
        if mode == "hold5":
            return last_cl
        if mode.startswith("tp"):
            th = float(mode[2:])
            for d in days:
                if (d.get("hi%") or -999.0) >= th:
                    return th
            return last_cl
        if mode == "ladder25":
            half = False
            for d in days:
                hi = d.get("hi%") or -999.0
                if not half and hi >= 2.0:
                    half = True
                    if hi >= 5.0:
                        return 5.0
                    continue
                if half and hi >= 5.0:
                    return (2.0 + 5.0) / 2.0
            return (2.0 + last_cl) / 2.0 if half else last_cl
        return None

    exits = {}
    for mode in ("hold5", "tp2", "tp3", "tp5", "ladder25"):
        vals = [v for r in rows if (v := _exit_pct(r["dn"], mode)) is not None]
        if not vals:
            exits[mode] = {"n": 0}
            continue
        pos = sum(x for x in vals if x > 0)
        neg = -sum(x for x in vals if x < 0)
        exits[mode] = {
            "n": len(vals),
            "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
            "avg%": round(sum(vals) / len(vals), 2),
            "pf": round(pos / neg, 2) if neg > 0 else None,
        }
    osc = [r for r in rows if r["regime"] == "中线"]
    osc_exits = {}
    for mode in ("hold5", "tp2", "ladder25"):
        vals = [v for r in osc if (v := _exit_pct(r["dn"], mode)) is not None]
        if vals:
            pos, neg = sum(x for x in vals if x > 0), -sum(x for x in vals if x < 0)
            osc_exits[mode] = {"n": len(vals),
                               "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
                               "avg%": round(sum(vals) / len(vals), 2),
                               "pf": round(pos / neg, 2) if neg > 0 else None}

    summary = {
        "n_picks": len(rows), "n_fwd": len(fwd), "n_full5": len(full5),
        "hi_win%": round(sum(1 for x in hi if x > 0) * 100.0 / len(hi), 1) if hi else None,
        "hi_avg%": round(sum(hi) / len(hi), 2) if hi else None,
        "ge2%": round(sum(1 for x in hi if x >= 2) * 100.0 / len(hi), 1) if hi else None,
        "ge5%": round(sum(1 for x in hi if x >= 5) * 100.0 / len(hi), 1) if hi else None,
        "lo_avg%": round(sum(lo) / len(lo), 2) if lo else None,
        "pl_ratio_avg": round(sum(ratios) / len(ratios), 2) if ratios else None,
        "close5_win%": round(sum(1 for x in cl if x > 0) * 100.0 / len(cl), 1) if cl else None,
        "close5_avg%": round(sum(cl) / len(cl), 2) if cl else None,
        "pf_close5": round(pos_close / neg_close, 2) if neg_close > 0 else None,
        "daily": daily,
        "exits": exits,
        "osc_n": len(osc),
        "osc_exits": osc_exits,
    }
    doc = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "PC 备选池埋伏选股记录 D+1~D+5 成功率与盈亏比",
        "cmd": "python smalltools/resonance/resonance_ambush_patrol_stats.py",
        "sources": [os.path.relpath(p, ROOT) for p in SOURCES if os.path.isfile(p)],
        "method": "入选价=信号日收盘；D+1~D+5 取之后各日最高/最低/收盘相对入选价；最高价口径胜率=5日内最高价>入选价",
        "n": len(rows),
        "summary": summary,
        "rows": [{"date": r["date"], "code": r["code"][-6:], "name": r["name"],
                  "buy_count": r["buy_count"], "six_ok": r["six_ok"],
                  "d_type": r["d_type"], "strong": r["strong"],
                  "base": (r["dn"] or {}).get("base"),
                  "days_n": (r["dn"] or {}).get("days_n") or 0,
                  "max_hi%": (r["dn"] or {}).get("max_hi%"),
                  "min_lo%": (r["dn"] or {}).get("min_lo%"),
                  "close%": (r["dn"] or {}).get("close%"), "regime": r["regime"]}
                 for r in rows],
    }
    s = summary
    doc["conclusion"] = (
        "PC 备选池埋伏 %d 条选股记录（有后续 %d 条 / 满5日 %d 条）："
        "5交易日内最高价>入选价成功率 %s%%（均最高 %s%%，≥2%% %s%%，≥5%% %s%%），"
        "单样本均值盈亏比(最高涨幅/|最大回撤|) %s；"
        "D+5 收盘成功率 %s%%、均 %s%%、PF %s。"
        % (s["n_picks"], s["n_fwd"], s["n_full5"], s["hi_win%"], s["hi_avg%"],
           s["ge2%"], s["ge5%"], s["pl_ratio_avg"], s["close5_win%"],
           s["close5_avg%"], s["pf_close5"]))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print(doc["conclusion"])
    print("daily:", s["daily"])
    return doc


if __name__ == "__main__":
    run()
