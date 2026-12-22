# -*- coding: utf-8 -*-
"""短线正确率 × 四大指数状态（2026-12-13 结论脚本，改闸门前用它复算）

四大指数 = 上证 sh000001 / 科创50 sh000688 / 创业板 sz399006 / 深证成指 sz399001。
输入：data/backtest/accuracy/_partial_2026-12-08_all-s3.jsonl（48 锚点逐笔）
输出：按各指数状态 / 四大指数合成状态的短线胜率与均值。
"""
import json
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'smalltools'))
os.chdir(ROOT)

from kline import kline_store as KS  # noqa: E402

IDX = {'sh000001': '上证', 'sh000688': '科创50',
       'sz399006': '创业板', 'sz399001': '深证成指'}
PART = 'data/backtest/accuracy/_partial_2026-12-08_all-s3.jsonl'

print('加载全库（约 20s）…')
store = KS.load_store()
series = {}
for c in IDX:
    item = store.get(c) or {}
    bars = item.get('snaps') or item.get('bars') or []
    series[c] = [(str(b.get('date'))[:10], float(b.get('close') or 0)) for b in bars if b.get('close')]
    print('  %s %d 根 %s~%s' % (IDX[c], len(series[c]),
                                series[c][0][0] if series[c] else '-',
                                series[c][-1][0] if series[c] else '-'))


def ma(vals, n, i):
    if i + 1 < n:
        return None
    return sum(vals[i + 1 - n:i + 1]) / n


def state_at(code, day):
    """返回 'UP'(价>MA20且MA20上行) / 'MID' / 'DOWN'（价<MA20且MA20下行）。"""
    s = series.get(code) or []
    dates = [d for d, _ in s]
    if day not in dates:
        # 取 <= day 的最后一根
        cand = [i for i, d in enumerate(dates) if d <= day]
        if not cand:
            return None, None
        i = cand[-1]
    else:
        i = dates.index(day)
    vals = [v for _, v in s]
    m20 = ma(vals, 20, i)
    m20_prev = ma(vals, 20, i - 5)
    if m20 is None or m20_prev is None:
        return None, None
    close = vals[i]
    up_slope = m20 > m20_prev
    if close > m20 and up_slope:
        st = 'UP'
    elif close < m20 and not up_slope:
        st = 'DOWN'
    else:
        st = 'MID'
    ret20 = (close / vals[i - 20] - 1) * 100 if i >= 20 else None
    return st, ret20


rows = [json.loads(l) for l in open(PART, encoding='utf-8') if l.strip()]
print('\n锚点数', len(rows))

per_idx = {c: defaultdict(list) for c in IDX}
combo = defaultdict(list)
by_state = defaultdict(list)
for r in rows:
    anchor = r['anchor']
    trades = (r.get('types') or {}).get('短线') or []
    if not trades:
        continue
    by_state[r.get('state') or '?'].extend(t['ret'] for t in trades)
    ups = 0
    for c in IDX:
        st, _ = state_at(c, anchor)
        if st == 'UP':
            ups += 1
        if st:
            per_idx[c][st].extend(t['ret'] for t in trades)
    combo[ups].extend(t['ret'] for t in trades)


def show(title, groups):
    print('\n== %s ==' % title)
    print('%-10s %5s %8s %9s %9s' % ('分组', 'n', '胜率%', '均值%', '中位%'))
    for k in sorted(groups, key=lambda x: str(x)):
        v = groups[k]
        if not v:
            continue
        wins = sum(1 for x in v if x > 0)
        sv = sorted(v)
        print('%-10s %5d %8.1f %+9.2f %+9.2f'
              % (k, len(v), 100.0 * wins / len(v), sum(v) / len(v), sv[len(v) // 2]))


show('原有 state（_market_env 三态）', by_state)
for c in IDX:
    show(IDX[c] + ' 状态（UP=价>MA20且MA20上行）', per_idx[c])
show('四大指数中 UP 的个数', combo)
