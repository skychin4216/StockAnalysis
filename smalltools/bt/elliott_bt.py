# -*- coding: utf-8 -*-
"""艾略特波浪回测（2026-12-14 用户需求）。

对比：C 浪末端低吸 / 1·3 浪突破追 / 两者都用 × 固定 5% / 波动率自适应，
并与当前短线 A 档（分形5）同口径对照。

    python smalltools/bt/elliott_bt.py --bars 3000
    python smalltools/bt/elliott_bt.py --bars 3000 --preset

产物 data/stats/elliott_bt.json
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

from wave.elliott_wave import wave_signals            # noqa: E402
from wave.wave_fractal_bt import fractal5             # noqa: E402
from signals.indicators import macd as _macd          # noqa: E402

STORE = os.path.join(ROOT, "data", "kline_store.json")
OUT = os.path.join(ROOT, "data", "stats", "elliott_bt.json")


def _clean(snaps):
    out, prev = [], None
    for s in snaps:
        c = float(s.get("close") or 0)
        if c <= 0:
            prev = None
            continue
        if prev and prev > 0 and abs(c / prev - 1.0) > 0.21:
            prev = None
            continue
        out.append(s)
        prev = c
    return out


def _fwd(closes, i, hold, stop=0.05):
    if i + 1 >= len(closes) or closes[i] <= 0:
        return None, None
    e = closes[i]
    end = min(i + hold, len(closes) - 1)
    seg = closes[i + 1:end + 1]
    if not seg:
        return None, None
    hh = (max(seg) / e - 1) * 100
    lo = min(seg)
    ret = -stop * 100 if lo <= e * (1 - stop) else (closes[end] / e - 1) * 100
    return ret, hh


def _stat(vals):
    if not vals:
        return {"n": 0, "mean": 0.0, "win": 0.0, "pf": 0.0}
    win = sum(1 for v in vals if v > 0)
    g = sum(v for v in vals if v > 0)
    l = -sum(v for v in vals if v < 0)
    return {"n": len(vals), "mean": round(sum(vals) / len(vals), 3),
            "win": round(100.0 * win / len(vals), 1),
            "pf": round(g / l, 2) if l > 0 else 0.0}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", type=int, default=3000)
    ap.add_argument("--store", default=STORE)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    combos = {
        "A档分形5(基线)": ("fractal", None, False),
        "C末端·固定5%": ("c_end", 5.0, False),
        "C末端·自适应K3": ("c_end", 5.0, True),
        "C末端·自适应K2": ("c_end", 5.0, "k2"),
        "突破·固定5%": ("impulse", 5.0, False),
        "突破·自适应K3": ("impulse", 5.0, True),
        "突破·自适应K2": ("impulse", 5.0, "k2"),
        "都用·固定5%": ("both", 5.0, False),
        "都用·自适应K3": ("both", 5.0, True),
        "都用·自适应K2": ("both", 5.0, "k2"),
    }
    samples = {k: [] for k in combos}
    with open(a.store, encoding="utf-8") as f:
        store = json.load(f)
    codes = 0
    sig_total = 0

    for code, ent in store.items():
        nm = (ent or {}).get("name") or ""
        if "ST" in nm.upper() or "退" in nm:
            continue
        sn = _clean((ent or {}).get("snaps") or [])
        sn = sn[-a.bars:] if a.bars else sn
        if len(sn) < 80:
            continue
        codes += 1
        h = [float(x.get("high") or x["close"]) for x in sn]
        l = [float(x.get("low") or x["close"]) for x in sn]
        c = [float(x["close"]) for x in sn]
        if min(h) <= 0 or min(l) <= 0:
            continue

        f5 = fractal5(h, l) if "A档分形5(基线)" in samples else (set(), set())
        for name, (mode, thr, ad) in combos.items():
            if name.startswith("A档"):
                # 分形5 在 i+2 才确认 → 同样用确认日收盘买，与波浪口径公平对比
                idxs = sorted(i + 2 for i in (f5[0] if isinstance(f5, tuple) else f5)
                              if 30 <= i + 2 < len(c) - 1)
            else:
                k = 2.0 if ad == "k2" else 3.0
                idxs = wave_signals(h, l, c, mode=mode, threshold=thr or 5.0,
                                    k=k, adaptive=bool(ad))
            for i in idxs:
                r5, hh5 = _fwd(c, i, 5)
                r10, _ = _fwd(c, i, 10)
                r20, _ = _fwd(c, i, 20)
                if r5 is None:
                    continue
                sig_total += 1
                samples[name].append({"code": code, "date": sn[i]["date"],
                                       "f5": r5, "f10": r10, "f20": r20, "hh5": hh5})

    print("=== 艾略特波浪 vs A档分形5（全池 %d 只，总信号 %d，−5%% 止损）===" % (codes, sig_total))
    print("%-20s %7s | %-25s | %-25s | %7s %7s" % (
        "方案", "n", "fwd5(收盘)", "fwd10/fwd20", "兑现≥3%", "≥5%"))
    rows = {}
    for name in combos:
        recs = samples[name]
        r5 = _stat([r["f5"] for r in recs])
        r10 = _stat([r["f10"] for r in recs])
        r20 = _stat([r["f20"] for r in recs])
        hh = [r["hh5"] for r in recs]
        ge3 = round(100.0 * sum(1 for v in hh if v >= 3) / len(hh), 1) if hh else 0.0
        ge5 = round(100.0 * sum(1 for v in hh if v >= 5) / len(hh), 1) if hh else 0.0
        rows[name] = {"count": len(recs), "f5": r5, "f10": r10, "f20": r20,
                      "cash3": ge3, "cash5": ge5}
        print("%-20s %7d | n=%d %+6.2f%% 胜%4.1f%% PF%4.2f | %+6.2f%% PF%4.2f / %+6.2f%% PF%4.2f | %6.1f%% %6.1f%%" % (
            name, len(recs), r5["n"], r5["mean"], r5["win"], r5["pf"],
            r10["mean"], r10["pf"], r20["mean"], r20["pf"], ge3, ge5))

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"built_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "bars": a.bars, "codes": codes, "signals": sig_total, "rows": rows},
                  f, ensure_ascii=False, indent=1)
    print("\n产物 → %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
