# -*- coding: utf-8 -*-
"""涨停强趋势候选池 / 趋势龙头四点 & 补充清单 3 年回测（2026-12-21）。

口径：
  · 股票池：data/kline_store.json + data/kline_store_short.json（排除指数/ETF）；
  · 事件：每票每个交易日 i 用截至 i 的日线（窗口取最近 130 根，无未来函数）跑
    `first_limit.limit_trend_pool.eval_code` 的硬条件（近10日涨停 + MA5>MA10>MA20 且
    MA20 上行 + 守 MA10），只检查涨停日附近 10 个交易日的候选日；
  · 前向收益：信号日收盘买入 → 后 5/10/20 日收盘收益%（脏点 close<=0 或单日|涨跌|>21%
    整笔剔除）；另统计持有 5 日（-6% 止损）交易臂与 10 日最高涨幅；
  · 因子贡献：每个因子 true/false 两组 fwd5/fwd10 均值、胜率、样本 n；
    评分分桶、买点类型分组；
  · 非重叠交易臂：同票 10 个交易日内只取第一个信号（避免重复计数）。

用法：
  python smalltools/bt/limit_trend_bt.py --start 2023-01-01
输出：
  data/stats_archive/limit_trend_bt_20261221.json
"""
from __future__ import print_function

import argparse
import io
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)
ROOT = os.path.dirname(SMALL)
for _p in (SMALL, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from first_limit import limit_trend_pool as L  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "limit_trend_bt_20261221.json")
WIN = 130


def _stat(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0, "win": 0.0, "mean": 0.0, "median": 0.0, "pf": 0.0}
    g = sum(x for x in xs if x > 0)
    l = -sum(x for x in xs if x < 0)
    return {
        "n": len(xs),
        "win": round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
        "mean": round(sum(xs) / len(xs), 3),
        "median": round(statistics.median(xs), 3),
        "pf": round(g / l, 2) if l > 0 else (99.0 if g > 0 else 0.0),
    }


def _fwd(cl, i, days):
    if i + days >= len(cl):
        return None
    win = cl[i:i + days + 1]
    if any(c <= 0 for c in win):
        return None
    for a, b in zip(win, win[1:]):
        if a <= 0 or abs(b / a - 1.0) > 0.21:
            return None
    return (win[-1] / win[0] - 1.0) * 100.0


def _max_gain(hi, i, days):
    if i + days >= len(hi):
        return None
    base = hi[i]
    if base <= 0:
        return None
    return (max(hi[i:i + days + 1]) / base - 1.0) * 100.0


def _hold5_stop(cl, i, stop=-0.06):
    if i + 5 >= len(cl):
        return None
    win = cl[i:i + 6]
    if any(c <= 0 for c in win):
        return None
    for a, b in zip(win, win[1:]):
        if abs(b / a - 1.0) > 0.21:
            return None
    cost = win[0]
    for k in range(1, 6):
        if win[k] <= cost * (1.0 + stop):
            return (win[k] / cost - 1.0) * 100.0
    return (win[5] / cost - 1.0) * 100.0


FACTORS = [
    ("buy_signal", lambda r: bool(r.get("buy_signal"))),
    ("pullback_ok", lambda r: bool(r.get("pullback_ok"))),
    ("vol_v_rebound", lambda r: bool(r.get("vol_v_rebound"))),
    ("vol_pullback_ok", lambda r: bool(r.get("vol_pullback_ok"))),
    ("a_no_broken", lambda r: bool((r.get("factors") or {}).get("a_no_broken"))),
    ("b_vol_wash", lambda r: bool((r.get("factors") or {}).get("b_vol_wash"))),
    ("c_strong_rhythm", lambda r: bool((r.get("factors") or {}).get("c_strong_rhythm"))),
    ("d_reversal_yang", lambda r: bool((r.get("factors") or {}).get("d_reversal_yang"))),
    ("sector_link", lambda r: bool((r.get("factors") or {}).get("sector_link"))),
    ("market_up>=3", lambda r: int(r.get("market_up") or 0) >= 3),
    ("turnover_5_15", lambda r: 5.0 <= float(r.get("lu_turnover") or 0) <= 15.0),
    ("lu_vol_1.5_3", lambda r: 1.5 <= float(r.get("lu_vol_ratio") or 0) <= 3.0),
    ("vol_price_diverge", lambda r: bool((r.get("factors") or {}).get("vol_price_diverge"))),
    ("vol_climax_stall", lambda r: bool((r.get("factors") or {}).get("vol_climax_stall"))),
    ("pos60>=0.9", lambda r: float(r.get("pos60") or 0) >= 0.9),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    t0 = time.time()
    from kline.kline_store import load_store
    store = load_store()
    try:
        from ingest import dynamic_kline as DK
        for sc, se in (DK.load_short_store() or {}).items():
            store.setdefault(sc, se)
    except Exception:
        pass
    ctx = L.build_context(store, start=a.start, with_turnover=True)
    ctx["bars_total"] = {c: len((e or {}).get("snaps") or []) for c, e in store.items()}
    scanned = 0
    sigs = []
    for code, ent in store.items():
        if str(code).startswith(("sh000", "sz399")) or L._is_etf(code):
            continue
        snaps = [s for s in ((ent or {}).get("snaps") or []) if L._f(s, "close") > 0]
        n = len(snaps)
        if n < 80:
            continue
        scanned += 1
        cl = [L._f(s, "close") for s in snaps]
        hi = [L._f(s, "high") or L._f(s, "close") for s in snaps]
        dt = [str(s.get("date") or "") for s in snaps]
        thr = L._thr(code, (ent or {}).get("name") or "")
        lu_idxs = []
        for k in range(1, n):
            if cl[k - 1] > 0 and (cl[k] / cl[k - 1] - 1.0) * 100.0 >= thr:
                lu_idxs.append(k)
        if not lu_idxs:
            continue
        cand = set()
        for lu in lu_idxs:
            for i in range(lu, min(lu + L.LU_WIN, n - 5)):
                if dt[i] >= a.start and (not a.end or dt[i] <= a.end):
                    cand.add(i)
        for i in sorted(cand):
            w0 = max(0, i - WIN + 1)
            window = snaps[w0:i + 1]
            try:
                r = L.eval_code(code, (ent or {}).get("name") or code, window, ctx=ctx)
            except Exception:
                r = None
            if not r:
                continue
            r["fwd5"] = _fwd(cl, i, 5)
            r["fwd10"] = _fwd(cl, i, 10)
            r["fwd20"] = _fwd(cl, i, 20)
            r["max10"] = _max_gain(hi, i, 10)
            r["hold5"] = _hold5_stop(cl, i)
            r["_i"] = i
            sigs.append(r)

    # 因子贡献
    factor_stats = {}
    for name, fn in FACTORS:
        t = [r for r in sigs if fn(r)]
        f = [r for r in sigs if not fn(r)]
        factor_stats[name] = {
            "true": {"n": len(t), "fwd5": _stat([r["fwd5"] for r in t]),
                     "fwd10": _stat([r["fwd10"] for r in t]),
                     "fwd20": _stat([r["fwd20"] for r in t]),
                     "max10": _stat([r["max10"] for r in t]),
                     "hold5": _stat([r["hold5"] for r in t])},
            "false": {"n": len(f), "fwd5": _stat([r["fwd5"] for r in f]),
                      "fwd10": _stat([r["fwd10"] for r in f]),
                      "fwd20": _stat([r["fwd20"] for r in f]),
                      "max10": _stat([r["max10"] for r in f]),
                      "hold5": _stat([r["hold5"] for r in f])},
        }

    # 评分分桶
    buckets = [(85, 101, ">=85"), (75, 85, "75-85"), (65, 75, "65-75"), (0, 65, "<65")]
    score_stats = {}
    for lo, hi_, label in buckets:
        sub = [r for r in sigs if lo <= float(r["score"]) < hi_]
        score_stats[label] = {
            "n": len(sub), "fwd5": _stat([r["fwd5"] for r in sub]),
            "fwd10": _stat([r["fwd10"] for r in sub]),
            "fwd20": _stat([r["fwd20"] for r in sub]),
            "hold5": _stat([r["hold5"] for r in sub]),
            "max10": _stat([r["max10"] for r in sub]),
        }

    # 组合条件（买点 × 大盘/形态）
    combos = [
        ("buy_signal&market_up>=3", lambda r: r["buy_signal"] and int(r.get("market_up") or 0) >= 3),
        ("buy_signal&d_reversal", lambda r: r["buy_signal"] and bool((r.get("factors") or {}).get("d_reversal_yang"))),
        ("vol_v_rebound&market_up>=3", lambda r: r["vol_v_rebound"] and int(r.get("market_up") or 0) >= 3),
        ("vol_v_rebound&d_reversal", lambda r: r["vol_v_rebound"] and bool((r.get("factors") or {}).get("d_reversal_yang"))),
        ("vol_pullback&market_up>=3", lambda r: r["vol_pullback_ok"] and int(r.get("market_up") or 0) >= 3),
        ("pullback_ok&market_up>=3", lambda r: r["pullback_ok"] and int(r.get("market_up") or 0) >= 3),
        ("fresh_limit(i<=lu)&market_up>=3", lambda r: r["buy_type"].startswith("涨停强趋势") and int(r.get("market_up") or 0) >= 3),
        ("d_reversal&market_up>=3", lambda r: bool((r.get("factors") or {}).get("d_reversal_yang")) and int(r.get("market_up") or 0) >= 3),
    ]
    combo_stats = {}
    for name, fn in combos:
        sub = [r for r in sigs if fn(r)]
        combo_stats[name] = {"n": len(sub), "fwd5": _stat([r["fwd5"] for r in sub]),
                             "fwd10": _stat([r["fwd10"] for r in sub]),
                             "hold5": _stat([r["hold5"] for r in sub]),
                             "max10": _stat([r["max10"] for r in sub])}

    # 买点类型
    by_type = {}
    for r in sigs:
        by_type.setdefault(r["buy_type"], []).append(r)
    type_stats = {}
    for k, sub in by_type.items():
        type_stats[k] = {
            "n": len(sub), "fwd5": _stat([r["fwd5"] for r in sub]),
            "fwd10": _stat([r["fwd10"] for r in sub]),
            "fwd20": _stat([r["fwd20"] for r in sub]),
            "hold5": _stat([r["hold5"] for r in sub]),
            "max10": _stat([r["max10"] for r in sub]),
        }

    # 非重叠交易臂（同票 10 日内只取首个信号）
    seen_end = {}
    nonoverlap = []
    for r in sorted(sigs, key=lambda x: (x["code"], x["_i"])):
        c = r["code"]
        if r["_i"] <= seen_end.get(c, -1):
            continue
        seen_end[c] = r["_i"] + 10
        nonoverlap.append(r)
    buy_only = [r for r in nonoverlap if r["buy_signal"]]
    trade_arm = {
        "all": {"n": len(nonoverlap),
                "hold5": _stat([r["hold5"] for r in nonoverlap]),
                "fwd5": _stat([r["fwd5"] for r in nonoverlap]),
                "fwd10": _stat([r["fwd10"] for r in nonoverlap]),
                "max10": _stat([r["max10"] for r in nonoverlap])},
        "buy_signal": {"n": len(buy_only),
                       "hold5": _stat([r["hold5"] for r in buy_only]),
                       "fwd5": _stat([r["fwd5"] for r in buy_only]),
                       "fwd10": _stat([r["fwd10"] for r in buy_only]),
                       "max10": _stat([r["max10"] for r in buy_only])},
    }

    all_stat = {"n": len(sigs), "fwd5": _stat([r["fwd5"] for r in sigs]),
                "fwd10": _stat([r["fwd10"] for r in sigs]),
                "fwd20": _stat([r["fwd20"] for r in sigs]),
                "hold5": _stat([r["hold5"] for r in sigs]),
                "max10": _stat([r["max10"] for r in sigs])}

    # 结论（自动生成方向性描述，供手册引用）
    def _cmp(name):
        st = factor_stats.get(name) or {}
        t, f = st.get("true") or {}, st.get("false") or {}
        tm = (t.get("fwd5") or {}).get("mean", 0.0)
        fm = (f.get("fwd5") or {}).get("mean", 0.0)
        return round(tm - fm, 3), (t.get("fwd5") or {}).get("n", 0)

    conclusion = {
        "signals": len(sigs),
        "scanned": scanned,
        "elapsed_sec": round(time.time() - t0, 1),
        "factor_edge_fwd5": {n: _cmp(n)[0] for n, _ in FACTORS},
        "factor_n_true": {n: _cmp(n)[1] for n, _ in FACTORS},
        "note": "fwd5/fwd10/fwd20 为信号日收盘买入后 5/10/20 日收盘收益%（脏点剔除）；"
                "hold5 为持有 5 日含 -6% 止损；edge=fwd5(true)-fwd5(false)；"
                "换手率来自 market_data.db，板块联动用当前 board_members.json（有轻微幸存者偏差）。",
    }
    doc = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "limit_trend_bt",
        "cmd": "python smalltools/bt/limit_trend_bt.py --start %s" % a.start,
        "window": {"start": a.start, "end": a.end or "latest"},
        "scanned": scanned, "signals": len(sigs),
        "all": all_stat,
        "factor_stats": factor_stats,
        "score_buckets": score_stats,
        "buy_types": type_stats,
        "combo_stats": combo_stats,
        "nonoverlap_trade_arm": trade_arm,
        "conclusion": conclusion,
        "rows": [{k: v for k, v in r.items() if k != "_i"} for r in sigs[-500:]],
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with io.open(a.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)

    print("扫描 %d 只 / 信号 %d 条 / 用时 %.1fs" % (scanned, len(sigs), time.time() - t0))
    print("全样本 fwd5 %s  fwd10 %s  hold5 %s" % (all_stat["fwd5"], all_stat["fwd10"], all_stat["hold5"]))
    print("--- 因子 fwd5 均值差 (true - false) / n_true ---")
    for name, _ in FACTORS:
        st = factor_stats[name]
        print("  %-20s true n=%5d fwd5=%7.3f win=%5.1f | false n=%5d fwd5=%7.3f | edge=%+.3f"
              % (name, st["true"]["n"], st["true"]["fwd5"]["mean"], st["true"]["fwd5"]["win"],
                 st["false"]["n"], st["false"]["fwd5"]["mean"],
                 st["true"]["fwd5"]["mean"] - st["false"]["fwd5"]["mean"]))
    print("--- 买点类型 ---")
    for k, st in type_stats.items():
        print("  %-16s n=%5d fwd5=%7.3f win=%5.1f hold5=%7.3f max10=%6.2f"
              % (k, st["n"], st["fwd5"]["mean"], st["fwd5"]["win"],
                 st["hold5"]["mean"], st["max10"]["mean"]))
    print("--- 评分分桶 ---")
    for k, st in score_stats.items():
        print("  %-6s n=%5d fwd5=%7.3f win=%5.1f hold5=%7.3f"
              % (k, st["n"], st["fwd5"]["mean"], st["fwd5"]["win"], st["hold5"]["mean"]))
    print("--- 组合条件 ---")
    for k, st in combo_stats.items():
        print("  %-32s n=%5d fwd5=%7.3f win=%5.1f hold5=%7.3f"
              % (k, st["n"], st["fwd5"]["mean"], st["fwd5"]["win"], st["hold5"]["mean"]))
    print("--- 非重叠交易臂 ---")
    for k, st in trade_arm.items():
        print("  %-10s n=%5d hold5=%7.3f win=%5.1f fwd10=%7.3f"
              % (k, st["n"], st["hold5"]["mean"], st["hold5"]["win"], st["fwd10"]["mean"]))
    print("落盘 %s" % a.out)


if __name__ == "__main__":
    main()
