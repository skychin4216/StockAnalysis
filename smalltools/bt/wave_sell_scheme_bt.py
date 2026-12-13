# -*- coding: utf-8 -*-
"""主战场「峰分型」卖点 A/B：chan3（已删）vs fractal5（现役 A 档）（2026-12-14）。

## 为什么要单独测这一项

删掉 chan3 时，`wave_main_battle.shapes()` 的默认从旧 A(chan3) 换成 A(fractal5)。
**选股**链（XML DAG）不含 wave 节点，所以中线/长线/基金**选股**不受影响；
但 `resonance/executor.sell_candidates()` 对**所有周期持仓**调用 `_MB.is_sell(snaps)`，
旧默认 A 就是 chan3 峰分型 → 这条卖出/减仓路径的判据被换掉了。这里量化差多少。

## 口径

  · 卖点 = 峰分型（近 2 根内出现）且 BB/OBV 峰拐下（近 2 根内），与 is_sell 同式
  · 每个卖点统计随后 5/10 日收益（**越负说明减仓越及时**），以及「10 日内下跌占比」
  · 全部用 kline_store 日线，不做复权假设，脏点（close<=0 / |日涨跌|>21%）跳过

用法：python -m smalltools.bt.wave_sell_scheme_bt [--limit 300]
产物：data/stats/wave_sell_scheme_bt.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from wave.wave_fractal_bt import chan3, fractal5            # noqa: E402
from wave.wave_system_bt import build_turn_maps             # noqa: E402
from kline.kline_store import load_store, sanitize_snaps    # noqa: E402

OUT = os.path.join(ROOT, 'data', 'stats', 'wave_sell_scheme_bt.json')


def _prep(snaps):
    h = [float(s.get('high') or 0) for s in snaps]
    l = [float(s.get('low') or 0) for s in snaps]
    c = [float(s.get('close') or 0) for s in snaps]
    return h, l, c


def sell_points(snaps, shapes_fn):
    """与 wave_main_battle.is_sell 同式：峰分型近 2 根 + 峰拐下近 2 根。"""
    if len(snaps) < 40:
        return []
    h, l, c = _prep(snaps)
    try:
        _, pk = shapes_fn(h, l)
        _, sell_t = build_turn_maps(snaps)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for i in range(30, len(snaps)):
        if not any(t in pk for t in range(max(0, i - 2), i + 1)):
            continue
        if not any(k in sell_t for k in range(max(0, i - 2), i + 1)):
            continue
        out.append(i)
    return out


def fwd(closes, i, h):
    j = i + h
    if j >= len(closes) or closes[i] <= 0:
        return None
    return (closes[j] / closes[i] - 1.0) * 100.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=300)
    args = ap.parse_args()
    store = load_store()
    codes = sorted(store.keys())[: args.limit]
    res = {'meta': {'stocks': len(codes), 'limit': args.limit}, 'schemes': {}}
    acc = {
        'chan3': {5: [], 10: []},
        'fractal5': {5: [], 10: []},
    }
    n_bar = {k: 0 for k in acc}
    for n, code in enumerate(codes):
        snaps = sanitize_snaps((store.get(code) or {}).get('snaps') or [])
        if len(snaps) < 120:
            continue
        _, _, closes = _prep(snaps)
        for name, fn in (('chan3', chan3), ('fractal5', fractal5)):
            pts = sell_points(snaps, fn)
            n_bar[name] += len(pts)
            for i in pts:
                for h in (5, 10):
                    v = fwd(closes, i, h)
                    if v is not None:
                        acc[name][h].append(v)
        if (n + 1) % 100 == 0:
            print('  进度 %d/%d' % (n + 1, len(codes)))
    for name, d in acc.items():
        row = {'signals': n_bar[name]}
        for h in (5, 10):
            v = d[h]
            if v:
                row['f%d' % h] = round(sum(v) / len(v), 2)
                row['win_down_%d' % h] = round(sum(1 for x in v if x < 0) * 100.0 / len(v), 1)
                row['n%d' % h] = len(v)
            else:
                row['f%d' % h] = None
                row['win_down_%d' % h] = None
                row['n%d' % h] = 0
        res['schemes'][name] = row
        print(name, row)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘：%s' % os.path.relpath(OUT, ROOT))


if __name__ == '__main__':
    main()
