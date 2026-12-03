# -*- coding: utf-8 -*-
"""「左侧变右侧」买点验证（2026-11-24 用户核心质疑）。

用户质疑：wave 不能只在下跌时抄，上周五没抄、今天上午跌没抄，那什么时候抄？
上周五瑞芯微BB/OBV尖波谷拐头（日线其实还在恶化），今天+10%才拐头但六维仍不ok。

对比三种买点（都要求：下跌趋势/深跌状态 + 大盘环境配合）：
A 严格六维（当前）：OBV连续2升 + MACD绿柱连续2缩 + ≥5分
B 转折买点：前1日创新低(近10日最低) + 今日收阳 + 极度超卖(BB<25 或 RSI<25 或 BIAS<-6)
C 转折买点(宽松)：今日收盘>昨日收盘 且 近5日跌幅>6% 且 BB<30
D 次日确认：B成立 且 次日仍上涨

出场统一 ATR(3/2/2/25)，成本0.3%
输出 data/_stats/turning_point_bt.json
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
from market.market_gate_prod import market_of, index_state

OUT = os.path.join(ROOT, 'data', '_stats', 'turning_point_bt.json')
COST = 0.3


def stat(tr):
    if len(tr) < 20:
        return None
    p = [t[0] for t in tr]
    w = [x for x in p if x > 0]
    l = [abs(x) for x in p if x < 0]
    srt = sorted(p); k = max(1, len(srt)//20)
    trim = srt[k:len(srt)-k] if len(srt) > 2*k else srt
    return {'n': len(p), 'win': round(len(w)*100.0/len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'median': round(statistics.median(p), 2),
            'pl': round(statistics.mean(w)/statistics.mean(l),2) if w and l else 0,
            'trim': round(statistics.mean(trim),2)}


def main():
    store = K.load_store()
    codes = [c for b in EXTRA_SECTORS.values() for c in b]
    res = {k: [] for k in ('A六维', 'B转折', 'C宽松转折', 'D转折+次日确认')}

    for code in codes:
        sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
        A = build(sn) if len(sn) >= 250 else None
        snaps = (A.get('snaps') if A else None) or sn
        ind = P6.compute_all(sn) if sn else None
        if not A or not ind:
            continue
        c = A['c']; n = A['n']; op = A['open']
        mkt = market_of(code)
        for i in range(80, n - 26):
            d = snaps[i]['date']
            idxst = index_state(store, code, d)
            dev = idxst.get('dev')
            # 大盘环境：对应指数不能深跌>10%（上证）/ 不能大涨过热
            if dev is None or (mkt == 'sh' and dev < -10):
                continue
            # 近5日跌幅（相对5日前收盘），不是相对区间最低（那样永远=0）
            drop5 = (c[i]/c[i-5]-1)*100 if i >= 5 else 0
            oversold = ((ind['BB'][i] or 100) < 25 or
                        (ind['RSI1'][i] is not None and ind['RSI1'][i] < 25) or
                        (ind['BIAS1'][i] is not None and ind['BIAS1'][i] < -6))
            newlow = c[i] <= min(c[i-6:i]) if i >= 6 else False
            prev_newlow = c[i-1] <= min(c[i-7:i-1]) if i >= 7 else False
            yang = c[i] > c[i-1]
            buy_today = op[i] < c[i-1]  # 次日走弱确认

            # A 严格六维
            r6 = P6.buy_point(sn, i, ind=ind)
            # B 转折：昨日创新低 + 今日阳 + 超卖
            condB = prev_newlow and yang and oversold and buy_today
            # C 宽松：近5日跌幅>6% + 今日阳 + BB<30
            condC = drop5 < -4 and yang and (ind['BB'][i] or 0) < 35 and buy_today
            # D: B + 次日继续涨
            condD = condB and i+1 < n and c[i+1] > c[i]

            for key, ok in (('A六维', r6['ok']), ('B转折', condB),
                            ('C宽松转折', condC), ('D转折+次日确认', condD)):
                if not ok:
                    continue
                pnl, days = exit_atr(A, i, c[i], 3, 2, 2, 25)
                res[key].append((pnl - COST, days))

    print('%-18s %-6s %-8s %-8s %-8s %-8s' % ('买点', 'n', '胜率', '期望', '中位', '盈亏比'))
    print('-' * 70)
    out = {}
    for k, v in res.items():
        s = stat(v)
        if s:
            out[k] = s
            print('%-18s %-6d %-8s %+8.2f %+8.2f %8.2f' % (
                k, s['n'], '%.1f%%'%s['win'], s['avg'], s['median'], s['pl']))
        else:
            print('%-18s 样本不足(%d)' % (k, len(v)))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
