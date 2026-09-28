# -*- coding: utf-8 -*-
"""XML 长线 止损单 vs 持有到期/止盈单 的买入日特征画像（R1+R2 近两年）。

目标：在买入端找「会触发止损的假信号」可识别特征，把止损率 17-28% 压下来，
让剩余持仓接近「持有到期单 85-91% 胜率」的纯度。
"""
import bisect
import json
import math
import os
import statistics
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "smalltools"))
from _full_cycle_backtest import load_cache  # noqa: E402

cache = load_cache()
STATE_CN = {"BULLISH": "牛", "OSCILLATION": "震荡", "BEARISH": "熊", "CRASH": "崩"}
WANT = {"止损": 1, "持有到期": 0, "止盈": 0}


def feats(code, buy):
    ent = cache.get(code)
    if not ent:
        return None
    snaps = ent.get("snaps") or []
    dates = [s["date"] for s in snaps]
    i = bisect.bisect_left(dates, buy)
    if i <= 0 or i >= len(dates):
        return None
    seg = snaps[max(0, i - 260):i]  # 买入前的窗口（不含当日）
    if len(seg) < 30:
        return None
    closes = [s["close"] for s in seg]
    highs = [s["high"] for s in seg]
    vols = [s.get("volume") or 0 for s in seg]
    c0 = closes[-1]
    if c0 <= 0:
        return None

    def ma(n):
        return sum(closes[-n:]) / n if len(closes) >= n else None

    def ret_n(n):
        return (c0 / closes[-1 - n] - 1) * 100 if len(closes) > n and closes[-1 - n] > 0 else None

    def std_n(n):
        seg2 = closes[-n - 1:]
        if len(seg2) < 4:
            return None
        rs = []
        for a, b in zip(seg2, seg2[1:]):
            if a > 0:
                rs.append((b / a - 1) * 100)
        return statistics.pstdev(rs) if len(rs) >= 4 else None

    ma250, ma60, ma20 = ma(250), ma(60), ma(20)
    f = {
        "bias250": (c0 / ma250 - 1) * 100 if ma250 else None,       # 年线乖离
        "bias60": (c0 / ma60 - 1) * 100 if ma60 else None,
        "mom20": ret_n(20),
        "mom60": ret_n(60),
        "dist_high20": (c0 / max(highs[-20:]) - 1) * 100,            # 距20日高
        "dd_peak60": (min(closes[-60:]) / max(highs[-60:]) - 1) * 100,  # 60日最深回撤
        "vol20": std_n(20),
        "turnover": sum(vols[-20:]) / (sum(vols) / max(1, len(vols))),
    }
    # 年线上/下
    if ma250:
        f["above250"] = 1 if c0 > ma250 else 0
    return f


def load_trades(jf, pk):
    d = json.load(open(os.path.join(HERE, jf), encoding="utf-8"))
    return (d.get("trades") or {}).get("xml", {}).get(pk) or []


def main():
    rows = []  # (label, state, feat)
    for jf in ("wf_R1_2324.json", "wf_R2_2526.json"):
        for t in load_trades(jf, "long"):
            lab = WANT.get(t.get("reason"))
            if lab is None:
                continue
            f = feats(t.get("code"), t.get("buy"))
            if f is None:
                continue
            rows.append((lab, t.get("state"), f, t.get("reason"), t.get("name"), t.get("code"), t.get("buy"), t.get("ret")))

    g0 = [r for r in rows if r[0] == 0]
    g1 = [r for r in rows if r[0] == 1]
    print("XML 长线 近两年(R1+R2) 画像：到期/止盈组 n=%d，止损组 n=%d" % (len(g0), len(g1)))
    keys = ["bias250", "bias60", "mom20", "mom60", "dist_high20", "dd_peak60", "vol20", "turnover", "above250"]

    def col(xs, k):
        v = [r[2][k] for r in xs if r[2].get(k) is not None]
        return v

    print("\n%-12s | %8s %8s %8s | %8s %8s %8s" % ("特征", "到期p50", "到期均", "到期>=", "止损p50", "止损均", "止损>="))
    for k in keys:
        a = col(g0, k)
        b = col(g1, k)
        if not a or not b:
            continue
        ap, bp = statistics.median(a), statistics.median(b)
        # 阈值尝试: >0 (年线上方) / 分位边界
        am, bm = sum(a) / len(a), sum(b) / len(b)
        # 用「>0」或「<0」这种可操作门做命中率
        if k == "above250":
            a1 = sum(1 for x in a if x > 0) / len(a) * 100
            b1 = sum(1 for x in b if x > 0) / len(b) * 100
            print("%-12s | %8.1f %8.1f %7.0f%% | %8.1f %8.1f %7.0f%%  (年线上方占比)" % (k, ap, bm if False else am, a1, bp, bm, b1))
        else:
            a1 = sum(1 for x in a if x > 0) / len(a) * 100
            b1 = sum(1 for x in b if x > 0) / len(b) * 100
            print("%-12s | %8.2f %8.2f %7.0f%% | %8.2f %8.2f %7.0f%%" % (k, ap, am, a1, bp, bm, b1))

    # 状态分布
    from collections import Counter
    print("\n状态分布:")
    for lab, name in ((0, "到期/止盈"), (1, "止损")):
        c = Counter(r[1] for r in (g0 if lab == 0 else g1))
        print("  %-8s %s" % (name, {k: v for k, v in c.items()}))

    # 组合门槛粗筛：年线上方 且 mom20>-? 且 dd 浅？
    def combo(xs, pred):
        v = [x for x in xs if pred(x[2])]
        return len(v), len(v) / len(xs) * 100

    print("\n组合门槛实验（近两年 XML 长线信号）：")
    tests = [
        ("全量", lambda f: True),
        ("年线上方", lambda f: f.get("above250") == 1),
        ("年线上+距20日高>-6%", lambda f: f.get("above250") == 1 and (f.get("dist_high20") or -99) > -6),
        ("年线上+vol20<3", lambda f: f.get("above250") == 1 and (f.get("vol20") or 99) < 3),
        ("年线上+60日回撤>-15%", lambda f: f.get("above250") == 1 and (f.get("dd_peak60") or -99) > -15),
    ]
    for nm, pred in tests:
        keep = [r for r in rows if pred(r[2])]
        if not keep:
            print("  %-22s 无" % nm)
            continue
        sl = sum(1 for r in keep if r[0] == 1)
        wr = sum(1 for r in keep if r[3] != "止损" and r[7] and r[7] > 0)
        n = len(keep)
        ok = [r for r in keep if r[0] == 0]
        slw = sum(1 for r in keep if r[0] == 1)
        print("  %-22s 保留 n=%3d (%.0f%%) | 止损率 %.1f%% | 保留组胜率(现状) %.1f%%" %
              (nm, n, n / len(rows) * 100, slw / n * 100,
               (sum(1 for r in keep if r[7] and r[7] > 0)) / n * 100))


if __name__ == "__main__":
    main()
