# -*- coding: utf-8 -*-
import json, os, sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
_HERE = TOOLS
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from bt.full_cycle_backtest import load_cache, run_period, SELL_RULES, stats

cache = load_cache()
all_dates = sorted({s["date"] for v in cache.values() for s in (v.get("snaps") or []) if s.get("date")})
date_to_idx = {d: i for i, d in enumerate(all_dates)}

PJ = os.path.join(_HERE, "..", "app", "src", "main", "assets", "backtest_params.json")
fitted = json.load(open(PJ, encoding="utf-8")) if os.path.exists(PJ) else {}
sell_rules = fitted.get("sell_rules", {})


def evals(period, rule):
    r = run_period(cache, all_dates, date_to_idx, period, rule=rule)
    if not r:
        return None
    rets = [t["ret"] for t in r["trades"]]
    n, avg, wr, cum, pf, _ = stats(rets)
    return dict(n=n, avg=avg, wr=wr, cum=cum, pf=pf, nret=r["nav"]["total_ret"])


print("A/B 开始（4周期 x 拟合/默认）", flush=True)
rows = []
for period in SELL_RULES.keys():
    dr = SELL_RULES[period]
    jk = period.replace("短线", "")
    fr = (sell_rules.get(jk) or sell_rules.get(period) or {}).get("default") or dr
    print(">>> %s 默认规则" % period, flush=True)
    d = evals(period, dr)
    print(">>> %s 拟合规则" % period, flush=True)
    f = evals(period, fr)
    if d and f:
        rows.append((period, d, f))
        print("<<< %s 默认均%+.2f/胜%.1f/净%+.2f  拟合均%+.2f/胜%.1f/净%+.2f" % (
            period, d["avg"], d["wr"], d["nret"], f["avg"], f["wr"], f["nret"]), flush=True)

print("=" * 70, flush=True)
print("A/B 结果（拟合 vs 默认，退出规则口径）", flush=True)
print("=" * 70, flush=True)
for period, d, f in rows:
    print("%s  默认均%+.2f/胜%.1f/净%+.2f  拟合均%+.2f/胜%.1f/净%+.2f" % (
        period, d["avg"], d["wr"], d["nret"], f["avg"], f["wr"], f["nret"]), flush=True)
