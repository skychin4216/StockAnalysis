# -*- coding: utf-8 -*-
"""用真实 _resonance_ambush.json 的埋伏信号，算 D+1~D+5 最高价相对信号日收盘收益。"""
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

import sys, json, io, os, statistics
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from kline.kline_store import load_store

st = load_store()
doc = json.load(io.open('data/picks/_resonance_ambush.json', encoding='utf-8'))
print('埋伏更新:', doc.get('updated'), '命中:', doc.get('hit_count'))

rows = []
for g in doc.get('groups') or []:
    date = g.get('date')
    for h in g.get('hits') or []:
        code = h.get('code')
        sn = [s for s in (st.get(code, {}).get('snaps') or []) if s.get('close')]
        idx = next((i for i, s in enumerate(sn) if s['date'][:10] == date), None)
        if idx is None:
            continue
        base = sn[idx]['close']
        gains = []
        for k in range(1, 6):
            j = idx + k
            if j >= len(sn): break
            hi = sn[j].get('high') or sn[j]['close']
            gains.append(round((hi / base - 1) * 100, 2))
        rows.append({'code': code, 'name': h.get('name', ''), 'date': date,
                     'signal_price': round(base, 2), 'buy': h.get('buy_count'),
                     'gains': gains})

print('\n=== 真实埋伏信号 D+1~D+5 最高涨幅（相对信号日收盘）===')
print('信号数:', len(rows))
for r in rows:
    print(' %s %s %s 买%d 信号价%.2f → %s' %
          (r['date'], r['code'], r['name'][:8], r['buy'], r['signal_price'], r['gains']))

if rows:
    print('\n=== 分天统计 ===')
    for k in range(5):
        vals = [r['gains'][k] for r in rows if len(r['gains']) > k]
        if vals:
            ok = sum(1 for v in vals if v >= 3)
            print(' D+%d: n=%d 平均%+.2f%% 最高%+.1f%% 合格(≥3%%) %d/%d' %
                  (k+1, len(vals), statistics.mean(vals), max(vals), ok, len(vals)))
