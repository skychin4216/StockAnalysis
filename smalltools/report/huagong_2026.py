# -*- coding: utf-8 -*-
"""华工科技 sz000988 2026年7~11月 买点/卖点（用户任务3）。

用最新方法：
- 买点：六维波谷 / wave共振 / 转折+次日确认（D）三种口径并列
- 卖点：ATR动态出场（3x首卖/2x追踪/2x止损/25日）+ 六维卖点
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
from wave.wave_sector_atr_fit import build, exit_atr
from wave.wave_atr_exit import exit_signal

CODE = 'sz000988'
store = load_store()
sn = [s for s in (store.get(CODE, {}).get('snaps') or []) if s.get('close')]
A = build(sn); ind = P6.compute_all(sn)
c = A['c']; n = A['n']

START, END = '2026-07-01', '2026-11-30'
in_range = lambda d: START <= d[:10] <= END

print('华工科技 %s: %d 根, %s ~ %s' % (CODE, len(sn), sn[0]['date'], sn[-1]['date']))

# ── 买点 ──
print('\n=== 买点（2026-07 ~ 11）===')
buys = {'六维波谷': [], 'wave共振': [], '转折+次日确认': []}
for i in range(80, n - 2):
    d = sn[i]['date']
    if not in_range(d):
        continue
    r6 = P6.buy_point(sn, i, ind=ind)
    if r6['ok']:
        buys['六维波谷'].append((d, c[i], r6['score'], ','.join(r6['parts'])[:45]))

    if A['islow'][i] and A['res'][i] >= 2 and A['disc'][i] >= 3.0:
        buys['wave共振'].append((d, c[i], A['disc'][i], A['res'][i]))

    # 转折+次日确认：昨日近5日新低 + 今日阳 + 超卖 + 次日继续涨
    drop5 = (c[i]/c[i-5]-1)*100 if i >= 5 else 0
    over = ((ind['BB'][i] or 100) < 25 or
            (ind['RSI1'][i] is not None and ind['RSI1'][i] < 25) or
            (ind['BIAS1'][i] is not None and ind['BIAS1'][i] < -6))
    prev_low = c[i-1] <= min(c[i-7:i-1]) if i >= 7 else False
    if prev_low and c[i] > c[i-1] and over and drop5 < 0 and c[i+1] > c[i]:
        buys['转折+次日确认'].append((d, c[i], round(drop5,1), next((x['date'] for x in sn[max(0,i-6):i+1] if (ind['BB'][sn.index(x)] or 100)<25), '')))

for k, v in buys.items():
    print('\n【%s】%d 次' % (k, len(v)))
    for x in v[:12]:
        if k == '六维波谷':
            print('  %s 买%.2f 六维%d分 | %s' % (x[0], x[1], x[2], x[3]))
        elif k == 'wave共振':
            print('  %s 买%.2f 折价%.1f%% 共振%d' % (x[0], x[1], x[2], x[3]))
        else:
            print('  %s 买%.2f 近5日%.1f%% 超卖确认' % (x[0], x[1], x[2]))

# ── 卖点（以六维最近买点为起点，看ATR何时卖）──
print('\n=== 卖点（六维买点后的ATR出场）===')
if buys['六维波谷']:
    for d0, p0, _, _ in buys['六维波谷'][-5:]:
        i0 = next((i for i,s in enumerate(sn) if s['date']==d0), None)
        if i0 is None or i0 >= n-2:
            continue
        pnl, days = exit_atr(A, i0, c[i0], 3, 2, 2, 25)
        si = min(i0+days, n-1)
        print('  %s 买%.2f → %s 卖%.2f (%+5.2f%%, 持%d日)' % (
            d0, p0, sn[si]['date'], c[si], pnl-0.3, days))

# 六维卖点
print('\n=== 六维卖点（sell_point ok）===')
sells = []
for i in range(80, n):
    d = sn[i]['date']
    if not in_range(d):
        continue
    r = P6.sell_point(sn, i, ind=ind)
    if r['ok']:
        sells.append((d, c[i], r['score'], ','.join(r['parts'])[:40]))
for x in sells[:12]:
    print('  %s 收%.2f 卖点%d分 | %s' % (x[0], x[1], x[2], x[3]))
print('  合计 %d 次' % len(sells))
