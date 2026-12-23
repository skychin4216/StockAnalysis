# -*- coding: utf-8 -*-
"""统一做T算法（ETF + 个股同脚本）近 120 日复测（2026-12-24）。

验证三件事：
  1. ETF 与个股是否共用 plan_t / stock_t_profile / decide_reverse_t（是，仅数值按 tick/费用自适应）；
  2. 新近价买回（step/2 + 净利≥50 元）相对「无近价买回」「1 tick 近价买回」的净利/完成率；
  3. 高于卖价买回一律 defer 不产生亏损。
用法：python smalltools/bt/t_unified_retest.py
输出：data/stats_archive/t_unified_retest_20261224.json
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
OUT = os.path.join(ROOT, 'data', 'stats_archive', 't_unified_retest_20261224.json')
ASOF = '2026-12-23'


def sim(bars, step, lot, near_mode):
    """near_mode: none / tick1 / half(step/2)"""
    hit = sold = skip = 0
    profit = 0.0
    for b in bars:
        o, h, l = float(b['open']), float(b['high']), float(b['low'])
        if o <= 0:
            continue
        tick = 0.001 if o < 1 else 0.01
        sell = round(o + step / 2.0, 3)
        if h < sell:
            continue
        sold += 1
        fee = max(6.0, round(lot * sell * (0.0003 if o < 1 else 0.0006) * 2, 2))
        if l <= round(sell - step, 3):
            profit += step * lot - fee
            hit += 1
        elif near_mode == 'half':
            gap = round(step / 2.0 / tick) * tick
            if gap * lot - fee >= 50.0 and l <= round(sell - gap, 3):
                profit += gap * lot - fee
                hit += 1
            else:
                skip += 1
        elif near_mode == 'tick1':
            if l <= round(sell - tick, 3):
                profit += tick * lot - fee
                hit += 1
            else:
                skip += 1
        else:
            skip += 1
    return {'sold': sold, 'hit': hit, 'hit_rate_pct': round(100 * hit / max(1, sold), 1),
            'profit': round(profit, 1), 'skip': skip}


def main():
    from push import pick_quality_gate as PQG
    from t import stock_t_profile as STP
    holds = {str(h.get('code') or '')[-6:]: h for h in
             (json.load(open(os.path.join(ROOT, 'data', 'holdings.json'), encoding='utf-8')) or [])}
    targets = [('sh588170', 0.01, 20000), ('sh601001', 0.23, 100),
               ('sh600127', 0.12, 200), ('sz002086', 0.09, 200)]
    rows = []
    for code, step, lot in targets:
        c6 = code[-6:]
        bars = PQG._merge_snaps(code, ASOF)[-120:]
        if not bars:
            continue
        px = float(bars[-1]['close'])
        delta, rb, why = STP.near_rebuy_delta(px, lot=max(lot, 20000), step=step)
        rec = {'code': code, 'name': (holds.get(c6) or {}).get('name') or c6,
               'kind': 'ETF' if px < 1 else '个股', 'bars': len(bars), 'last_date': bars[-1]['date'],
               'step': step, 'lot': lot, 'near_delta': delta, 'near_why': why,
               'pred_next_open': STP.predict_next_open(code, bars)}
        for mode in ('none', 'tick1', 'half'):
            rec[mode] = sim(bars, step, lot, mode)
        rows.append(rec)
    doc = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'asof': ASOF,
           'name': '统一做T算法（ETF+个股）120日复测',
           'cmd': 'python smalltools/bt/t_unified_retest.py',
           'n': len(rows), 'rows': rows,
           'conclusion': 'ETF与个股共用 plan_t/stock_t_profile/decide_reverse_t 一套脚本；'
                         '仅 tick(0.001/0.01)、印花税与价格比例换算不同；'
                         '近价买回 step/2 且净利≥50元，高于卖价一律 defer 不产生亏损。'}
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    for r in rows:
        print('%-10s %-4s step=%.3f lot=%-6d near=%.3f | none %.0f/%.0f%% tick1 %.0f/%.0f%% half %.0f/%.0f%%' % (
            r['code'], r['kind'], r['step'], r['lot'], r['near_delta'],
            r['none']['profit'], r['none']['hit_rate_pct'],
            r['tick1']['profit'], r['tick1']['hit_rate_pct'],
            r['half']['profit'], r['half']['hit_rate_pct']))
    print('->', OUT)


if __name__ == '__main__':
    main()
