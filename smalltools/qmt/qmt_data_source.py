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

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
STORE = os.path.join(ROOT, 'data', 'kline_store.json')
MINUTE = os.path.join(ROOT, 'data', '_qmt_bridge', 'minute_export.json')
QMT = os.path.join(ROOT, 'data', '_qmt_bridge', 'kline_export.json')


def source():
    m = os.environ.get("DATA_SOURCE", "AUTO").upper()
    return 'QMT' if m == 'QMT' else ('kline_store' if m == 'OFFLINE' else 'AUTO')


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
    """数据源分流（2026-11-27 用户定稿「only QMT」）：
      DATA_SOURCE=QMT → 只读 QMT kline_export.json（断链返回空，绝不回退 kline_store）
      DATA_SOURCE=OFFLINE → 只读 kline_store（本地回测例外）
      DATA_SOURCE=AUTO → QMT 新鲜优先，否则 kline_store
    绝不静默回退：QMT 档断链必须让上层 fail-closed 抛错。
    """
    mode = os.environ.get("DATA_SOURCE", "AUTO").upper()
    if mode == "OFFLINE":
        return _bars_store(code, n)
    qmt_bars = _bars_qmt(code, n)
    if mode == "QMT":
        return qmt_bars  # 断链返回空，上层 get_bars_auto() 会 fail-closed
    if mode == "AUTO" and qmt_bars and is_fresh():
        return qmt_bars
    return _bars_store(code, n)


def _bars_qmt(code, n=120):
    """从 QMT kline_export.json 读 bar（真·QMT 数据源）。"""
    try:
        d = json.load(open(QMT, encoding='utf-8'))
    except Exception:
        return []
    bare = _bare(code)
    rows = []
    for qcode, seq in (d.get('bars') or {}).items():
        if _bare(qcode) != bare:
            continue
        for r in (seq or []):
            px = float(r.get('close') or 0)
            vol = float(r.get('volume') or 0)
            if px <= 0 or vol <= 0:
                continue
            dt = str(r.get('date') or '')
            rows.append({'date': dt[:4]+'-'+dt[4:6]+'-'+dt[6:8] if len(dt)==8 else dt,
                         'open': float(r.get('open') or px), 'high': float(r.get('high') or px),
                         'low': float(r.get('low') or px), 'close': px, 'volume': vol})
    return rows[-n:]


def _bars_store(code, n=120):
    """从 kline_store 取完整历史snaps（本地回测/OFFLINE 用）。"""
    try:
        d = json.load(open(STORE, encoding='utf-8'))
    except Exception:
        return []
    full = _full(code)
    entry = d.get(full) or d.get(_bare(code)) or {}
    snaps = [s for s in (entry.get('snaps') or []) if s.get('close') and float(s.get('close') or 0)>0]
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
