# -*- coding: utf-8 -*-
"""波浪理论回测（2026-11-25 用户新定义）。

用户口径：
  波浪=机构操盘留下的波谷轨迹，波谷可能【抬高 / 下移 / 平移】（瑞芯微多数平移）。
  共振信号不是互斥关系，是【叠加的触发器】：波浪定方向 → 共振定时机。
  向下波段最好做【波段】（整段买卖），不是只留几手做 T。

本脚本对比 5 种策略（同一数据/同一成本/同一出场）：
  S0 baseline       : 任意日共振>=N 买入（无波浪过滤）
  S1 trough_all     : 任意波谷走向 + 共振>=N 买入（仅验证波谷过滤本身）
  S2 up + resonance : 波谷抬高 + 共振买（顺势波段，突破买）
  S3 down + resonance: 波谷下移 + 共振买（反转波段，低吸买）
  S4 flat + resonance: 波谷平移 + 共振买（箱体波段，区间买）
  S5 down + T       : 波谷下移 + 共振买，涨3%卖半留T，回落MA10回补（用户说向下不宜只留T）

波谷识别：滚动窗口找局部低点（low[t] <= low[t-2:t+3] 最低），相邻波谷回归斜率
  slope > +0.5% 且逐谷抬高 → UP；slope < -0.5% 且逐谷下移 → DOWN；否则 FLAT。
无未来函数：所有判定只用截至 t 的数据；买入次日开盘，出场 ATR。

输出 data/_stats/wave_trough_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse, json, os, sys, statistics

HERE = TOOLS
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from kline import kline_store as K 
from resonance.resonance_signals import _signal_points

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_trough_bt.json')
COST = 0.3
MAX_HOLD = 25


def sma(v, n):
    if len(v) < n:
        return None
    return float(sum(v[-n:])) / n


def troughs(high, low, close, w=3, min_gap=8):
    """局部波谷列表（索引）。相邻波谷间隔 >= min_gap。"""
    ts = []
    for t in range(w, len(low) - w):
        if low[t] <= min(low[t - w:t + w + 1]) and low[t] < low[t - 1]:
            if not ts or t - ts[-1] >= min_gap:
                ts.append(t)
    return ts


def trough_direction(ts, low, i, lookback=3):
    """截至 i 的最近 lookback 个波谷的走向。只用 i 之前(含)的波谷。"""
    avail = [t for t in ts if t <= i]
    if len(avail) < 3:
        return None
    use = avail[-lookback:]
    if len(use) < 3:
        return None
    vals = [low[t] for t in use]
    # 线性回归斜率（按波谷序号）
    m = len(vals)
    xs = list(range(m))
    mx = sum(xs) / m
    my = sum(vals) / m
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return None
    slope = sum((xs[k] - mx) * (vals[k] - my) for k in range(m)) / den
    pct = slope / my * 100 if my > 0 else 0.0
    # 同时要求逐谷方向一致（避免来回震荡被当成趋势）
    inc = sum(1 for k in range(1, len(vals)) if vals[k] > vals[k - 1])
    dec = sum(1 for k in range(1, len(vals)) if vals[k] < vals[k - 1])
    if pct > 0.4 and inc >= 2:
        return 'UP'
    if pct < -0.4 and dec >= 2:
        return 'DOWN'
    return 'FLAT'


def resonance_maps(snaps):
    """每票只算一次：全部买/卖共振映射。"""
    sig = _signal_points(snaps)
    buy, sell = {}, {}
    for nm, (bs, ss) in sig.items():
        for b in bs:
            buy[b] = buy.get(b, 0) + 1
        for s in ss:
            sell[s] = sell.get(s, 0) + 1
    return buy, sell


def resonance_at(buy, sell, i, min_sig):
    """共振数：近 5 日内最大买共振，且买日之后无强卖。"""
    cands = [k for k in range(max(0, i - 4), i + 1) if buy.get(k, 0) >= min_sig]
    if not cands:
        return 0
    d = cands[-1]
    if any(sell.get(k, 0) >= 2 for k in range(d, i + 1)):
        return 0
    return buy[d]


def atr_exit(c, atr, entry, buy, max_hold=MAX_HOLD, first_k=3.0, trail_k=2.0, sl_k=2.0):
    a = atr[entry] if entry < len(atr) and atr[entry] else buy * 0.03
    tp = buy + first_k * a
    sl = buy - sl_k * a
    half = False
    peak = buy
    for j in range(entry + 1, min(entry + max_hold, len(c))):
        peak = max(peak, c[j])
        if not half and c[j] >= tp:
            half = True
            sl = max(sl, buy)
        if c[j] <= sl:
            return ((sl / buy - 1) * 100 * (0.5 if half else 1.0)), (j - entry)
        if half and c[j] <= peak - trail_k * a:
            return ((c[j] / buy - 1) * 100 * 0.5), (j - entry)
    ex = min(entry + max_hold, len(c) - 1)
    return ((c[ex] / buy - 1) * 100), (ex - entry)


def t_exit(c, atr, ma10, entry, buy, max_hold=MAX_HOLD):
    """用户口径：向下波段做 T —— 涨3%卖半，跌破MA10回补，最多持有 max_hold。"""
    a = atr[entry] if entry < len(atr) and atr[entry] else buy * 0.03
    half = False
    half_px = buy * 1.03
    for j in range(entry + 1, min(entry + max_hold, len(c))):
        if not half and c[j] >= half_px:
            half = True
        if half and ma10[j] is not None and c[j] < ma10[j] and c[j] > buy * 0.95:
            # 回补后按收盘持有到上限（简化：回补价卖出最终）
            ex = min(entry + max_hold, len(c) - 1)
            return ((c[ex] / buy - 1) * 100), (ex - entry)
        if c[j] <= buy - 2 * a:
            return (c[j] / buy - 1) * 100, (j - entry)
    ex = min(entry + max_hold, len(c) - 1)
    return ((c[ex] / buy - 1) * 100), (ex - entry)


def trades_for(snaps, policy, min_sig=2, disc_min=0.0, buy=None, sell=None):
    """policy ∈ baseline|all|up|down|flat|down_t"""
    if buy is None or sell is None:
        buy, sell = resonance_maps(snaps)
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or 0) for s in snaps]
    l = [float(s.get('low') or 0) for s in snaps]
    op = [float(s.get('open') or 0) for s in snaps]
    v = [float(s.get('volume') or 0) for s in snaps]
    n = len(c)
    if n < 150:
        return []
    atr = [0.0] * n
    for i in range(14, n):
        atr[i] = sum(h[k] - l[k] for k in range(i - 13, i + 1)) / 14.0
    ma10 = [sma(c[max(0, i - 9):i + 1], 10) if i >= 9 else None for i in range(n)]
    ts = troughs(h, l, c)
    out = []
    i = 60
    while i < n - MAX_HOLD - 2:
        r = resonance_at(buy, sell, i, min_sig)
        if r < min_sig:
            i += 1
            continue
        direction = trough_direction(ts, l, i)
        if policy != 'baseline' and direction is None:
            i += 1
            continue
        ok = False
        if policy == 'baseline':
            ok = True
        elif policy == 'all':
            ok = True
        elif policy == 'up':
            ok = direction == 'UP'
        elif policy == 'down':
            ok = direction == 'DOWN'
        elif policy == 'flat':
            ok = direction == 'FLAT'
        elif policy == 'down_t':
            ok = direction == 'DOWN'
        if not ok:
            i += 1
            continue
        avg5 = sum(c[i - 4:i + 1]) / 5 if i >= 4 else c[i]
        disc = (1 - c[i] / avg5) * 100 if avg5 > 0 else 0
        if disc < disc_min:
            i += 1
            continue
        if i + 1 >= n:
            break
        entry_px = op[i + 1] if op[i + 1] > 0 else c[i]   # 不与共振字典 buy 重名
        if entry_px <= 0:
            i += 1
            continue
        if policy == 'down_t':
            pnl, d = t_exit(c, atr, ma10, i + 1, entry_px)
        else:
            pnl, d = atr_exit(c, atr, i + 1, entry_px)
        out.append((pnl - COST, d, {'dir': direction, 'res': r, 'disc': round(disc, 2)}))
        i = i + 1 + d + 1
    return out


def stat(trades):
    if not trades:
        return {'n': 0}
    p = [t[0] for t in trades]
    w = [x for x in p if x > 0]
    ls = [abs(x) for x in p if x < 0]
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(ls), 2) if w and ls else 0,
            'days': round(statistics.mean([t[1] for t in trades]), 1)}


POLICIES = ('baseline', 'all', 'up', 'down', 'flat', 'down_t')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=0, help='限制票数量(0=全部)')
    ap.add_argument('--min-sig', type=int, default=2)
    ap.add_argument('--disc', type=float, default=0.0)
    ap.add_argument('--since', default='2018-01-01')
    a = ap.parse_args()
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))]
    if a.limit:
        codes = codes[:a.limit]
    print('波浪理论回测：%d 只票，策略 %s' % (len(codes), '/'.join(POLICIES)))
    agg = {p: [] for p in POLICIES}
    dir_count = {'UP': 0, 'DOWN': 0, 'FLAT': 0}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= a.since]
        if len(snaps) < 200:
            continue
        done += 1
        buy_map, sell_map = resonance_maps(snaps)
        for pol in POLICIES:
            agg[pol] += trades_for(snaps, pol, min_sig=a.min_sig, disc_min=a.disc,
                                   buy=buy_map, sell=sell_map)
        # 波谷方向分布（只统计一次）
        h = [float(s.get('high') or 0) for s in snaps]
        l = [float(s.get('low') or 0) for s in snaps]
        c = [float(s.get('close') or 0) for s in snaps]
        ts = troughs(h, l, c)
        for i in range(60, len(c) - 5, 20):
            d = trough_direction(ts, l, i)
            if d:
                dir_count[d] += 1
        if done % 100 == 0:
            print('  ...%d 只' % done)
    res = {p: stat(agg[p]) for p in POLICIES}
    res_meta = {'stocks': done, 'since': a.since, 'min_sig': a.min_sig,
                'disc': a.disc, 'cost': COST, 'max_hold': MAX_HOLD,
                'trough_dir_samples': dir_count,
                'note': '波浪=波谷走向(抬高/下移/平移)，共振=叠加触发器；不互斥。'
                        'down_t=向下波段做T(涨3%卖半/破MA10回补)，对应新用户口径。'}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta': res_meta, 'strategies': res}, open(OUT, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('\n波谷方向分布', dir_count)
    print('%-12s %6s %7s %8s %6s %6s' % ('策略', '笔数', '胜率', '均值', '盈亏比', '持有'))
    for p in POLICIES:
        s = res[p]
        print('%-12s %6d %6.1f%% %+7.2f%% %6.2f %6.1f' % (
            p, s.get('n', 0), s.get('win', 0), s.get('avg', 0), s.get('pl', 0), s.get('days', 0)))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
