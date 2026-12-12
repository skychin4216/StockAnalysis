# -*- coding: utf-8 -*-
"""现状卖出 reason 分布：止损/止盈/持有到期 对 XML 长/中线胜率与平均收益的贡献"""
import json
import os
import sys
from collections import Counter, defaultdict

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
JSONS = ["wf_H_1518.json", "wf_M_1923.json", "wf_R1_2324.json", "wf_R2_2526.json"]

for jf in JSONS:
    p = os.path.join(HERE, jf)
    if not os.path.exists(p):
        continue
    d = json.load(open(p, encoding="utf-8"))
    tr = (d.get("trades") or {}).get("xml") or {}
    print("\n== %s %s~%s" % (jf, d["window"][0], d["window"][1]))
    for pk in ("mid", "long"):
        trades = tr.get(pk) or []
        if not trades:
            continue
        by = defaultdict(list)
        for t in trades:
            by[t.get("reason", "?")].append(t.get("ret"))
        print("  XML %s n=%d:" % (pk, len(trades)))
        for reason, rets in sorted(by.items(), key=lambda kv: -len(kv[1])):
            n = len(rets)
            wr = sum(1 for r in rets if r > 0) / n * 100
            print("     %-6s n=%4d 胜率%5.1f%% 均%+6.2f%%" % (reason, n, wr, sum(rets) / n))
