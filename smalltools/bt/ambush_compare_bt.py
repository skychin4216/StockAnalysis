# -*- coding: utf-8 -*-
"""股池埋伏各口径「准确率 / 盈亏比」横向回测（2026-12-24 用户诉求）。

对比口径（同一套日线、同一前向窗口，信号日收盘为入场价）：
  · 共振埋伏(完整)  = 近5日出现 ≥3 个不同指标同日买共振 + 买日无 ≥2 卖共振 + 趋势闸 + 共振有效性过滤
                      （与 `resonance_ambush.scan` 生产口径同源：_signal_points/trend_gate/eval_effectiveness）
  · 共振≥3(仅) / +卖过滤 / +趋势闸 / +有效性 / 完整
  · MACD绿翻红（近3日金叉+当前红柱）
  · 抄底（连跌≥5 等，AmbushRank 口径）
  · 五条件：波段低吸 / 波段高抛 / 上升优先 / 下降优先 / wave谷双拐（PC 同口径镜像）
前向：D+1~D+5 每日最高/最低相对信号日收盘；D+5 收盘收益；胜率=收盘>0；盈亏比=均盈利/|均亏损|。
去重：同一股票 5 个交易日内同口径信号只计一次（防同簇重复）。
用法：python smalltools/bt/ambush_compare_bt.py [--start 2016-01-01] [--step 1]
输出：data/stats_archive/ambush_compare_bt.json
"""
import argparse
import collections
import datetime
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

from kline import kline_store as K                    # noqa: E402
from resonance.resonance_signals import _signal_points  # noqa: E402
from screen import trend_gate as TG                   # noqa: E402
from resonance import resonance_trade as RT           # noqa: E402
from bt.ambush_signal_bt import macd_flags            # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "ambush_compare_bt.json")
FUT = 5
DEDUP = 5


def _rsi6(c, i):
    if i < 7:
        return 50.0
    g = l = 0.0
    for k in range(i - 5, i + 1):
        d = c[k] - c[k - 1]
        if d > 0:
            g += d
        else:
            l -= d
    if l == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + (g / 6.0) / (l / 6.0))


def _is_stock(code):
    c = str(code or "")
    if c.startswith(("sh000", "sz399", "bj899", "bj8")):
        return False
    if len(c) >= 4 and c[2:4] in ("51", "15", "16", "56", "58"):
        return False
    return True


def _ret_of(closes, highs, lows, t):
    """信号日 t 收盘 → 前向 D+1..D+5（不足返回 None）。"""
    n = len(closes)
    if t + FUT >= n or closes[t] <= 0:
        return None
    e = closes[t]
    hi = [highs[t + k] / e - 1.0 for k in range(1, FUT + 1)]
    lo = [lows[t + k] / e - 1.0 for k in range(1, FUT + 1)]
    c5 = closes[t + FUT] / e - 1.0
    if abs(c5) > 0.6 or max(hi) > 0.8:
        return None
    return {"c5": c5 * 100.0, "hi": hi, "lo": lo,
            "maxhi": max(hi) * 100.0, "minlo": min(lo) * 100.0,
            "d_hi": [x * 100.0 for x in hi]}


def _agg(rows):
    if not rows:
        return {"n": 0}
    c5 = [r["c5"] for r in rows]
    wins = [x for x in c5 if x > 0]
    losses = [x for x in c5 if x <= 0]
    aw = sum(wins) / len(wins) if wins else 0.0
    al = abs(sum(losses) / len(losses)) if losses else 0.0
    mh = [r["maxhi"] for r in rows]
    ml = [r["minlo"] for r in rows]
    ds = [r["d_hi"] for r in rows]
    out = {
        "n": len(rows),
        "win5_pct": round(100.0 * len(wins) / len(c5), 1),
        "avg5_pct": round(sum(c5) / len(c5), 2),
        "pf": round(aw / al, 2) if al > 1e-9 else None,
        "avg_win_pct": round(aw, 2), "avg_loss_pct": round(-al, 2),
        "maxhi_avg": round(sum(mh) / len(mh), 2),
        "maxhi_ge1_pct": round(100.0 * sum(1 for x in mh if x >= 1.0) / len(mh), 1),
        "maxhi_ge3_pct": round(100.0 * sum(1 for x in mh if x >= 3.0) / len(mh), 1),
        "maxhi_ge5_pct": round(100.0 * sum(1 for x in mh if x >= 5.0) / len(mh), 1),
        "minlo_avg": round(sum(ml) / len(ml), 2),
        "d_hi_avg": [round(sum(r[k] for r in ds) / len(ds), 2) for k in range(FUT)],
    }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--max-codes", type=int, default=0)
    a = ap.parse_args()
    t0 = time.time()
    store = K.load_store_sanitized()[0]
    codes = [c for c in store if _is_stock(c) and len(store[c].get("snaps") or []) >= 150]
    if a.max_codes:
        codes = codes[:a.max_codes]
    rows = collections.defaultdict(list)
    ev = collections.defaultdict(int)
    for ci, code in enumerate(codes):
        raw = store[code].get("snaps") or []
        snaps = [s for s in raw if float(s.get("close") or 0) > 0
                 and float(s.get("high") or 0) > 0 and float(s.get("low") or 0) > 0]
        n = len(snaps)
        if n < 150:
            continue
        closes = [float(s["close"]) for s in snaps]
        highs = [float(s["high"]) for s in snaps]
        lows = [float(s["low"]) for s in snaps]
        vols = [float(s.get("volume") or 0) for s in snaps]
        dates = [str(s.get("date") or "")[:10] for s in snaps]
        try:
            sig = _signal_points(snaps)
        except Exception:  # noqa: BLE001
            continue
        buy_cnt = collections.Counter()
        sell_cnt = collections.Counter()
        for _name, (bs, ss) in sig.items():
            for i in set(bs):
                buy_cnt[i] += 1
            for i in set(ss):
                sell_cnt[i] += 1
        # OBV / 均线 / BOLL / WR（五条件用）
        obv = [0.0] * n
        for i in range(1, n):
            obv[i] = obv[i - 1] + (vols[i] if closes[i] > closes[i - 1] else
                                   (-vols[i] if closes[i] < closes[i - 1] else 0.0))
        ma5 = [sum(closes[i - 4:i + 1]) / 5 for i in range(n)] if n >= 5 else [0.0] * n
        ma20 = [sum(closes[i - 19:i + 1]) / 20 if i >= 19 else 0.0 for i in range(n)]
        ma60 = [sum(closes[i - 59:i + 1]) / 60 if i >= 59 else 0.0 for i in range(n)]
        sd20 = [0.0] * n
        for i in range(19, n):
            m = ma20[i]
            sd20[i] = (sum((x - m) ** 2 for x in closes[i - 19:i + 1]) / 20.0) ** 0.5
        hh10 = [0.0] * n
        ll10 = [0.0] * n
        for i in range(10, n):
            hh10[i] = max(highs[i - 10:i + 1])
            ll10[i] = min(lows[i - 10:i + 1])
        rsi6 = [0.0] * n
        # 逐日状态
        last_ev = {}
        last_dd = {}
        m_plain, _m_low = macd_flags(closes)

        def add(name, t, extra_key=None):
            k = extra_key or name
            prev = last_dd.get(k, -999)
            if t - prev < DEDUP:
                return
            r = _ret_of(closes, highs, lows, t)
            if r is None:
                return
            last_dd[k] = t
            rows[name].append(r)
            ev[name] += 1

        for t in range(80, n - FUT, max(1, a.step)):
            if dates[t] < a.start:
                continue
            # 基础指标
            bc = buy_cnt.get(t, 0)
            sc = sell_cnt.get(t, 0)
            # ── 共振埋伏系 ──
            if bc >= 3:
                prev = last_ev.get("reso_cluster", -999)
                if t - prev >= DEDUP:
                    last_ev["reso_cluster"] = t
                    add("①共振≥3(仅)", t, "r_all")
                    nosell = sc < 2
                    if nosell:
                        add("②共振+卖过滤", t, "r_ns")
                    win = snaps[max(0, t - 79):t + 1]
                    trend_ok = False
                    try:
                        trend_ok = bool(TG.evaluate(win)[0])
                    except Exception:  # noqa: BLE001
                        trend_ok = False
                    eff_ok = True
                    if nosell:
                        try:
                            _avg, _wr, en, valid = RT.eval_effectiveness(
                                win, min_strong=3, max_hold=10, code=code)
                            eff_ok = not (en >= 2 and not valid)
                        except Exception:  # noqa: BLE001
                            eff_ok = True
                    if nosell and trend_ok:
                        add("③共振+趋势闸", t, "r_tr")
                    if nosell and eff_ok:
                        add("④共振+有效性", t, "r_eff")
                    if nosell and trend_ok and eff_ok:
                        add("⑤共振埋伏(完整)", t, "r_full")
            # ── MACD 绿翻红 ──
            if t in m_plain:
                add("⑥MACD绿翻红", t)
            # ── 抄底 ──
            streak = 0
            for k in range(t, max(0, t - 15), -1):
                if closes[k] < closes[k - 1]:
                    streak += 1
                else:
                    break
            base_i = t - streak
            drop = (closes[t] / closes[base_i] - 1.0) * 100.0 if base_i >= 0 and closes[base_i] > 0 else 0.0
            rsi6[t] = _rsi6(closes, t)
            dip = (streak >= 5 or (streak >= 4 and drop <= -10 and rsi6[t] <= 30)
                   or (streak >= 4 and drop <= -8))
            if dip:
                add("⑦抄底", t)
            # ── 五条件 ──
            if t >= 25:
                m, sd = ma20[t], sd20[t]
                if sd > 1e-9:
                    up, dn = m + 2 * sd, m - 2 * sd
                    wr = (hh10[t] - closes[t]) / (hh10[t] - ll10[t]) * 100.0 if hh10[t] > ll10[t] else 50.0
                    if closes[t] <= dn * 1.01 and wr >= 75 and rsi6[t] >= 0:
                        add("⑧波段低吸", t)
                    if closes[t] >= up * 0.99 and wr <= 25:
                        add("⑨波段高抛", t)
                    if ma5[t] > ma20[t] > ma60[t] and closes[t] > ma5[t]:
                        add("⑩上升优先", t)
                    if ma5[t] < ma20[t] < ma60[t] and closes[t] < ma5[t]:
                        add("⑪下降优先", t)
                    if (t >= 4 and closes[t - 1] <= dn and closes[t] > dn
                            and obv[t] > obv[t - 1] and obv[t - 1] <= min(obv[t - 4:t])
                            and bc >= 3):
                        add("⑫wave谷双拐", t)
        if (ci + 1) % 100 == 0:
            print("  ... %d/%d (%.0fs)" % (ci + 1, len(codes), time.time() - t0), flush=True)
    out_rows = {k: _agg(v) for k, v in rows.items()}
    ranked = sorted(out_rows.items(),
                    key=lambda kv: (-(kv[1].get("win5_pct") or 0), -(kv[1].get("pf") or 0)))
    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "start": a.start, "step": a.step,
           "codes": len(codes), "cmd": "python smalltools/bt/ambush_compare_bt.py --start %s" % a.start,
           "method": "信号日收盘入场；D+1~D+5 最高/最低相对信号日收盘；D+5 收盘胜率/均值/盈亏比",
           "rows": out_rows,
           "ranking": [{"name": k, "n": v.get("n"), "win5_pct": v.get("win5_pct"),
                        "avg5_pct": v.get("avg5_pct"), "pf": v.get("pf"),
                        "maxhi_avg": v.get("maxhi_avg"),
                        "maxhi_ge3_pct": v.get("maxhi_ge3_pct")}
                       for k, v in ranked]}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n=== 股池埋伏各口径对比（%s 起，n=%d 只）===" % (a.start, len(codes)))
    print("%-20s %7s %8s %8s %6s %8s %8s" % ("口径", "n", "D+5胜率", "D+5均", "盈亏比", "期高均", "≥3%hit"))
    for r in doc["ranking"]:
        print("%-20s %7s %8s %8s %6s %8s %8s" % (
            r["name"], r["n"], r["win5_pct"], r["avg5_pct"], r["pf"],
            r["maxhi_avg"], r["maxhi_ge3_pct"]))
    print("耗时 %.0fs -> %s" % (time.time() - t0, OUT))


if __name__ == "__main__":
    main()
