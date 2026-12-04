# -*- coding: utf-8 -*-
"""涨停后「良性震荡」埋伏 A/B（2026-12-04）。

问题：首板（第一次涨停）之后，是直接追、还是等它震一震再低吸？
定义「良性震荡」（无未来函数，全部用 T 日及之前数据）：
  · 首板日 T0；观察 T0+1 ~ T0+3 三天
  · 不破位：三日最低价 ≥ T0 收盘 × 0.96（不吞掉涨停实体）
  · 缩量  ：三日平均成交量 ≤ T0 成交量 × 0.7（分歧不出货）
  · 不失位：T0+3 收盘 ≥ MA5(T0+3)
满足 → T0+4 开盘买入；对照组 = 所有首板 T0+1 开盘直接买。

统计 T+5 / T+10 收益（相对买入价，卖出取收盘），按组输出 n / 均值 / 胜率 / 中位。
产物：data/stats/benign_shakeout_bt.json
用法：python smalltools/first_limit/benign_shakeout_bt.py [--fwd 5,10]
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

from kline import kline_store as K          # noqa: E402
from leader import leader_score as LS       # noqa: E402


def _ma(vals, i, n):
    if i + 1 < n:
        return None
    return sum(vals[i + 1 - n:i + 1]) / n


def main():
    ap = argparse.ArgumentParser(description='涨停后良性震荡 A/B')
    ap.add_argument('--fwd', default='5,10')
    ap.add_argument('--start', default='2010-01-01')
    a = ap.parse_args()
    fwds = [int(x) for x in a.fwd.split(',') if x.strip()]

    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    groups = {'benign': {f: [] for f in fwds}, 'all_first': {f: [] for f in fwds},
              'bad': {f: [] for f in fwds}}
    n_first = 0
    t0 = time.time()

    for code, ent in store.items():
        snaps = ent.get('snaps') or []
        if len(snaps) < 60:
            continue
        closes = [float(s.get('close') or 0) for s in snaps]
        vols = [float(s.get('volume') or 0) for s in snaps]
        lows = [float(s.get('low') or 0) or float(s.get('close') or 0) for s in snaps]
        opens = [float(s.get('open') or 0) or float(s.get('close') or 0) for s in snaps]
        dates = [str(s.get('date') or '')[:10] for s in snaps]

        for i in range(21, len(snaps) - 20):
            prev = closes[i - 1]
            if prev <= 0 or closes[i] <= 0 or dates[i] < a.start:
                continue
            if not LS._is_limit(snaps[i], prev, code):
                continue
            prior = any(LS._is_limit(snaps[j], closes[j - 1], code)
                        for j in range(i - 20, i) if closes[j - 1] > 0)
            if prior:
                continue
            n_first += 1
            # 对照组：T0+1 开盘直接买
            buy1 = opens[i + 1]
            for f in fwds:
                j = i + 1 + f
                if j < len(closes) and buy1 > 0 and closes[j] > 0:
                    groups['all_first'][f].append(closes[j] / buy1 - 1.0)

            # 良性震荡组：观察 3 天
            if i + 4 >= len(snaps):
                continue
            win_low = min(lows[i + 1:i + 4])
            win_vol = sum(vols[i + 1:i + 4]) / 3.0
            ma5 = _ma(closes, i + 3, 5)
            ok = (win_low >= closes[i] * 0.96 and vols[i] > 0
                  and win_vol <= vols[i] * 0.7 and ma5 and closes[i + 3] >= ma5)
            group = 'benign' if ok else 'bad'
            buy4 = opens[i + 4]
            for f in fwds:
                j = i + 4 + f
                if j < len(closes) and buy4 > 0 and closes[j] > 0:
                    groups[group][f].append(closes[j] / buy4 - 1.0)

    def agg(arr):
        if len(arr) < 20:
            return {'n': len(arr)}
        return {'n': len(arr), 'mean': round(sum(arr) / len(arr) * 100, 2),
                'win': round(sum(1 for x in arr if x > 0) / len(arr) * 100, 1),
                'median': round(statistics.median(arr) * 100, 2)}

    out = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'first_limit_events': n_first,
           'fwd': fwds, 'groups': {}}
    print('首板事件 %d，耗时 %.0fs' % (n_first, time.time() - t0))
    print('%-10s %8s %9s %8s %8s' % ('组', 'n', '均值', '胜率', '中位'))
    for g in ('all_first', 'benign', 'bad'):
        row = {f: agg(groups[g][f]) for f in fwds}
        out['groups'][g] = row
        r = row[fwds[0]]
        print('%-10s %8d %8s %8s %8s' % (
            g, r.get('n', 0),
            ('%.2f%%' % r['mean']) if 'mean' in r else '—',
            ('%.1f%%' % r['win']) if 'win' in r else '—',
            ('%.2f%%' % r['median']) if 'median' in r else '—'))

    p = os.path.join(ROOT, 'data', 'stats', 'benign_shakeout_bt.json')
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('结果 ->', p)


if __name__ == '__main__':
    main()
