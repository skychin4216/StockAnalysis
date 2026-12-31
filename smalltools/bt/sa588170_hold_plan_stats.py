# -*- coding: utf-8 -*-
"""588170 持仓管理与滚动仓位统计支持（2026-12-29）。

全部行情来自本机 QMT / 已融合主库，不联网：
  · 1m/5m：data/minute_history/、data/minute_history_5m/（QMT 60s/300s DAT）
  · 日线：data/kline_store.json 单键流式提取（sh588170 / sh000001 / sh000688 / sh588000），
    不整库 load_store，遵守 kline-memory-discipline。
  · 持仓：data/holdings.json（qmt_live 588170 452200 股 @0.78）。

产出四块统计：
  1) 1m A 单档固定参数扫描 + 月度稳定性（确定生产做T口径）
  2) 588170 地量/地价实证（成交额分位、地量后新低与反抽概率）
  3) 上证 3200~3400 情景统计（2005 起，前向收益/回撤/反抽与破位概率）
  4) 科创50 / 588170 长持与反抽路径（多年持有概率与最大回撤）

用法：python smalltools/bt/sa588170_hold_plan_stats.py
"""
from __future__ import annotations
import collections
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import t_588170_1m5m_ab as AB  # noqa: E402

STORE = os.path.join(ROOT, "data", "kline_store.json")
OUT = os.path.join(ROOT, "data", "stats_archive", "sa588170_hold_plan_stats.json")
MIN_COMM, COMM_RATE, STAMP_RATE = 5.0, 0.0001, 0.0005


def extract_key(raw, key):
    """从 373MB 主库中只解析一个顶层键，避免整库 load_store。"""
    needle = ('"' + key + '":{').encode("utf-8")
    i = raw.find(needle)
    if i < 0:
        return {}
    j = i + len(needle) - 1
    depth, instr, esc = 0, False, False
    for k in range(j, len(raw)):
        c = raw[k]
        if instr:
            if esc:
                esc = False
            elif c == 92:
                esc = True
            elif c == 34:
                instr = False
        else:
            if c == 34:
                instr = True
            elif c == 123:
                depth += 1
            elif c == 125:
                depth -= 1
                if depth == 0:
                    return json.loads(raw[j:k + 1])
    return {}


def pct_rank(val, series):
    if not series:
        return 0.0
    return round(100.0 * sum(1 for x in series if x <= val) / len(series), 1)


def q(v, p):
    if not v:
        return 0.0
    s = sorted(v)
    return round(s[min(len(s) - 1, int(p * (len(s) - 1)))], 2)


def mean(v):
    return round(sum(v) / len(v), 2) if v else 0.0


def win_rate(v):
    return round(100.0 * sum(1 for x in v if x > 0) / len(v), 1) if v else 0.0


def fee(notional, side):
    return max(MIN_COMM, notional * COMM_RATE) + (notional * STAMP_RATE if side == "S" else 0.0)


# ── 1) 1m A 单档固定双向：参数扫描 + 月度稳定性 ───────────────────
def run_a_trades(days, qty, entry, tgt):
    """与 t_588170_1m5m_ab.run_baseline 完全同口径，多返回逐笔明细。"""
    trades = []
    day_list = sorted(days)
    for i, day in enumerate(day_list):
        bars = [b for b in days[day] if b["hhmm"] <= AB.CUTOFF]
        if len(bars) < 10:
            continue
        prev_close = 0.0
        if i > 0:
            pb = [b for b in days[day_list[i - 1]] if b["hhmm"] <= 1500]
            prev_close = pb[-1]["c"] if pb else 0.0
        op = bars[0]["o"]
        if prev_close <= 0 or op <= 0:
            continue
        gap = op / prev_close - 1.0
        if gap <= -0.002:
            side, p1, p2 = "B", round(op * (1 - entry), 4), 0.0
            p2 = round(p1 * (1 + tgt), 4)
            hit = next((b for b in bars if b["l"] <= p1), None)
            done = next((b for b in bars if b["t"] > hit["t"] and b["h"] >= p2), None) if hit else None
        elif gap >= 0.002:
            side, p1 = "S", round(op * (1 + entry), 4)
            p2 = round(p1 * (1 - tgt), 4)
            hit = next((b for b in bars if b["h"] >= p1), None)
            done = next((b for b in bars if b["t"] > hit["t"] and b["l"] <= p2), None) if hit else None
        else:
            continue
        if not hit:
            continue
        exit_px = p2 if done else bars[-1]["c"]
        sign = 1 if side == "B" else -1
        exit_side = "S" if side == "B" else "B"
        realized = sign * (exit_px - p1) * qty - fee(p1 * qty, side) - fee(exit_px * qty, exit_side)
        trades.append({"day": day, "month": day[:6], "side": side, "net": round(realized, 2),
                       "done": bool(done)})
    return trades


def sweep_a(d1):
    grid = []
    for entry in (0.003, 0.005, 0.007, 0.010):
        for tgt in (0.006, 0.010, 0.015, 0.020):
            for qty in (20000, 40000):
                tr = run_a_trades(d1, qty, entry, tgt)
                nets = [t["net"] for t in tr]
                by_m = collections.defaultdict(float)
                for t in tr:
                    by_m[t["month"]] += t["net"]
                mvals = list(by_m.values())
                gp = sum(x for x in nets if x > 0)
                gl = -sum(x for x in nets if x < 0)
                peak = acc = mdd = 0.0
                for x in nets:
                    acc += x
                    peak = max(peak, acc)
                    mdd = min(mdd, acc - peak)
                grid.append({"entry": entry, "tgt": tgt, "qty": qty, "n": len(tr),
                             "net": round(sum(nets), 2), "mean": mean(nets),
                             "win": win_rate(nets), "pf": round(gp / gl, 2) if gl > 0 else 99.0,
                             "done_rate": round(100.0 * sum(t["done"] for t in tr) / len(tr), 1) if tr else 0.0,
                             "max_dd": round(mdd, 2),
                             "months": len(mvals), "pos_months": sum(1 for x in mvals if x > 0),
                             "worst_month": round(min(mvals), 2) if mvals else 0.0})
    return grid


# ── 2) 日线工具 ────────────────────────────────────────────────
def prep_daily(snaps, amount=True):
    out = []
    for r in snaps:
        c = float(r.get("close") or 0)
        v = float(r.get("volume") or 0)
        if c <= 0:
            continue
        out.append({"date": str(r.get("date") or ""), "o": float(r.get("open") or c),
                    "c": c, "h": float(r.get("high") or c), "l": float(r.get("low") or c),
                    "v": v, "amt": v * c if amount else v})
    return out


def fwd_stats(rows, idx, days):
    if idx + days >= len(rows):
        return None
    c0 = rows[idx]["c"]
    end = rows[idx + days]["c"]
    seg = rows[idx + 1:idx + days + 1]
    return {"ret": round((end / c0 - 1) * 100, 2),
            "min": round((min(x["l"] for x in seg) / c0 - 1) * 100, 2),
            "max": round((max(x["h"] for x in seg) / c0 - 1) * 100, 2)}


def event_stats(rows, indices, horizons=(5, 10, 20, 60, 120)):
    out = {}
    for h in horizons:
        vals = [fwd_stats(rows, i, h) for i in indices]
        vals = [v for v in vals if v]
        if not vals:
            continue
        out[str(h)] = {
            "n": len(vals),
            "ret_mean": mean([v["ret"] for v in vals]),
            "ret_med": q([v["ret"] for v in vals], 0.5),
            "win": win_rate([v["ret"] for v in vals]),
            "dd_med": q([v["min"] for v in vals], 0.5),
            "dip5_prob": round(100.0 * sum(1 for v in vals if v["min"] <= -5.0) / len(vals), 1),
            "dip10_prob": round(100.0 * sum(1 for v in vals if v["min"] <= -10.0) / len(vals), 1),
            "rebound5_prob": round(100.0 * sum(1 for v in vals if v["max"] >= 5.0) / len(vals), 1),
            "rebound10_prob": round(100.0 * sum(1 for v in vals if v["max"] >= 10.0) / len(vals), 1),
        }
    return out


def dedup_events(indices, gap=10):
    out = []
    for i in sorted(indices):
        if not out or i - out[-1] >= gap:
            out.append(i)
    return out


# ── 3) 上证区间情景 ────────────────────────────────────────────
def sse_bucket(c):
    if c < 3200:
        return "<3200"
    if c < 3400:
        return "3200~3400"
    if c < 3600:
        return "3400~3600"
    return ">=3600"


def main():
    raw = open(STORE, "rb").read()
    series = {k: prep_daily(extract_key(raw, k).get("snaps") or [])
              for k in ("sh000001", "sh000688", "sh588000", "sh588170")}
    del raw
    d1 = AB.load_days(AB.H1, 100)
    d5 = AB.load_days(AB.H5, 30)
    print("QMT 1m 天数 %d / 5m 天数 %d" % (len(d1), len(d5)))
    for k, v in series.items():
        print("日线 %s: %d 根 %s ~ %s" % (k, len(v), v[0]["date"], v[-1]["date"]))

    # ① 1m A 单档固定参数扫描
    grid = sweep_a(d1)
    base = [g for g in grid if (g["entry"], g["tgt"], g["qty"]) == (0.005, 0.010, 20000)][0]
    print("A基准(entry0.5%%,tgt1.0%%,20000股): n=%d 净%+0.0f 胜%.1f%% PF=%.2f DD=%.0f 月度为正 %d/%d"
          % (base["n"], base["net"], base["win"], base["pf"], base["max_dd"],
             base["pos_months"], base["months"]))
    robust = [g for g in grid if g["n"] >= 100 and g["pf"] >= 1.15 and g["pos_months"] >= 7]
    robust.sort(key=lambda g: (-g["net"], g["max_dd"]))
    print("稳健候选(top5):")
    for g in robust[:5]:
        print("  entry%.3f tgt%.3f qty%d: 净%+0.0f 胜%.1f%% PF=%.2f DD=%.0f 月正%d/%d 最差月%.0f"
              % (g["entry"], g["tgt"], g["qty"], g["net"], g["win"], g["pf"],
                 g["max_dd"], g["pos_months"], g["months"], g["worst_month"]))
    # 样本外半段验证：前 123 天选参 → 后 123 天检验
    dkeys = sorted(d1)
    h1, h2 = dict((k, d1[k]) for k in dkeys[:len(dkeys) // 2]), dict((k, d1[k]) for k in dkeys[len(dkeys) // 2:])
    oos = []
    for g in robust[:8]:
        tr1 = run_a_trades(h1, g["qty"], g["entry"], g["tgt"])
        tr2 = run_a_trades(h2, g["qty"], g["entry"], g["tgt"])
        oos.append({"entry": g["entry"], "tgt": g["tgt"], "qty": g["qty"],
                    "in_net": round(sum(t["net"] for t in tr1), 2),
                    "oos_net": round(sum(t["net"] for t in tr2), 2),
                    "oos_win": win_rate([t["net"] for t in tr2]),
                    "oos_n": len(tr2)})
    print("前半段选参 → 后半段样本外验证:")
    for o in oos:
        print("  entry%.3f tgt%.3f qty%d: 内%+0.0f → 外%+0.0f 胜%.1f%% n=%d"
              % (o["entry"], o["tgt"], o["qty"], o["in_net"], o["oos_net"], o["oos_win"], o["oos_n"]))

    # ② 588170 地量/地价
    r170 = series["sh588170"]
    amts = [r["amt"] for r in r170]
    cur = r170[-1]
    a20 = [mean([r["amt"] for r in r170[i - 19:i + 1]]) for i in range(19, len(r170))]
    a250 = amts[-250:]
    a20_250 = a20[-250:]
    roll5 = mean([r["amt"] for r in r170[-5:]])
    roll20 = mean([r["amt"] for r in r170[-20:]])
    roll60 = mean([r["amt"] for r in r170[-60:]])
    hi_all = max(r["h"] for r in r170)
    hi120 = max(r["h"] for r in r170[-120:])
    hi60 = max(r["h"] for r in r170[-60:])
    ma = lambda n: mean([r["c"] for r in r170[-n:]])
    closes = [r["c"] for r in r170]
    # 地量事件：当日成交额处于滚动 250 日后 20%/30% 分位以下（30% 保证样本量）
    thr_amt, thr_amt30 = q(a250, 0.2), q(a250, 0.3)
    thr_a20, thr_a2030 = q(a20_250, 0.2), q(a20_250, 0.3)
    ev_amt = dedup_events([i for i, r in enumerate(r170) if i >= 250 and r["amt"] <= thr_amt30], 10)
    ev_a20 = dedup_events([i for i in range(250, len(r170)) if a20[i - 19] <= thr_a2030], 10)
    # 量比 < 0.5（当日量 / 前20日均量）
    ev_ratio = dedup_events([i for i in range(20, len(r170))
                             if r170[i]["amt"] < 0.5 * mean([r["amt"] for r in r170[i - 20:i]])], 10)
    # 12-28 QMT 分时只到 13:24（145/240 根），半日成交额不可直接与全日比
    half_day = len([b for b in (AB.load_days(AB.H1, 100).get(cur["date"]) or [])]) < 200
    vol_floor = {
        "date": cur["date"], "close": cur["c"], "amount_yuan": round(cur["amt"]),
        "partial_day": half_day,
        "amount_est_full_day": round(cur["amt"] / 0.65) if half_day else round(cur["amt"]),
        "amount_pct_all": pct_rank(cur["amt"], amts), "amount_pct_250": pct_rank(cur["amt"], a250),
        "amount_vs_ma5": round(cur["amt"] / roll5, 2), "amount_vs_ma20": round(cur["amt"] / roll20, 2),
        "amount_vs_ma60": round(cur["amt"] / roll60, 2),
        "close_pct_all": pct_rank(cur["c"], closes),
        "drawdown_from_hi_all": round((cur["c"] / hi_all - 1) * 100, 2),
        "drawdown_from_hi120": round((cur["c"] / hi120 - 1) * 100, 2),
        "drawdown_from_hi60": round((cur["c"] / hi60 - 1) * 100, 2),
        "ma20": ma(20), "ma60": ma(60), "ma120": ma(120),
        "thr_amt_20pct": round(thr_amt), "thr_amt_30pct": round(thr_amt30),
        "thr_a20_20pct": round(thr_a20), "thr_a20_30pct": round(thr_a2030),
        "events_amt": len(ev_amt), "event_dates_amt": [r170[i]["date"] for i in ev_amt],
        "stats_amt": event_stats(r170, ev_amt),
        "events_a20": len(ev_a20), "event_dates_a20": [r170[i]["date"] for i in ev_a20],
        "stats_a20": event_stats(r170, ev_a20),
        "events_ratio05": len(ev_ratio), "event_dates_ratio05": [r170[i]["date"] for i in ev_ratio],
        "stats_ratio05": event_stats(r170, ev_ratio),
        "sample_warning": "事件样本 <8 仅作参考，不能当规则",
    }
    print("588170 地量: 当日成交 %.2f亿（%s）/ 250日分位 %.1f%% / 20日均量 %.2f亿 (%.2fx) / 距历史高 %.1f%% / 价分位 %.1f%%"
          % (cur["amt"] / 1e8, "半日，折算全日约 %.2f亿" % (vol_floor["amount_est_full_day"] / 1e8) if half_day else "全日",
             vol_floor["amount_pct_250"], roll20 / 1e8,
             cur["amt"] / roll20, vol_floor["drawdown_from_hi_all"], vol_floor["close_pct_all"]))
    for nm, ev in (("单日地量30%分位", ev_amt), ("20日均量地量30%分位", ev_a20), ("量比<0.5", ev_ratio)):
        st = event_stats(r170, ev, (5, 20, 60))
        print("  %s n=%d %s" % (nm, len(ev), [r170[i]["date"] for i in ev][:8]))
        for h, v in st.items():
            print("    +%sd: 中位%+.1f%% 胜%.0f%% 期间最大回撤中位%.1f%% 跌超5%%概率%.0f%% 反抽5%%概率%.0f%%"
                  % (h, v["ret_med"], v["win"], v["dd_med"], v["dip5_prob"], v["rebound5_prob"]))

    # ③ 上证 3200~3400 情景（2005 起）
    sse = [r for r in series["sh000001"] if r["date"] >= "2005-01-01"]
    by_b = collections.defaultdict(list)
    for i, r in enumerate(sse):
        by_b[sse_bucket(r["c"])].append(i)
    sse_buckets = {}
    for b, ids in by_b.items():
        sse_buckets[b] = {"days": len(ids), "years": sorted({sse[i]["date"][:4] for i in ids}),
                          "fwd": event_stats(sse, ids, (20, 60, 120, 250))}
        f60 = sse_buckets[b]["fwd"].get("60", {})
        print("上证 %-10s n=%4d 天 | 60日中位%+.1f%% 胜%.0f%% 60日回撤>5%%概率%.0f%% 反抽5%%概率%.0f%%"
              % (b, len(ids), f60.get("ret_med", 0), f60.get("win", 0),
                 f60.get("dip5_prob", 0), f60.get("rebound5_prob", 0)))
    # 去重事件：跌破 3400 / 跌破 3200 / 从上方进入 3400~3600
    into_3400 = dedup_events([i for i in range(1, len(sse))
                              if sse[i - 1]["c"] >= 3400 and 3200 <= sse[i]["c"] < 3400], 20)
    below_3200 = dedup_events([i for i in range(1, len(sse))
                               if sse[i - 1]["c"] >= 3200 and sse[i]["c"] < 3200], 20)
    into_3600 = dedup_events([i for i in range(1, len(sse))
                              if sse[i - 1]["c"] >= 3600 and 3400 <= sse[i]["c"] < 3600], 20)
    sse_events = {
        "into_3200_3400": {"n": len(into_3400), "dates": [sse[i]["date"] for i in into_3400],
                           "fwd": event_stats(sse, into_3400, (20, 60, 120, 250))},
        "break_below_3200": {"n": len(below_3200), "dates": [sse[i]["date"] for i in below_3200],
                             "fwd": event_stats(sse, below_3200, (20, 60, 120, 250))},
        "into_3400_3600": {"n": len(into_3600), "dates": [sse[i]["date"] for i in into_3600],
                           "fwd": event_stats(sse, into_3600, (20, 60, 120, 250))},
    }
    for en, ev in sse_events.items():
        f60 = ev["fwd"].get("60", {})
        print("  事件 %-18s n=%2d | 60日中位%+.1f%% 胜%.0f%% 回撤>5%%%.0f%% 反抽5%%%.0f%%"
              % (en, ev["n"], f60.get("ret_med", 0), f60.get("win", 0),
                 f60.get("dip5_prob", 0), f60.get("rebound5_prob", 0)))
    cur_sse = series["sh000001"][-1]["c"]
    # 从当前位置 3553 起，历史同区间(3400~3600) 在 60/120/250 日内触及 3400 / 3200 概率
    hit_prob = {}
    for h in (60, 120, 250):
        vals = [fwd_stats(sse, i, h) for i in by_b["3400~3600"]]
        vals = [v for v in vals if v]
        hit_prob[str(h)] = {
            "n": len(vals),
            "hit_3400": round(100.0 * sum(1 for v in vals if v["min"] <= (3400 / cur_sse - 1) * 100) / len(vals), 1),
            "hit_3200": round(100.0 * sum(1 for v in vals if v["min"] <= (3200 / cur_sse - 1) * 100) / len(vals), 1),
            "rebound5": round(100.0 * sum(1 for v in vals if v["max"] >= 5.0) / len(vals), 1),
        }
    print("上证当前 %.2f（距3400 %.1f%% / 距3200 %.1f%%），3400~3600 历史触发概率 %s"
          % (cur_sse, (3400 / cur_sse - 1) * 100, (3200 / cur_sse - 1) * 100, hit_prob))

    # ④ 长持路径（科创50 与 588170）
    hold = {}
    for key, rows in (("sh000688", series["sh000688"]), ("sh588170", r170)):
        hold[key] = {}
        for h in (20, 60, 120, 250, 500):
            vals = [fwd_stats(rows, i, h) for i in range(0, len(rows) - h)]
            vals = [v for v in vals if v]
            if not vals:
                continue
            hold[key][str(h)] = {"n": len(vals), "ret_mean": mean([v["ret"] for v in vals]),
                                 "ret_med": q([v["ret"] for v in vals], 0.5),
                                 "win": win_rate([v["ret"] for v in vals]),
                                 "dd_med": q([v["min"] for v in vals], 0.5),
                                 "dd_p10": q([v["min"] for v in vals], 0.1),
                                 "up_p90": q([v["max"] for v in vals], 0.9)}
        print("%s 长持:" % key,
              {h: "n=%d 中位%+.1f%% 胜%.0f%% 期间中位回撤%.1f%%" %
               (v["n"], v["ret_med"], v["win"], v["dd_med"]) for h, v in hold[key].items()})

    # 持仓事实
    hold_rec = {}
    hp = os.path.join(ROOT, "data", "holdings.json")
    if os.path.isfile(hp):
        for h in json.load(open(hp, encoding="utf-8")):
            if str(h.get("code"))[-6:] == "588170":
                hold_rec = h
                break
    qty = int(hold_rec.get("qty") or 0)
    cost = float(hold_rec.get("avg") or hold_rec.get("cost") or 0)
    pos = {"qty": qty, "can_use": int(hold_rec.get("can_use") or 0), "cost": cost,
           "close_qmt_1m": round([b["c"] for b in (AB.load_days(AB.H1, 100)
                                                   .get("20261228") or [])][-1], 4)
           if AB.load_days(AB.H1, 100).get("20261228") else None,
           "close_daily": cur["c"],
           "market_value": round(qty * cur["c"]),
           "pnl": round(qty * (cur["c"] - cost), 2),
           "pnl_pct": round((cur["c"] / cost - 1) * 100, 2) if cost else 0.0}

    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
           "name": "588170 持仓管理与滚动仓位统计支持（QMT 分时 + 主库日线）",
           "cmd": "python smalltools/bt/sa588170_hold_plan_stats.py",
           "data": {"1m": "data/minute_history/YYYYMMDD.json (QMT 60s DAT)",
                    "5m": "data/minute_history_5m/YYYYMMDD.json (QMT 300s DAT)",
                    "daily": "data/kline_store.json 单键提取（sh588170/sh000001/sh000688）",
                    "holding": "data/holdings.json"},
           "n": {"1m_days": len(d1), "5m_days": len(d5),
                 "sh588170_bars": len(r170), "sse_bars_2005plus": len(sse),
                 "grid": len(grid)},
           "position": pos,
           "scheme_A_grid": grid, "scheme_A_robust_top5": robust[:5], "scheme_A_oos": oos,
           "volume_price_floor": vol_floor,
           "sse_buckets": sse_buckets, "sse_events": sse_events,
           "sse_from_current": {"close": cur_sse, "hit_prob": hit_prob},
           "long_hold": hold,
           "conclusion": "见 docs/量化统计与算法手册.md §280"}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved:", OUT)


if __name__ == "__main__":
    main()
