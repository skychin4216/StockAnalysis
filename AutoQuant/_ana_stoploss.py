# -*- coding: utf-8 -*-
"""止损单解剖：XML 长线止损单的 state/月份/行情分布 → 设计过滤规则"""
import json
import sys
from collections import defaultdict

path = sys.argv[1] if len(sys.argv) > 1 else "wf_R2_2526.json"
d = json.load(open(path, encoding="utf-8"))
trs = []
for eng, periods in d["trades"].items():
    for per, lst in periods.items():
        for t in lst:
            t = dict(t)
            t["engine"] = eng
            t["period"] = per
            trs.append(t)

eng = sys.argv[2] if len(sys.argv) > 2 else "xml"
per = sys.argv[3] if len(sys.argv) > 3 else "long"
sel = [t for t in trs if t["engine"] == eng and t["period"] == per and t.get("ret") is not None]
sl = [t for t in sel if t.get("reason") == "止损"]
hold = [t for t in sel if t.get("reason") != "止损"]
print("engine=%s period=%s  全部 n=%d 止损 n=%d 非止损 n=%d" % (eng, per, len(sel), len(sl), len(hold)))
wr_sl = sum(1 for t in sl if t["ret"] > 0) * 100.0 / max(len(sl), 1)
wr_h = sum(1 for t in hold if t["ret"] > 0) * 100.0 / max(len(hold), 1)
print("止损单胜率 %.0f%% | 非止损胜率 %.0f%%" % (wr_sl, wr_h))

print("\n--- 止损单按 state ---")
g = defaultdict(list)
for t in sl:
    g[t["state"]].append(t["ret"])
for st, rs in sorted(g.items(), key=lambda kv: -len(kv[1])):
    n = len(rs)
    w = sum(1 for r in rs if r > 0)
    print("  %-11s n=%3d 胜率%3.0f%% 均%+6.2f%%" % (st, n, w * 100.0 / n, sum(rs) / n))

print("\n--- 止损单按 sig 月份 ---")
g = defaultdict(list)
for t in sl:
    g[t["sig"][:7]].append(t["ret"])
for m, rs in sorted(g.items()):
    print("  %s n=%2d 均%+6.2f%%" % (m, len(rs), sum(rs) / len(rs)))

print("\n--- 非止损单(持有到期/止盈)按 state ---")
g = defaultdict(list)
for t in hold:
    g[t["state"]].append(t["ret"])
for st, rs in sorted(g.items(), key=lambda kv: -len(kv[1])):
    n = len(rs)
    w = sum(1 for r in rs if r > 0)
    print("  %-11s n=%3d 胜率%3.0f%% 均%+6.2f%%" % (st, n, w * 100.0 / n, sum(rs) / n))

print("\n--- 止损单持有时长(买入->卖出交易日数) ---")
import datetime


def days(a, b):
    try:
        return (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days
    except Exception:
        return -1


for t in sl[:15]:
    print("  %s %s %s buy=%s sell=%s 持%d天 ret=%+.1f%%" % (
        t["state"], t["code"], t["name"][:8], t["buy"], t["sell"], days(t["buy"], t["sell"]), t["ret"]))
