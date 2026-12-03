# -*- coding: utf-8 -*-
"""按节点消融的胜率/收益增幅生成打分权重（2026-11-28 用户要求）。

规则（用户口径：胜率增加越多的加分越多）：
  weight = 1 + (该节点胜率 - 基线胜率) / 基线胜率 * GAIN_K
  同时把均值增幅纳入：weight *= 1 + clamp(delta_avg / 基线avg, -0.5, +0.5) * AVG_K
  clip 到 [0.3, 2.0]，负贡献节点 weight<1（自然降权，不硬删）
输出 data/_stats/node_score_weights.json + data/node_score_weights.json（运行时可读）

用法：
  python smalltools/node/node_score_weights.py                    # 用全池回测结果
  python smalltools/node/node_score_weights.py --src node_impact  # 用抽样结果
  python -c "from _node_score_weights import node_weight; print(node_weight('lowpe'))"
"""
from __future__ import print_function
import argparse, io, json, os, sys, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STATS = os.path.join(ROOT, 'data', '_stats')
OUT = os.path.join(ROOT, 'data', 'node_score_weights.json')
GAIN_K = 2.0   # 胜率增幅放大系数（+1pp 胜率 → +约4%权重，按基线48.6%）
AVG_K = 0.5

_CACHE = {}


def node_weight(key, default=1.0):
    """运行时读权重（节点打分乘此值）。文件不存在返回 default，绝不崩。"""
    if key not in _CACHE:
        try:
            d = json.load(io.open(OUT, encoding='utf-8'))
            _CACHE[key] = float((d.get('weights') or {}).get(key, default))
        except Exception:
            _CACHE[key] = default
    return _CACHE[key]


def load_rows(src):
    p = os.path.join(STATS, src + '.json')
    d = json.load(io.open(p, encoding='utf-8'))
    return d['rows'], d.get('universe')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default='node_full_bt')
    ap.add_argument('--fwd', default='f10')
    a = ap.parse_args()
    rows, universe = load_rows(a.src)
    fwd = a.fwd
    base = rows.get('base_current_obv_amp') or rows.get('base_current') or {}
    bw = float(base.get(fwd, {}).get('win') or 0) or 48.6
    ba = float(base.get(fwd, {}).get('avg') or 0) or 0.3
    weights, detail = {}, {}
    for name, d in rows.items():
        if name.startswith('base_') or name.startswith('-'):
            continue
        w = d.get(fwd) or {}
        win, avg = float(w.get('win') or 0), float(w.get('avg') or 0)
        dwin = (win - bw) / bw
        davg = (avg - ba) / abs(ba) if ba else 0
        davg = max(-0.5, min(0.5, davg))
        weight = (1 + dwin * GAIN_K) * (1 + davg * AVG_K)
        weight = round(max(0.3, min(2.0, weight)), 3)
        key = name.lstrip('+').replace('_', '')
        weights[key] = weight
        detail[key] = {'win': win, 'avg': avg, 'dwin_pp': round(win - bw, 2),
                       'davg_pp': round(avg - ba, 3), 'weight': weight}
    doc = {'ts': time.time(), 'src': a.src, 'universe': universe, 'fwd': fwd,
           'base_win': bw, 'base_avg': ba, 'GAIN_K': GAIN_K, 'AVG_K': AVG_K,
           'weights': weights, 'detail': detail,
           'conclusion': '胜率增幅越大权重越高；负贡献节点权重<1自然降权，不硬删'}
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    json.dump(doc, io.open(os.path.join(STATS, 'node_score_weights.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print('=== 节点打分权重（基线胜率%.2f%%，均值%+.3f%%）===' % (bw, ba))
    for k, v in sorted(detail.items(), key=lambda x: -x[1]['weight']):
        print('  %-14s 胜率%+.2fpp 均值%+.3fpp → 权重%.3f %s' % (
            k, v['dwin_pp'], v['davg_pp'], v['weight'],
            '⬆加分' if v['weight'] > 1.05 else ('⬇降权' if v['weight'] < 0.95 else '→中性')))
    print('落盘', OUT)


if __name__ == '__main__':
    main()
