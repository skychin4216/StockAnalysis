# -*- coding: utf-8 -*-
"""回溯最近共振埋伏信号的 D+1~D+5 收益（2026-11-26 用户任务6）。"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys
HERE = TOOLS
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from kline import kline_store as K 

d = json.load(open(os.path.join(ROOT, 'data', '_resonance_ambush.json'), encoding='utf-8'))
st = K.load_store()
print('%-11s %-10s %8s | %s' % ('信号日','股票','信号价','D+1~D+5 最高涨幅%'))
all_r = []
for grp in d.get('groups') or []:
    date = grp.get('date') or grp.get('signalDate') or ''
    for it in (grp.get('items') or grp.get('hits') or []):
        code = it.get('code') or ''
        snaps = [s for s in (st.get(code, {}).get('snaps') or []) if s.get('close')]
        idx = next((i for i, s in enumerate(snaps) if s.get('date') == date), None)
        if idx is None:
            print(date, code, '无数据'); continue
        px = snaps[idx]['close']
        rets = []
        for k in range(1, 6):
            if idx + k < len(snaps):
                hi = float(snaps[idx+k].get('high') or snaps[idx+k]['close'])
                rets.append(round((hi/px-1)*100, 2))
            else: rets.append(None)
        name = (it.get('name') or '')[:8]
        print('%-11s %-10s %8.2f | %s' % (date, name, px, rets))
        all_r += [x for x in rets if x is not None]
print('\n全样本 n=%d 均值%+.2f%% 胜率%.1f%% 最大%+.2f%% 最小%+.2f%%' % (
    len(all_r), sum(all_r)/max(1,len(all_r)),
    sum(1 for x in all_r if x>0)*100.0/max(1,len(all_r)),
    max(all_r) if all_r else 0, min(all_r) if all_r else 0))
