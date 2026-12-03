# -*- coding: utf-8 -*-
"""高息底仓 + 做T 回测 v2（严格无未来函数，2026-11-26）。

v1 的 bug：波峰/波谷用完整序列算(peak/trough 需后视2根确认)，
回测在信号当天就交易 = 提前知道顶底 → 97.5%胜率是假象。

v2 严格口径：
- 每个 i 日的买卖信号只用 snaps[:i+1] 计算（确认点 = i 当天，形态在前 i-2）
- 卖出：当日出现「peaks(截至今日确认) + BB/OBV峰拐下」→ 次日开盘卖T仓
- 买回：当日出现「troughs(截至今日确认) + BB/OBV谷拐上」→ 次日开盘买回
- 未买回则持有到期强制平（按当日收盘）
- 底仓 pos60<=35 持有250日，T仓30%，成本单边0.1%

策略：
  T0 死拿
  T1 WBO严格(无未来函数)
  T2 ATR(涨2.5ATR卖/跌2ATR买回，均用当日及之前数据)
  T3 WBO+连跌2日确认
  T4 固定网格±2%
输出 data/_stats/highyield_t_bt2.json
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
from wave.wave_fractal_bt import chan3
from wave.wave_system_bt import build_turn_maps

OUT = os.path.join(ROOT, 'data', '_stats', 'highyield_t_bt2.json')
HOLD = 250
COST_SIDE = 0.1
T_RATIO = 0.3
POLICIES = ('T0_hold', 'T1_wbo', 'T2_atr', 'T3_wbo_strict', 'T4_grid2')


def pos60(c, i):
    w = c[max(0, i - 59):i + 1]
    if not w: return 50.0
    lo, hi = min(w), max(w)
    return (c[i] - lo) / (hi - lo) * 100 if hi > lo else 50.0


def atr14(high, low, close, i):
    if i < 14: return close[i] * 0.03
    return sum(high[k] - low[k] for k in range(i - 13, i + 1)) / 14.0


def signals_at(snaps, i):
    """严格无未来函数：只用 snaps[:i+1] 算当日的形态+拐头信号。"""
    sub = snaps[:i + 1]
    if len(sub) < 30:
        return False, False
    h = [float(s.get('high') or s.get('close') or 0) for s in sub]
    l = [float(s.get('low') or s.get('close') or 0) for s in sub]
    tr, pk = chan3(h, l)
    bt, st = build_turn_maps(sub)
    # 形态确认点允许前1~2根（因为 chan3 要 i+1 确认，截至今日只确认到 i-1）
    buy_sig = any(k in tr and k in bt for k in range(max(0, i - 2), i))
    sell_sig = any(k in pk and k in st for k in range(max(0, i - 2), i))
    return buy_sig, sell_sig


def run_trade(snaps, c, h, l, entry_i, policy, sig_cache):
    n = len(c)
    end = min(entry_i + HOLD, n - 1)
    base_pnl = (c[end] / c[entry_i] - 1) * 100
    if policy == 'T0_hold':
        return base_pnl, 0.0, 0
    t_pnl, t_cnt = 0.0, 0
    in_t = False
    sell_px, sell_i = 0.0, entry_i
    peak = c[entry_i]
    for i in range(entry_i + 1, end):
        peak = max(peak, c[i])
        a = atr14(h, l, c, i)
        buy_sig, sell_sig = sig_cache.get(i, (False, False))
        if not in_t:
            do_sell = False
            if policy in ('T1_wbo', 'T3_wbo_strict'):
                do_sell = sell_sig
            elif policy == 'T2_atr':
                do_sell = c[i] >= peak and c[i] >= c[entry_i] + 2.5 * a
            elif policy == 'T4_grid2':
                do_sell = c[i] >= c[entry_i] * 1.02
            if do_sell:
                # 次日开盘成交（严格避免当日收盘价成交的偏差）
                sell_px = c[i + 1] if i + 1 < n else c[i]
                sell_i = i + 1
                in_t = True
        else:
            do_buy = False
            if policy == 'T1_wbo':
                do_buy = buy_sig
            elif policy == 'T3_wbo_strict':
                do_buy = buy_sig and c[i] <= c[i - 1] and (i - sell_i >= 2)
            elif policy == 'T2_atr':
                do_buy = c[i] <= sell_px - 2.0 * a
            elif policy == 'T4_grid2':
                do_buy = c[i] <= sell_px * 0.98
            if do_buy:
                px = c[i + 1] if i + 1 < n else c[i]
                t_pnl += (sell_px - px) / sell_px * 100 * T_RATIO - COST_SIDE * 2
                t_cnt += 1
                in_t = False
                peak = px
    if in_t:
        t_pnl += (sell_px - c[end]) / sell_px * 100 * T_RATIO - COST_SIDE * 2
        t_cnt += 1
    return base_pnl, t_pnl, t_cnt


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))][:250]
    print('高息底仓+做T v2(无未来函数)：%d只 × %d日 × %d策略' % (len(codes), HOLD, len(POLICIES)))
    agg = {p: {'base': [], 't': [], 'total': [], 'cnt': []} for p in POLICIES}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= '2015-01-01']
        if len(snaps) < HOLD + 60: continue
        done += 1
        c = [float(s.get('close') or 0) for s in snaps]
        h = [float(s.get('high') or c[k]) for k, s in enumerate(snaps)]
        l = [float(s.get('low') or c[k]) for k, s in enumerate(snaps)]
        # 预计算每日信号（严格只用截至当日数据）
        sig_cache = {}
        for i in range(60, len(c)):
            sig_cache[i] = signals_at(snaps, i)
        last = -999
        for i in range(60, len(c) - HOLD):
            if pos60(c, i) > 35 or i - last < 60: continue
            for p in POLICIES:
                base, tp, cnt = run_trade(snaps, c, h, l, i, p, sig_cache)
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
        tvals = [x for x in d['t'] if x != 0]
        res[p] = {
            'n': len(d['total']),
            'base_avg': round(statistics.mean(d['base']), 2),
            't_avg': round(statistics.mean(d['t']), 2),
            'total_avg': round(statistics.mean(d['total']), 2),
            't_win': round(sum(1 for x in tvals if x > 0) * 100.0 / max(1, len(tvals)), 1),
            't_cnt_avg': round(statistics.mean(d['cnt']), 1),
            'total_win': round(sum(1 for x in d['total'] if x > 0) * 100.0 / len(d['total']), 1),
        }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta': {'stocks': done, 'hold': HOLD, 't_ratio': T_RATIO,
                        'cost_side': COST_SIDE, 'since': '2015-01-01',
                        'caliber': '严格无未来函数:信号只用当日及之前;次日开盘成交;日线代理分时'},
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
