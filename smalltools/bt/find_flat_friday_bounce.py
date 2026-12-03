# -*- coding: utf-8 -*-
"""找趋势平缓+缩量+周五(11-27)先反弹的票（2026-11-28 用户任务2）。

口径：
1. 趋势平缓：近20日振幅收敛（20日高低差/低价 <= 12%）且 MA20 斜率趋平（|5日斜率|<1.5%）
2. 成交量越来越小：近5日均量 / 近20日均量 <= 0.75（持续缩量）
3. 周五先反弹：11-27 当日涨幅 >= 2%（或收阳且涨幅前25%），且放量（量比近5日>=1.2）
4. 结合底部反转形态（_reversal_patterns）优先

输出 data/_stats/flat_friday_bounce_20261128.json
"""
from __future__ import print_function
import io, json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from kline import kline_store as K 

OUT = os.path.join(ROOT, 'data', '_stats', 'flat_friday_bounce_20261128.json')
ASOF = '2026-11-27'


def run():
    st = K.load_store()
    rows = []
    for code, e in st.items():
        if code.startswith(('sh000','sz399','bj899','sh510','sz159')):
            continue
        snaps = [x for x in (e.get('snaps') or []) if float(x.get('close') or 0)>0
                 and str(x.get('date') or '') <= ASOF]
        if len(snaps) < 60 or snaps[-1]['date'] != ASOF:
            continue
        c = [float(x['close']) for x in snaps]
        h = [float(x['high']) for x in snaps]
        l = [float(x['low']) for x in snaps]
        v = [float(x.get('volume') or 0) for x in snaps]
        o = [float(x.get('open') or c[i]) for i, x in enumerate(snaps)]
        name = e.get('name') or code

        # 1. 趋势平缓：20日振幅 <= 12%
        amp20 = (max(h[-20:])-min(l[-20:]))/min(l[-20:])*100
        if amp20 > 12:
            continue
        # MA20 斜率（5日变化）
        ma20 = sum(c[-20:])/20
        ma20_5ago = sum(c[-25:-5])/20
        slope = (ma20/ma20_5ago-1)*100 if ma20_5ago else 0
        if abs(slope) > 1.5:
            continue
        # 2. 缩量：近5日均量/近20日均量 <= 0.8
        v5 = sum(v[-6:-1])/5  # 周五之前
        v20 = sum(v[-25:-5])/20
        vr = v5/v20 if v20 else 0
        if vr > 0.80:
            continue
        # 3. 周五先反弹
        chg_fri = (c[-1]/c[-2]-1)*100
        if chg_fri < 2.0:
            continue
        vol_fri = v[-1]/v5 if v5 else 0
        if vol_fri < 1.2:
            continue
        # 4. 位置（离60日高多远）
        pos60 = c[-1]/max(h[-60:])-1
        # 5. 周五K线实体（收阳且收盘在高位）
        close_pos = (c[-1]-l[-1])/(h[-1]-l[-1])*100 if h[-1]>l[-1] else 50

        rows.append({'code': code, 'name': name, 'amp20': round(amp20,2),
                     'slope': round(slope,2), 'vol_shrink': round(vr,2),
                     'fri_chg': round(chg_fri,2), 'fri_volratio': round(vol_fri,2),
                     'pos60': round(pos60*100,1), 'close_pos': round(close_pos,0),
                     'close': round(c[-1],2)})
    rows.sort(key=lambda x: (-x['fri_chg'], x['vol_shrink']))
    doc = {'ts': __import__('time').time(), 'asof': ASOF, 'n': len(rows), 'rows': rows,
           'note': '20日振幅<=12%+MA20趋平+缩量(5/20<=0.8)+周五涨>=2%且放量(>=1.2)'}
    json.dump(doc, io.open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('=== 趋势平缓+缩量+周五先反弹 共 %d 只 ===' % len(rows))
    print('%-10s %-8s %6s %6s %6s %7s %6s %7s %6s' % (
        'code','name','振幅20','斜率','缩量比','周五涨','放量','pos60','收盘'))
    for r in rows[:60]:
        print('%-10s %-8s %6.1f %6.2f %6.2f %+7.2f %6.2f %+7.1f%% %6.2f' % (
            r['code'], r['name'][:8], r['amp20'], r['slope'], r['vol_shrink'],
            r['fri_chg'], r['fri_volratio'], r['pos60'], r['close']))
    print('落盘', OUT)


if __name__ == '__main__':
    run()
