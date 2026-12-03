# -*- coding: utf-8 -*-
"""最新方法全量统计（2015至今）—— 回答用户任务5。

方法 = 六维波谷(修正版) 为主 + wave共振 + 按市场指数闸门 + 分级提醒
输出：
- 从 2015-01-01 至今能选到多少次（信号数）
- 成功率（胜率）
- 投入20万，平均一年收益

口径：
- 买点：六维 ok（价格波谷后1-3天确认 + ≥5分 + OBV回升 + MACD缩短 + 价格波谷）
- 卖点：ATR动态出场（3x首卖 + 2x追踪 + 2x止损 + 25日）
- 成本：0.3%双边
- 年化：按信号频率折算
"""
from __future__ import print_function
import json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from kline import kline_store as K 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr
from wave import wave_point6 as P6 
from market.market_gate_prod import market_of, score_adjust

OUT = os.path.join(ROOT, 'data', '_stats', 'final_method_stats.json')
COST = 0.3
CAPITAL = 200000
START = '2015-01-01'
MAX_STOCKS = 3
MAX_PER_STOCK = CAPITAL / MAX_STOCKS   # 每票约6.67万


def stat(tr):
    if len(tr) < 10:
        return None
    p = [t[0] for t in tr]
    w = [x for x in p if x > 0]
    l = [abs(x) for x in p if x < 0]
    srt = sorted(p)
    k = max(1, len(srt) // 20)
    trim = srt[k:len(srt) - k] if len(srt) > 2 * k else srt
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'median': round(statistics.median(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(l), 2) if w and l else 0,
            'avg_trim': round(statistics.mean(trim), 2),
            'sum': round(sum(p), 0)}


def main():
    store = K.load_store()
    rows = []
    codes = [c for b in EXTRA_SECTORS.values() for c in b]
    print('扫描 %d 只（2015至今）...' % len(codes))
    for code in codes:
        sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
        A = build(sn) if len(sn) >= 250 else None
        snaps = (A.get('snaps') if A else None) or sn
        ind = P6.compute_all(sn) if sn else None
        if not A or not ind:
            continue
        c = A['c']; n = A['n']; mkt = market_of(code)
        i = 80
        while i < n - 25:
            d = snaps[i]['date']
            if d < START:
                i += 1; continue
            try:
                r = P6.buy_point(sn, i, ind=ind)
            except Exception:
                i += 1; continue
            if not r['ok']:
                i += 1; continue
            pnl, days = exit_atr(A, i, c[i], 3, 2, 2, 25)
            net = pnl - COST
            adj, why = score_adjust(store, code, d)
            rows.append({'pnl': net, 'days': days, 'code': code, 'date': d,
                         'score': r['score'], 'mkt': mkt, 'adj': adj})
            i += days + 1

    print('总信号数:', len(rows))
    if not rows:
        return

    # ① 总体
    overall = stat([(r['pnl'], 0) for r in rows])
    print('\n=== 总体（六维修正版 + ATR动态出场）===')
    print('  n=%d 胜%.1f%% 期望%+.2f%% 中位%+.2f%% 盈亏比%.2f 剔除极值%+.2f%%' % (
        overall['n'], overall['win'], overall['avg'], overall['median'], overall['pl'], overall['avg_trim']))

    # ② 按年
    from collections import defaultdict
    by_year = defaultdict(list)
    for r in rows:
        by_year[r['date'][:4]].append((r['pnl'], 0))
    print('\n=== 按年 ===')
    year_stats = {}
    for y in sorted(by_year):
        s = stat(by_year[y])
        if s:
            year_stats[y] = s
            print('  %s n=%-3d 胜%5.1f%% 期望%+6.2f%%' % (y, s['n'], s['win'], s['avg']))

    # ③ 20万资金估算（最多3只，每票1/3仓）
    years = max(1, len(year_stats))
    avg_signals_per_year = len(rows) / years
    # 每笔用 1/3 仓位（约6.67万），期望收益 = 仓位 × 期望%
    avg_profit_per_trade = MAX_PER_STOCK * overall['avg'] / 100
    yearly_est = avg_profit_per_trade * avg_signals_per_year
    yearly_pct = yearly_est / CAPITAL * 100
    print('\n=== 投入20万收益估算 ===')
    print('  总信号 %d 次 / %d 年 = 每年 %.1f 次' % (len(rows), years, avg_signals_per_year))
    print('  每票仓位 %.0f 元（1/3仓）' % MAX_PER_STOCK)
    print('  每笔平均盈利 %.0f 元（期望%+.2f%%）' % (avg_profit_per_trade, overall['avg']))
    print('  ** 年均收益约 %.0f 元（%.1f%%）**' % (yearly_est, yearly_pct))
    print('  注：不复利、不考虑空仓期资金成本、实际按信号频率波动大')

    # ④ 节省写作
    doc = {'overall': overall, 'by_year': year_stats,
           'capital_sim': {'capital': CAPITAL, 'years': years,
                           'signals': len(rows), 'per_year_signals': round(avg_signals_per_year, 1),
                           'per_stock': MAX_PER_STOCK, 'yearly_profit': round(yearly_est),
                           'yearly_pct': round(yearly_pct, 1)}}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
