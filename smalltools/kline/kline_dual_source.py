# -*- coding: utf-8 -*-
"""K线双源获取（2026-11-22）—— QMT优先 + 非QMT回退，双接口可测。

用户要求：设计两个接口，默认QMT，同时必须有非QMT方案（无QMT时验证/测试）。

接口：
  get_bars_dual(code, n=250, prefer='qmt', allow_network=True) -> dict
    返回 {source:'QMT'|'NET'|'STORE', snaps:[...], ok:bool}
  fetch_net(code, n=1600) -> list[snaps]   非QMT：腾讯接口（限制单次<=1600根）
  fetch_qmt(code, n=250) -> list[snaps]    QMT：内置策略导出的 kline_export

优先级（prefer='qmt'）：
  1. QMT 桥接（is_fresh）
  2. kline_store 本地
  3. 腾讯网络（allow_network=True 时）
失败返回 ok=False 而非抛异常（便于测试）。
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json,os,sys,time,urllib.request

HERE=TOOLS
TOOLS=os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bootstrap # noqa: E402
ROOT=_bootstrap.ensure_path()  # 2026-12-02：QMT 子目录迁入 qmt/ 后仍需裸名可解析

NET_MAX_COUNT=1600   # 腾讯单次上限（超过报 param error）


def _secid(code):
    c=str(code)
    if c[:2].isalpha() and '.' not in c: return c
    bare=c.split('.')[0]
    if bare[:2].isalpha(): bare=bare[2:]
    return ('sh' if bare.startswith(('6','5','9')) else ('bj' if bare.startswith(('8','4')) else 'sz'))+bare


def fetch_qmt(code, n=250):
    """QMT桥接K线（内置策略导出）。"""
    try:
        from qmt import qmt_data_source as Q 
        if not Q.is_fresh(): return []
        b=Q.bars(code,n)
        return b or []
    except Exception:
        return []


def fetch_net(code, n=NET_MAX_COUNT, start='2020-01-01', end='2026-12-31'):
    """非QMT：腾讯日K（单次<=1600根）。"""
    sec=_secid(code)
    cnt=min(int(n),NET_MAX_COUNT)
    url=('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?'
         'param=%s,day,%s,%s,%d,qfq'%(sec,start,end,cnt))
    try:
        d=json.loads(urllib.request.urlopen(url,timeout=20).read().decode())
        node=(d.get('data') or {}).get(sec) or {}
        rows=node.get('qfqday') or node.get('day') or []
        return [{'date':r[0],'open':float(r[1]),'close':float(r[2]),
                 'high':float(r[3]),'low':float(r[4]),'volume':float(r[5])} for r in rows]
    except Exception:
        return []


def fetch_store(code, n=0):
    """本地 kline_store。"""
    try:
        from kline.kline_store import load_store
        sn=[s for s in (load_store().get(code,{}).get('snaps') or []) if s.get('close')]
        return sn[-n:] if n else sn
    except Exception:
        return []


def get_bars_dual(code, n=250, prefer='qmt', allow_network=True):
    """双源取K线：QMT优先 → STORE → NET。返回 {source,snaps,ok}。"""
    order=['qmt','store','net'] if prefer=='qmt' else ['store','net','qmt']
    for src in order:
        if src=='qmt':
            b=fetch_qmt(code,n)
            if len(b)>=20: return {'source':'QMT','snaps':b,'ok':True}
        elif src=='store':
            b=fetch_store(code,n)
            if len(b)>=20: return {'source':'STORE','snaps':b,'ok':True}
        elif src=='net' and allow_network:
            b=fetch_net(code,min(n*3,NET_MAX_COUNT))
            if len(b)>=20: return {'source':'NET','snaps':b[:n] if n and len(b)>n else b,'ok':True}
    return {'source':'NONE','snaps':[],'ok':False}


if __name__=='__main__':
    for code in (sys.argv[1:] or ['sh600188','sz002714']):
        r=get_bars_dual(code,250,prefer='qmt')
        print('%-10s source=%-6s ok=%s bars=%d %s'%(
            code,r['source'],r['ok'],len(r['snaps']),
            (r['snaps'][0]['date']+'~'+r['snaps'][-1]['date']) if r['snaps'] else ''))
