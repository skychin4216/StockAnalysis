# -*- coding: utf-8 -*-
"""QMT 反转桥接数据源（2026-11-21）：读 QMT 内置策略导出的 K线，回退 kline_store。

QMT 内置策略（能取实时数据）把候选池全票日K写到 data/_qmt_bridge/kline_export.json，
本模块供 smalltools 选股/回测读取；QMT 数据不可用/过期时回退 kline_store（不伪造）。
接口：
  bars(code, n=120) -> list[dict]  优先 QMT K线，回退 kline_store
  source() -> 'QMT' | 'kline_store'
  is_fresh(max_age_sec=300) -> bool
"""
from __future__ import print_function
import json, os, sys, time

HERE=os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
KLINE_EXPORT=os.path.join(ROOT,'data','_qmt_bridge','kline_export.json')
MINUTE_EXPORT=os.path.join(ROOT,'data','_qmt_bridge','minute_export.json')

def _load():
    try:
        d=json.load(open(KLINE_EXPORT,encoding='utf-8'))
        return d if isinstance(d,dict) else {}
    except Exception:
        return {}

def is_fresh(max_age_sec=300):
    d=_load(); ts=d.get('ts') or 0
    return bool(ts) and (time.time()-float(ts))<=max_age_sec

def source():
    return 'QMT' if is_fresh() else 'kline_store'

def bars(code, n=120):
    """code 支持 sh600000/600000.SH/600000。返回旧→新 snaps。"""
    d=_load()
    if is_fresh():
        c=str(code or '').upper()
        # 归一到 QMT code 格式 600000.SH
        if c.startswith(('SH','SZ','BJ')):
            num=c[2:]; mkt=c[:2].upper()
        elif '.' in c:
            num,mkt=c.split('.')
        else:
            num=c; mkt='SH' if num.startswith(('6','5','9')) else ('BJ' if num.startswith(('8','4')) else 'SZ')
        key=num+'.'+mkt
        seq=(d.get('bars') or {}).get(key)
        if seq and len(seq)>=20:
            return seq[-n:]
    # 回退 kline_store
    try:
        import _kline_store as K
        full=K.load_store()
        _cs=str(code or '').upper()
        bare=(_cs.split('.')[0][2:] if _cs.startswith(('SH','SZ','BJ')) else _cs.split('.')[0])
        if bare.startswith(('6','5')): mkt='sh'
        elif bare.startswith(('0','3')): mkt='sz'
        else: mkt='bj'
        for k in (code, _cs, mkt+bare):
            snaps=(full.get(k) or {}).get('snaps')
            if snaps:
                return [s for s in snaps if s.get('close')][-n:]
    except Exception:
        pass
    return []

if __name__=='__main__':
    print('source:',source(),'fresh:',is_fresh())
    for c in ['sh000001','000001.SH','sz000823']:
        b=bars(c,5)
        print(c,'bars',len(b),'last',b[-1].get('date') if b else None)

def minute_bars(code, max_age_sec=180):
    """读 QMT 导出的1分钟K线（供做T/分时分析）；过期返回空。"""
    try:
        d=json.load(open(MINUTE_EXPORT,encoding='utf-8'))
        if time.time()-float(d.get('ts') or 0)>max_age_sec:
            return []
        c=str(code or '').upper()
        if c.startswith(('SH','SZ')) and c[2:3]!='.':
            key=c[2:]+'.'+c[:2]
        elif '.' in c:
            key=c
        else:
            key=c+('.SH' if c.startswith(('6','5')) else '.SZ')
        return (d.get('bars') or {}).get(key) or []
    except Exception:
        return []

