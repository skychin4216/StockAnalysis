# -*- coding: utf-8 -*-
"""青山纸业(sh600103)案例：按用户口径逐日扫描，回答「六维波谷会在哪天买」。

用户描述：11/03 十字星（分歧/趋势走缓）；4、5 向上；6、9、10、11、12 整体向上；
12 号打板买入；连续下跌后整体趋势向上；11/24 封板失败卖出；11/25 又成功封板。
本脚本逐日输出：收盘、涨跌、六维分/硬条件、BB/OBV拐头、波谷标记、共振数，
并标注「用户口径买点 = 波谷 + BB/OBV拐上」与「六维买点」分别落在哪天。
"""
from __future__ import print_function
import sys, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from review import review_tools as R 
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy, is_trough
from wave.wave_trough_bt import troughs, trough_direction
from wave.wave_system_bt import build_turn_maps
from resonance.resonance_signals import _signal_points, _resonance

CODE = 'sh600103'


def main():
    snaps = R._sina_snaps(CODE, 160)
    if not snaps:
        print('无数据'); return
    print('%s 共%d根 %s ~ %s' % (CODE, len(snaps), snaps[0]['date'], snaps[-1]['date']))
    ind = P6_compute(snaps)
    if not ind:
        print('六维指标计算失败'); return
    buy_t, sell_t = build_turn_maps(snaps)
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or 0) for s in snaps]
    l = [float(s.get('low') or 0) for s in snaps]
    ts = troughs(h, l, c)
    buy_map, sell_map = _resonance(snaps)
    sig = _signal_points(snaps)
    # 只看 2026-10-20 之后
    start = next((i for i, s in enumerate(snaps) if s['date'] >= '2026-10-20'), 0)
    print('\n%-11s %6s %7s | %5s %4s %4s | %8s %7s | %6s %6s' % (
        '日期', '收盘', '涨跌%', '六维', '硬', '波谷', 'BB/OBV拐', '共振', '波谷走向', '备注'))
    print('-' * 100)
    for i in range(start, len(snaps)):
        s = snaps[i]
        r6 = P6_buy(snaps, i, ind=ind)
        is_tr = i in ts
        tr_dir = trough_direction(ts, l, i) or '-'
        turn = ('买拐' if i in buy_t else ('卖拐' if i in sell_t else '-'))
        res = buy_map.get(i, 0)
        note = []
        if r6.get('ok'): note.append('★六维买点')
        if is_tr: note.append('波谷')
        if i in buy_t: note.append('谷拐上')
        if i in sell_t: note.append('峰拐下')
        lim = float(c[i - 1]) * 1.098 if i > 0 else 0
        if c[i] >= lim and c[i] > c[i - 1]: note.append('涨停')
        print('%-11s %6.2f %+6.2f%% | %3d分 %4s %4s | %8s %6d | %6s %s' % (
            s['date'], c[i], s.get('changePct') or 0, r6['score'],
            'Y' if r6.get('hard_ok') else '-', 'Y' if is_tr else '-',
            turn, res, tr_dir, ','.join(note)))
    # 汇总
    print('\n【汇总】')
    six_days = [snaps[i]['date'] for i in range(start, len(snaps)) if P6_buy(snaps, i, ind=ind).get('ok')]
    turn_days = [snaps[i]['date'] for i in range(start, len(snaps)) if i in buy_t]
    print('六维买点日:', six_days)
    print('谷拐上买点日:', turn_days)
    print('11/12(打板日)六维:', P6_buy(snaps, snaps.index(next(s for s in snaps if s['date'] == '2026-11-12')), ind=ind)
          if any(s['date'] == '2026-11-12' for s in snaps) else '无此日')


if __name__ == '__main__':
    main()
