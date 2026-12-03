# -*- coding: utf-8 -*-
"""中长线信号稀疏优化回测（2026-11-26）。

用户口径：中长线目前信号太少 → 加共振信号或六维波谷找最佳买点 + 过滤 noise。

对比策略（40日/60日持有，全池754只，2018起，成本0.3%）：
  M0 基线：任意日买入（噪声上限）
  M1 六维买点（OBV+MACD硬）
  M2 共振>=3
  M3 六维 + 共振>=3
  M4 六维 + 共振>=2
  M5 WBO主战场买（波谷+BB/OBV谷拐上）
  M6 WBO + 共振>=3
  M7 WBO + 六维
  M8 WBO + 共振>=2 + 六维
输出 data/_stats/midlong_res_bt.json
"""
from __future__ import print_function
import json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from kline import kline_store as K 
from wave import wave_trough_bt as WT 
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy
from resonance.resonance_signals import _signal_points
from wave.wave_system_bt import build_turn_maps
from wave.wave_main_battle import is_buy as wbo_buy

OUT = os.path.join(ROOT, 'data', '_stats', 'midlong_res_bt.json')
COST = 0.3
POLICIES = ('M0_base', 'M1_6d', 'M2_res3', 'M3_6d_res3', 'M4_6d_res2',
            'M5_wbo', 'M6_wbo_res3', 'M7_wbo_6d', 'M8_wbo_res2_6d')
HOLD = int(os.environ.get('BT_HOLD', '40'))  # 中线40日/长线60日可通过环境变量切换


def exit_trade(c, atr, entry, hold=HOLD):
    """ATR出场：3ATR卖半+2ATR追踪+2ATR止损。"""
    n = len(c)
    a = atr[entry] if entry < len(atr) and atr[entry] else c[entry] * 0.03
    tp = c[entry] + 3 * a; sl = c[entry] - 2 * a
    half = False; peak = c[entry]
    for j in range(entry + 1, min(entry + hold, n)):
        peak = max(peak, c[j])
        if not half and c[j] >= tp:
            half = True; sl = max(sl, c[entry])
        if c[j] <= sl:
            return (sl / c[entry] - 1) * 100 * (0.5 if half else 1.0), (j - entry)
        if half and c[j] <= peak - 2 * a:
            return (c[j] / c[entry] - 1) * 100 * 0.5, (j - entry)
    ex = min(entry + hold, n - 1)
    return (c[ex] / c[entry] - 1) * 100, (ex - entry)


def run(snaps, policy, ind, buy_map, p6_cache, wbo_cache):
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or 0) for s in snaps]
    l = [float(s.get('low') or 0) for s in snaps]
    op = [float(s.get('open') or 0) for s in snaps]
    n = len(c)
    if n < 150: return []
    atr = [0.0] * n
    for i in range(14, n):
        atr[i] = sum(h[k] - l[k] for k in range(i - 13, i + 1)) / 14.0
    out = []
    i = 60
    while i < n - HOLD - 2:
        r = buy_map.get(i, 0)
        s6 = p6_cache[i]
        wbo = wbo_cache[i]
        ok = False
        if policy == 'M0_base': ok = True
        elif policy == 'M1_6d': ok = s6
        elif policy == 'M2_res3': ok = r >= 3
        elif policy == 'M3_6d_res3': ok = s6 and r >= 3
        elif policy == 'M4_6d_res2': ok = s6 and r >= 2
        elif policy == 'M5_wbo': ok = wbo
        elif policy == 'M6_wbo_res3': ok = wbo and r >= 3
        elif policy == 'M7_wbo_6d': ok = wbo and s6
        elif policy == 'M8_wbo_res2_6d': ok = wbo and r >= 2 and s6
        if not ok:
            i += 1; continue
        if i + 1 >= n: break
        px = op[i+1] if op[i+1] > 0 else c[i]
        if px <= 0:
            i += 1; continue
        pnl, d = exit_trade(c, atr, i + 1)
        out.append((pnl - COST, d))
        i = i + 1 + d + 1
    return out


def main():
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000','sz399','bj899'))][:120]  # 快速验证
    print('中长线优化回测：%d 只 × %d 策略，持有%d日' % (len(codes), len(POLICIES), HOLD))
    agg = {p: [] for p in POLICIES}
    done = 0
    for code in codes:
        snaps = [s for s in (store.get(code,{}).get('snaps') or [])
                 if s.get('close') and s.get('date','') >= '2021-01-01']
        if len(snaps) < 200: continue
        done += 1
        sig = _signal_points(snaps)
        buy_map = {}
        for name,(bs,ss) in sig.items():
            for b in bs: buy_map[b] = buy_map.get(b,0)+1
        ind = P6_compute(snaps)
        if not ind: continue
        n = len(snaps)
        p6_cache = [bool(P6_buy(snaps, i, ind=ind).get('ok')) for i in range(n)]
        wbo_cache = [wbo_buy(snaps, i) for i in range(n)]
        for p in POLICIES:
            agg[p] += run(snaps, p, ind, buy_map, p6_cache, wbo_cache)
        if done % 100 == 0: print('  ...%d' % done, flush=True)
    res = {}
    for p, trades in agg.items():
        if not trades:
            res[p] = {'n': 0}; continue
        vals = [t[0] for t in trades]
        w = [x for x in vals if x > 0]; ls = [abs(x) for x in vals if x < 0]
        res[p] = {'n': len(vals), 'win': round(len(w)*100.0/len(vals),1),
                  'avg': round(statistics.mean(vals),2),
                  'pl': round(statistics.mean(w)/statistics.mean(ls),2) if w and ls else 0,
                  'days': round(statistics.mean([t[1] for t in trades]),1)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta':{'stocks':done,'hold':HOLD,'cost':COST,'since':'2018-01-01'},
               'strategies':res}, open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n%-20s %7s %7s %8s %6s' % ('策略','笔数','胜率','均值','盈亏比'))
    for p in POLICIES:
        s = res[p]
        print('%-20s %7d %6.1f%% %+7.2f%% %6.2f' % (
            p, s.get('n',0), s.get('win',0), s.get('avg',0), s.get('pl',0)))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
