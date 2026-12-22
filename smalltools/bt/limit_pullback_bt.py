# -*- coding: utf-8 -*-
"""涨停后「震荡回踩低吸」回测（2026-12-14 用户思路）。

## 用户思路（原话大意）

老龙头 / 趋势龙 / 补涨龙：曾经涨停过，涨停后进入震荡；**在震荡期的低位买入**胜率高、盈亏比好
（举例：梦网科技、青山纸业）。网上有现成「涨停回踩」类算法。

## 本脚本口径（可复现、无未来函数）

· 涨停日 t：主板 close 涨幅 ≥ 9.8%（剔除 |涨跌|>21% 脏行），t 之后 1~5 日内找买点
· 买点日 j（t+1 ~ t+5）同时满足三条：
    ① 回踩：close ≤ 涨停日 close × (1 − PULLBACK%)（默认 3%），但仍 ≥ 涨停日 open × 0.98（没破涨停实体）
    ② 缩量：volume ≤ 涨停日 volume × VOL_SHRINK（默认 0.5）
    ③ 不破位：close ≥ MA10 × 0.98
· 买入 = j 次日开盘；卖出 = 持满 HOLD 日收盘（止损 −5% 可选对照）
· 对照：**基线** = 涨停后第 1~5 日内任一天收盘买（不筛回踩/缩量），同持有期

用法：
    python -m smalltools.bt.limit_pullback_bt --limit 300 --hold 5
产物：data/stats/limit_pullback_bt.json
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kline.kline_store import load_store, sanitize_snaps   # noqa: E402

OUT = os.path.join(ROOT, 'data', 'stats', 'limit_pullback_bt.json')
COST = 0.3
LIMIT_PCT = 9.8
PULLBACK = 3.0
VOL_SHRINK = 0.5
STOP_PCT = -5.0


def _ma(closes, i, n):
    if i + 1 < n:
        return 0.0
    return sum(closes[i - n + 1: i + 1]) / n


def _ret(entry, exitp):
    if entry <= 0 or exitp <= 0:
        return None
    return (exitp / entry - 1.0) * 100.0 - COST


def scan_one(snaps, hold, need_pullback=True, pullback=PULLBACK, shrink_ratio=VOL_SHRINK, use_shrink=True, ma_ref=10):
    """返回 [(ret, days, kind)]；kind=sig/base。"""
    out = []
    n = len(snaps)
    if n < 60:
        return out
    c = [s.get('close') or 0 for s in snaps]
    o = [s.get('open') or 0 for s in snaps]
    v = [float(s.get('volume') or 0) for s in snaps]
    for t in range(20, n - hold - 6):
        if c[t - 1] <= 0 or c[t] <= 0:
            continue
        chg = (c[t] / c[t - 1] - 1.0) * 100.0
        if abs(chg) > 21.0 or chg < LIMIT_PCT - 0.3:
            continue                      # 非涨停（或脏行）
        for j in range(t + 1, min(t + 6, n - hold - 1)):
            base_entry = o[j + 1] if o[j + 1] > 0 else c[j]
            if base_entry > 0:
                ex = c[min(j + hold, n - 1)]
                r = _ret(base_entry, ex)
                if r is not None:
                    out.append((r, hold, 'base'))
            if not need_pullback:
                continue
            pulled = c[j] <= c[t] * (1 - pullback / 100.0)
            hold_body = c[j] >= o[t] * 0.98
            shrink = (not use_shrink) or ((v[t] > 0) and (v[j] <= v[t] * shrink_ratio))
            ma10 = _ma(c, j, ma_ref)
            above = ma10 > 0 and c[j] >= ma10 * 0.98
            if pulled and hold_body and shrink and above:
                entry = o[j + 1] if o[j + 1] > 0 else c[j]
                if entry <= 0:
                    continue
                # 止损 −5%（触及按触发价）
                ex_i = min(j + hold, n - 1)
                fill = c[ex_i]
                for k in range(j + 1, ex_i + 1):
                    lo = snaps[k].get('low') or 0
                    if lo > 0 and lo <= entry * (1 + STOP_PCT / 100.0):
                        fill = min(snaps[k].get('open') or entry, entry * (1 + STOP_PCT / 100.0))
                        break
                r = _ret(entry, fill)
                if r is not None:
                    out.append((r, hold, 'sig'))
                break     # 同一涨停只取第一个买点
    return out


def stat(xs):
    if not xs:
        return {'n': 0}
    p = [x[0] for x in xs]
    ups = [v for v in p if v > 0]
    dns = [abs(v) for v in p if v < 0]
    return {'n': len(p),
            'mean': round(statistics.mean(p), 2),
            'win': round(len(ups) * 100.0 / len(p), 1),
            'pf': round(statistics.mean(ups) / statistics.mean(dns), 2) if ups and dns else 0,
            'days': round(statistics.mean([x[1] for x in xs]), 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=300)
    ap.add_argument('--hold', type=int, default=5)
    ap.add_argument('--pullback', type=float, default=PULLBACK)
    ap.add_argument('--shrink', type=float, default=VOL_SHRINK)
    ap.add_argument('--no-shrink', action='store_true')
    ap.add_argument('--ma', type=int, default=10)
    args = ap.parse_args()
    store = load_store()
    codes = sorted(store.keys())[: args.limit]
    sig, base, codes_hit = [], [], 0
    for n, code in enumerate(codes):
        snaps = sanitize_snaps((store.get(code) or {}).get('snaps') or [])
        if len(snaps) < 120:
            continue
        r = scan_one(snaps[-600:], args.hold, pullback=args.pullback,
                     shrink_ratio=args.shrink, use_shrink=not args.no_shrink, ma_ref=args.ma)
        s = [x for x in r if x[2] == 'sig']
        b = [x for x in r if x[2] == 'base']
        if s:
            codes_hit += 1
        sig += s
        base += b
        if (n + 1) % 100 == 0:
            print('  进度 %d/%d' % (n + 1, len(codes)))
    res = {'meta': {'stocks': len(codes), 'hold': args.hold, 'cost': COST,
                    'pullback_pct': args.pullback, 'vol_shrink': (None if args.no_shrink else args.shrink),
                    'ma': args.ma,
                    'stop_pct': STOP_PCT, 'hit_stocks': codes_hit},
           'signal': stat(sig), 'baseline': stat(base)}
    print('\n持有 %d 日：' % args.hold)
    print('  涨停后回踩低吸(缩量+不破MA10+止损-5%%)：', res['signal'])
    print('  基线(涨停后1~5日内任一天买)：', res['baseline'])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘：%s' % os.path.relpath(OUT, ROOT))


if __name__ == '__main__':
    main()
