# -*- coding: utf-8 -*-
"""修复 data/kline_store.json：snaps 按 date 排序 + 去重（保留首个=原有新块优先）。

背景：2008 扩展把老数据块 append 到新数据块尾部，导致 107 只股票 snaps
日期不单调（2026-09-04 后接 2008 老块）→ xml 引擎在 2024-06 起分析死循环/极慢。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "smalltools"))
from _full_cycle_backtest import CACHE  # noqa: E402

cache = json.load(open(CACHE, encoding="utf-8"))
fixed = sorted_count = dup = 0
for code, e in cache.items():
    snaps = e.get("snaps")
    if not snaps:
        continue
    seen = {}
    n_dup = 0
    for s in snaps:
        d = s["date"]
        if d in seen:
            n_dup += 1
            continue  # 保留首个（原新块优先）
        seen[d] = s
    out = [seen[d] for d in sorted(seen)]
    if len(out) != len(snaps):
        dup += n_dup
        fixed += 1
        e["snaps"] = out
    elif out != snaps:
        fixed += 1
        e["snaps"] = out
print("修复 %d 只(含 %d 重复snap被去重), 其余 %d 只保持原序"
      % (fixed, dup, len(cache) - fixed))

with open(CACHE, "w", encoding="utf-8") as f:
    json.dump(cache, f, ensure_ascii=False)
print("已写回", CACHE)

# 校验
cache2 = json.load(open(CACHE, encoding="utf-8"))
bad = 0
for code, e in cache2.items():
    dates = [s["date"] for s in e.get("snaps", [])]
    if any(dates[i] <= dates[i - 1] for i in range(1, len(dates))):
        bad += 1
print("校验：仍乱序股票数 =", bad)
