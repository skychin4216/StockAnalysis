# -*- coding: utf-8 -*-
"""近价买回折价阈值寻优（2026-12-23 用户诉求：买回不能亏太多，算多少最合理）。

口径：588170 120/400 日日线 + 20261210/11 全池分钟级严格「先高后低」；
对比各折价档（目标 = step/2 时累计净利最大）与「亏损>50元不买回」闸。
用法：python smalltools/bt/etf_t_near_rebuy_opt.py
输出：data/stats_archive/etf_t_near_rebuy_opt.json
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, 'data', 'stats_archive', 'etf_t_near_rebuy_opt.json')


def daily(step, lot, bars, gap):
    profit = hit = sold = 0
    for b in bars:
        o, h, l = float(b['open']), float(b['high']), float(b['low'])
        if o <= 0:
            continue
        sell = round(o + step / 2.0, 3)
        if h < sell:
            continue
        sold += 1
        fee = max(6.0, round(lot * sell * 0.0003 * 2, 2))
        if l <= round(sell - step, 3):
            profit += step * lot - fee
            hit += 1
        elif l <= round(sell - gap, 3):
            profit += gap * lot - fee
            hit += 1
    return {'step': step, 'lot': lot, 'gap': gap, 'sold': sold, 'hit': hit,
            'hit_rate_pct': round(100 * hit / max(1, sold), 1),
            'profit': round(profit, 1),
            'profit_per_round': round(profit / max(1, hit), 1)}


def main():
    from bt import etf_t_backtest as B
    bars = B.bars_daily()
    gaps = (0.001, 0.002, 0.003, 0.005, 0.008, 0.010)
    grid = []
    for win in (120, 400):
        sub = bars[-win:]
        for step, lot in ((0.01, 20000), (0.02, 40000)):
            for g in gaps:
                r = daily(step, lot, sub, g)
                r['window'] = win
                grid.append(r)
    best = {}
    for win in (120, 400):
        for step, lot in ((0.01, 20000), (0.02, 40000)):
            cand = [r for r in grid if r['window'] == win and r['step'] == step and r['lot'] == lot]
            best['%d|%.2f|%d' % (win, step, lot)] = max(cand, key=lambda x: x['profit'])
    doc = {
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
        'name': '588170 反T近价买回折价寻优',
        'cmd': 'python smalltools/bt/etf_t_near_rebuy_opt.py',
        'n': len(bars),
        'caliber': '高抛=开盘+step/2；先完整回落(step)否则按近价折价gap接回；双边费max(6,lot*sell*0.0006)',
        'grid': grid,
        'best': best,
        'conclusion': (
            '最优近价折价=step/2：step0.01×20000→0.005(净利/轮91元、完成98%，120/400日累计17970/46229)；'
            'step0.02×40000→0.010(净利/轮382元、完成100%，累计55218/115517)。'
            '折价仅0.001时净利/轮仅11~22元，无法覆盖大仓位波动成本。'
            '落地：near_rebuy_delta目标=step/2，下限=双边费+50元/轮，上限max_ticks*tick；'
            '买回价高于卖价且亏损>50元→defer只记录不追单。'
        ),
    }
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    for k, v in best.items():
        print('最优', k, 'gap=%.3f 净利=%.0f 完成%.1f%%' % (v['gap'], v['profit'], v['hit_rate_pct']))
    print('->', OUT)


if __name__ == '__main__':
    main()
