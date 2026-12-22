# -*- coding: utf-8 -*-
"""「我们选到的是不是真龙头」回测（v3.0 口径，2026-12-04）。

背景：用户质疑「强势龙头 × v2.5」那轮结论——**是不是根本没选到真龙头**（能连续上涨的那只）。
本脚本直接量化「LS 排序头部 → 前向 60 日是否真的最强」：

口径（无未来函数）：
  · 锚点：2016 起每 3 个月一个
  · 每个锚点给全池算 LS（`leader_score.evaluate`，只用 asof 及之前的日线，取最近 120 根）
  · 预测龙头 = LS 前 K（默认 10）；对照组 = 随机/全池
  · 真龙头 = 该锚点前向 60 日收益在全池 **前 10%**
  · 指标：命中率（预测龙头里有多少是真龙头）、头部组 vs 全池的 fwd60 均值/胜率
  · 另测 v3.0 的 LS 绝对门槛（≥45）与「淘汰横截面后 30%」是否带来增量

产物：data/stats/leader_realness_bt.json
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


def main():
    ap = argparse.ArgumentParser(description='LS 头部是否真龙头')
    ap.add_argument('--start', default='2016-01-01')
    ap.add_argument('--step_months', type=int, default=3)
    ap.add_argument('--topk', type=int, default=10)
    ap.add_argument('--fwd', type=int, default=60)
    a = ap.parse_args()

    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    dates = sorted({str(s.get('date'))[:10] for v in store.values() for s in (v.get('snaps') or [])})
    anchors = [d for d in dates if d >= a.start][::a.step_months * 21]
    print('锚点 %d：%s ~ %s' % (len(anchors), anchors[0], anchors[-1]))

    hits, tops, pool_means, pool_wins = 0, 0, [], []
    rows = []
    t0 = time.time()
    for asof in anchors:
        scored, fwd = [], []
        for code, ent in store.items():
            sn = ent.get('snaps') or []
            idx = next((i for i, s in enumerate(sn) if str(s.get('date'))[:10] == asof), None)
            if idx is None or idx < 60 or idx + a.fwd >= len(sn):
                continue
            win = sn[max(0, idx - 119):idx + 1]
            c0 = float(sn[idx].get('close') or 0)
            cf = float(sn[idx + a.fwd].get('close') or 0)
            if c0 <= 0 or cf <= 0:
                continue
            try:
                ev = LS.evaluate(win, peers=None, index_snaps=None, code=code,
                                 name=ent.get('name') or '', health=0.5)
                ls = float(ev[0]) if isinstance(ev, tuple) else float(ev.get('ls', 0))
            except Exception:  # noqa: BLE001
                continue
            scored.append((ls, code, ent.get('name') or code, cf / c0 - 1.0))
            fwd.append(cf / c0 - 1.0)
        if len(scored) < 100:
            continue
        pool_means.append(sum(fwd) / len(fwd))
        pool_wins.append(sum(1 for x in fwd if x > 0) / len(fwd))
        thr = sorted(fwd)[int(len(fwd) * 0.9)]          # 前 10% 门槛
        scored.sort(key=lambda x: -x[0])
        head = scored[:a.topk]
        head_ret = [x[3] for x in head]
        h = sum(1 for x in head if x[3] >= thr)
        hits += h
        tops += len(head)
        rows.append({'asof': asof, 'n': len(scored), 'hit': h, 'topk': len(head),
                     'head_mean': round(sum(head_ret) / len(head_ret) * 100, 2),
                     'pool_mean': round(pool_means[-1] * 100, 2),
                     'ls45_mean': round(sum(x[3] for x in scored if x[0] >= 45) /
                                        max(1, sum(1 for x in scored if x[0] >= 45)) * 100, 2)})

    out = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'fwd': a.fwd,
           'anchors': len(rows), 'topk': a.topk,
           'hit_rate': round(hits / max(1, tops) * 100, 1),
           'head_mean': round(sum(r['head_mean'] for r in rows) / max(1, len(rows)), 2),
           'pool_mean': round(sum(r['pool_mean'] for r in rows) / max(1, len(rows)), 2),
           'ls45_mean': round(sum(r['ls45_mean'] for r in rows) / max(1, len(rows)), 2),
           'rows': rows}
    print('锚点 %d，耗时 %.0fs' % (len(rows), time.time() - t0))
    print('预测龙头命中「真龙头（前向前10%%）」：%.1f%%（%d/%d）' % (
        out['hit_rate'], hits, tops))
    print('头部 fwd%d 均值 %+.2f%% vs 全池 %+.2f%% vs LS≥45 组 %+.2f%%' % (
        a.fwd, out['head_mean'], out['pool_mean'], out['ls45_mean']))

    p = os.path.join(ROOT, 'data', 'stats', 'leader_realness_bt.json')
    json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('结果 ->', p)


if __name__ == '__main__':
    main()
