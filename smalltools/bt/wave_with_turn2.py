# -*- coding: utf-8 -*-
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

import sys, statistics
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from kline.kline_store import load_store
from wave.wave_sector_atr_fit import build, exit_atr
from sector.sector_extra_map import EXTRA_SECTORS
from phase import phase4_indicators as PI 

st = load_store()
buckets = {k: [] for k in 'ABCDE'}

for board, codes in EXTRA_SECTORS.items():
    for code in codes:
        sn = [s for s in (st.get(code, {}).get('snaps') or []) if s.get('close')]
        if len(sn) < 250: continue
        A = build(sn)
        if not A: continue
        snaps = A['snaps']
        c = A['c']; n = A['n']
        ind = PI.compute(snaps)
        pb = ind.get('percent_b') or []
        # 自算OBV
        obv = [0.0] * n
        for k in range(1, n):
            vol = float(snaps[k].get('volume') or 0)
            obv[k] = obv[k-1] + (vol if c[k] > c[k-1] else (-vol if c[k] < c[k-1] else 0))
        i = 60
        while i < n - 25:
            if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                i += 1; continue
            if not (A['open'][i+1] < c[i]):
                i += 1; continue
            pnl, days = exit_atr(A, i+1, min(A['open'][i+1], c[i+1]), 3, 2, 2, 25)
            net = pnl - 0.3
            obv_up = (i >= 10 and obv[i-2] < obv[i-1] < obv[i] and
                      obv[i] > sum(obv[i-9:i+1]) / 10)
            bb_up = False
            if len(pb) > i+1 and i >= 3:
                b0, b1, b2 = pb[i-2], pb[i-1], pb[i]
                if b1 and b2 is not None and b1 <= b0 and b2 > b1 and b2 < 0.5:
                    bb_up = True
            buckets['A'].append(net)
            if obv_up: buckets['B'].append(net)
            if bb_up: buckets['C'].append(net)
            if obv_up and bb_up: buckets['D'].append(net)
            if obv_up or bb_up: buckets['E'].append(net)
            i += days + 1

def stat(v):
    if len(v) < 5: return 'n=%d 样本不足' % len(v)
    w = [x for x in v if x > 0]; l = [abs(x) for x in v if x < 0]
    return 'n=%-4d 胜%.1f%% 期望%+.2f%% 盈亏比%.2f' % (
        len(v), len(w)*100.0/len(v), statistics.mean(v),
        statistics.mean(w)/statistics.mean(l) if l else 0)

print('=== wave共振 + BB/OBV拐头（修正指标后）===')
for k, label in [('A','基线(无拐头)'), ('B','+OBV谷拐上'), ('C','+BB谷拐上'),
                 ('D','+OBV且BB'), ('E','+OBV或BB')]:
    print(' %s %-16s %s' % (k, label, stat(buckets[k])))
