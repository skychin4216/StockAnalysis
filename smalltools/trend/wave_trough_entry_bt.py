# -*- coding: utf-8 -*-
"""验证用户质疑：确定买在波谷是否一定赚钱。

修正前回测的 bug：六维=波谷后1~3天确认点，等确认再买已溢价 2.8~5.7%，
不是「买在波谷」，所以收益被溢价吃掉。

本脚本对比三种入场：
  E0 confirm   : 确认日次日开盘买（旧口径，溢价 2.8~5.7%）
  E1 trough_px : 在波谷价挂限价单，未来3日内跌到该价才成交（真·买在波谷）
  E2 trough_1pct: 波谷价上浮1%挂单（保证能成交一点，仍接近波谷）
  E3 half      : 确认日买一半 + 波谷价挂单买一半

出场统一 ATR；对比 UP/DOWN/FLAT 三种波谷走向。
输出 data/_stats/wave_trough_entry_bt.json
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
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
from kline import kline_store as K 
from wave import wave_trough_bt as WT 
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy
from wave.wave_system_bt import build_turn_maps

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_trough_entry_bt.json')
COST = 0.3


def run(snaps, direction, use6, turn_required, entry_mode, min_sig,
        buy_map, sell_map, ts, low, ind):
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or 0) for s in snaps]
    op = [float(s.get('open') or 0) for s in snaps]
    n = len(c)
    if n < 150: return []
    atr = [0.0] * n
    for i in range(14, n):
        atr[i] = sum(h[k] - low[k] for k in range(i - 13, i + 1)) / 14.0
    buy_t, _ = build_turn_maps(snaps)
    out = []
    i = 60
    while i < n - WT.MAX_HOLD - 2:
        d = WT.trough_direction(ts, low, i)
        if direction and d != direction:
            i += 1; continue
        r = WT.resonance_at(buy_map, sell_map, i, min_sig)
        s6 = P6_buy(snaps, i, ind=ind)
        if use6 and not s6.get('ok'):
            i += 1; continue
        if turn_required and i not in buy_t:
            i += 1; continue
        avail = [t for t in ts if t <= i]
        if not avail:
            i += 1; continue
        tr = avail[-1]
        trough_px = low[tr]
        if trough_px <= 0:
            i += 1; continue
        # 入场价
        entry = None
        if entry_mode == 'confirm':
            entry = op[i + 1] if op[i + 1] > 0 else c[i]
            entry_idx = i + 1
        elif entry_mode in ('trough_px', 'trough_1pct', 'half'):
            limit = trough_px if entry_mode != 'trough_1pct' else trough_px * 1.01
            # 未来3日内最低价触及挂单才算成交（保守：不假设一定成交）
            fill_idx = None
            for k in range(i + 1, min(i + 4, n)):
                if low[k] <= limit:
                    fill_idx = k
                    break
            if fill_idx is None:
                i += 1; continue
            entry = limit
            entry_idx = fill_idx
            if entry_mode == 'half':
                # 一半在确认价、一半在波谷价，加权
                cprice = op[i + 1] if op[i + 1] > 0 else c[i]
                entry = (cprice + limit) / 2.0
        if not entry or entry <= 0:
            i += 1; continue
        pnl, hold = WT.atr_exit(c, atr, entry_idx, entry)
        premium = (entry / trough_px - 1) * 100
        out.append((pnl - COST, hold, round(premium, 2)))
        i = entry_idx + hold + 1
    return out


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))][:250]
    combos = [
        ('UP', True, True), ('UP', True, False),
        ('DOWN', False, True), ('DOWN', True, True),
        ('FLAT', False, True),
    ]
    modes = ('confirm', 'trough_px', 'trough_1pct', 'half')
    agg = {}
    for direction, use6, turn in combos:
        for m in modes:
            agg[(direction, use6, turn, m)] = []
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= '2018-01-01']
        if len(snaps) < 200: continue
        buy_map, sell_map = WT.resonance_maps(snaps)
        h = [float(s.get('high') or 0) for s in snaps]
        l = [float(s.get('low') or 0) for s in snaps]
        ts = WT.troughs(h, l, [float(s.get('close') or 0) for s in snaps])
        ind = P6_compute(snaps)
        if not ind: continue
        for direction, use6, turn in combos:
            for m in modes:
                agg[(direction, use6, turn, m)] += run(
                    snaps, direction, use6, turn, m, 2, buy_map, sell_map, ts, l, ind)
    res = {}
    for key, rows in agg.items():
        direction, use6, turn, mode = key
        label = '%s/6d%s/turn%s/%s' % (direction, 'Y' if use6 else 'N',
                                       'Y' if turn else 'N', mode)
        if not rows:
            res[label] = {'n': 0}; continue
        pnl = [r[0] for r in rows]
        prem = [r[2] for r in rows]
        w = [x for x in pnl if x > 0]
        ls = [abs(x) for x in pnl if x < 0]
        res[label] = {
            'n': len(rows),
            'win': round(len(w) * 100.0 / len(pnl), 1),
            'avg': round(statistics.mean(pnl), 2),
            'pl': round(statistics.mean(w) / statistics.mean(ls), 2) if w and ls else 0,
            'premium': round(statistics.mean(prem), 2),
        }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('%-30s %6s %7s %8s %6s %8s' % ('组合', '笔数', '胜率', '均值', '盈亏比', '波谷溢价'))
    for label, s in sorted(res.items()):
        if not s.get('n'): continue
        print('%-30s %6d %6.1f%% %+7.2f%% %6.2f %7.2f%%' % (
            label, s['n'], s['win'], s['avg'], s['pl'], s['premium']))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
