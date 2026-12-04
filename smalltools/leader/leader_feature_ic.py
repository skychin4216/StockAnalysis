# -*- coding: utf-8 -*-
"""龙头特征有效性检验（IC + 分层，2026-12-04）。

起因：`leader_realness_bt.py` 证明现有 LS 前 10 命中真龙头仅 11.7%（随机 10%）——
排序没有信息量。本脚本换目标函数，直接检验**哪些特征真的能预测「继续上涨 / 创新高」**。

特征（全部只用 asof 及之前数据）：
  · limit_n   近 10 日涨停次数（连板高度代理）
  · board_rk  所属板块 20 日等权涨幅的全市场分位（板块内涨幅排名）
  · pos60     距 60 日高（%）
  · ma20_sl   MA20 斜率（当前 MA20 / 5 日前 MA20 − 1，%）
  · vr        量比（5 日均量 / 20 日均量）
  · r20       近 20 日涨幅（动量基准）
  · ls        现有 LS 分（对照）

目标：
  · ret60     前向 60 日收益
  · nh60      未来 60 日内最高价 ≥ 当日收盘 × 1.10（"继续上涨/创新高"事件）

输出：
  · 每个特征的 Rank IC 均值、IC_IR（均值/标准差）、分层（五分位）平均 ret60 与 nh60 命中率

产物：data/stats/leader_feature_ic.json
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

FEATURES = ['limit_n', 'board_rk', 'pos60', 'ma20_sl', 'vr', 'r20', 'ls']


def _rank(vals):
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    r = [0.0] * len(vals)
    for pos, i in enumerate(order):
        r[i] = pos
    return r


def _spearman(x, y):
    if len(x) < 30:
        return None
    rx, ry = _rank(x), _rank(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    dx = sum((a - mx) ** 2 for a in rx) ** 0.5
    dy = sum((b - my) ** 2 for b in ry) ** 0.5
    return num / (dx * dy) if dx and dy else None


def main():
    ap = argparse.ArgumentParser(description='龙头特征 IC/分层')
    ap.add_argument('--start', default='2016-01-01')
    ap.add_argument('--step_months', type=int, default=3)
    ap.add_argument('--fwd', type=int, default=60)
    ap.add_argument('--nh', type=float, default=1.10, help='创新高判定阈值（收盘×1.10）')
    a = ap.parse_args()

    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    members = json.load(open(os.path.join(ROOT, 'data', '_board_members.json'), encoding='utf-8'))
    code2board = {}
    for b, codes in members.items():
        for c in codes:
            code2board.setdefault(c, b)

    dates = sorted({str(s.get('date'))[:10] for v in store.values() for s in (v.get('snaps') or [])})
    anchors = [d for d in dates if d >= a.start][::a.step_months * 21]
    print('锚点 %d：%s ~ %s' % (len(anchors), anchors[0], anchors[-1]))

    ics = {f: [] for f in FEATURES}
    layers = {f: [[] for _ in range(5)] for f in FEATURES}     # 五分位 ret60
    nh_layers = {f: [[] for _ in range(5)] for f in FEATURES}
    t0 = time.time()

    for asof in anchors:
        # 板块 20 日涨幅 → 分位
        board_r20 = {}
        for b, codes in members.items():
            rs = []
            for c in codes[:80]:
                sn = (store.get(c) or {}).get('snaps') or []
                i = next((k for k, s in enumerate(sn) if str(s.get('date'))[:10] == asof), None)
                if i is None or i < 20:
                    continue
                c0, c1 = float(sn[i - 20].get('close') or 0), float(sn[i].get('close') or 0)
                if c0 > 0 and c1 > 0:
                    rs.append(c1 / c0 - 1.0)
            if len(rs) >= 3:
                board_r20[b] = sum(rs) / len(rs)
        if not board_r20:
            continue
        br_sorted = sorted(board_r20.values())
        n_b = len(br_sorted)

        def pct_rank(v):
            lo = sum(1 for x in br_sorted if x < v)
            return lo / max(1, n_b - 1)

        rows = []
        for code, ent in store.items():
            sn = ent.get('snaps') or []
            i = next((k for k, s in enumerate(sn) if str(s.get('date'))[:10] == asof), None)
            if i is None or i < 60 or i + a.fwd >= len(sn):
                continue
            c = [float(s.get('close') or 0) for s in sn]
            if c[i] <= 0:
                continue
            fut = c[i + 1:i + 1 + a.fwd]
            if not fut:
                continue
            ret = c[i + a.fwd] / c[i] - 1.0
            hi = max(fut)
            nh = 1.0 if hi >= c[i] * a.nh else 0.0

            limit_n = sum(1 for j in range(max(1, i - 9), i + 1)
                          if c[j - 1] > 0 and LS._is_limit(sn[j], c[j - 1], code))
            ma_now = sum(c[i - 19:i + 1]) / 20
            ma_prev = sum(c[i - 24:i - 4]) / 20 if i >= 24 else ma_now
            ma_sl = (ma_now / ma_prev - 1.0) * 100 if ma_prev > 0 else 0.0
            v5 = sum(float(s.get('volume') or 0) for s in sn[i - 4:i + 1]) / 5
            v20 = sum(float(s.get('volume') or 0) for s in sn[i - 19:i + 1]) / 20
            vr = v5 / v20 if v20 > 0 else 1.0
            r20 = c[i] / c[i - 20] - 1.0 if c[i - 20] > 0 else 0.0
            hi60 = max(c[max(0, i - 59):i + 1])
            pos60 = (c[i] / hi60 - 1.0) * 100 if hi60 > 0 else 0.0
            br = code2board.get(code)
            board_rk = pct_rank(board_r20[br]) if (br in board_r20) else 0.5
            try:
                ls = float(LS.evaluate(sn[max(0, i - 119):i + 1], code=code,
                                       name=ent.get('name') or '').get('ls', 0))
            except Exception:  # noqa: BLE001
                ls = 0.0

            rows.append({'limit_n': limit_n, 'board_rk': board_rk, 'pos60': pos60,
                         'ma20_sl': ma_sl, 'vr': vr, 'r20': r20, 'ls': ls,
                         'ret': ret, 'nh': nh})
        if len(rows) < 100:
            continue

        for f in FEATURES:
            xs = [r[f] for r in rows]
            ys = [r['ret'] for r in rows]
            ic = _spearman(xs, ys)
            if ic is not None:
                ics[f].append(ic)
            # 五分位
            order = sorted(range(len(rows)), key=lambda i: rows[i][f])
            n = len(order)
            for q in range(5):
                seg = order[q * n // 5:(q + 1) * n // 5]
                if not seg:
                    continue
                layers[f][q].append(sum(rows[i]['ret'] for i in seg) / len(seg))
                nh_layers[f][q].append(sum(rows[i]['nh'] for i in seg) / len(seg))

    def agg(f):
        arr = ics[f]
        mean = sum(arr) / len(arr) if arr else None
        sd = statistics.pstdev(arr) if len(arr) > 1 else None
        q = [round(sum(x) / len(x) * 100, 2) if x else None for x in layers[f]]
        nh = [round(sum(x) / len(x) * 100, 1) if x else None for x in nh_layers[f]]
        return {'ic_mean': round(mean, 4) if mean is not None else None,
                'ic_ir': round(mean / sd, 2) if (mean is not None and sd) else None,
                'layers_ret60': q, 'layers_nh': nh}

    out = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'fwd': a.fwd,
           'anchors': len(anchors), 'nh_thr': a.nh,
           'features': {f: agg(f) for f in FEATURES}}
    print('\n%-9s %9s %7s   %s' % ('特征', 'IC均值', 'IC_IR', '五分位 ret60（低→高）'))
    for f in FEATURES:
        r = out['features'][f]
        print('%-9s %9s %7s   %s' % (f, r['ic_mean'], r['ic_ir'],
                                     ' '.join('%+.1f%%' % x if x is not None else '--'
                                              for x in r['layers_ret60'])))
    print('\n%-9s %7s   %s' % ('特征', '', '五分位 创新高率（低→高）'))
    for f in FEATURES:
        r = out['features'][f]
        print('%-9s %7s   %s' % (f, '', ' '.join('%.0f%%' % x if x is not None else '--'
                                                 for x in r['layers_nh'])))

    p = os.path.join(ROOT, 'data', 'stats', 'leader_feature_ic.json')
    json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('\n耗时 %.0fs -> %s' % (time.time() - t0, p))


if __name__ == '__main__':
    main()
