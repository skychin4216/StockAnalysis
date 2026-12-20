# -*- coding: utf-8 -*-
"""D型 / MACD绿翻红 / 共振 组合验证（2026-12-14 用户需求）。

用户口径：「验证 D型 + MACD 由绿翻红（或刚金叉），共振信号正确率也很高；
目前强势可能不适合选股，需要找竞价龙头」。

口径与 `smalltools/resonance/signal_combo_bt.py` 完全一致（锚点每 STEP 根，fwd5 收盘 + 期间最高），
只**新增两个 MACD 位**：
  MACD  = 近3日金叉 + 当前红柱（不要求低位）
  MACDL = MACD + 距60日高 ≤ −20%（低位闸，用户已选的埋伏口径）

⚠ 关键性能：MACD 位必须**每只票预计算一次**逐 bar 集合，不能在锚点里
`macd_turn(closes[:i+1])` 重算（O(n²)，实测 20 分钟跑不完）。

    python smalltools/bt/ambush_signal_bt.py
产物 data/stats/ambush_signal_bt.json
"""
import collections
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

from resonance import signal_combo_bt as S            # noqa: E402
from signals.indicators import macd as _macd           # noqa: E402

OUT = os.path.join(ROOT, "data", "stats", "ambush_signal_bt.json")


def macd_flags(closes, lookback=3, drop=None):
    """返回 (plain_set, low_set)：逐 bar 的 MACD 翻红 / 翻红+低位。"""
    n = len(closes)
    plain, low = set(), set()
    if n < 40:
        return plain, low
    _dif, _dea, hist = _macd(closes)
    for i in range(35, n):
        if hist[i] <= 0:
            continue
        if not any(hist[j] > 0 and hist[j - 1] <= 0
                   for j in range(i, max(1, i - lookback) - 1, -1)):
            continue
        plain.add(i)
        hi60 = max(closes[max(0, i - 59):i + 1])
        if hi60 > 0 and (closes[i] / hi60 - 1.0) * 100.0 <= (drop if drop is not None else -20.0):
            low.add(i)
    return plain, low


def main(argv=None):
    store = S.K.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(("sh000", "sz399", "bj899"))
             and len(e.get("snaps") or []) >= 150]
    buckets = collections.defaultdict(lambda: ([], []))
    anchors = 0
    for ci, code in enumerate(codes):
        snaps = [x for x in (store[code].get("snaps") or []) if S._f(x.get("close")) > 0]
        if len(snaps) < 150:
            continue
        try:
            p6ind = S.P6.compute_all(snaps)
            d_ind = S.PI.compute(snaps)
            rbm, rsm = S.RG.res_maps(snaps, tol=0)
        except Exception:                                        # noqa: BLE001
            continue
        closes = [S._f(x.get("close")) for x in snaps]
        m_plain, m_low = macd_flags(closes)
        for i in range(80, len(snaps) - 5, S.STEP):
            entry = closes[i]
            if entry <= 0:
                continue
            win = snaps[i + 1:i + 6]
            if len(win) < 5:
                continue
            try:
                f_d = bool(S.turning_d_signal(snaps, i, ind=d_ind)[0])
            except Exception:                                     # noqa: BLE001
                f_d = False
            f_res = int(rbm.get(i, 0) or 0) >= 3
            f_str = S.strong_at(snaps, i)
            try:
                f_p6 = bool(p6ind and S.P6.buy_point(snaps, i, ind=p6ind).get("ok"))
            except Exception:                                     # noqa: BLE001
                f_p6 = False
            f_m, f_ml = i in m_plain, i in m_low
            bits = {"D": f_d, "RES": f_res, "STR": f_str, "P6": f_p6,
                    "MACD": f_m, "MACDL": f_ml}
            if not (f_d or f_res or f_m or f_ml):
                continue
            c5 = (S._f(win[-1].get("close")) / entry - 1) * 100
            mh = (max(S._f(b.get("high")) or S._f(b.get("close")) for b in win) / entry - 1) * 100
            if abs(c5) > 50 or mh > 60:
                continue
            anchors += 1
            key = "+".join(k for k, v in bits.items() if v) or "none"
            buckets[key][0].append(c5)
            buckets[key][1].append(mh)

    rows = []
    for key, (cs, hs) in buckets.items():
        if len(cs) < 8:
            continue
        win = 100.0 * sum(1 for v in cs if v > 0) / len(cs)
        avg = sum(cs) / len(cs)
        mh = sum(hs) / len(hs)
        pl = (sum(v for v in cs if v > 0) / max(1e-9, -sum(v for v in cs if v < 0)))
        rows.append({"combo": key, "n": len(cs), "win5": round(win, 1),
                     "avg_close5": round(avg, 3), "avg_maxhi5": round(mh, 2),
                     "pl": round(pl, 2)})
    rows.sort(key=lambda r: (-r["win5"], -r["avg_close5"]))

    print("锚点 %d（每5根取样，fwd5 收盘/期间最高）" % anchors)
    print("%-22s %6s %8s %10s %10s %6s" % ("组合", "n", "收盘胜率", "均收盘5", "期间最高5", "pl"))
    for r in rows[:22]:
        print("%-22s %6d %7.1f%% %+9.2f%% %+9.2f%% %5.2f" % (
            r["combo"], r["n"], r["win5"], r["avg_close5"], r["avg_maxhi5"], r["pl"]))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"built_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "anchors": anchors, "codes": len(codes), "rows": rows},
                  f, ensure_ascii=False, indent=1)
    print("\n产物 → %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
