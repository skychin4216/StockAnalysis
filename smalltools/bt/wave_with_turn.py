# -*- coding: utf-8 -*-
"""wave共振叠加 BB/OBV 拐头(像扫描股票池)的回测对比。

基线: wave共振 = 下跌趋势 + 折价 + >=2共振
变体:
 A 基线
 B +OBV谷拐上(加分)
 C +BB谷拐上(加分)
 D +OBV谷拐上 AND BB谷拐上
 E +两者任一
"""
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

import sys, statistics, os, io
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
        if len(sn) < 250:
            continue
        A = build(sn)
        if not A:
            continue
        snaps = A['snaps']  # 对齐日期
        c = A['c']; n = A['n']
        ind = PI.compute(snaps)
        obv = ind.get('obv') or []
        bb = ind.get('boll') or ind.get('bb') or []
        i = 60
        while i < n - 25:
            if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                i += 1
                continue
            if not (A['open'][i+1] < c[i]):
                i += 1
                continue
            pnl, days = exit_atr(A, i+1, min(A['open'][i+1], c[i+1]), 3, 2, 2, 25)
            net = pnl - 0.3
            # OBV谷拐上: 连续2日上升 且 在MA10上方
            obv_up = (i >= 3 and len(obv) > i+1 and
                      obv[i-2] < obv[i-1] < obv[i] and
                      obv[i] > sum(obv[i-9:i+1]) / 10 if i >= 10 else False)
            # BB谷拐上: %B 前低后升
            bb_up = False
            if len(bb) > i+1 and i >= 3:
                try:
                    b0, b1, b2 = float(bb[i-2]), float(bb[i-1]), float(bb[i])
                    bb_up = b1 <= b0 and b2 > b1 and b2 < 50
                except Exception:
                    pass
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

print('=== wave共振 + BB/OBV拐头（像扫描股票池）===')
for k, label in [('A','基线(无拐头要求)'), ('B','+OBV谷拐上'), ('C','+BB谷拐上'),
                 ('D','+OBV且BB谷拐上'), ('E','+OBV或BB谷拐上')]:
    print(' %s %-18s %s' % (k, label, stat(buckets[k])))
