# -*- coding: utf-8 -*-
"""验证：用最新六维+wave方法，2025年10-11月能否选到华工科技(sz000988)。

用户问："昨天六维评分好像针对某些股票不适用，后来完善了，还记得是哪个么？"
答案：兖矿能源(sh600188)——波谷当天 OBV命中仅6%，修为"波谷后1-3天确认点"后提升到28.3%。
"""
from __future__ import print_function
import sys, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)

from wave import wave_point6 as P6 
from kline.kline_store import load_store
from wave.wave_signal_grade import grade_signal
from market.market_gate_prod import market_of, score_adjust

CODE = 'sz000988'
store = load_store()
sn = [s for s in (store.get(CODE, {}).get('snaps') or []) if s.get('close')]
print('华工科技 %s: %d 根K线 %s ~ %s' % (CODE, len(sn), sn[0]['date'], sn[-1]['date']))
ind = P6.compute_all(sn)

# ① 六维买点（最新修正版）
print('\n=== 六维波谷买点（2025-10 ~ 2025-11）===')
finds = []
for i in range(80, len(sn) - 1):
    d = sn[i]['date']
    if not ('2025-10' <= d[:7] <= '2025-11'):
        continue
    r = P6.buy_point(sn, i, ind=ind)
    if r['ok']:
        finds.append((d, sn[i]['close'], r['score'], r['parts'], r.get('price_trough')))
for d, px, sc, parts, pt in finds:
    print('  %s 收%.2f 六维%d分 价格波谷=%s %s' % (d, px, sc, pt, ','.join(parts)))
print('  合计 %d 次' % len(finds))

# ② wave共振口径
from wave.wave_sector_atr_fit import build
A = build(sn)
print('\n=== wave共振口径（下跌+折价≥3%+共振≥2，2025-10~11）===')
c = A['c']; n = A['n']
wfs = []
for i in range(80, n):
    d = sn[i]['date']
    if not ('2025-10' <= d[:7] <= '2025-11'):
        continue
    if A['islow'][i] and A['res'][i] >= 2 and A['disc'][i] >= 3.0:
        wfs.append((d, c[i], round(A['disc'][i], 2), A['res'][i]))
for d, px, disc, res in wfs:
    print('  %s 收%.2f 折价%.1f%% 共振%d' % (d, px, disc, res))
print('  合计 %d 次' % len(wfs))

# ③ 按市场指数闸门加分
print('\n=== 市场闸门（华工=深主板）===')
dt = sn[-1]['date']
print('  最新:', score_adjust(store, CODE, dt), '| 市场:', market_of(CODE))
