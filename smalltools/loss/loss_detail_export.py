# -*- coding: utf-8 -*-
"""亏损标的明细导出（2026-11-22）—— 供用户逐笔复盘指标。

每笔亏损单输出：代码/名称/买入日/买入价/卖出日/卖出价/亏损%/持有天数
+ 买入时全指标快照：折价/共振数/ATR%/BB位置/RSI/MACD/KDJ/SKDJ/BIAS/WR/MA关系/量比/板块20日涨幅
输出：data/_stats/wave_loss_detail.csv（UTF-8-BOM，Excel可直开）
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import csv, json, os, sys

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr
from bt.regime.sector_rotation_gate_bt import board_ret_series

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_loss_detail.csv')
COST = 0.3

# 名称表
NAMES = {}
try:
    m = json.load(open(os.path.join(ROOT, 'data', '_industry_leader_map.json'), encoding='utf-8'))
    for s in m.get('sectors', []):
        for l in (s.get('core_leaders') or []):
            NAMES[str(l.get('code'))] = l.get('name')
        for k in ('day_hot', 'month_hot'):
            h = s.get(k) or {}
            NAMES[str(h.get('code'))] = h.get('name')
except Exception:
    pass


def main():
    store = K.load_store()
    bret = board_ret_series(store)
    rows = []
    for board, codes in EXTRA_SECTORS.items():
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            A = build(sn) if len(sn) >= 250 else None
            if not A:
                continue
            ind = PI.compute(sn)
            c = A['c']; n = A['n']; op = A['open']
            i = 60
            while i < n - 25 - 1:
                if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                    i += 1; continue
                if not (op[i + 1] < c[i]):
                    i += 1; continue
                entry = i + 1
                buy = min(op[i + 1], c[i + 1])
                pnl, d = exit_atr(A, entry, buy, 3, 2, 2, 25)
                net = pnl - COST
                if net < 0:   # 只导出亏损
                    sold_idx = min(entry + d, n - 1)
                    b = (bret.get(board) or {}).get(sn[i]['date']) or {}
                    def gv(arr, idx=i):
                        try:
                            v = arr[idx]
                            return round(v, 2) if v is not None else ''
                        except Exception:
                            return ''
                    ma20 = PI.sma(c, 20)
                    rows.append({
                        'code': code, 'name': NAMES.get(code[-6:], ''),
                        'board': board,
                        'buy_date': sn[entry]['date'], 'buy_price': round(buy, 2),
                        'sell_date': sn[sold_idx]['date'], 'sell_price': round(c[sold_idx], 2),
                        'pnl_pct': round(net, 2), 'days': d,
                        # 买入时指标
                        'disc': round(A['disc'][i], 2),
                        'res': A['res'][i],
                        'atr_pct': gv(ind.get('atr_pct')),
                        'bb_pos': gv(ind.get('percent_b')),
                        'rsi14': gv(ind.get('rsi14')),
                        'macd': gv(ind.get('macd')),
                        'dif': gv(ind.get('dif')),
                        'K': gv(ind.get('K')), 'D': gv(ind.get('D')),
                        'SK': gv(ind.get('SK')), 'SD': gv(ind.get('SD')),
                        'bias6': gv(ind.get('bias6')),
                        'wr14': gv(ind.get('wr14')),
                        'vol_ratio': gv(ind.get('vol_ratio')),
                        'ma5': gv(PI.sma(c, 5)), 'ma10': gv(PI.sma(c, 10)),
                        'ma20': gv(ma20), 'ma60': gv(PI.sma(c, 60)),
                        'close': round(c[i], 2),
                        'sector_d20': round(b.get('d20'), 1) if b.get('d20') is not None else '',
                    })
                i = entry + d + 1
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    if rows:
        with open(OUT, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
    print('亏损单 %d 笔 → %s' % (len(rows), OUT))
    # 打印最近10笔
    print('\n最近10笔亏损明细:')
    for r in rows[-10:]:
        print('  %s %-6s %s 买%.2f → 卖%.2f (%+.2f%%) 持%d天 | 折%.1f%% 共振%d ATR%.1f BB%.0f RSI%.0f 板块20日%+.1f%%' % (
            r['code'], r['name'], r['buy_date'], r['buy_price'], r['sell_price'],
            r['pnl_pct'], r['days'], r['disc'], r['res'],
            r['atr_pct'] or 0, r['bb_pos'] or 0, r['rsi14'] or 0, r['sector_d20'] or 0))


if __name__ == '__main__':
    main()
