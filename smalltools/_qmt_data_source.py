# -*- coding: utf-8 -*-
"""QMT 数据源（2026-11-26 重写）：本地kline_store为历史主源 + QMT补当日实时。

旧设计的错：QMT kline_export 每票只有1根当日快照，却标记 source=QMT，
导致 bars() 因 len<20 回退 kline_store —— 白折腾且误导。

正确架构（数据时效性最大化）：
  历史120根：kline_store（777只，完整）
  当日实时：QMT kline_export 的1根（若新鲜）覆盖/追加到末根
  → bars() 永远返回完整历史 + 最新QMT价，不再有"回退"概念。

接口：
  bars(code, n=120) -> 完整snaps（历史+QMT当日）
  source() -> 'QMT+local' | 'local'
  is_fresh(max_age_sec=300) -> QMT当日数据是否新鲜
"""
from __future__ import print_function
import json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
KLINE_EXPORT = os.path.join(ROOT, 'data', '_qmt_bridge', 'kline_export.json')
MINUTE_EXPORT = os.path.join(ROOT, 'data', '_qmt_bridge', 'minute_export.json')


def _load_qmt():
    try:
        d = json.load(open(KLINE_EXPORT, encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def is_fresh(max_age_sec=300):
    d = _load_qmt()
    ts = d.get('ts') or 0
    return bool(ts) and (time.time() - float(ts)) <= max_age_sec


def source():
    return 'QMT+local' if is_fresh() else 'local'


def _norm_qmt_key(code):
    c = str(code or '').upper()
    if c.startswith(('SH', 'SZ', 'BJ')) and len(c) > 2 and c[2] != '.':
        num = c[2:]; mkt = c[:2]
    elif '.' in c:
        num, mkt = c.split('.')
    else:
        num = ''.join(ch for ch in c if ch.isdigit())[-6:]
        mkt = 'SH' if num.startswith(('6', '5', '9')) else ('BJ' if num.startswith(('4', '8')) else 'SZ')
    return num + '.' + mkt


def qmt_today(code):
    """取QMT当日1根（若新鲜）。"""
    d = _load_qmt()
    if not is_fresh():
        return None
    key = _norm_qmt_key(code)
    seq = (d.get('bars') or {}).get(key)
    if seq and len(seq) > 0:
        return seq[-1]
    # 裸码兜底
    bare = ''.join(ch for ch in str(code or '') if ch.isdigit())[-6:]
    for k, v in (d.get('bars') or {}).items():
        if k.replace('.SH','').replace('.SZ','').replace('.BJ','') == bare and v:
            return v[-1]
    return None


def bars(code, n=120):
    """完整历史snaps（kline_store）+ QMT当日实时覆盖末根。"""
    # 1) 本地完整历史
    local = []
    try:
        import _kline_store as K
        full = K.load_store()
        cs = str(code or '').upper()
        bare = ''.join(ch for ch in cs if ch.isdigit())[-6:]
        if bare.startswith(('6', '5', '9')): mkt = 'sh'
        elif bare.startswith(('0', '3')): mkt = 'sz'
        else: mkt = 'bj'
        for k in (code, cs, mkt + bare):
            snaps = (full.get(k) or {}).get('snaps')
            if snaps:
                local = [s for s in snaps if s.get('close')][-n:]
                break
    except Exception:
        pass
    # 2) QMT当日实时覆盖/追加
    today = qmt_today(code)
    if today and local:
        dstr = str(today.get('date') or '')
        fmt = dstr[:4] + '-' + dstr[4:6] + '-' + dstr[6:8] if len(dstr) == 8 else dstr
        if local[-1].get('date') == fmt:
            merged = dict(local[-1]); merged.update(today); merged['date'] = fmt
            local[-1] = merged   # 覆盖末根
        elif fmt > str(local[-1].get('date') or ''):
            local.append(dict(today, date=fmt))
            local = local[-n:]
    elif today and not local:
        dstr = str(today.get('date') or '')
        fmt = dstr[:4] + '-' + dstr[4:6] + '-' + dstr[6:8] if len(dstr) == 8 else dstr
        local = [dict(today, date=fmt)]
    return local


def minute_bars(code, max_age_sec=180):
    """读QMT导出的1分钟K线（供做T/分时分析）；过期返回空。"""
    try:
        d = json.load(open(MINUTE_EXPORT, encoding='utf-8'))
        if time.time() - float(d.get('ts') or 0) > max_age_sec:
            return []
        c = str(code or '').upper()
        key = _norm_qmt_key(code)
        bars = d.get('bars') or {}
        if key in bars: return bars[key]
        bare = ''.join(ch for ch in c if ch.isdigit())[-6:]
        for k, v in bars.items():
            if k.replace('.SH','').replace('.SZ','') == bare: return v
    except Exception:
        pass
    return []


if __name__ == '__main__':
    print('source', source(), 'fresh', is_fresh())
    for c in ['sh600188', '000001.SZ', 'sh600000']:
        b = bars(c, 5)
        print(c, 'bars', len(b), 'last', b[-1].get('date') if b else '-', b[-1].get('close') if b else '-')
