# -*- coding: utf-8 -*-
"""回答用户核心质疑：什么时候抄？上周五瑞芯微为什么没触发？

逐日打印 2026-11-13 ~ 11-23：
- 瑞芯微 sh603893：BB/OBV/MACD/RSI/BIAS/WR 逐维读数
- 六维总分 + 是否 ok + 每维为何不满足
- 对应大盘（上证，因为603是沪主板）状态
"""
from __future__ import print_function
import sys, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)

from wave import wave_point6 as P6 
from phase import phase4_indicators as PI 
from kline.kline_store import load_store
from market.market_gate_prod import market_of, index_state

CODE = 'sh603893'
store = load_store()
sn = [s for s in (store.get(CODE, {}).get('snaps') or []) if s.get('close')]
ind = P6.compute_all(sn)
c = ind['close']

print('瑞芯微 %s: %d 根, 末日 %s 收%.2f' % (CODE, len(sn), sn[-1]['date'], c[-1]))

# 逐日明细
print('\n=== 2026-11-13 ~ 11-23 逐维读数 ===')
print('%-11s %7s %6s | %-5s %-5s %-5s %-5s %-5s %-5s | %4s %-5s' % (
    '日期','收盘','涨跌%','OBV回升','WR1>2','BB抬升','MACD缩','RSI收窄','BIAS回升','得分','ok'))
print('-' * 100)
for i in range(len(sn) - 9, len(sn)):
    d = sn[i]['date']
    r = P6.buy_point(sn, i, ind=ind)
    chg = (c[i]/c[i-1]-1)*100 if i > 0 else 0
    yn = lambda x: '✅' if x else '❌'
    print('%-11s %7.2f %+6.2f | %-5s %-5s %-5s %-5s %-5s %-5s | %2d   %-5s' % (
        d, c[i], chg, yn(r.get('obv_trough')), yn(r.get('wr')), yn(r.get('bb')),
        yn(r.get('macd_shrink')), yn(r.get('rsi')), yn(r.get('bias')),
        r['score'], yn(r['ok'])))
    print('             条件明细: %s' % (','.join(r['parts']) if r['parts'] else '无一满足'))

# 上周五（11-20）详细数值
print('\n=== 上周五 2026-11-20 详细数值（用户说BB/OBV尖波谷拐头）===')
i = [k for k,s in enumerate(sn) if s['date']=='2026-11-20']
if i:
    i = i[0]
    r = P6.buy_point(sn, i, ind=ind)
    print('  收%.2f | score=%d ok=%s | 价格波谷=%s' % (c[i], r['score'], r['ok'], r.get('price_trough')))
    for k in ('obv_trough','wr','bb','macd_shrink','rsi','bias'):
        print('    %-12s %s' % (k, r.get(k)))
    # 原始指标
    print('  原始读数:')
    print('    BB(%%B)      %.1f  (前一日 %.1f)' % (ind['BB'][i], ind['BB'][i-1]))
    print('    WR1(10)     %.1f  WR2(6) %.1f' % (ind['WR1'][i], ind['WR2'][i]))
    print('    RSI1(6)     %.1f  RSI2(12) %.1f' % (ind['RSI1'][i], ind['RSI2'][i]))
    print('    BIAS1(6)    %.2f  BIAS2(12) %.2f' % (ind['BIAS1'][i], ind['BIAS2'][i]))
    print('    MACD柱      %.3f (前 %.3f, 前2 %.3f)' % (ind['macd'][i], ind['macd'][i-1], ind['macd'][i-2]))
    print('    OBV         %.0f (前 %.0f, 前2 %.0f)' % (ind['OBV'][i], ind['OBV'][i-1], ind['OBV'][i-2]))
    print('    OBV_MA30    %.0f' % ind['MAOBV'][i])
    # 大盘
    mkt = market_of(CODE)
    st = index_state(store, CODE, '2026-11-20')
    print('    大盘(%s): dev=%s%% nolow3=%s' % (mkt, st['dev'], st['nolow3']))
else:
    print('  无 11-20 数据')
