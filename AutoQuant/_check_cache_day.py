# -*- coding: utf-8 -*-
"""检查 cache 中 2024-06-10/11 snap 的字段结构，定位引擎卡死根源"""
import json
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "smalltools"))
from _full_cycle_backtest import load_cache  # noqa: E402

cache = load_cache()
print("codes=%d" % len(cache))
D10, D11 = "2024-06-10", "2024-06-11"
cnt10 = cnt11 = 0
bad = []
samples = []
for code, e in cache.items():
    snaps = e.get("snaps", [])
    if not snaps:
        continue
    last = snaps[-1]["date"]
    # 该股票是否有 6-10 / 6-11
    for d in (D10, D11):
        if any(s["date"] == d for s in snaps[-60:]):
            pass
    dates = [s["date"] for s in snaps]
    if D10 in dates:
        cnt10 += 1
    if D11 in dates:
        cnt11 += 1
    # 检查 6-11 当天的 snap 类型
    for s in snaps:
        if s["date"] == D11:
            for k, v in s.items():
                if k != "date" and not isinstance(v, (int, float)) and not (
                        isinstance(v, str) and k in ("name", "changePct")):
                    bad.append((code, k, repr(v)[:60]))
            if len(samples) < 3:
                samples.append((code, s))
            break
    # 找 snap 序列断裂点：date 非严格递增或在 2024-06 有重复
    if len(dates) >= 2:
        for i in range(max(0, len(dates) - 4000), len(dates)):
            if dates[i] <= dates[i - 1]:
                bad.append((code, "date-not-increasing", dates[i - 1], dates[i]))
                break
print("有%s的股票数=%d, 有%s的股票数=%d" % (D10, cnt10, D11, cnt11))
print("异常数=%d" % len(bad))
for b in bad[:20]:
    print("  BAD", b)
print("6-11 snap 样本:")
for code, s in samples:
    print("  ", code, s)
