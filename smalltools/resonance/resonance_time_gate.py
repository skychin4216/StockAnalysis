# -*- coding: utf-8 -*-
"""共振信号「时间差」口径（2026-12-26 用户修正）。

用户口径（纠正早前「整天反向=0」）：
  · 不是要求整个交易日买点=0 / 卖点=0，而是**出现买共振 / 卖共振的那个时刻**，
    在自定义时间差 Δ 内没有反向信号（买共振时 Δ 内卖点=0；卖共振时 Δ 内买点=0）；
  · 过了 Δ 之后，同一交易日可以同时存在买点和卖点，只是发生时刻不同——
    后发生的反向信号属于另一段日内节奏，不 retroactively 否决先前的共振，
    而是作为独立的退出/反T信号。

实现：
  · TIME_DELTA_MIN 默认 10 分钟（≈2×5min K 周期；可用环境变量 RES_TIME_DELTA_MIN 覆盖）；
  · 分钟级信号取自 QMT 60s DAT 重采样到 BAR_MIN 分钟 K，复用
    `resonance.resonance_signals._signal_points` 的 7 信号同判据；
  · `timed_resonance(events, delta)` 返回某日全部有效/失效共振簇（含时刻与买卖数）；
  · `--calibrate CODE` 在分钟历史上标定不同 Δ 的区分度（前向 30/60min 收益），
    产物 `data/stats_archive/resonance_time_delta_<code>.json`。

用法：
  python smalltools/resonance/resonance_time_gate.py --calibrate 588170
"""
from __future__ import print_function

import argparse
import collections
import datetime
import json
import math
import os
import statistics
import struct
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from resonance.resonance_signals import _signal_points  # noqa: E402

# 2026-12-26 标定：Δ≈2×K线周期最优（5min K→10min、15min K→30min）；
# Δ 过大时同日反向信号必然落进窗口，有效簇被杀光；Δ 过小则区分度不足。
TIME_DELTA_MIN = int(os.environ.get("RES_TIME_DELTA_MIN") or "10")
BAR_MIN = 5
MIN_STRONG = 3


def _wall_min(hm):
    return (hm // 100) * 60 + hm % 100


def load_minute_series(code="588170", market="SH", bar_min=BAR_MIN):
    """读 QMT 60s DAT，重采样成 bar_min 分钟 K 序列；每条带 day / hm / wall_min。"""
    p = os.path.join(os.environ.get("QMT_HOME", r"D:/QMT"), "datadir", market, "60",
                     "%s.DAT" % code)
    if not os.path.isfile(p):
        return []
    data = open(p, "rb").read()
    n = (len(data) - 8) // 64
    epoch = datetime.datetime(1970, 1, 1)
    by_bucket = collections.OrderedDict()
    for i in range(n):
        t, o, h, l, c = struct.unpack_from("<5i", data, 8 + i * 64)
        v = struct.unpack_from("<i", data, 8 + i * 64 + 24)[0]
        dt = epoch + datetime.timedelta(seconds=t + 8 * 3600)
        hm = dt.hour * 100 + dt.minute
        if not (930 <= hm <= 1130 or 1300 <= hm <= 1500):
            continue
        o, h, l, c = o / 1000.0, h / 1000.0, l / 1000.0, c / 1000.0
        if min(o, h, l, c) <= 0:
            continue
        day = dt.strftime("%Y-%m-%d")
        m = _wall_min(hm)
        bk = (day, (m // bar_min) * bar_min)
        bar = by_bucket.setdefault(bk, {"date": day, "minute": (m // bar_min) * bar_min,
                                        "hm": (bk[1] // 60) * 100 + bk[1] % 60,
                                        "o": o, "h": h, "l": l, "c": c, "v": v})
        bar["h"] = max(bar["h"], h)
        bar["l"] = min(bar["l"], l)
        bar["c"] = c
        bar["v"] += max(0, v)
    return list(by_bucket.values())


def signal_events(bars):
    """返回逐日事件 [(day, [(minute, side, sig), ...])]。复用 7 信号日线同判据。"""
    snaps = [{"close": b["c"], "high": b["h"], "low": b["l"], "volume": b["v"]} for b in bars]
    sig = _signal_points(snaps)
    by_day = collections.defaultdict(list)
    for name, (bs, ss) in sig.items():
        for i in bs:
            if 0 <= i < len(bars):
                b = bars[i]
                by_day[b["date"]].append((b["minute"], "buy", name))
        for i in ss:
            if 0 <= i < len(bars):
                b = bars[i]
                by_day[b["date"]].append((b["minute"], "sell", name))
    out = []
    for d in sorted(by_day):
        out.append((d, sorted(by_day[d], key=lambda x: (x[0], x[1], x[2]))))
    return out


def timed_resonance(events, delta=TIME_DELTA_MIN, min_strong=MIN_STRONG):
    """在 ±delta 分钟窗口内判共振：同向不同信号>=min_strong 且反向信号=0 才算有效。

    同一交易日内超过 delta 的反向信号**不否决**本簇（只作为另一时刻的独立信号）。
    @return list of dict(day, t_min, side, same_n, opp_n, ok, reason)
    """
    out = []
    for day, evs in events:
        seen = set()
        for t, side, name in evs:
            opp = "sell" if side == "buy" else "buy"
            win = [e for e in evs if abs(e[0] - t) <= delta]
            same = sorted({e[2] for e in win if e[1] == side})
            opposite = sorted({e[2] for e in win if e[1] == opp})
            key = (t, side, tuple(same))
            if key in seen or len(same) < min_strong:
                continue
            seen.add(key)
            ok = (len(opposite) == 0)
            out.append({
                "day": day, "t_min": t, "side": side,
                "same_n": len(same), "opp_n": len(opposite), "ok": ok,
                "same": same, "opposite": opposite,
                "reason": "有效(±%d分钟内反向=0)" % delta if ok else
                          "失效(±%d分钟内反向%d个:%s)" % (delta, len(opposite), ",".join(opposite)),
            })
    return out


def _fwd_ret(bars_by_day, day, t_min, horizon_min, side):
    """共振时刻到 +horizon_min 分钟的收益%（buy 取正向，sell 取反向 = 下跌为盈利）。"""
    bars = bars_by_day.get(day) or []
    base = next((b["c"] for b in bars if b["minute"] >= t_min), None)
    if not base:
        return None
    end = next((b["c"] for b in bars if b["minute"] >= t_min + horizon_min), bars[-1]["c"])
    r = (end / base - 1.0) * 100.0
    return r if side == "buy" else -r


def _stats(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0}
    wins = [x for x in xs if x > 0]
    losses = [x for x in xs if x <= 0]
    avg_w = statistics.mean(wins) if wins else 0.0
    avg_l = statistics.mean(losses) if losses else 0.0
    return {
        "n": len(xs), "win_pct": round(len(wins) / len(xs) * 100.0, 1),
        "avg_pct": round(statistics.mean(xs), 3),
        "median_pct": round(statistics.median(xs), 3),
        "payoff_ratio": round(avg_w / abs(avg_l), 2) if avg_l < 0 else 0.0,
        "profit_factor": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else 99.0,
    }


def calibrate(code="588170", market="SH", deltas=(5, 8, 10, 12, 15, 30, 45, 60), bar_min=BAR_MIN):
    bars = load_minute_series(code, market, bar_min)
    if not bars:
        raise RuntimeError("无分钟 DAT：%s/%s/60/%s.DAT" % (market, code, code))
    by_day = collections.defaultdict(list)
    for b in bars:
        by_day[b["date"]].append(b)
    evs = signal_events(bars)
    res = {"code": code, "bar_min": bar_min, "days": len(evs),
           "window": [evs[0][0], evs[-1][0]], "deltas": {}}
    for delta in deltas:
        clusters = timed_resonance(evs, delta=delta)
        by_grp = collections.defaultdict(lambda: {"fwd30": [], "fwd60": [], "fwd_close": []})
        same_day_opp_allowed = 0
        for c in clusters:
            key = ("有效" if c["ok"] else "失效(时间差内反向)")
            for h, k in ((30, "fwd30"), (60, "fwd60")):
                by_grp[key][k].append(_fwd_ret(by_day, c["day"], c["t_min"], h, c["side"]))
            day_bars = by_day.get(c["day"]) or []
            end_c = day_bars[-1]["c"] if day_bars else 0
            base = next((b["c"] for b in day_bars if b["minute"] >= c["t_min"]), 0)
            if base and end_c:
                r = (end_c / base - 1.0) * 100.0
                by_grp[key]["fwd_close"].append(r if c["side"] == "buy" else -r)
        # 同一交易日存在反向信号、但落在 delta 之外 → 仍被判定为有效簇的数量
        for day, devents in evs:
            for c in clusters:
                if c["day"] != day or not c["ok"]:
                    continue
                opp = "sell" if c["side"] == "buy" else "buy"
                if any(e[1] == opp and abs(e[0] - c["t_min"]) > delta for e in devents):
                    same_day_opp_allowed += 1
        res["deltas"][str(delta)] = {
            "clusters": len(clusters),
            "valid": sum(1 for c in clusters if c["ok"]),
            "invalidated": sum(1 for c in clusters if not c["ok"]),
            "same_day_opposite_outside_delta_valid": same_day_opp_allowed,
            "groups": {k: {h: _stats(v[h]) for h in ("fwd30", "fwd60", "fwd_close")}
                       for k, v in by_grp.items()},
        }
    res["recommended_delta_min"] = TIME_DELTA_MIN
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibrate", default="588170")
    ap.add_argument("--market", default="SH")
    ap.add_argument("--bar-min", type=int, default=BAR_MIN)
    a = ap.parse_args()
    doc = calibrate(a.calibrate, a.market, bar_min=a.bar_min)
    out = os.path.join(ROOT, "data", "stats_archive",
                       "resonance_time_delta_%s.json" % a.calibrate)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("days=%d bar=%dmin window=%s~%s" % (doc["days"], a.bar_min, *doc["window"]))
    for k, v in doc["deltas"].items():
        print("\nΔ=%s min｜簇=%d 有效=%d 失效=%d 同日Δ外反向仍有效=%d"
              % (k, v["clusters"], v["valid"], v["invalidated"],
                 v["same_day_opposite_outside_delta_valid"]))
        for g, gs in v["groups"].items():
            print("  %-16s fwd30 n=%-3d win%5.1f%% avg%+6.3f%% | fwd60 n=%-3d win%5.1f%% avg%+6.3f%% | close n=%-3d avg%+6.3f%% PF%s"
                  % (g, gs["fwd30"]["n"], gs["fwd30"].get("win_pct", 0), gs["fwd30"].get("avg_pct", 0),
                     gs["fwd60"]["n"], gs["fwd60"].get("win_pct", 0), gs["fwd60"].get("avg_pct", 0),
                     gs["fwd_close"]["n"], gs["fwd_close"].get("avg_pct", 0),
                     gs["fwd_close"].get("profit_factor", 0)))
    print("saved:", out)


if __name__ == "__main__":
    main()
