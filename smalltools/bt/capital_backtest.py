# -*- coding: utf-8 -*-
"""真实资金回测（2015至今）—— 生产口径 + 最多3只持仓 + 信号互斥。

用户任务5：投入20万，平均一年收益？

生产口径（与 APK 推送一致）：
- wave 信号：下跌趋势 + 折价≥sector阈值 + 共振≥2 + 次日走弱
- 按市场指数闸门（上证涨加分/深跌拒，创业板跌加分）
- 分级 S/A/B/C（折价×科创50）
- ATR动态出场（3x首卖/2x追踪/2x止损/25日）
- 最多同时持3只，每只1/3仓（66667元）
- 同一天多个信号：按 grade+score 排序，只买名额内的
- 成本 0.3% 双边

输出：真实年化收益（考虑资金占用，非虚假复利）
"""
from __future__ import print_function
import json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from kline import kline_store as K 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr
from wave.wave_signal_grade import grade_signal
from market.market_gate_prod import hard_gate, score_adjust

OUT = os.path.join(ROOT, 'data', '_stats', 'capital_backtest_2015.json')
COST = 0.3
CAPITAL = 200000.0
MAX_POS = 3
PER = CAPITAL / MAX_POS
START = '2015-01-01'


def main():
    store = K.load_store()
    print('准备全池指标...')
    prepared = {}
    for board, codes in EXTRA_SECTORS.items():
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            A = build(sn) if len(sn) >= 250 else None
            snaps = (A.get('snaps') if A else None) or sn
            if not A:
                continue
            prepared[code] = (A, sn)
    print('有效票', len(prepared))

    # 生成所有候选信号（带出场）
    signals = []
    for code, (A, sn) in prepared.items():
        snaps = A.get('snaps') or sn   # 2026-11-24 P0：用裁剪后的日线对齐 A['c'] 索引
        c = A['c']; n = A['n']; op = A['open']
        i = 60
        while i < n - 26:
            d = snaps[i]['date']
            if d < START:
                i += 1; continue
            if not (A['islow'][i] and A['res'][i] >= 2 and A['disc'][i] >= 3.0):
                i += 1; continue
            if not (op[i + 1] < c[i]):
                i += 1; continue
            ok, why = hard_gate(store, code, d)
            if not ok:
                i += 1; continue
            # 六维评分（仅加分用，不作硬门槛，与生产一致）
            g = grade_signal(store, code, d, A['disc'][i])
            gscore = {'S': 8, 'A': 5, 'B': 2, 'C': 0}[g['grade']]
            adj, _ = score_adjust(store, code, d)
            entry = i + 1
            buy = min(op[i + 1], c[i + 1])
            pnl, days = exit_atr(A, entry, buy, 3, 2, 2, 25)
            net = pnl - COST
            signals.append({'code': code, 'date': snaps[entry]['date'], 'exit_date': snaps[min(entry+days, n-1)]['date'],
                            'pnl': net, 'days': days, 'rank': gscore + int(adj) + A['res'][i],
                            'grade': g['grade'], 'buy': buy})
            i = entry + days + 1

    print('原始信号', len(signals))
    # 按日期排序，逐日模拟持仓
    signals.sort(key=lambda x: x['date'])
    by_date = defaultdict(list)
    for s in signals:
        by_date[s['date']].append(s)

    positions = []   # [(exit_date, pnl)]
    trades = []
    all_dates = sorted(by_date.keys())
    for d in all_dates:
        positions = [p for p in positions if p[0] > d]   # 到期出局
        slots = MAX_POS - len(positions)
        if slots <= 0:
            continue
        cands = sorted(by_date[d], key=lambda x: -x['rank'])[:slots]
        for s in cands:
            positions.append((s['exit_date'], s['pnl']))
            trades.append(s)

    print('实际成交（受3只约束）', len(trades))
    by_grade = defaultdict(list)
    for t in trades:
        by_grade[t['grade']].append(t['pnl'])
    for g in ('S', 'A', 'B', 'C'):
        arr = by_grade[g]
        if arr:
            print('  %s级 n=%-4d 胜%.1f%% 期望%+.2f%%' % (
                g, len(arr), sum(1 for x in arr if x>0)*100.0/len(arr), statistics.mean(arr)))

    p = [t['pnl'] for t in trades]
    win = sum(1 for x in p if x > 0) * 100.0 / len(p)
    avg = statistics.mean(p)
    print('\n=== 真实成交统计 ===')
    print('  总笔数 %d 胜率 %.1f%% 每笔期望 %+.2f%% 中位 %+.2f%%' % (
        len(p), win, avg, statistics.median(p)))

    # 按年计算资金收益
    by_year = defaultdict(list)
    for t in trades:
        by_year[t['date'][:4]].append(t['pnl'])
    print('\n=== 20万资金 · 每年收益（每笔1/3仓）===')
    year_ret = {}
    for y in sorted(by_year):
        arr = by_year[y]
        profit = PER * sum(arr) / 100.0
        ret = profit / CAPITAL * 100
        year_ret[y] = {'trades': len(arr), 'profit': round(profit), 'pct': round(ret, 1),
                       'win': round(sum(1 for x in arr if x>0)*100.0/len(arr), 1)}
        print('  %s 交易%3d笔 胜%5.1f%% 盈利%8.0f元 (%.1f%%)' % (
            y, len(arr), year_ret[y]['win'], profit, ret))
    vals = [v['pct'] for v in year_ret.values()]
    print('\n  年均收益率 %.1f%% | 中位数 %.1f%% | 最好 %.1f%% | 最差 %.1f%%' % (
        statistics.mean(vals), statistics.median(vals), max(vals), min(vals)))

    doc = {'trades': len(trades), 'win': round(win, 1), 'avg': round(avg, 2),
           'by_grade': {g: {'n': len(a), 'avg': round(statistics.mean(a), 2)} for g,a in by_grade.items() if a},
           'by_year': year_ret,
           'avg_yearly_pct': round(statistics.mean(vals), 1)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('落盘', OUT)


if __name__ == '__main__':
    main()
