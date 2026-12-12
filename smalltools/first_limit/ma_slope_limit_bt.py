# -*- coding: utf-8 -*-
"""「均线缓升 + 首次涨停」是否可预测后续趋势（2026-12-04）。

背景：用户观察到 金浦钛业 前几天均线缓慢上升、随后连续涨停（化工题材）。
问题：① 均线上升本身是不是"可关注"信号？② 「缓升 + 突然涨停」能否预测趋势？

口径（无未来函数，T 日及之前）：
  · 首板 T0：当日涨停且前 20 日无涨停
  · 缓升 MA_UP：T0 日 MA20 > 5 个交易日前的 MA20（斜率向上）
  · 长期缓升 SLOW_UP：MA20 连续 10 个交易日单调不减（"缓慢上升"）
  分组：①MA_UP 首板  ②SLOW_UP 首板  ③其余首板（对照）
  买入：T0+1 开盘；统计 T+5 / T+10 收益。

产物：data/stats/ma_slope_limit_bt.json
"""
import argparse
import json
import os
import statistics
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)

from kline import kline_store as K       # noqa: E402
from leader import leader_score as LS    # noqa: E402


def ma(vals, i, n):
    if i + 1 < n:
        return None
    return sum(vals[i + 1 - n:i + 1]) / n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--fwd', default='5,10')
    ap.add_argument('--start', default='2010-01-01')
    a = ap.parse_args()
    fwds = [int(x) for x in a.fwd.split(',') if x.strip()]

    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    groups = {'ma_up': {f: [] for f in fwds}, 'slow_up': {f: [] for f in fwds},
              'plain': {f: [] for f in fwds}}
    n0 = 0
    t0 = time.time()

    for code, ent in store.items():
        snaps = ent.get('snaps') or []
        if len(snaps) < 80:
            continue
        closes = [float(s.get('close') or 0) for s in snaps]
        opens = [float(s.get('open') or 0) or float(s.get('close') or 0) for s in snaps]
        dates = [str(s.get('date') or '')[:10] for s in snaps]

        for i in range(40, len(snaps) - 12):
            prev = closes[i - 1]
            if prev <= 0 or closes[i] <= 0 or dates[i] < a.start:
                continue
            if not LS._is_limit(snaps[i], prev, code):
                continue
            if any(LS._is_limit(snaps[j], closes[j - 1], code)
                   for j in range(i - 20, i) if closes[j - 1] > 0):
                continue
            n0 += 1
            m_now, m_5 = ma(closes, i, 20), ma(closes, i - 5, 20)
            ma_up = bool(m_now and m_5 and m_now > m_5)
            slow = ma_up and all((ma(closes, i - k, 20) or 0) >= (ma(closes, i - k - 1, 20) or 0)
                                 for k in range(0, 10))
            grp = 'slow_up' if slow else ('ma_up' if ma_up else 'plain')

            buy = opens[i + 1]
            if buy <= 0:
                continue
            for f in fwds:
                j = i + 1 + f
                if j < len(closes) and closes[j] > 0:
                    groups[grp][f].append(closes[j] / buy - 1.0)

    def agg(arr):
        if len(arr) < 30:
            return {'n': len(arr)}
        return {'n': len(arr), 'mean': round(sum(arr) / len(arr) * 100, 2),
                'win': round(sum(1 for x in arr if x > 0) / len(arr) * 100, 1),
                'median': round(statistics.median(arr) * 100, 2)}

    out = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'first_limit_events': n0,
           'fwd': fwds, 'groups': {g: {f: agg(v[f]) for f in fwds} for g, v in groups.items()}}
    print('首板事件 %d，耗时 %.0fs' % (n0, time.time() - t0))
    print('%-10s %7s %9s %8s %8s' % ('组', 'n', '均值', '胜率', '中位'))
    for g in ('slow_up', 'ma_up', 'plain'):
        r = out['groups'][g][fwds[0]]
        print('%-10s %7d %8s %8s %8s' % (g, r.get('n', 0),
                                        ('%.2f%%' % r['mean']) if 'mean' in r else '—',
                                        ('%.1f%%' % r['win']) if 'win' in r else '—',
                                        ('%.2f%%' % r['median']) if 'median' in r else '—'))
    p = os.path.join(ROOT, 'data', 'stats', 'ma_slope_limit_bt.json')
    json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('结果 ->', p)


if __name__ == '__main__':
    main()
