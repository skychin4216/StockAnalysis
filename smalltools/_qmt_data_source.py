# -*- coding: utf-8 -*-
"""数据源（2026-11-26 用户定稿简化版）：本地 kline_store 唯一数据源。

架构：
  QMT 每10秒导出当日bar → _qmt_store.sync() 写回 kline_store（publish每轮）
  选股/回测/APK 只读 kline_store ← 唯一事实源
  
本模块保留接口兼容（bars/source/is_fresh/minute_bars），
但内部全部直接读 kline_store，不再有「QMT+local 双源判断」。
"""
from __future__ import print_function
import json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
STORE = os.path.join(ROOT, 'data', 'kline_store.json')
MINUTE = os.path.join(ROOT, 'data', '_qmt_bridge', 'minute_export.json')
QMT = os.path.join(ROOT, 'data', '_qmt_bridge', 'kline_export.json')


def source():
    return 'kline_store'


def is_fresh(max_age_sec=300):
    """QMT桥是否新鲜（仅用于状态显示，不影响bars()）。"""
    try:
        d = json.load(open(QMT, encoding='utf-8'))
        return time.time() - float(d.get('ts') or 0) <= max_age_sec
    except Exception:
        return False


def _bare(code):
    c = str(code or '').upper()
    if c.startswith(('SH','SZ','BJ')) and len(c) > 2 and c[2] != '.':
        return c[2:]
    if '.' in c:
        return c.split('.')[0]
    return ''.join(ch for ch in c if ch.isdigit())[-6:]


def _full(code):
    c = str(code or '').lower()
    bare = _bare(code)
    if c.startswith('sh') or bare.startswith(('6','5','9')): return 'sh' + bare
    if c.startswith('bj') or bare.startswith(('4','8')): return 'bj' + bare
    return 'sz' + bare


def bars(code, n=120):
    """从唯一数据源 kline_store 取完整历史snaps。"""
    try:
        d = json.load(open(STORE, encoding='utf-8'))
    except Exception:
        return []
    full = _full(code)
    entry = d.get(full) or d.get(_bare(code)) or {}
    snaps = [s for s in (entry.get('snaps') or []) if s.get('close')]
    return snaps[-n:]


def minute_bars(code, max_age_sec=180):
    """QMT分时（临时数据，供做T实时用；历史归档在 minute_history/）。"""
    try:
        d = json.load(open(MINUTE, encoding='utf-8'))
        if time.time() - float(d.get('ts') or 0) > max_age_sec: return []
        bare = _bare(code)
        for k, v in (d.get('bars') or {}).items():
            if _bare(k) == bare: return v
    except Exception:
        pass
    return []


if __name__ == '__main__':
    print('source', source(), 'fresh', is_fresh())
    for c in ['sh600188', '000001.SZ', 'sh600103']:
        b = bars(c, 3)
        print(c, 'bars', len(b), 'last', b[-1].get('date') if b else '-')
