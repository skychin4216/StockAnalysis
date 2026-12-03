# -*- coding: utf-8 -*-
"""失败情形挖掘 + 剔除规则验证（Task B, 2026-10-01）
读 data/_morph_raw.jsonl（控盘标签 x 形态 的逐窗口前向样本），
找出前向亏损窗口的失败特征，生成剔除规则并验证剔除后准确率是否提升。
用法：python failure_mine.py
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import json, os, sys
from collections import defaultdict

ROOT = _ROOT
RAW = os.path.join(ROOT, 'data', '_morph_raw.jsonl')


def load():
    rows = []
    for line in open(RAW, encoding='utf-8'):
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def stat(rows, key):
    vals = [r[key] for r in rows]
    n = len(vals)
    if n == 0:
        return dict(n=0, win=0.0, mean=0.0)
    win = sum(1 for v in vals if v > 0) / n * 100
    return dict(n=n, win=round(win, 1), mean=round(sum(vals) / n, 2))


def med(vals):
    v = sorted(vals)
    return round(v[len(v) // 2], 2)


def main():
    rows = load()
    print('total windows', len(rows))
    b5 = stat(rows, 'f5'); b20 = stat(rows, 'f20'); b60 = stat(rows, 'f60')
    print('baseline win5=%.1f mean5=%.2f mean20=%.2f mean60=%.2f' % (b5['win'], b5['mean'], b20['mean'], b60['mean']))
    fail = [r for r in rows if r['f20'] < -2]
    print('failure(f20<-2): %d (%.1f%%)' % (len(fail), len(fail) / len(rows) * 100))
    print('--- failure feature signature (median) ---')
    for feat in ['pos60', 'volr', 'gain20', 'amp20']:
        allv = [r[feat] for r in rows]; fav = [r[feat] for r in fail]
        print('  %-7s all=%.2f  fail=%.2f' % (feat, med(allv), med(fav)))
    g = defaultdict(list)
    for r in rows:
        g[(r['label'], r['pattern'])].append(r)
    print('--- worst groups by mean20 (N>=50) ---')
    print('%-18s %-10s %6s %7s %7s' % ('label', 'morph', 'N', 'mean20', 'mean60'))
    gr = []
    for (lab, pat), v in g.items():
        if len(v) < 50:
            continue
        gr.append((lab, pat, len(v), stat(v, 'f20')['mean'], stat(v, 'f60')['mean']))
    gr.sort(key=lambda x: x[3])
    for lab, pat, n, m20, m60 in gr[:12]:
        print('%-18s %-10s %6d %7.2f %7.2f' % (lab, pat, n, m20, m60))
    rules = [
        ('pattern=hard_eat', lambda r: r['pattern'] == 'hard_eat'),
        ('pattern=dist_end', lambda r: r['pattern'] == 'dist_end'),
        ('label=机构票', lambda r: r['label'].startswith('机构票')),
        ('label=多主力博弈', lambda r: '多主力' in r['label']),
        ('amp20>=8', lambda r: r['amp20'] >= 8),
        ('volr>=2.0', lambda r: r['volr'] >= 2.0),
        ('gain20<=-10', lambda r: r['gain20'] <= -10),
        ('pos60<=-15', lambda r: r['pos60'] <= -15),
    ]
    print('--- candidate exclusion rules (exclude matching windows) ---')
    print('%-16s %6s %7s %7s %7s %8s' % ('rule', 'excl', 'remWin5', 'remMean20', 'remMean60', 'exclMean20'))
    out = []
    for name, pred in rules:
        ex = [r for r in rows if pred(r)]
        rem = [r for r in rows if not pred(r)]
        if not ex:
            continue
        remb = stat(rem, 'f20'); remw = stat(rem, 'f5'); rems = stat(rem, 'f60'); exm = stat(ex, 'f20')
        out.append((name, len(ex), remw['win'], remb['mean'], rems['mean'], exm['mean']))
    out.sort(key=lambda x: -x[4])
    for name, ne, w, m20, m60, em in out:
        print('%-16s %6d %7.1f %7.2f %7.2f %8.2f' % (name, ne, w, m20, m60, em))
    def combined(r):
        return (r['label'].startswith('机构票') or r['pattern'] == 'hard_eat'
                or r['amp20'] >= 8 or r['volr'] >= 2.0)
    ex = [r for r in rows if combined(r)]; rem = [r for r in rows if not combined(r)]
    print('--- combined (机构票 or hard_eat or amp20>=8 or volr>=2) ---')
    print('excluded=%d remaining=%d' % (len(ex), len(rem)))
    print('remaining win5=%.1f mean20=%.2f mean60=%.2f (baseline mean60=%.2f)' % (
        stat(rem, 'f5')['win'], stat(rem, 'f20')['mean'], stat(rem, 'f60')['mean'], b60['mean']))


if __name__ == '__main__':
    main()
