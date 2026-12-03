# -*- coding: utf-8 -*-
"""短线「选错票」特征挖掘 + 剔除规则验证（2026-11-03，问题2）

回答：短线选到的票里，失败票（fwd5<0）在哪些特征上显著区别于成功票？
能不能用简单阈值把它们剔除？剔除后短线胜率/均值是否提升？

数据：
  · 样本 = data/selection_records/engine_live/pick_history_ledger.jsonl 的 period=短线
    （8102 条，含 date='YYYY-MM' 选股月 + code + fwd5 T+5 收益 + verdict）
  · 特征 = kline_store 在「选股月最后交易日」现算（只用当日及之前 K 线，无未来函数）
      pos60  60日位置(0~1)          dd60  距60日高回撤%
      chg5   近5日涨跌%             amp20 20日均振幅%
      volr   当日量/前5日均量        bull  多头排列(MA5>MA10>MA20)
      above20/above60 收盘站上MA20/60  ma20_up MA20上行(20日均线上翘)
      streak 连跌(负)/连涨(正)天数
  · 分组 = 成功(fwd5>0) vs 失败(fwd5<=0)，各特征分档看胜率/均值

输出：各特征分档表 + 「失败集中档」剔除规则 + 剔除前后对比。落 data/_fail_mine_short.json

用法：python fail_mine_short.py [--period 短线] [--json]
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import argparse
import bisect
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict

import numpy as np

sys.path.insert(0, TOOLS)
from kline import kline_store as K # noqa: E402

ROOT = _ROOT
LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live",
                      "pick_history_ledger.jsonl")
OUT = os.path.join(ROOT, "data", "_fail_mine_short.json")


def _snaps(store, code):
    v = store.get(code)
    if isinstance(v, dict):
        return v.get("snaps") or []
    return v or []


def _ma(a, n):
    if len(a) < n:
        return None
    return float(np.mean(a[-n:]))


def feats_at(snaps, idx):
    n = idx + 1
    if n < 61:
        return None
    c = np.array([s.get("close") or np.nan for s in snaps[:n]], dtype=float)
    h = np.array([s.get("high") or np.nan for s in snaps[:n]], dtype=float)
    lo = np.array([s.get("low") or np.nan for s in snaps[:n]], dtype=float)
    v = np.array([s.get("volume") or np.nan for s in snaps[:n]], dtype=float)
    cl = c[~np.isnan(c)]
    if len(cl) < 61 or cl[-1] <= 0:
        return None
    win = cl[-60:]
    hi = float(np.nanmax(win))
    mn = float(np.nanmin(win))
    if not (hi > 0 and hi > mn):
        return None
    pos60 = (cl[-1] - mn) / (hi - mn)
    dd60 = (cl[-1] / hi - 1.0) * 100.0
    chg5 = (cl[-1] / cl[-6] - 1.0) * 100.0 if len(cl) >= 6 and cl[-6] > 0 else np.nan
    hl = (h[-20:] / lo[-20:] - 1.0) * 100.0
    amp20 = float(np.nanmean(hl)) if len(hl) else np.nan
    volr = np.nan
    if len(v) >= 6:
        base = float(np.nanmean(v[-6:-1]))
        if base > 0:
            volr = float(v[-1]) / base
    ma5, ma10, ma20, ma60 = _ma(cl, 5), _ma(cl, 10), _ma(cl, 20), _ma(cl, 60)
    bull = int(bool(ma5 and ma10 and ma20 and ma5 > ma10 > ma20))
    above20 = int(bool(ma20 and cl[-1] > ma20))
    above60 = int(bool(ma60 and cl[-1] > ma60))
    ma20_up = 0
    if len(cl) >= 25:
        m_now, m_prev = _ma(cl, 20), _ma(cl[:-5], 20)
        ma20_up = int(bool(m_now and m_prev and m_now > m_prev))
    diff = np.diff(cl)
    streak = 0
    for d in diff[::-1]:
        if d < 0:
            if streak > 0:
                break
            streak -= 1
        elif d > 0:
            if streak < 0:
                break
            streak += 1
        else:
            break
    return dict(pos60=round(float(pos60), 3), dd60=round(float(dd60), 2),
                chg5=round(float(chg5), 2) if np.isfinite(chg5) else None,
                amp20=round(float(amp20), 2) if np.isfinite(amp20) else None,
                volr=round(float(volr), 2) if np.isfinite(volr) else None,
                bull=bull, above20=above20, above60=above60,
                ma20_up=ma20_up, streak=int(streak))


def bucket(samples, key, edges):
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        sub = [s for s in samples if s.get(key) is not None and a <= s[key] < b]
        if not sub:
            continue
        win = sum(s["win"] for s in sub) / len(sub) * 100
        mean = sum(s["fwd5"] for s in sub) / len(sub)
        out.append({"bucket": "%s~%s" % (a, b), "n": len(sub),
                    "win": round(win, 1), "mean": round(mean, 2)})
    return out


def flag_stat(samples, key):
    out = {}
    for v in (0, 1):
        sub = [s for s in samples if s.get(key) == v]
        if sub:
            out[v] = {"n": len(sub),
                      "win": round(sum(s["win"] for s in sub) / len(sub) * 100, 1),
                      "mean": round(sum(s["fwd5"] for s in sub) / len(sub), 2)}
    return out


def run(period="短线"):
    store = K.load_store()
    rows = []
    with open(LEDGER, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass
    sc = [r for r in rows if r.get("period") == period]
    cache = {}
    samples = []
    for r in sc:
        code = str(r.get("code") or "")
        dm = str(r.get("date") or "")[:7]
        fwd5 = r.get("fwd5")
        if len(dm) != 7 or fwd5 is None or not code:
            continue
        snaps = cache.get(code)
        if snaps is None:
            snaps = _snaps(store, code)
            cache[code] = snaps
        if len(snaps) < 61:
            continue
        dates = [s.get("date") or "" for s in snaps]
        idx = bisect.bisect_right(dates, dm + "-99") - 1
        if idx < 60:
            continue
        ft = feats_at(snaps, idx)
        if not ft:
            continue
        ft["code"] = code
        ft["date"] = dm
        ft["fwd5"] = round(float(fwd5), 2)
        ft["win"] = 1 if fwd5 > 0 else 0
        samples.append(ft)

    n = len(samples)
    win = sum(s["win"] for s in samples) / n * 100 if n else 0
    mean = sum(s["fwd5"] for s in samples) / n if n else 0
    res = {"generated": "2026-11-03", "period": period, "n": n,
           "base_win": round(win, 1), "base_mean": round(mean, 2),
           "buckets": {}, "flags": {}}

    res["buckets"]["pos60"] = bucket(samples, "pos60", [0, .2, .4, .6, .8, .9, 1.01])
    res["buckets"]["dd60"] = bucket(samples, "dd60", [-100, -50, -40, -30, -20, -10, 0.01])
    res["buckets"]["chg5"] = bucket(samples, "chg5", [-100, -10, -5, -2, 0, 3, 8, 100])
    res["buckets"]["amp20"] = bucket(samples, "amp20", [0, 2, 3, 4, 6, 10, 100])
    res["buckets"]["volr"] = bucket(samples, "volr", [0, .7, 1.0, 1.5, 2.5, 5, 100])
    res["buckets"]["streak"] = bucket(samples, "streak", [-100, -3, -1, 1, 3, 100])
    for k in ("bull", "above20", "above60", "ma20_up"):
        res["flags"][k] = flag_stat(samples, k)

    # 失败集中档 = 分档里 win 最低且 n>=100 的档；验证剔除
    fails = []
    for key in ("pos60", "dd60", "chg5", "amp20", "volr", "streak"):
        for b in res["buckets"][key]:
            if b["n"] >= 100 and b["win"] < res["base_win"] - 8:
                fails.append((key, b["bucket"], b["n"], b["win"], b["mean"]))
    res["bad_buckets"] = fails

    # 剔除「位置最高 + 放量最大 + 涨幅最大」追高型（pos60>=0.9 且 volr>=2 且 chg5>=5）
    def is_chase(s):
        return (s.get("pos60") is not None and s["pos60"] >= 0.9
                and s.get("volr") is not None and s["volr"] >= 2.0
                and s.get("chg5") is not None and s["chg5"] >= 5.0)
    chase = [s for s in samples if is_chase(s)]
    keep = [s for s in samples if not is_chase(s)]
    if chase and keep:
        res["chase"] = {
            "n": len(chase),
            "win": round(sum(s["win"] for s in chase) / len(chase) * 100, 1),
            "mean": round(sum(s["fwd5"] for s in chase) / len(chase), 2),
            "after_n": len(keep),
            "after_win": round(sum(s["win"] for s in keep) / len(keep) * 100, 1),
            "after_mean": round(sum(s["fwd5"] for s in keep) / len(keep), 2),
        }
    return res, samples


def print_report(res):
    print("短线失败票挖掘 ｜ n=%d ｜ 基线 胜率%.1f%% 均值%.2f%%"
          % (res["n"], res["base_win"], res["base_mean"]))
    for key in ("pos60", "dd60", "chg5", "amp20", "volr", "streak"):
        print("\n【%s】" % key)
        for b in res["buckets"][key]:
            print("  %-12s n=%5d  胜率%5.1f%%  均值%+6.2f%%"
                  % (b["bucket"], b["n"], b["win"], b["mean"]))
    print("\n【布尔特征】")
    for k, d in res["flags"].items():
        for v in (0, 1):
            if v in d:
                print("  %-8s=%d  n=%5d 胜率%5.1f%% 均值%+6.2f%%"
                      % (k, v, d[v]["n"], d[v]["win"], d[v]["mean"]))
    if res.get("bad_buckets"):
        print("\n【失败集中档（win 低于基线 8pp 且 n>=100）】")
        for key, bk, n, w, m in res["bad_buckets"]:
            print("  %s %s  n=%d 胜率%.1f%% 均值%+.2f%%" % (key, bk, n, w, m))
    c = res.get("chase")
    if c:
        print("\n【剔除「追高型」验证】pos60>=0.9 且 volr>=2 且 chg5>=5")
        print("  追高组 n=%d 胜率%.1f%% 均值%+.2f%%" % (c["n"], c["win"], c["mean"]))
        print("  剔除后 n=%d 胜率%.1f%% 均值%+.2f%%（基线 %.1f%%/%.2f%%）"
              % (c["after_n"], c["after_win"], c["after_mean"],
                 res["base_win"], res["base_mean"]))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", default="短线")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res, _ = run(a.period)
    try:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    except OSError as e:
        print("落盘失败: %s" % e)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print_report(res)
        print("\n已落盘 %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
