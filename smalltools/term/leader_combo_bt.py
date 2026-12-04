# -*- coding: utf-8 -*-
"""「板块强势 × v2.5 AGE」联合打分回测（2026-12-04）。

问题：板块层（强势龙头）与题材寿命层（AGE）叠加，到底有没有增量？

口径（无未来函数）：
  · 样本：每半年一个锚点（2016~2026），锚点日全池扫「近 10 日内有涨停且站上 MA5」的龙头态个股
  · 板块强度：用 `data/_board_members.json`（板块→成分）算该板块 20 日等权涨幅，
    锚点日全板块横截面取中位数：高于中位 = 强势(ST)，否则弱势(WK)
  · AGE：`leader/leader_age.py`（LIFE_h 默认 C=60）
  · 前向：fwd60 收盘收益
输出：板块(强/弱) × AGE 四档 的 8 格表。

产物：data/stats/leader_combo_bt.json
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
from leader import leader_age as LA      # noqa: E402

BANDS = [(0.0, 0.5, 'A<0.5'), (0.5, 0.8, 'B0.5-0.8'), (0.8, 1.0, 'C0.8-1.0'), (1.0, 99, 'D>1.0')]


def _ret(closes, i, n):
    if i - n < 0 or closes[i - n] <= 0:
        return None
    return closes[i] / closes[i - n] - 1.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='2016-01-01')
    ap.add_argument('--step_months', type=int, default=6)
    ap.add_argument('--fwd', type=int, default=60)
    a = ap.parse_args()

    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    members = json.load(open(os.path.join(ROOT, 'data', '_board_members.json'), encoding='utf-8'))
    # 日期索引
    all_dates = sorted({str(s.get('date'))[:10] for v in store.values()
                        for s in (v.get('snaps') or [])})
    anchors = [d for d in all_dates if d >= a.start][::a.step_months * 21]
    print('锚点 %d 个：%s ~ %s' % (len(anchors), anchors[0], anchors[-1]))

    cells = {(st, b): [] for st in ('ST', 'WK') for _, _, b in BANDS}
    t0 = time.time()
    for asof in anchors:
        # ① 板块 20 日涨幅 → 中位数
        board_ret = {}
        for board, codes in members.items():
            rs = []
            for c in codes[:80]:
                e = store.get(c) or {}
                sn = e.get('snaps') or []
                idx = next((i for i, s in enumerate(sn) if str(s.get('date'))[:10] == asof), None)
                if idx is None:
                    continue
                cs = [float(s.get('close') or 0) for s in sn]
                r = _ret(cs, idx, 20)
                if r is not None:
                    rs.append(r)
            if len(rs) >= 3:
                board_ret[board] = sum(rs) / len(rs)
        if not board_ret:
            continue
        med = statistics.median(board_ret.values())

        # ② 个股：龙头态 + AGE
        for code, ent in store.items():
            sn = ent.get('snaps') or []
            idx = next((i for i, s in enumerate(sn) if str(s.get('date'))[:10] == asof), None)
            if idx is None or idx < 40 or idx + a.fwd >= len(sn):
                continue
            cs = [float(s.get('close') or 0) for s in sn]
            if cs[idx] <= 0:
                continue
            lu = [j for j in range(max(20, idx - 10), idx + 1)
                  if cs[j - 1] > 0 and LS._is_limit(sn[j], cs[j - 1], code)]
            if not lu:
                continue
            if idx < 5 or cs[idx] < sum(cs[idx - 4:idx + 1]) / 5:
                continue
            start_i = None
            for j in range(20, idx + 1):
                if cs[j - 1] > 0 and LS._is_limit(sn[j], cs[j - 1], code) and not any(
                        cs[k - 1] > 0 and LS._is_limit(sn[k], cs[k - 1], code) for k in range(max(20, j - 20), j)):
                    start_i = j
            if start_i is None:
                continue
            age = LA.age_of(str(sn[start_i].get('date'))[:10], asof, 'C')
            band = next((b for lo, hi, b in BANDS if lo <= age < hi), None)
            if band is None:
                continue
            # 该票属哪个板块（取第一个包含它的）
            board = next((b for b, codes in members.items() if code in codes), None)
            if board is None or board not in board_ret:
                continue
            st = 'ST' if board_ret[board] >= med else 'WK'
            r = cs[idx + a.fwd] / cs[idx] - 1.0
            cells[(st, band)].append(r)

    def agg(arr):
        if len(arr) < 20:
            return {'n': len(arr)}
        return {'n': len(arr), 'mean': round(sum(arr) / len(arr) * 100, 2),
                'win': round(sum(1 for x in arr if x > 0) / len(arr) * 100, 1)}

    out = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'fwd': a.fwd,
           'anchors': len(anchors), 'cells': {}}
    print('\n板块 × AGE（fwd%d，样本需 ≥20 才给数值）' % a.fwd)
    print('%-4s %-10s %8s %9s %8s' % ('板块', 'AGE', 'n', '均值', '胜率'))
    for st in ('ST', 'WK'):
        for _, _, b in BANDS:
            r = agg(cells[(st, b)])
            out['cells']['%s|%s' % (st, b)] = r
            print('%-4s %-10s %8d %9s %8s' % (
                st, b, r.get('n', 0),
                ('%.2f%%' % r['mean']) if 'mean' in r else '—',
                ('%.1f%%' % r['win']) if 'win' in r else '—'))

    p = os.path.join(ROOT, 'data', 'stats', 'leader_combo_bt.json')
    json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('耗时 %.0fs -> %s' % (time.time() - t0, p))


if __name__ == '__main__':
    main()
