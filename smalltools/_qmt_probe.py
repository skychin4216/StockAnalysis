# -*- coding: utf-8 -*-
"""探测QMT历史日线：诊断为什么get_market_data2只返回1根。"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _kline_store as K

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
p = 'data/_qmt_bridge/kline_export.json'
d = json.load(open(p, encoding='utf-8'))
bars = d.get('bars') or {}
print('\nQMT kline_export', len(bars), '只')
c2 = {}
for k, v in bars.items():
    c2[len(v)] = c2.get(len(v), 0) + 1
print('根数分布', c2)
print('样例', list(bars.items())[0][0], list(bars.items())[0][1][:2])
