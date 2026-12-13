# -*- coding: utf-8 -*-
"""六维 / 强共振 / 强势 / D型 四信号组合的前向收益统计（2026-12-11）。

口径（全部用 kline_store 消毒后的日线，锚点 i 在 [80, len-6]，每 5 根取样）：
  P6  : smalltools.wave.wave_point6.buy_point(..., i).ok（六维买点，与 APK WaveSixDimScore 同口径）
  RES : 同日共振买点 >= 3（resonance_gate.res_maps，tol=0）
  STR : trend_score(截至 i) >= 0.60（强势）
  D   : turning_d_signal(锚点 i) 为真（D 型转折，需 i+1 确认；本统计入场仍按 i 收盘，避免口径漂移）
前向：entry = close[i]；D+1~D+5 取 i 后 1~5 根的最高价/收盘相对 entry 的百分比。
输出：data/stats/signal_combo_bt.json，按满足个数(0~4)与具体组合聚合。
"""
from __future__ import print_function

import collections
import datetime
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for p in (TOOLS, os.path.join(TOOLS, "wave"), os.path.join(TOOLS, "resonance"),
          os.path.join(TOOLS, "leader"), os.path.join(TOOLS, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from kline import kline_store as K  # noqa: E402
from wave import wave_point6 as P6  # noqa: E402
from resonance import resonance_gate as RG  # noqa: E402
from leader.leader_score import trend_score  # noqa: E402
from tools.turning_d import turning_d_signal  # noqa: E402
from phase import phase4_indicators as PI  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats", "signal_combo_bt.json")
STEP = 10
FLAGS = ("P6", "RES", "STR", "D")


def _f(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def strong_at(snaps, i):
    """强势近似（O(20)）：MA5>MA10>MA20 且 20日位置>=0.5，10日涨幅>0。"""
    if i < 20:
        return False
    w = [_f(b.get("close")) for b in snaps[i - 19:i + 1]]
    if len(w) < 20 or min(w) <= 0:
        return False
    ma5, ma10, ma20 = sum(w[-5:]) / 5, sum(w[-10:]) / 10, sum(w) / 20
    pos = (w[-1] - min(w)) / (max(w) - min(w)) if max(w) > min(w) else 0.5
    return bool(ma5 > ma10 > ma20 and pos >= 0.5 and w[-1] > w[-11])


def stats_archive(rets, highs):
    if not rets:
        return {"n": 0, "win5": 0.0, "avg_close5": 0.0, "avg_maxhi5": 0.0, "pl": 0.0}
    wins = [x for x in rets if x > 0]
    losses = [x for x in rets if x <= 0]
    aw = sum(wins) / len(wins) if wins else 0.0
    al = abs(sum(losses) / len(losses)) if losses else 0.0
    return {
        "n": len(rets),
        "win5": round(100.0 * len(wins) / len(rets), 2),
        "avg_close5": round(sum(rets) / len(rets), 3),
        "avg_maxhi5": round(sum(highs) / len(highs), 3) if highs else 0.0,
        "pl": round(aw / al, 2) if al else 0.0,
    }


def main():
    store = K.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(("sh000", "sz399", "bj899"))
             and len(e.get("snaps") or []) >= 150]
    _limit = int(os.environ.get("CODES_LIMIT", "0") or 0)
    if _limit:
        codes = codes[:_limit]
    by_count = collections.defaultdict(lambda: ([], []))
    by_combo = collections.defaultdict(lambda: ([], []))
    n_anchor = 0
    for ci, code in enumerate(codes):
        snaps = [x for x in (store[code].get("snaps") or []) if _f(x.get("close")) > 0]
        if len(snaps) < 150:
            continue
        try:
            p6ind = P6.compute_all(snaps)
            d_ind = PI.compute(snaps)
            rbm, rsm = RG.res_maps(snaps, tol=0)
        except Exception:
            continue
        for i in range(80, len(snaps) - 5, STEP):
            entry = _f(snaps[i].get("close"))
            if entry <= 0:
                continue
            win = snaps[i + 1:i + 6]
            if len(win) < 5:
                continue
            f_p6 = bool(p6ind and P6.buy_point(snaps, i, ind=p6ind).get("ok"))
            f_res = int(rbm.get(i, 0) or 0) >= 3
            f_str = strong_at(snaps, i)
            try:
                f_d = bool(turning_d_signal(snaps, i, ind=d_ind)[0])
            except Exception:
                f_d = False
            flags = (f_p6, f_res, f_str, f_d)
            cnt = sum(flags)
            close5 = (_f(win[-1].get("close")) / entry - 1) * 100
            maxhi = (max(_f(b.get("high")) or _f(b.get("close")) for b in win) / entry - 1) * 100
            if abs(close5) > 50 or maxhi > 60:
                continue  # 脏点/极端复权异常
            n_anchor += 1
            by_count[cnt][0].append(close5)
            by_count[cnt][1].append(maxhi)
            key = "+".join(f for f, ok in zip(FLAGS, flags) if ok) or "none"
            by_combo[key][0].append(close5)
            by_combo[key][1].append(maxhi)
        if (ci + 1) % 200 == 0:
            print("scan %d/%d anchors=%d" % (ci + 1, len(codes), n_anchor), flush=True)

    count_rows = [{"flags": k, **stats_archive(*by_count[k])} for k in sorted(by_count, reverse=True)]
    combo_rows = [{"combo": k, **stats_archive(*v)} for k, v in by_combo.items()
                  if v[0] and len(v[0]) >= 8]
    combo_rows.sort(key=lambda x: (x["n"], x["avg_close5"]), reverse=True)
    conclusion = ("四信号全满足 n=%s；按满足个数比较，优先看 win5/avg_close5；"
                  "具体组合表见 rows.combo") % (
        next((r["n"] for r in count_rows if r["flags"] == 4), 0))
    doc = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "六维/共振/强势/D型四信号组合前向统计",
        "cmd": "python smalltools/resonance/signal_combo_bt.py",
        "n": n_anchor,
        "universe": "kline_store 全池（剔除指数），锚点每5根取样",
        "window": "全历史 2008-2026（以 kline_store 实际范围为准）",
        "flags": {"P6": "六维买点 ok", "RES": "同日共振买>=3",
                  "STR": "MA5>MA10>MA20 + pos20>=0.5 + 10日涨幅>0", "D": "turning_d_signal"},
        "rows": {"by_count": count_rows, "by_combo": combo_rows[:80]},
        "conclusion": conclusion,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("anchors", n_anchor, "->", OUT)
    for r in count_rows:
        print(r)


if __name__ == "__main__":
    main()
