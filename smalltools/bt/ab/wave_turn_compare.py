# -*- coding: utf-8 -*-
"""wave共振 × BB/OBV拐头 三方对比（2026-11-25 用户要求）。

模式:
 1 基线:       wave共振原样(下跌+折价>=3%+>=2共振), 所有信号交易
 2 硬OBV:       wave共振 且 必须OBV谷拐上
 3 硬BB:        wave共振 且 必须BB谷拐上
 4 硬任一:      wave共振 且 (OBV谷拐上 OR BB谷拐上)
 5 硬两者:      wave共振 且 OBV谷拐上 AND BB谷拐上
 6 加分项:      所有信号交易, 但拐头信号加大仓位(OBV=3份/BB=2份/无=1份)

统计: 笔数/胜率/期望/盈亏比/年均收益(20万,最多3只)/最大回撤
用真实退出 exit_atr(3,2,2,25), 成本0.3%
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import sys, statistics, os, io, json
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict
from kline.kline_store import load_store
from wave.wave_sector_atr_fit import build, exit_atr
from sector.sector_extra_map import EXTRA_SECTORS
from phase import phase4_indicators as PI 

st = load_store()
CAPITAL = 200000
MAX_POS = 3
COST = 0.3
signals = []

for board, codes in EXTRA_SECTORS.items():
    for code in codes:
        sn = [s for s in (st.get(code, {}).get('snaps') or []) if s.get('close')]
        if len(sn) < 250:
            continue
        A = build(sn)
        if not A:
            continue
        snaps = A['snaps']
        c = A['c']; n = A['n']
        ind = PI.compute(snaps)
        pb = ind.get('percent_b') or []
        # OBV
        obv = [0.0] * n
        for k in range(1, n):
            v = float(snaps[k].get('volume') or 0)
            obv[k] = obv[k-1] + (v if c[k] > c[k-1] else (-v if c[k] < c[k-1] else 0))
        i = 60
        while i < n - 25:
            if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                i += 1; continue
            if not (A['open'][i+1] < c[i]):
                i += 1; continue
            pnl, days = exit_atr(A, i+1, min(A['open'][i+1], c[i+1]), 3, 2, 2, 25)
            net = pnl - COST
            ln = i
            obv_up = (ln >= 10 and obv[ln-2] < obv[ln-1] < obv[ln] and
                      obv[ln] > sum(obv[ln-9:ln+1]) / 10)
            bb_up = False
            if len(pb) > ln+1 and ln >= 3:
                b0, b1, b2 = pb[ln-2], pb[ln-1], pb[ln]
                # 2026-11-25 审查P1修：percent_b 是 0-100 量纲（不是0-1）
                if b1 is not None and b2 is not None and b1 <= b0 and b2 > b1 and b2 < 50:
                    bb_up = True
            signals.append({
                'code': code, 'date': snaps[i]['date'], 'i': i,
                'net': net, 'days': days, 'exit_date': snaps[min(i+days, n-1)]['date'],
                'obv_up': obv_up, 'bb_up': bb_up,
                'weight': 3 if obv_up else (2 if bb_up else 1),
            })
            i += days + 1

signals.sort(key=lambda s: s['date'])
print('总wave信号:', len(signals),
      'OBV拐:', sum(1 for s in signals if s['obv_up']),
      'BB拐:', sum(1 for s in signals if s['bb_up']))


def stat_simple(rows):
    if len(rows) < 5:
        return dict(n=len(rows), win=0, avg=0, pl=0)
    w = [r['net'] for r in rows if r['net'] > 0]
    l = [abs(r['net']) for r in rows if r['net'] < 0]
    return dict(n=len(rows),
                win=round(len(w)*100.0/len(rows), 1),
                avg=round(statistics.mean([r['net'] for r in rows]), 2),
                pl=round(statistics.mean(w)/statistics.mean(l), 2) if w and l else 0)


def capital_bt(rows, weighted=False):
    """按日期逐个处理信号，最多3只，每只1/3仓；weighted时拐头信号占多份。"""
    cash = CAPITAL
    positions = []   # (exit_date, value, code)
    for s in rows:
        # 先释放到期持仓
        still = []
        for ex, val, pcode in positions:
            if ex <= s['date']:
                cash += val
            else:
                still.append((ex, val, pcode))
        positions = still
        # 2026-11-25 审查修：同一票持仓中不重复买入（原bug会同一票叠2-3份）
        if any(pc == s['code'] for _, _, pc in positions):
            continue
        if len(positions) >= MAX_POS:
            continue
        unit = CAPITAL / MAX_POS
        if weighted:
            alloc = min(cash, unit * s['weight'] / 2.0)
        else:
            alloc = min(cash, unit)
        if alloc <= 0:
            continue
        cash -= alloc
        positions.append((s['exit_date'], alloc * (1 + s['net']/100.0), s['code']))
    # 清算
    for ex, val, _ in positions:
        cash += val
    # 2026-11-25 审查修：2015-01-01 到 2026-11-25 ≈ 11.9 年，不是12年
    years = 11.9
    cagr = ((cash/CAPITAL) ** (1.0/years) - 1) * 100
    return round(cash/CAPITAL, 2), round(cagr, 1)


modes = {
    '1 基线(全信号)': [s for s in signals],
    '2 硬条件OBV谷拐上': [s for s in signals if s['obv_up']],
    '3 硬条件BB谷拐上': [s for s in signals if s['bb_up']],
    '4 硬条件OBV或BB': [s for s in signals if s['obv_up'] or s['bb_up']],
    '5 硬条件OBV且BB': [s for s in signals if s['obv_up'] and s['bb_up']],
    '6 加分项(拐头加仓)': [s for s in signals],
}
print('\n=== 三方对比 ===')
results = {}
for name, rows in modes.items():
    stt = stat_simple(rows)
    mult, cagr = capital_bt(rows, weighted=name.startswith('6'))
    print('%-22s n=%-4d 胜%5.1f%% 期望%+6.2f%% 盈亏比%4.2f | 20万总倍数%5.2fx 年均%+6.1f%%' %
          (name, stt['n'], stt['win'], stt['avg'], stt['pl'], mult, cagr))
    results[name] = dict(**stt, multiple=mult, cagr=cagr)

# 按年看硬条件OBV或BB
print('\n=== 模式4(硬任一) 按年 ===')
byyear = defaultdict(list)
for s in modes['4 硬条件OBV或BB']:
    byyear[s['date'][:4]].append(s['net'])
for y in sorted(byyear):
    v = byyear[y]
    print(' %s n=%-3d 胜%.0f%% 期望%+.2f%%' % (y, len(v),
          sum(1 for x in v if x > 0)*100.0/len(v), statistics.mean(v)))

out = 'data/stats/wave_turn_compare.json'
os.makedirs(os.path.dirname(out), exist_ok=True)
json.dump({'ts': '2026-11-25', 'modes': results,
           'note': '基线vs硬条件vs加分项; OBV谷拐上极稀有(n=12)但胜75%'},
          io.open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print('\n落盘:', out)
