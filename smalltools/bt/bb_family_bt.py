# -*- coding: utf-8 -*-
"""BB家族三信号统计验证（2026-11-21）——依据《BB指标全解手册》。

验证：
A) %B 布林极限：超买(>1)/强势(0.8-1)/中轨穿越(0.5)/弱势(0-0.2)/超卖(<0) 前向收益
B) BBW 带宽：Squeeze(挤压<10%分位)/Bulge(膨胀)/Breakout(挤压后上穿MA20) 前向收益+变盘有效性
C) BBIBOLL：站上/跌破BBI、收敛后发散+站上BBI(变盘启动) 前向收益
D) BB背离：顶背离/底背离 前向收益

输出：data/_stats/bb_family_bt.json
"""
from __future__ import print_function
import argparse, json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from kline import kline_store as K 
import bb_family as BF

OUT = os.path.join(ROOT, 'data', '_stats', 'bb_family_bt.json')


def stat(r):
    if not r:
        return {'n': 0}
    s = sorted(r)
    w = [x for x in s if x > 0]
    l = [x for x in s if x < 0]
    lo, hi = s[int(len(s)*0.05)], s[min(len(s)-1, int(len(s)*0.95))]
    cl = [max(lo, min(hi, x)) for x in s]
    return {'n': len(s), 'win': round(len(w)*100.0/len(s), 1),
            'avg': round(statistics.mean(s), 3), 'median': round(statistics.median(s), 3),
            'avg_clip': round(statistics.mean(cl), 3),
            'pl': round(statistics.mean(w)/abs(statistics.mean(l)), 2) if w and l else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--max-codes', type=int, default=400)
    a = ap.parse_args()
    store = K.load_store()
    codes = [c for c in store if len(store[c].get('snaps') or []) >= 120][:a.max_codes]
    groups = {k: {h: [] for h in (5, 10, 20)} for k in [
        '%B超买>1', '%B强势0.8-1', '%B中轨穿越上', '%B中轨穿越下',
        '%B弱势0-0.2', '%B超卖<0',
        'BBW挤压Squeeze', 'BBW膨胀Bulge', 'BBW突破确认',
        '站上BBI', '跌破BBI', 'BBIBOLL变盘启动(收敛发散+站BBI)', 'BBIBOLL向下变盘',
        'BB顶背离', 'BB底背离']}
    print('全池', len(codes), '只 2022起...')
    for ci, code in enumerate(codes):
        full = [s for s in (store[code].get('snaps') or []) if s.get('close')]
        if len(full) < 120:
            continue
        c = [s['close'] for s in full]
        pb = BF.percent_b(full)
        bbf = BF.bbiboll(full)
        div_series = BF.divergence_series(full)
        # BBW逐日状态(滑窗250太重，用简化：当前分位)
        w = BF.bbw(full)
        valid = [x for x in w if x is not None]
        if len(valid) < 30:
            continue

        def ret(i, h):
            j = min(i+h, len(full)-1)
            return (c[j]/c[i]-1)*100 if c[i] > 0 else 0

        for i in range(60, len(full)-21):
            if full[i]['date'] < '2022-01-01':
                continue
            if pb[i] is None or bbf['bbi'][i] is None:
                continue
            flags = []
            # %B
            if pb[i] > 1:
                flags.append('%B超买>1')
            elif pb[i] >= 0.8:
                flags.append('%B强势0.8-1')
            elif pb[i] <= 0.0:
                flags.append('%B超卖<0')
            elif pb[i] <= 0.2:
                flags.append('%B弱势0-0.2')
            if (i > 0 and pb[i-1] is not None and pb[i-1] <= 0.5 < pb[i]):
                flags.append('%B中轨穿越上')
            if (i > 0 and pb[i-1] is not None and pb[i-1] >= 0.5 > pb[i]):
                flags.append('%B中轨穿越下')
            # BBI
            above = c[i] > bbf['bbi'][i]
            flags.append('站上BBI' if above else '跌破BBI')
            # BBW squeeze/bulge(用250日分位)
            if w[i] is not None and i >= 30:
                recent = [x for x in w[max(0,i-250):i+1] if x is not None]
                rk = sum(1 for x in recent if x <= w[i]) / len(recent)
                if rk <= 0.10:
                    flags.append('BBW挤压Squeeze')
                ma20w = sum(x for x in w[i-19:i+1] if x is not None) / min(20, len([x for x in w[i-19:i+1] if x is not None]))
                if w[i] > ma20w * 1.3 and w[i-1] is not None and w[i] > w[i-1]:
                    flags.append('BBW膨胀Bulge')
                if rk <= 0.10 and w[i] > ma20w:
                    flags.append('BBW突破确认')
            # BBIBOLL变盘
            if i > 0 and bbf['upper'][i] is not None and bbf['upper'][i-1] is not None:
                w_now = bbf['width'][i]; w_prev = bbf['width'][i-1]
                if w_now > w_prev and w_prev < statistics.mean([x for x in bbf['width'][max(0,i-20):i] if x is not None] or [w_prev]):
                    if above:
                        flags.append('BBIBOLL变盘启动(收敛发散+站BBI)')
                    else:
                        flags.append('BBIBOLL向下变盘')
            # 背离（逐日）
            if i < len(div_series):
                if div_series[i]['top']:
                    flags.append('BB顶背离')
                if div_series[i]['bottom']:
                    flags.append('BB底背离')
            for f in flags:
                for h in (5, 10, 20):
                    groups[f][h].append(ret(i, h))
        if (ci+1) % 100 == 0:
            print(' ', ci+1, '/', len(codes))
    out = {k: {str(h): stat(v) for h, v in d.items()} for k, d in groups.items()}
    doc = {'note': 'BB家族三信号统计(%%B/BBW/BBIBOLL/背离) 2022起全池%d只; 依据BB指标全解手册' % len(codes),
           'groups': out}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print('\n=== BB家族三信号（5/10/20日 均收益% 胜率%）===')
    for k, g in out.items():
        print('%-30s n=%-6d 5d %+6.2f/%4.1f 10d %+6.2f 20d %+6.2f' % (
            k, g['5'].get('n', 0), g['5'].get('avg', 0), g['5'].get('win', 0),
            g['10'].get('avg', 0), g['20'].get('avg', 0)))
    print('落盘', OUT)


if __name__ == '__main__':
    main()
