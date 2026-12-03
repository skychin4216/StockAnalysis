# -*- coding: utf-8 -*-
"""高息底仓 + WBO做T 回测（2026-11-26 用户定稿）。

用户口径（关键）：
- WBO 主要找买卖点，不能提高盈亏比；真正提高收益的是【对中长线票不断做T】。
- 卖点不清仓，留一手（底仓永远在），波峰卖T仓、波谷买回，反复降成本。
- 分时数据已通(QMT minute_export.json)，但历史只有今天12根 → 本回测用日线高频代理，
  结论是【上限估计】，真实分时做T收益需等分时历史攒够（_qmt_minute_store 落盘中）。

底仓：pos60<=35 埋伏，持有 HOLD=250 日（高息长线，dividend_long_bt 口径）。
做T层（底仓之上，用 T 仓 = 底仓的 t_ratio 比例资金）：
  T0 死拿：不做T，纯底仓收益
  T1 WBO做T：主战场卖点(build_turn_maps sell)卖T仓，之后买点(buy)买回，闭环计一次T收益
  T2 ATR做T：涨3ATR卖T仓、跌2ATR买回（_wave_atr_exit 口径）
  T3 WBO+严格：卖点后必须连跌2日才买回（防V反追高）
  T4 每日固定网格：涨2%卖、跌2%买回（无脑对照）
成本：单边0.1%（佣金+印花税摊），一次T闭环0.2%。

输出 data/_stats/highyield_t_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
ROOT = os.path.dirname(TOOLS)
from kline import kline_store as K 
from wave.wave_system_bt import build_turn_maps
from wave.wave_main_battle import shapes

OUT = os.path.join(ROOT, 'data', '_stats', 'highyield_t_bt.json')
HOLD = 250
COST_SIDE = 0.1          # 单边成本%
T_RATIO = 0.3            # T仓占底仓30%
POLICIES = ('T0_hold', 'T1_wbo', 'T2_atr', 'T3_wbo_strict', 'T4_grid2')


def pos60(c, i):
    w = c[max(0, i - 59):i + 1]
    if not w: return 50.0
    lo, hi = min(w), max(w)
    return (c[i] - lo) / (hi - lo) * 100 if hi > lo else 50.0


def atr14(high, low, close, i):
    if i < 14: return close[i] * 0.03
    return sum(high[k] - low[k] for k in range(i - 13, i + 1)) / 14.0


def run_trade(c, h, l, entry_i, policy, buy_t, sell_t, pk_set, tr_set):
    """底仓 entry_i 买入，持有 HOLD；期间做T；返回 (底仓收益%, T收益%, T次数)."""
    n = len(c)
    end = min(entry_i + HOLD, n - 1)
    base_pnl = (c[end] / c[entry_i] - 1) * 100
    if policy == 'T0_hold':
        return base_pnl, 0.0, 0
    entry = c[entry_i]
    t_pnl = 0.0
    t_cnt = 0
    in_t = False          # T仓是否已卖出（等待买回）
    sell_px = 0.0
    sell_i = 0
    peak = entry
    for i in range(entry_i + 1, end + 1):
        peak = max(peak, c[i])
        a = atr14(h, l, c, i)
        if not in_t:
            do_sell = False
            if policy in ('T1_wbo', 'T3_wbo_strict'):
                do_sell = (i in sell_t) or (i in pk_set)
            elif policy == 'T2_atr':
                do_sell = c[i] >= peak + 0 and c[i] >= entry + 2.5 * a and c[i] >= peak * 0.98
            elif policy == 'T4_grid2':
                do_sell = c[i] >= entry * 1.02
            if do_sell and c[i] > entry:
                sell_px = c[i]
                sell_i = i
                in_t = True
                t_pnl += 0  # 卖出未实现
        else:
            do_buy = False
            if policy == 'T1_wbo':
                do_buy = (i in buy_t) or (i in tr_set)
            elif policy == 'T3_wbo_strict':
                do_buy = ((i in buy_t) or (i in tr_set)) and (c[i] <= c[i - 1]) and (i - sell_i >= 2)
            elif policy == 'T2_atr':
                do_buy = c[i] <= sell_px - 2.0 * a
            elif policy == 'T4_grid2':
                do_buy = c[i] <= sell_px * 0.98
            if do_buy or i >= end - 1:
                px = c[i]
                t_pnl += (sell_px - px) / sell_px * 100 * T_RATIO - COST_SIDE * 2
                t_cnt += 1
                in_t = False
    if in_t:  # 收盘强制买回
        t_pnl += (sell_px - c[end]) / sell_px * 100 * T_RATIO - COST_SIDE * 2
        t_cnt += 1
    return base_pnl, t_pnl, t_cnt


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))][:250]
    print('高息底仓+做T回测：%d只 × 持有%d日 × %d策略' % (len(codes), HOLD, len(POLICIES)))
    agg = {}
    for p in POLICIES:
        agg[p] = {'base': [], 'total': [], 't': [], 'cnt': []}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= '2015-01-01']
        if len(snaps) < HOLD + 60: continue
        done += 1
        c = [float(s.get('close') or 0) for s in snaps]
        h = [float(s.get('high') or c[k]) for k, s in enumerate(snaps)]
        l = [float(s.get('low') or c[k]) for k, s in enumerate(snaps)]
        buy_t, sell_t = build_turn_maps(snaps)
        tr, pk = shapes(snaps, 'A')
        last = -999
        for i in range(60, len(c) - HOLD):
            if pos60(c, i) > 35 or i - last < 60: continue
            for p in POLICIES:
                base, tp, cnt = run_trade(c, h, l, i, p, buy_t, sell_t, pk, tr)
                agg[p]['base'].append(base)
                agg[p]['t'].append(tp)
                agg[p]['total'].append(base + tp)
                agg[p]['cnt'].append(cnt)
            last = i
        if done % 50 == 0: print('  ...%d' % done, flush=True)
    res = {}
    for p in POLICIES:
        d = agg[p]
        if not d['total']:
            res[p] = {'n': 0}; continue
        tvals = d['t']
        res[p] = {
            'n': len(d['total']),
            'base_avg': round(statistics.mean(d['base']), 2),
            't_avg': round(statistics.mean(tvals), 2),
            'total_avg': round(statistics.mean(d['total']), 2),
            't_win': round(sum(1 for x in tvals if x > 0) * 100.0 / max(1, sum(1 for x in tvals if x != 0)), 1),
            't_cnt_avg': round(statistics.mean(d['cnt']), 1),
            'total_win': round(sum(1 for x in d['total'] if x > 0) * 100.0 / len(d['total']), 1),
        }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta': {'stocks': done, 'hold': HOLD, 't_ratio': T_RATIO,
                        'cost_side': COST_SIDE, 'since': '2015-01-01',
                        'caliber': '底仓pos60<=35持有250日; T仓30%做T; 日线代理分时(上限估计)'},
               'strategies': res}, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n%-14s %6s %9s %9s %9s %8s %8s' % ('策略','笔数','底仓均','做T均','合计均','T胜率','T次数'))
    for p in POLICIES:
        s = res[p]
        print('%-14s %6d %+8.2f%% %+8.2f%% %+8.2f%% %7.1f%% %8.1f' % (
            p, s.get('n', 0), s.get('base_avg', 0), s.get('t_avg', 0),
            s.get('total_avg', 0), s.get('t_win', 0), s.get('t_cnt_avg', 0)))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
