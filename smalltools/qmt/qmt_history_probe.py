# -*- coding: utf-8 -*-
"""QMT历史K线能力探测说明 + 生成全历史导出指令（2026-11-26）。

问题：能否从2008年获取完整历史K线？
答案：QMT get_market_data2(fields, codes, period, start_time, end_time, count, ...)
      支持 start_time='20080101'。但前提是QMT客户端本地已下载该股历史数据。
      若未下载，需先 download_history_data（内置策略ContextInfo.context无此方法，
      但QMT客户端「数据管理→历史数据下载」可批量下载）。

本脚本：
1) 检查当前 kline_export 的历史起点
2) 生成 core/qmt/WBO.py 的「全历史模式」配置（start_time=20080101）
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

import json, os, sys
ROOT = _ROOT

d = json.load(open(os.path.join(ROOT, 'data', '_qmt_bridge', 'kline_export.json'), encoding='utf-8'))
bars = d.get('bars') or {}
starts = [v[0]['date'] for v in bars.values() if v]
print('股票数', len(bars))
print('最早起点分布(前8):', sorted(set(starts))[:8])
print('最早', min(starts) if starts else '-', '最晚', max(starts) if starts else '-')
print('每只bar数范围', min(len(v) for v in bars.values()), '~', max(len(v) for v in bars.values()))

# 本地kline_store起点
st = json.load(open(os.path.join(ROOT, 'data', 'kline_store.json'), encoding='utf-8'))
kstarts = []
for k, v in list(st.items())[:200]:
    sn = v.get('snaps') or []
    if sn and sn[0].get('date'): kstarts.append(sn[0]['date'])
print('\n本地kline_store 最早前8:', sorted(set(kstarts))[:8])
print('本地最早', min(kstarts) if kstarts else '-')
