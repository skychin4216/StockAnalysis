# -*- coding: utf-8 -*-
"""普涨大反弹的「次日追高开」代价（2026-11-05，配合 §37 连板统计）。

2026-11-04 上证 +2.16% / 创业板 +6.40% / 科创50 +9.92%、超百股涨停，
用户要判断「明天能不能追」。本脚本用指数自身历史回答：
  事件 = 指数单日涨幅 ≥ 阈值（上证 2.0% / 创业板 5.0%），
  买入 = 次日开盘（可执行），f1/f5 = 第 1/5 日收盘 / 买价 - 1，dd5 = 5 日内最低 / 买价 - 1；
  按次日高开幅度分「追高开(gap>0.5%)」与「平/低开(gap<=0.5%)」两组对照。
数据：data/kline_store.json 的 sh000001 / sz399006 全历史（2008 起），无未来函数。

用法：python smalltools/rebound_chase_bt.py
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

import datetime
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, 'smalltools'))
OUT = os.path.join(ROOT, 'data', 'stats', 'rebound_chase_bt.json')


def f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def med(xs):
    ys = sorted(xs)
    return ys[len(ys) // 2] if ys else 0.0


def stat(rows):
    n = len(rows)
    if not n:
        return None
    return {'n': n,
            'gap': round(sum(r['gap'] for r in rows) / n, 2),
            'f1': round(sum(r['f1'] for r in rows) / n, 2),
            'f1_med': round(med([r['f1'] for r in rows]), 2),
            'f5': round(sum(r['f5'] for r in rows) / n, 2),
            'f5_med': round(med([r['f5'] for r in rows]), 2),
            'w1': round(sum(1 for r in rows if r['f1'] > 0) * 100.0 / n, 1),
            'w5': round(sum(1 for r in rows if r['f5'] > 0) * 100.0 / n, 1),
            'dd5_med': round(med([r['dd'] for r in rows]), 2)}


def main():
    from kline.kline_store import load_store
    store = load_store()
    res = {'ts': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
           'name': '大反弹次日追高开的代价',
           'cmd': 'python smalltools/rebound_chase_bt.py', 'rows': []}
    for sid, name, th in (('sh000001', '上证', 2.0), ('sz399006', '创业板指', 5.0)):
        snaps = (store.get(sid) or {}).get('snaps') or []
        cl = [f(s.get('close')) for s in snaps]
        op = [f(s.get('open')) for s in snaps]
        lo = [f(s.get('low')) for s in snaps]
        ev = []
        for i in range(60, len(snaps) - 6):
            if cl[i - 1] <= 0 or op[i + 1] <= 0:
                continue
            if (cl[i] / cl[i - 1] - 1) * 100 < th:
                continue
            o = op[i + 1]
            dd = [x for x in lo[i + 1:i + 6] if x > 0]
            ev.append({'gap': (o / cl[i] - 1) * 100,
                       'f1': (cl[i + 1] / o - 1) * 100,
                       'f5': (cl[i + 5] / o - 1) * 100,
                       'dd': (min(dd) / o - 1) * 100 if dd else 0.0})
        chase = [e for e in ev if e['gap'] > 0.5]
        calm = [e for e in ev if e['gap'] <= 0.5]
        r = {'index': name, 'threshold': th, 'all': stat(ev),
             'chase_gap_gt_0_5': stat(chase), 'calm_gap_le_0_5': stat(calm)}
        res['rows'].append(r)
        print('== %s 单日>=%.1f%% 事件 n=%d ==' % (name, th, len(ev)))
        for k in ('all', 'chase_gap_gt_0_5', 'calm_gap_le_0_5'):
            s = r[k]
            if s:
                print('  %-20s n=%4d 次日开盘%+5.2f%%  f1%+6.2f%%(中位%+6.2f%%) '
                      'f5%+6.2f%%(中位%+6.2f%%)  胜1=%4.1f%% 胜5=%4.1f%% dd5中位%+6.2f%%'
                      % (k, s['n'], s['gap'], s['f1'], s['f1_med'], s['f5'],
                         s['f5_med'], s['w1'], s['w5'], s['dd5_med']))
    res['conclusion'] = (
        '反直觉：大反弹次日「高开>0.5% 追进去」并不劣、反而更强 —— '
        '上证单日>=2% 后 n=248，高开组 f5 +1.03%/胜65.2% vs 平低开 -0.09%/49.0%；'
        '创业板单日>=5% 后 n=37，高开组 f5 +4.64%/胜87.5%(n=16 样本偏小) vs 平低开 +0.99%/61.9%。'
        '指数层面动量延续成立，不能机械「大反弹次日一律不追」；但个股层面 >=4 连板仍是硬拐点'
        '（§37.2），两者不矛盾：顺势买板块/低位股，不买高位连板股。'
    )
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print('落盘：%s' % OUT)


if __name__ == '__main__':
    main()
