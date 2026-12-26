# -*- coding: utf-8 -*-
"""涨停强趋势 D+1~D+5 盈利概率专项回测（2026-12-26，手册 §257.6）。

用户口径：「看到涨停强趋势入选挺多，是否有回测涨停强势股 D+1~D+5 能够盈利的概率」。
现有 `limit_trend_bt.py` 只统计 fwd5/10/20 与 -6% 止损持有臂，没有逐日 D+1~D+5 胜率。

口径（与 `limit_trend_bt.py` 完全一致，无未来函数）：
  · 股票池 = data/kline_store.json + dynamic_kline 短库；事件 = 近10日涨停 + MA5>MA10>MA20
    且 MA20 上行 + 守 MA10，只检查涨停日附近 LU_WIN 个交易日；
  · 非重叠交易臂：同票 10 个交易日内只取首个信号（避免重复计数）；
  · 两种入场价：① 信号日收盘价；② 次日开盘价（追高买）；
  · 盈利 = 收盘价 > 入场价（同时统计 >=+2% / >=+5% / <=-5% 与期间任一 D 收盘盈利、
    期间最高价 >= 入场价×1.02 的「有兑现机会」概率）；
  · 脏点过滤：窗口内 close<=0 或单日 |涨跌|>21% 整笔剔除。

产物：`data/stats_archive/limit_trend_d1_d5_bt.json`
用法：`python smalltools/bt/limit_trend_d1_d5_bt.py --start 2023-01-01`
"""
from __future__ import print_function

import argparse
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

from bt import limit_trend_bt as BT       # noqa: E402
from first_limit import limit_trend_pool as L  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "limit_trend_d1_d5_bt.json")


def _clean(win):
    if any(float(c or 0) <= 0 for c in win):
        return False
    for a, b in zip(win, win[1:]):
        if abs(b / a - 1.0) > 0.21:
            return False
    return True


def _daily_stats(rets):
    """rets = [D+1%, ..., D+5%] 列表（每笔已按 D 对齐，脏点 None）。"""
    out = {}
    for d in range(1, 6):
        xs = [r[d - 1] for r in rets if r[d - 1] is not None]
        if not xs:
            out["D+%d" % d] = {"n": 0}
            continue
        out["D+%d" % d] = {
            "n": len(xs),
            "win_pct": round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
            "ge2_pct": round(100.0 * sum(1 for x in xs if x >= 2.0) / len(xs), 1),
            "ge5_pct": round(100.0 * sum(1 for x in xs if x >= 5.0) / len(xs), 1),
            "le_m5_pct": round(100.0 * sum(1 for x in xs if x <= -5.0) / len(xs), 1),
            "mean": round(sum(xs) / len(xs), 3),
            "median": round(statistics.median(xs), 3),
        }
    return out


def _summary(rets, hi_rets):
    """组合级：任一 D 收盘盈利 / 任一 D 收盘 >=+2% / 期间最高 >=+2%。"""
    rows = [r for r in rets if any(x is not None for x in r)]
    n = len(rows)
    if not n:
        return {"n": 0}
    any_win = sum(1 for r in rows if any(x is not None and x > 0 for x in r))
    any_ge2 = sum(1 for r in rows if any(x is not None and x >= 2.0 for x in r))
    any_hi2 = sum(1 for h in hi_rets if h is not None and h >= 2.0)
    return {
        "n": n,
        "any_close_win_pct": round(100.0 * any_win / n, 1),
        "any_close_ge2_pct": round(100.0 * any_ge2 / n, 1),
        "max_hi_ge2_pct": round(100.0 * any_hi2 / n, 1),
        "daily": _daily_stats(rows),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default="")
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
    sigs, cl_map, hi_map, op_map, dt_map = [], {}, {}, {}, {}
    for code, ent in store.items():
        if str(code).startswith(("sh000", "sz399")) or L._is_etf(code):
            continue
        snaps = [s for s in ((ent or {}).get("snaps") or []) if L._f(s, "close") > 0]
        n = len(snaps)
        if n < 80:
            continue
        cl = [L._f(s, "close") for s in snaps]
        hi = [L._f(s, "high") or L._f(s, "close") for s in snaps]
        op = [L._f(s, "open") or L._f(s, "close") for s in snaps]
        dt = [str(s.get("date") or "") for s in snaps]
        thr = L._thr(code, (ent or {}).get("name") or "")
        lu_idxs = [k for k in range(1, n)
                   if cl[k - 1] > 0 and (cl[k] / cl[k - 1] - 1.0) * 100.0 >= thr]
        if not lu_idxs:
            continue
        cand = set()
        for lu in lu_idxs:
            for i in range(lu, min(lu + L.LU_WIN, n - 6)):
                if dt[i] >= a.start and (not a.end or dt[i] <= a.end):
                    cand.add(i)
        for i in sorted(cand):
            window = snaps[max(0, i - BT.WIN + 1):i + 1]
            try:
                r = L.eval_code(code, (ent or {}).get("name") or code, window, ctx=ctx)
            except Exception:
                r = None
            if not r:
                continue
            r["_i"] = i
            sigs.append(r)
            cl_map[(code, i)] = cl
            hi_map[(code, i)] = hi
            op_map[(code, i)] = op
            dt_map[(code, i)] = dt

    # 非重叠交易臂（同票 10 日内首个信号）
    seen = {}
    nonov = []
    for r in sorted(sigs, key=lambda x: (x["code"], x["_i"])):
        c = r["code"]
        if r["_i"] <= seen.get(c, -1):
            continue
        seen[c] = r["_i"] + 10
        nonov.append(r)

    groups = {
        "all": lambda r: True,
        "buy_signal": lambda r: bool(r.get("buy_signal")),
        "涨停强趋势": lambda r: str(r.get("buy_type") or "").startswith("涨停强趋势"),
        "market_up>=3": lambda r: int(r.get("market_up") or 0) >= 3,
        "score>=85": lambda r: float(r.get("score") or 0) >= 85,
        "score75-85": lambda r: 75 <= float(r.get("score") or 0) < 85,
        "score<75": lambda r: float(r.get("score") or 0) < 75,
    }
    result = {}
    for gname, fn in groups.items():
        sub = [r for r in nonov if fn(r)]
        for entry, tag in (("close", "信号日收盘买"), ("next_open", "次日开盘买")):
            rets, his = [], []
            for r in sub:
                c, i = r["code"], r["_i"]
                cl, hi, op = cl_map[(c, i)], hi_map[(c, i)], op_map[(c, i)]
                if entry == "close":
                    base = cl[i]
                    win = cl[i:i + 6]
                    hwin = hi[i + 1:i + 6]
                else:
                    if i + 1 >= len(cl):
                        continue
                    base = op[i + 1]
                    win = cl[i + 1:i + 7]
                    hwin = hi[i + 1:i + 6]
                if base <= 0 or len(win) < 6 or len(hwin) < 5 or not _clean(win):
                    continue
                rets.append([(x / base - 1.0) * 100.0 for x in win[1:]])
                his.append((max(hwin) / base - 1.0) * 100.0)
            result.setdefault(gname, {})[tag] = _summary(rets, his)

    print("非重叠信号 n=%d（%s 起，全样本含涨停强趋势/回踩买点）" % (len(nonov), a.start))
    print("\n== 信号日收盘买入 → D+1~D+5 收盘盈利概率（>0） ==")
    print("  分组           n   |  D+1   D+2   D+3   D+4   D+5  | 任一D盈利 任一D≥2% 最高≥2% | D+5均值")
    for g in groups:
        s = result[g]["信号日收盘买"]
        d = s.get("daily", {})
        if not s.get("n"):
            continue
        print("  %-12s %5d | %5.1f %5.1f %5.1f %5.1f %5.1f | %8.1f %8.1f %8.1f | %+6.2f"
              % (g, s["n"], d["D+1"]["win_pct"], d["D+2"]["win_pct"], d["D+3"]["win_pct"],
                 d["D+4"]["win_pct"], d["D+5"]["win_pct"], s["any_close_win_pct"],
                 s["any_close_ge2_pct"], s["max_hi_ge2_pct"], d["D+5"]["mean"]))

    doc = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "涨停强趋势 D+1~D+5 盈利概率专项回测",
        "cmd": "python smalltools/bt/limit_trend_d1_d5_bt.py --start %s" % a.start,
        "start": a.start, "end": a.end or "数据末端",
        "n_signals_all": len(sigs), "n_nonoverlap": len(nonov),
        "entry_defs": {
            "信号日收盘买": "以信号日 close 为成本，D+1..D+5 每日 close 比较",
            "次日开盘买": "以 D+1 open 为成本，D+1..D+5 每日 close 比较",
        },
        "groups": result,
        "conclusion": "见 groups 各分组信号日收盘买 / 次日开盘买的 D+1~D+5 逐日胜率与「任一 D 收盘盈利」概率；"
                      "涨停强趋势入选多≠逐日胜率高，需结合 D+1 追高溢价与 max_hi_ge2_pct 决定是否等回踩兑现。",
        "limits": "非重叠臂同票10交易日只取首信号；脏点整笔剔除；未扣手续费/印花税与打板滑点；"
                  "次日开盘买未过滤一字板不可成交情形，属乐观上界。",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("\nsaved: %s (%.1fs)" % (OUT, time.time() - t0))
    return 0


if __name__ == "__main__":
    main()
