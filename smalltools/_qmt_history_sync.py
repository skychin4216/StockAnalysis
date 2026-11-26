# -*- coding: utf-8 -*-
"""请求QMT导出指定票2008起全历史 + 写回kline_store（2026-11-26）。

用法：
  python smalltools/_qmt_history_sync.py --request   # 生成请求（全池按批）
  python smalltools/_qmt_history_sync.py --apply     # 把QMT导出的历史写回kline_store
"""
from __future__ import print_function
import json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
BRIDGE = os.path.join(ROOT, 'data', '_qmt_bridge')
REQ = os.path.join(BRIDGE, 'kline_history_request.json')
EXPORT = os.path.join(BRIDGE, 'kline_history_export.json')
STORE = os.path.join(ROOT, 'data', 'kline_store.json')


def request(codes=None, batch=30):
    st = json.load(open(STORE, encoding='utf-8'))
    if not codes:
        # 只请求历史不足2008的票
        codes = [c for c, e in st.items()
                 if (e.get('snaps') or [{}])[0].get('date','') > '2010-01-01'
                 and not c.startswith(('sh000','sz399','bj899'))][:batch]
    os.makedirs(BRIDGE, exist_ok=True)
    json.dump({'status':'pending','start':'20080101','codes':codes,
               'ts':time.time()}, open(REQ,'w',encoding='utf-8'), ensure_ascii=False)
    print('请求 %d 只历史 -> %s' % (len(codes), REQ))
    print('QMT 编译新策略后会自动导出到 kline_history_export.json')
    print('然后运行 python smalltools/_qmt_history_sync.py --apply')


def apply():
    if not os.path.exists(EXPORT):
        print('无导出文件'); return
    d = json.load(open(EXPORT, encoding='utf-8'))
    bars = d.get('bars') or {}
    if not bars: print('导出为空'); return
    st = json.load(open(STORE, encoding='utf-8'))
    updated = 0
    for qcode, seq in bars.items():
        if not seq: continue
        bare = ''.join(ch for ch in qcode if ch.isdigit())[-6:]
        full = ('sh' if bare.startswith(('6','5','9')) else
                'bj' if bare.startswith(('4','8')) else 'sz') + bare
        entry = st.get(full) or {'name': bare, 'snaps': []}
        # 合并：QMT历史 + 现有（按date去重）
        m = {}
        for s in seq:
            dt = str(s['date'])
            if len(dt)==8: dt = dt[:4]+'-'+dt[4:6]+'-'+dt[6:8]
            m[dt] = dict(s, date=dt)
        for s in (entry.get('snaps') or []):
            m[s['date']] = s
        entry['snaps'] = sorted(m.values(), key=lambda x: x['date'])
        st[full] = entry
        updated += 1
    tmp = STORE + '.tmp'
    json.dump(st, open(tmp,'w',encoding='utf-8'), ensure_ascii=False)
    os.replace(tmp, STORE)
    # 清理请求
    if os.path.exists(REQ):
        os.remove(REQ)
    print('写回 %d 只历史 -> kline_store' % updated)
    for c in list(bars)[:3]:
        bare=''.join(ch for ch in c if ch.isdigit())[-6:]
        sn=(st.get('sh'+bare) or st.get('sz'+bare) or {}).get('snaps') or []
        print(' ',c,'bars',len(sn),sn[0]['date'] if sn else '-')


if __name__ == '__main__':
    a = sys.argv[1:]
    if '--apply' in a: apply()
    else: request()
