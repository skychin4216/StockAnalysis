# -*- coding: utf-8 -*-
"""兖矿能源 wave 买卖点实查（2026-11-23）—— 回答用户"有没有找到买点卖点"。

两条口径对照：
A. 当前生产口径（下跌趋势+折价≥3%+共振≥2 → 次日走弱市价买；ATR动态出场）
B. 六维波谷口径（价格波谷后1-3天 + 六维≥5分 + OBV回升 + MACD缩短）

输出：近3年逐笔买卖点（日期/价格/盈亏），以及最近一次信号状态。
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
from kline import kline_store as K 
from wave.wave_sector_atr_fit import build, exit_atr
from wave import wave_point6 as P6 

CODE = 'sh600188'


def main():
    store = K.load_store()
    sn = [s for s in (store.get(CODE, {}).get('snaps') or []) if s.get('close')]
    print('兖矿能源 %s：%d 根 %s ~ %s' % (CODE, len(sn), sn[0]['date'], sn[-1]['date']))
    A = build(sn)
    ind = P6.compute_all(sn)
    c = A['c']; n = A['n']; op = A['open']

    # ── A. 生产口径 ──────────────────────────────
    print('\n=== A. 生产口径（下跌+折价≥3%+共振≥2 → 次日走弱市价）===')
    print('%-12s %-8s %-8s %-8s %-8s %-6s %s' % ('买入日', '买入价', '卖出日', '卖出价', '盈亏%', '持有', '折价/共振'))
    trades = []
    i = 60
    while i < n - 25 - 1:
        if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
            i += 1; continue
        if not (op[i + 1] < c[i]):
            i += 1; continue
        entry = i + 1
        buy = min(op[i + 1], c[i + 1])
        pnl, d = exit_atr(A, entry, buy, 3, 2, 2, 25)
        sell_idx = min(entry + d, n - 1)
        trades.append((sn[i]['date'], buy, sn[sell_idx]['date'], c[sell_idx], pnl - 0.3, d,
                       A['disc'][i], A['res'][i]))
        i = entry + d + 1
    for t in trades[-8:]:
        print('%-12s %-8.2f %-12s %-8.2f %+8.2f %-6d 折%.1f%%/共振%d' % (
            t[0], t[1], t[2], t[3], t[4], t[5], t[6], t[7]))
    if trades:
        wins = [x for x in trades if x[4] > 0]
        print('  合计 %d 笔，胜率 %.1f%%，均盈亏 %+.2f%%' % (
            len(trades), len(wins) * 100.0 / len(trades),
            sum(x[4] for x in trades) / len(trades)))

    # ── B. 六维波谷口径 ──────────────────────────
    print('\n=== B. 六维波谷口径（价格波谷后1-3天+六维≥5分+OBV回升+MACD缩短）===')
    print('%-12s %-8s %-8s %-8s %-8s %-6s %s' % ('买入日', '买入价', '卖出日', '卖出价', '盈亏%', '持有', '六维分/条件'))
    t6 = []
    i = 60
    while i < n - 25:
        if not ind:
            break
        r = P6.buy_point(sn, i, ind=ind)
        if not r['ok']:
            i += 1; continue
        pnl, d = exit_atr(A, i, c[i], 3, 2, 2, 25)
        sell_idx = min(i + d, n - 1)
        t6.append((sn[i]['date'], c[i], sn[sell_idx]['date'], c[sell_idx], pnl - 0.3, d,
                   r['score'], ','.join(r['parts'])))
        i += d + 1
    for t in t6[-8:]:
        print('%-12s %-8.2f %-12s %-8.2f %+8.2f %-6d %d分/%s' % (
            t[0], t[1], t[2], t[3], t[4], t[5], t[6], t[7][:30]))
    if t6:
        wins = [x for x in t6 if x[4] > 0]
        print('  合计 %d 笔，胜率 %.1f%%，均盈亏 %+.2f%%' % (
            len(t6), len(wins) * 100.0 / len(t6), sum(x[4] for x in t6) / len(t6)))
    else:
        print('  无信号')

    # ── C. 当前状态 ──────────────────────────────
    print('\n=== C. 最新一日状态（%s）===' % sn[-1]['date'])
    i = n - 1
    r6 = P6.buy_point(sn, i, ind=ind)
    print('  收盘 %.2f | 下跌趋势:%s | 折价%.1f%% | 共振%d' % (
        c[i], '是' if A['islow'][i] else '否', A['disc'][i], A['res'][i]))
    print('  生产口径买点: %s' % ('✅ 满足' if (A['islow'][i] and A['res'][i] >= 2 and A['disc'][i] >= 3) else '❌ 不满足'))
    print('  六维买点: %s（%d分 %s）' % ('✅ 满足' if r6['ok'] else '❌ 不满足', r6['score'], ','.join(r6['parts'])))
    sell = P6.sell_point(sn, i, ind=ind)
    print('  六维卖点: %s（%d分 %s）' % ('⚠️ 成立' if sell['ok'] else '无', sell['score'], ','.join(sell['parts'])))


if __name__ == '__main__':
    main()
