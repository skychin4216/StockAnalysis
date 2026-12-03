# -*- coding: utf-8 -*-
"""找7月下跌 → A反弹高点 → 再回撤30%左右的票（2026-11-28 用户任务1）。

口径（用户描述）：
1. 7月内出现一次下跌低点（7月最低价日 july_low）
2. 之后（7月底~10月）出现 A 反弹高点（从 july_low 反弹 >= 15% 的局部高点）
3. 从 A 反高点持续下跌，当前(11-27)距 A 高点回撤 28~33%
4. 排除：A高点在11月（说明还在反弹）、当前价创新低一路阴跌无企稳迹象

输出 data/_stats/july_aretrace_20261128.json + 控制台Top表
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import io, json, os, sys

# 2026-12-02：搬到 trace/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = TOOLS
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

from kline import kline_store as K 

OUT = os.path.join(ROOT, 'data', '_stats', 'july_aretrace_20261128.json')
ASOF = '2026-11-27'


def run():
    st = K.load_store()
    rows = []
    for code, e in st.items():
        if code.startswith(('sh000','sz399','bj899','sh510','sz159')):
            continue
        snaps = [x for x in (e.get('snaps') or []) if float(x.get('close') or 0) > 0
                 and str(x.get('date') or '') <= ASOF]
        if len(snaps) < 120:
            continue
        dates = [str(x['date']) for x in snaps]
        c = [float(x['close']) for x in snaps]
        h = [float(x['high']) for x in snaps]
        l = [float(x['low']) for x in snaps]
        v = [float(x.get('volume') or 0) for x in snaps]
        name = e.get('name') or code

        # 1. 7月低点
        july = [i for i, d in enumerate(dates) if d.startswith('2026-07')]
        if not july:
            continue
        jl = min(july, key=lambda i: l[i])

        # 2. A反弹高点：july低点之后、11月之前，从低点反弹>=15%的局部最高
        cand = [i for i in range(jl+3, len(snaps))
                if dates[i] < '2026-11-01' and c[i]/l[jl]-1 >= 0.15
                and h[i] >= max(h[max(0,i-10):i+11])]
        if not cand:
            continue
        ah = max(cand, key=lambda i: h[i])
        ahp = h[ah]

        # 3. 当前距A高点回撤
        cur = c[-1]
        dd = (cur/ahp - 1) * 100
        if not (-35 <= dd <= -25):
            continue
        # 排除A高点就在最近20日（说明还在反弹）
        if len(snaps) - 1 - ah < 20:
            continue
        # 排除当前价低于7月低点（破位更深，不是A反后回撤）
        if cur < l[jl] * 0.95:
            continue

        # 4. 辅助：回撤过程是否缩量（近10日均量 / A高点前后10日均量）
        v_recent = sum(v[-10:])/10
        v_ah = sum(v[max(0,ah-5):ah+6])/11
        vr = v_recent/v_ah if v_ah else 0
        # 辅助：近5日是否企稳（低点不再创新低）
        stabilize = min(l[-3:]) > min(l[-13:-3])
        # 近5日/20日走势
        chg5 = (c[-1]/c[-6]-1)*100 if len(c)>6 else 0
        chg20 = (c[-1]/c[-21]-1)*100 if len(c)>21 else 0

        rows.append({'code': code, 'name': name, 'july_low': dates[jl],
                     'july_low_px': round(l[jl],2), 'a_high': dates[ah],
                     'a_high_px': round(ahp,2), 'cur': round(cur,2),
                     'drawdown': round(dd,1), 'vol_ratio': round(vr,2),
                     'stabilize': bool(stabilize), 'chg5': round(chg5,2),
                     'chg20': round(chg20,2)})
    rows.sort(key=lambda x: x['drawdown'])  # 回撤深→浅
    doc = {'ts': __import__('time').time(), 'asof': ASOF, 'n': len(rows), 'rows': rows,
           'note': '7月低点→A反弹高点(>=15%)→回撤25~35%；vol_ratio<1为缩量回撤'}
    json.dump(doc, io.open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('=== 7月下跌→A反弹高点→回撤~30%% 共 %d 只 ===' % len(rows))
    print('%-10s %-8s %-11s %-11s %7s %7s %6s %5s %7s' % (
        'code','name','7月低','A高点','A高价','现价','回撤','缩量','企稳'))
    for r in rows[:60]:
        print('%-10s %-8s %-11s %-11s %7.2f %7.2f %+6.1f%% %5.2f %s' % (
            r['code'], r['name'][:8], r['july_low'], r['a_high'],
            r['a_high_px'], r['cur'], r['drawdown'], r['vol_ratio'],
            'Y' if r['stabilize'] else '-'))
    print('落盘', OUT)


if __name__ == '__main__':
    run()
