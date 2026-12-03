# -*- coding: utf-8 -*-
"""卖出规则大对比（2026-11-23）—— 回答"买入后怎么卖"。

买入统一：wave信号 + 次日走弱市价（固定不变）
只变卖出规则，比较哪个最赚钱：

S1 固定止盈2% / 固定止损10%
S2 ATR止盈3x / ATR止损2x（全仓一起卖）
S3 ATR分批（3x卖半 + 2x追踪 + 2x止损）← 当前生产
S4 纯移动止损：从最高点回撤2xATR全卖（无固定止盈）
S5 时间止损：持5日不涨（未创新高）就卖
S6 技术止损：跌破MA10卖
S7 技术止损：跌破MA20卖
S8 止盈2%卖半 + 剩余移动止损2xATR
S9 ATR止盈3x全卖 + 时间止损10日
S10 移动止损1.5xATR（更紧）
S11 移动止损3xATR（更宽）

输出：data/_stats/exit_rules_bt.json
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
from phase import phase4_indicators as PI 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build

OUT = os.path.join(ROOT, 'data', '_stats', 'exit_rules_bt.json')
COST = 0.3


def collect_signals(store):
    """收集所有wave信号（买入日、买入价、ATR、后续走势）。"""
    sigs = []
    for board, codes in EXTRA_SECTORS.items():
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            A = build(sn) if len(sn) >= 250 else None
            if not A:
                continue
            ind = PI.compute(sn)
            ma10 = PI.sma([s['close'] for s in sn], 10)
            ma20 = PI.sma([s['close'] for s in sn], 20)
            c = A['c']; n = A['n']; op = A['open']
            atr = ind.get('atr14') or []
            i = 60
            while i < n - 40:
                if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                    i += 1; continue
                if not (op[i + 1] < c[i]):
                    i += 1; continue
                entry = i + 1
                buy = min(op[i + 1], c[i + 1])
                a = atr[i] if i < len(atr) and atr[i] else buy * 0.03
                sigs.append({'code': code, 'entry': entry, 'buy': buy, 'atr': a,
                             'c': c, 'n': n, 'ma10': ma10, 'ma20': ma20})
                i = entry + 1  # 不重叠，下一个信号往后找
    return sigs


def run_exit(s, rule):
    """按规则算 pnl（已扣成本）。返回 (pnl, days)。"""
    buy = s['buy']; a = s['atr']; c = s['c']; n = s['n']
    entry = s['entry']
    hold_max = 40
    end = min(entry + hold_max, n - 1)

    if rule == 'S1':  # 固定2%止盈/10%止损
        for j in range(entry + 1, end + 1):
            g = (c[j] / buy - 1) * 100
            if g <= -10: return -10 - COST, j - entry
            if g >= 2: return 2 - COST, j - entry
        return max(-30, min(30, (c[end] / buy - 1) * 100)) - COST, end - entry

    if rule == 'S2':  # ATR 3x止盈/2x止损 全仓
        tp = buy + 3 * a; sl = buy - 2 * a
        for j in range(entry + 1, end + 1):
            if c[j] <= sl: return max(-50, min(50, (sl / buy - 1) * 100)) - COST, j - entry
            if c[j] >= tp: return max(-50, min(50, (tp / buy - 1) * 100)) - COST, j - entry
        return max(-50, min(50, (c[end] / buy - 1) * 100)) - COST, end - entry

    if rule == 'S3':  # 分批 3x卖半+2x追踪+2x止损（当前生产）
        tp = buy + 3 * a; sl = buy - 2 * a
        half = False; hp = 0.0; peak = buy
        for j in range(entry + 1, end + 1):
            peak = max(peak, c[j])
            if not half and c[j] >= tp:
                hp = (tp / buy - 1) * 100 * 0.5; half = True; sl = max(sl, buy)
            if c[j] <= sl:
                rem = (sl / buy - 1) * 100 * (0.5 if half else 1.0)
                return max(-50, min(50, hp + rem if half else rem)) - COST, j - entry
            if half and c[j] <= peak - 2 * a:
                rem = (c[j] / buy - 1) * 100 * 0.5
                return max(-50, min(50, hp + rem)) - COST, j - entry
        rem = (c[end] / buy - 1) * 100 * (0.5 if half else 1.0)
        return max(-50, min(50, hp + rem if half else rem)) - COST, end - entry

    if rule in ('S4', 'S10', 'S11'):  # 纯移动止损（无固定止盈）
        k = {'S4': 2.0, 'S10': 1.5, 'S11': 3.0}[rule]
        peak = buy
        for j in range(entry + 1, end + 1):
            peak = max(peak, c[j])
            if c[j] <= peak - k * a:
                return max(-50, min(50, (c[j] / buy - 1) * 100)) - COST, j - entry
        return max(-50, min(50, (c[end] / buy - 1) * 100)) - COST, end - entry

    if rule == 'S5':  # 时间止损：持5日未创新高就卖
        peak = buy
        for j in range(entry + 1, end + 1):
            peak = max(peak, c[j])
            if j - entry >= 5 and c[j] < peak:
                return max(-50, min(50, (c[j] / buy - 1) * 100)) - COST, j - entry
        return max(-50, min(50, (c[end] / buy - 1) * 100)) - COST, end - entry

    if rule in ('S6', 'S7'):  # 跌破MA10/MA20卖
        ma = s['ma10'] if rule == 'S6' else s['ma20']
        for j in range(entry + 1, end + 1):
            if ma[j] and c[j] < ma[j]:
                return max(-50, min(50, (c[j] / buy - 1) * 100)) - COST, j - entry
        return max(-50, min(50, (c[end] / buy - 1) * 100)) - COST, end - entry

    if rule == 'S8':  # 止盈2%卖半 + 剩余移动止损2xATR
        half = False; hp = 0.0; peak = buy
        for j in range(entry + 1, end + 1):
            peak = max(peak, c[j])
            if not half and (c[j] / buy - 1) * 100 >= 2:
                hp = 2 * 0.5; half = True
            if half and c[j] <= peak - 2 * a:
                rem = (c[j] / buy - 1) * 100 * 0.5
                return max(-50, min(50, hp + rem)) - COST, j - entry
            if not half and c[j] <= buy - 2 * a:
                return max(-50, min(50, (c[j] / buy - 1) * 100)) - COST, j - entry
        rem = (c[end] / buy - 1) * 100 * (0.5 if half else 1.0)
        return max(-50, min(50, hp + rem if half else rem)) - COST, end - entry

    if rule == 'S9':  # ATR止盈3x全卖 + 时间止损10日
        tp = buy + 3 * a; sl = buy - 2 * a
        for j in range(entry + 1, end + 1):
            if c[j] <= sl: return max(-50, min(50, (sl / buy - 1) * 100)) - COST, j - entry
            if c[j] >= tp: return max(-50, min(50, (tp / buy - 1) * 100)) - COST, j - entry
            if j - entry >= 10: return max(-50, min(50, (c[j] / buy - 1) * 100)) - COST, j - entry
        return max(-50, min(50, (c[end] / buy - 1) * 100)) - COST, end - entry

    return 0, 0


def stat(tr):
    p = [t[0] for t in tr]
    w = [x for x in p if x > 0]; l = [abs(x) for x in p if x < 0]
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(l), 2) if w and l else 0,
            'sum': round(sum(p), 0),
            'days': round(statistics.mean([t[1] for t in tr]), 1),
            'worst': round(min(p), 1), 'best': round(max(p), 1)}


def main():
    store = K.load_store()
    print('收集wave信号...')
    sigs = collect_signals(store)
    print('信号数', len(sigs))
    rules = ['S1', 'S2', 'S3', 'S4', 'S5', 'S6', 'S7', 'S8', 'S9', 'S10', 'S11']
    names = {'S1': '固定2%盈/10%损', 'S2': 'ATR 3x盈/2x损全仓', 'S3': 'ATR分批3x+2x追踪',
             'S4': '纯移动止损2x', 'S5': '时间止损(5日不新高)', 'S6': '跌破MA10卖',
             'S7': '跌破MA20卖', 'S8': '2%卖半+2x追踪', 'S9': 'ATR3x全卖+10日时间',
             'S10': '移动止损1.5x(紧)', 'S11': '移动止损3x(宽)'}
    print('\n=== 卖出规则对比（买入统一：次日走弱市价）===')
    out = []
    for r in rules:
        tr = [run_exit(s, r) for s in sigs]
        st = stat(tr)
        out.append({'rule': r, 'name': names[r], **st})
        print('  %-3s %-18s 胜%5.1f%% 期望%+6.2f%% 盈亏比%.2f 持%4.1f天 累计%+7.0f%% 最差%+.1f%%/最好%+.1f%%' % (
            r, names[r], st['win'], st['avg'], st['pl'], st['days'], st['sum'], st['worst'], st['best']))
    out.sort(key=lambda x: -x['avg'])
    print('\n=== 按期望排序 Top5 ===')
    for x in out[:5]:
        print('  %-18s 期望%+.2f%% 胜%.1f%% 盈亏比%.2f 持%.0f天' % (
            x['name'], x['avg'], x['win'], x['pl'], x['days']))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'note': '卖出规则大对比(买入统一次日走弱)', 'rules': out},
              open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
