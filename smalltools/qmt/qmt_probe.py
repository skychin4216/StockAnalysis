# -*- coding: utf-8 -*-
"""探测QMT历史日线：诊断为什么get_market_data2只返回1根。"""
import json, os, sys

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
from kline import kline_store as K 

# 1) 本地kline_store有多少票有多少根
st = K.load_store()
print('kline_store 股票数', len(st))
counts = {}
for k, v in st.items():
    sn = [s for s in (v.get('snaps') or []) if s.get('close')]
    counts[k] = len(sn)
print('根数分布', {n: sum(1 for x in counts.values() if x == n) for n in set(counts.values()) if n < 500})
print('>=100根', sum(1 for x in counts.values() if x >= 100))

# 2) QMT 导出的日线
p = os.path.join(ROOT, 'data', '_qmt_bridge', 'kline_export.json')
d = json.load(open(p, encoding='utf-8'))
bars = d.get('bars') or {}
print('\nQMT kline_export', len(bars), '只')
c2 = {}
for k, v in bars.items():
    c2[len(v)] = c2.get(len(v), 0) + 1
print('根数分布', c2)
print('样例', list(bars.items())[0][0], list(bars.items())[0][1][:2])
