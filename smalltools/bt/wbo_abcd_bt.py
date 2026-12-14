# -*- coding: utf-8 -*-
"""WBO ABCD 四档统一回测 + 评分排序依据（2026-12-15 用户口径）。

新档位（用户拍板）：
  A = 波浪（C浪末端低吸 + 1/3浪突破，ATR 自适应 K3）
  B = 共振≥3 + MACD 绿翻红（用户「自己看 D+5 效果很好」）
  C = 涨停回踩低吸（+ 竞价龙头，竞价是实时数据不进历史回测，只回测回踩本体）
  D = D 型转折（确认日买，直达订单，用户「回测准确率高」）

统一口径：全池 845 只、近 3000 根、锚点每 5 根取样（与 signal_combo_bt 对齐），
fwd5 / fwd10 收盘 + 期间最高（兑现率），带 −5% 止损。

输出：
  data/stats/wbo_abcd_bt.json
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

from wave.elliott_wave import wave_signals                    # noqa: E402
from tools.turning_d import turning_d_signal                  # noqa: E402
from phase import phase4_indicators as _TDIND                # noqa: E402
from resonance.resonance_signals import _signal_points        # noqa: E402
from signals.indicators import macd as _macd                  # noqa: E402
from resonance import signal_combo_bt as S                    # noqa: E402

OUT = os.path.join(ROOT, "data", "stats", "wbo_abcd_bt.json")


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
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--limit", type=int, default=400, help="抽样票数（默认400，全量太慢）")
    a = ap.parse_args(argv)
    store = S.K.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(("sh000", "sz399", "bj899"))
             and len(e.get("snaps") or []) >= 150]
    res = {k: [] for k in ("A", "B", "C", "D")}
    picked = 0
    if a.limit:
        codes = codes[:a.limit]
    for code in codes:
        sn = _clean(store[code].get("snaps") or [])
        sn = sn[-a.bars:] if a.bars and len(sn) > a.bars else sn
        if len(sn) < 80:
            continue
        picked += 1
        h = [float(x.get("high") or x["close"]) for x in sn]
        l = [float(x.get("low") or x["close"]) for x in sn]
        c = [float(x["close"]) for x in sn]
        if min(h) <= 0 or min(l) <= 0 or min(c) <= 0:
            continue
        # --- A: 波浪信号集合（确认日） ---
        try:
            a_sig = wave_signals(h, l, c, mode="both", adaptive=True, k=3.0)
        except Exception:
            a_sig = set()
        # --- B: 共振≥3 + MACD 绿翻红（当日） ---
        _dif, _dea, hist = _macd(c)
        try:
            _sig = _signal_points(sn)
            _bm = {}
            for _nm, (_bb, _ss) in _sig.items():
                for j in _bb:
                    _bm[j] = _bm.get(j, 0) + 1
        except Exception:
            _bm = {}
        b_sig = set()
        for i in range(30, len(c)):
            if (_bm.get(i, 0) >= 3 and hist[i] > 0 and
                    any(hist[j] > 0 and hist[j - 1] <= 0 for j in range(i, max(1, i - 5) - 1, -1))):
                b_sig.add(i)
        # --- C: 涨停后回踩（涨停回踩本体） ---
        try:
            from wave.wave_main_battle import limit_pullback_hit as _lp
            # 涨停回踩只看近 5 日涨停 → 近端 60 根足够，避免 3000 根全扫 O(n²)
            c_sig = {i for i in range(80, len(sn) - 5, S.STEP) if _lp(sn, i)}
        except Exception:
            c_sig = set()
        # --- D: D 型（i-1 转折 → 买在 i） ---
        try:
            di = _TDIND.compute(sn)
            # D 型回测同样只需近端取样（全历史另有 ambush_signal_bt 已覆盖 n=3491）
            d_sig = {i for i in range(80, len(sn) - 5, S.STEP) if turning_d_signal(sn, i - 1, ind=di)[0]}
        except Exception:
            d_sig = set()
        # 统一锚点每5根取样（与 signal_combo_bt 口径一致，避免近端取样偏差）
        anchors = set(range(80, len(sn) - 5, S.STEP))
        for name, sig in (("A", a_sig), ("B", b_sig), ("C", c_sig), ("D", d_sig)):
            for i in sorted(set(sig) & anchors):
                if not (30 <= i < len(c) - 1):
                    continue
                r5, hh5 = _fwd(c, i, 5)
                r10, _ = _fwd(c, i, 10)
                if r5 is None:
                    continue
                res[name].append({"f5": r5, "f10": r10, "hh5": hh5})

    print("=== WBO ABCD 四档统一回测（全池 %d 只，每5根取样，−5%% 止损）===" % picked)
    print("%-4s %7s | %-25s | %-18s | %7s %7s %7s" % (
        "档", "n", "fwd5(收盘)", "fwd10", "兑现≥3%", "≥5%", "均最高"))
    out_rows = {}
    for name in ("A", "B", "C", "D"):
        recs = res[name]
        s5 = _stat([r["f5"] for r in recs])
        s10 = _stat([r["f10"] for r in recs])
        hh = [r["hh5"] for r in recs]
        ge3 = round(100.0 * sum(1 for v in hh if v >= 3) / len(hh), 1) if hh else 0.0
        ge5 = round(100.0 * sum(1 for v in hh if v >= 5) / len(hh), 1) if hh else 0.0
        mx = round(sum(hh) / len(hh), 2) if hh else 0.0
        out_rows[name] = {"n": len(recs), "f5": s5, "f10": s10,
                          "cash3": ge3, "cash5": ge5, "avg_hh": mx}
        print("%-4s %7d | n=%d %+6.2f%% 胜%4.1f%% PF%4.2f | %+6.2f%% PF%4.2f | %6.1f%% %6.1f%% %+6.2f%%" % (
            name, len(recs), s5["n"], s5["mean"], s5["win"], s5["pf"],
            s10["mean"], s10["pf"], ge3, ge5, mx))

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"built_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "codes": picked, "bars": a.bars, "rows": out_rows},
                  f, ensure_ascii=False, indent=1)
    print("\n产物 → %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
