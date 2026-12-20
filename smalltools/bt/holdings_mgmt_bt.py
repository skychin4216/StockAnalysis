# -*- coding: utf-8 -*-
"""持仓管理 A/B 回测（2026-12-14 用户要求「持仓管理回溯」）。

## 与 t_exit_guard_bt 的分工

| 脚本 | 回答的问题 |
|---|---|
| `bt/t_exit_guard_bt.py` | **短T出场**：hold5 / 分批兑现(+1%/+3%) / −3%/−6% 止损，哪个期望更高 |
| 本脚本 | **持仓管理**：建仓后「死拿」vs「峰值回撤止盈」vs「破 MA20 清仓」vs「固定 +3%/−5%」 |

入场统一用生产买点（`wave_main_battle.is_buy`，现 A 档 = 分形5 + BB/OBV 谷拐上），
样本 = kline_store 全池近 N 个交易日，全部次日开盘成交，成本 0.3%。

## 策略定义

· 死拿：持满 HOLD 个交易日后按收盘卖
· 回撤止盈：浮盈曾 ≥3% 后，从最高价回撤 ≥2pp → 次日开盘卖；否则持满
· 破 MA20：收盘跌破 MA20 → 次日开盘卖；否则持满
· 固定档：+3% 止盈 / −5% 止损（触及按触发价，跳空按开盘）

用法：python -m smalltools.bt.holdings_mgmt_bt [--limit 400] [--days 500] [--hold 10]
产物：data/stats/holdings_mgmt_bt.json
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

from wave.wave_main_battle import is_buy          # noqa: E402
from kline.kline_store import load_store, sanitize_snaps   # noqa: E402

OUT = os.path.join(ROOT, 'data', 'stats', 'holdings_mgmt_bt.json')
COST = 0.3
TAKE_PP = 3.0          # 回撤止盈：先到过 +3%
TRAIL_PP = 2.0         # 从最高回撤 2pp 触发
FIX_TP = 3.0
FIX_SL = -5.0


def _ma20(closes, i):
    if i < 19:
        return 0.0
    w = closes[i - 19: i + 1]
    return sum(w) / len(w)


def manage(bars, entry_i, hold, mode):
    """返回 (收益%, 持日)；bars 为 snaps 切片（已清洗）。"""
    if entry_i + 1 >= len(bars):
        return None
    entry = bars[entry_i + 1].get('open') or 0
    if entry <= 0:
        entry = bars[entry_i].get('close') or 0
    if entry <= 0:
        return None
    closes = [b.get('close') or 0 for b in bars]
    peak = entry
    for k in range(1, hold + 1):
        i = entry_i + k
        if i >= len(bars):
            i = len(bars) - 1
        bar = bars[i]
        hi = bar.get('high') or 0
        lo = bar.get('low') or 0
        cl = bar.get('close') or 0
        if cl <= 0:
            continue
        if hi > peak:
            peak = hi
        if mode == 'hold':
            if k == hold:
                return (cl / entry - 1) * 100 - COST, k
            continue
        if mode == 'trail':
            # 曾达 +3% 且从峰值回撤 ≥2pp → 当日收盘确认，次日开盘卖
            if (peak / entry - 1) * 100 >= TAKE_PP and (peak - cl) / peak * 100 >= TRAIL_PP:
                nx = min(i + 1, len(bars) - 1)
                return (bars[nx].get('close') or cl) / entry * 100 - 100 - COST, k + 1
        if mode == 'ma20':
            ma = _ma20(closes, i)
            if ma > 0 and cl < ma:
                nx = min(i + 1, len(bars) - 1)
                return (bars[nx].get('close') or cl) / entry * 100 - 100 - COST, k + 1
        if mode == 'fixed':
            tp = entry * (1 + FIX_TP / 100.0)
            sl = entry * (1 + FIX_SL / 100.0)
            if lo > 0 and lo <= sl:
                fill = bar.get('open') if (bar.get('open') or 0) <= sl else sl
                return (fill / entry - 1) * 100 - COST, k
            if hi >= tp:
                fill = max(bar.get('open') or tp, tp)
                return (fill / entry - 1) * 100 - COST, k
            if k == hold:
                return (cl / entry - 1) * 100 - COST, k
    i = min(entry_i + hold, len(bars) - 1)
    cl = bars[i].get('close') or entry
    return (cl / entry - 1) * 100 - COST, hold


def stat(xs):
    if not xs:
        return {'n': 0}
    p = [x[0] for x in xs]
    ups = [v for v in p if v > 0]
    dns = [abs(v) for v in p if v < 0]
    return {
        'n': len(p),
        'mean': round(statistics.mean(p), 2),
        'win': round(len(ups) * 100.0 / len(p), 1),
        'pf': round(statistics.mean(ups) / statistics.mean(dns), 2) if ups and dns else 0,
        'days': round(statistics.mean([x[1] for x in xs]), 1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=400)
    ap.add_argument('--days', type=int, default=500)
    ap.add_argument('--hold', type=int, default=10)
    args = ap.parse_args()
    store = load_store()
    codes = sorted(store.keys())[: args.limit]
    modes = ('hold', 'trail', 'ma20', 'fixed')
    acc = {m: [] for m in modes}
    buys = 0
    for n, code in enumerate(codes):
        snaps = sanitize_snaps((store.get(code) or {}).get('snaps') or [])
        if len(snaps) < 120:
            continue
        snaps = snaps[-args.days:]
        for i in range(40, len(snaps) - args.hold - 2):
            try:
                if not is_buy(snaps[: i + 1], i):
                    continue
            except Exception:  # noqa: BLE001
                continue
            buys += 1
            for m in modes:
                r = manage(snaps, i, args.hold, m)
                if r:
                    acc[m].append(r)
        if (n + 1) % 100 == 0:
            print('  进度 %d/%d' % (n + 1, len(codes)))
    res = {'meta': {'stocks': len(codes), 'days': args.days, 'hold': args.hold,
                    'buy_points': buys, 'cost': COST},
           'modes': {}}
    print('\n买点 %d 个（A 档分形5 + 谷拐上），持有上限 %d 日：' % (buys, args.hold))
    for m in modes:
        s = stat(acc[m])
        res['modes'][m] = s
        print('  %-6s %s' % (m, s))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘：%s' % os.path.relpath(OUT, ROOT))


if __name__ == '__main__':
    main()
