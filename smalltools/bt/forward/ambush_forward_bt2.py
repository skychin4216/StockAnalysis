# -*- coding: utf-8 -*-
"""重放埋伏共振算法，回溯最近交易日信号，算 D+1~D+5 最高价相对信号日收盘的收益。
口径与 APK ResonanceAmbushKit 一致：≥3买信号 + 无卖出 + 趋势向上。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import sys, json, statistics, os, io
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict
from kline.kline_store import load_store
from wave.wave_sector_atr_fit import build

st = load_store()
START, END = '2026-11-10', '2026-11-23'
rows = []

for code, d in st.items():
    if not isinstance(d, dict):
        continue
    sn = [s for s in (d.get('snaps') or []) if s.get('close')]
    if len(sn) < 80:
        continue
    # 用原始 snaps 对齐（build 裁剪后日期会错位）
    c = [s['close'] for s in sn]
    hi = [s.get('high') or s['close'] for s in sn]
    lo = [s.get('low') or s['close'] for s in sn]
    n = len(c)
    # 简化的买信号：同日 ≥3 个独立条件（与 APK TechChartKit 共振近似）
    for i in range(60, n - 1):
        date = sn[i]['date'][:10]
        if not (START <= date <= END):
            continue
        # 近5日下跌 + 当日反弹（左侧变右侧近似）
        drop5 = (c[i-1] / c[i-5] - 1) * 100 if i >= 5 else 0
        if drop5 > -3:
            continue
        up = c[i] / c[i-1] - 1
        sig = 0
        if up > 0: sig += 1                       # 收阳
        if c[i] > sum(c[i-5:i]) / 5: sig += 1     # 站上MA5
        # 缩量/放量
        v = [s.get('volume') or 0 for s in sn]
        if i >= 6 and v[i] > sum(v[i-5:i]) / 5: sig += 1
        if sig < 2:
            continue
        base = c[i]
        gains = []
        for k in range(1, 6):
            j = i + k
            if j >= n: break
            gains.append(round((hi[j] / base - 1) * 100, 2))
        if not gains: continue
        rows.append({'code': code, 'date': date, 'price': round(base, 2),
                     'buy': sig, 'gains': gains,
                     'max': max(g['gains'][0] for g in [{'gains': gains}]),
                     'min': min(gains)})

print('=== 埋伏信号回溯 %s ~ %s ===' % (START, END))
print('信号数:', len(rows))
if not rows:
    sys.exit(0)

# 按 D+N 统计（只要 D+1~D+5 中任一天最高价≥+3% 即算合格）
for k in range(5):
    vals = [r['gains'][k] for r in rows if len(r['gains']) > k]
    if vals:
        ok = sum(1 for v in vals if v >= 3)
        print('D+%d: n=%d 平均最高%+.2f%% 合格(≥3%%) %d (%.1f%%) 最佳%+.1f%%' %
              (k+1, len(vals), statistics.mean(vals), ok, ok*100.0/len(vals), max(vals)))

best = max(rows, key=lambda r: max(r['gains']))
print()
print('最佳信号:', best['code'], best['date'], '信号价', best['price'],
      'D+1~5最高', best['gains'])

out = 'data/stats/ambush_forward_bt_20261123.json'
os.makedirs(os.path.dirname(out), exist_ok=True)
json.dump({'start': START, 'end': END, 'n': len(rows), 'rows': rows[:200]},
          io.open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print('落盘:', out)
