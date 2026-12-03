# -*- coding: utf-8 -*-
"""v2.5 AGE 分档真实回测（本仓 kline_store，2008~2026）。

目的：验证报告里唯一成立的那条——**题材超期（AGE>1）后续收益显著变差**。
口径（无未来函数）：
  1. 对每只票扫「首板事件」= 当日涨停且前 20 日无涨停 → 记为题材 START；
  2. START 之后每个交易日 t，若该票「近 10 日内有涨停且收盘站上 MA5」= 仍是龙头状态，
     计算 AGE(t)=交易日数(START,t)/LIFE_h(默认 C=60)，并统计 t→t+5 / t+10 的收盘收益；
  3. 按 AGE 四档（<0.5 / 0.5~0.8 / 0.8~1.0 / >1.0）分桶，输出 n、均值、胜率、中位。

产物：data/_stats/leader_age_bt.json
用法：python smalltools/leader/leader_age_bt.py [--period C] [--fwd 5,10]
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
from leader import leader_age as LA         # noqa: E402

BANDS = [(0.0, 0.5, '青春期<0.5'), (0.5, 0.8, '成熟期0.5-0.8'),
         (0.8, 1.0, '末期0.8-1.0'), (1.0, 99.0, '超期>1.0')]


def _ma(closes, n, i):
    if i + 1 < n:
        return None
    return sum(closes[i + 1 - n:i + 1]) / n


def main():
    ap = argparse.ArgumentParser(description="v2.5 AGE 分档回测")
    ap.add_argument("--period", default="C", help="题材类型 A/B/C/D")
    ap.add_argument("--fwd", default="5,10", help="前向交易日，逗号分隔")
    ap.add_argument("--start", default="2010-01-01")
    ap.add_argument("--min_lu", type=int, default=1, help="START 之后至少几次涨停才算龙头状态")
    a = ap.parse_args()
    fwds = [int(x) for x in a.fwd.split(',') if x.strip()]
    t0 = time.time()

    if hasattr(K, "load_store_sanitized"):
        store, _fixed = K.load_store_sanitized()
    else:
        store = K.load_store()
    buckets = {b[2]: {f: [] for f in fwds} for b in BANDS}
    n_events = 0
    n_samples = 0

    for code, ent in store.items():
        snaps = ent.get("snaps") or []
        if len(snaps) < 120:
            continue
        closes = [float(s.get("close") or 0) for s in snaps]
        dates = [str(s.get("date") or "")[:10] for s in snaps]
        start_i = None
        lu_idx = []
        for i in range(20, len(snaps)):
            prev = closes[i - 1]
            cur = closes[i]
            if prev <= 0 or cur <= 0:
                continue
            # 脏点过滤（与手册口径一致）
            if abs(cur / prev - 1.0) > 0.21:
                continue
            is_lu = LS._is_limit(snaps[i], prev, code)
            if is_lu:
                prior = any(LS._is_limit(snaps[j], closes[j - 1], code)
                            for j in range(i - 20, i) if closes[j - 1] > 0)
                if not prior:
                    start_i = i
                    n_events += 1
                lu_idx.append(i)
            if start_i is None or dates[i] < a.start:
                continue
            # 龙头状态：近 10 日有涨停 且 站上 MA5
            lu_since = [k for k in lu_idx if start_i < k <= i]
            if len(lu_since) < a.min_lu:
                continue
            if not any(i - 10 < k <= i for k in lu_idx):
                continue
            ma5 = _ma(closes, 5, i)
            if ma5 is None or cur < ma5:
                continue
            age = LA.age_of(dates[start_i], dates[i], a.period)
            band = next((b[2] for b in BANDS if b[0] <= age < b[1]), None)
            if band is None:
                continue
            for f in fwds:
                j = i + f
                if j >= len(closes) or closes[j] <= 0:
                    continue
                buckets[band][f].append(closes[j] / cur - 1.0)
            n_samples += 1

    out = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'period': a.period,
           'fwd': fwds, 'min_lu': a.min_lu, 'events': n_events, 'samples': n_samples, 'bands': {}}
    print('首板事件 %d，样本 %d，耗时 %.1fs' % (n_events, n_samples, time.time() - t0))
    print('%-14s %7s %9s %8s %8s' % ('AGE 档', 'n', '均值', '胜率', '中位'))
    for band in [b[2] for b in BANDS]:
        row = {}
        for f in fwds:
            arr = buckets[band][f]
            if len(arr) < 30:
                row[f] = {'n': len(arr), 'mean': None, 'win': None, 'median': None}
                continue
            mean = sum(arr) / len(arr) * 100
            win = sum(1 for x in arr if x > 0) / len(arr) * 100
            row[f] = {'n': len(arr), 'mean': round(mean, 2), 'win': round(win, 1),
                      'median': round(statistics.median(arr) * 100, 2)}
        out['bands'][band] = row
        main_f = fwds[0]
        r = row[main_f]
        print('%-14s %7d %8s%% %7s%% %7s%%' % (band, r['n'],
                                             r['mean'] if r['mean'] is not None else '-',
                                             r['win'] if r['win'] is not None else '-',
                                             r['median'] if r['median'] is not None else '-'))

    p = os.path.join(ROOT, 'data', '_stats', 'leader_age_bt.json')
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('结果 ->', p)


if __name__ == "__main__":
    main()
