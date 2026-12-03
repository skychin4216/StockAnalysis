# -*- coding: utf-8 -*-
"""在新基线 A2（OBV谷拐+峰拐卖+振幅≥3%）上测试走平类条件能否过滤亏本票。

按 §120 方法论：
  1. 先查与 A2 的重叠率（<30% 互斥排除）
  2. 再看均值+胜率+盈亏比是否【同时正向】
  3. 特别关注：能否减少「亏损<-3%」的票数（用户目标：找到信号亏本的票并过滤）

候选：stabilize/ma_squeeze/weave/flat_trough/rsi_lt30/wr_gt80/idiom_up + 新增
      chg20_gt（20日跌幅收敛：chg20 > -5，即跌势减缓）
      pos60_low（pos60<=-30 深跌，验证是否创业板假信号）
输出 data/_stats/loss_filter_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import io, json, os, sys, time, statistics

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
from kline import kline_store as K 
from wave.wave_system_bt import build_turn_maps
from bt.obv_plus_bt import (stabilize, ma_squeeze, flat_trough, weave,
                          rsi, wr, idiom_up)
from bt.multi_algo_bt import amp_ge3, stats

OUT = os.path.join(ROOT, 'data', '_stats', 'loss_filter_bt.json')


def chg20_gentle(s, i):
    if i < 20:
        return False
    return float(s[i]['close'])/float(s[i-20]['close'])-1 > -0.05


def pos60_deep(s, i):
    if i < 60:
        return False
    h = [float(x['high']) for x in s[max(0,i-59):i+1]]
    return float(s[i]['close'])/max(h)-1 <= -0.30


EXTRAS = {
    'stabilize': lambda s, i: stabilize(s, i),
    'ma_squeeze': lambda s, i: ma_squeeze(s, i),
    'weave': lambda s, i: weave(s, i),
    'flat_trough': lambda s, i: flat_trough(s, i),
    'rsi_lt30': lambda s, i: rsi(s, i) < 30,
    'wr_gt80': lambda s, i: wr(s, i) > 80,
    'idiom_up': lambda s, i: idiom_up(s, i),
    'chg20_gentle': chg20_gentle,
    'pos60_deep': pos60_deep,
}


def run():
    t0 = time.time()
    store = K.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(('sh000','sz399','bj899'))
             and len(e.get('snaps') or []) >= 120]
    # A2 新基线信号
    base = []
    for c in codes:
        s = [x for x in (store[c].get('snaps') or []) if float(x.get('close') or 0)>0]
        if len(s) < 120:
            continue
        buy, sell = build_turn_maps(s)
        for i in sorted(buy):
            if i < 60 or i >= len(s)-5 or not amp_ge3(s, i):
                continue
            ex = [k for k in sell if i < k <= min(i+20, len(s)-1)]
            k = ex[0] if ex else i+10
            if k >= len(s):
                continue
            r = (float(s[k]['close'])/float(s[i]['close'])-1)*100 - 0.2
            if abs(r) > 50:
                continue
            base.append((c, s, i, r))
    bst = stats([x[3] for x in base])
    bloss = [x for x in base if x[3] < -3]
    print('A2新基线 n=%d avg=%+.3f win=%.2f pl=%.2f | 亏本(<-3%%) %d 笔 (%.1f%%)' % (
        bst['n'], bst['avg'], bst['win'], bst['pl'], len(bloss), 100*len(bloss)/len(base)))

    results = {}
    for name, fn in EXTRAS.items():
        hit = []
        for c, s, i, r in base:
            try:
                if fn(s, i):
                    hit.append((c, s, i, r))
            except Exception:
                pass
        if not hit:
            results[name] = {'n': 0, 'verdict': '无命中'}
            print('%-14s 无命中' % name); continue
        st = stats([x[3] for x in hit])
        overlap = 100*len(hit)/len(base)
        loss_n = sum(1 for x in hit if x[3] < -3)
        loss_rate = 100*loss_n/len(hit)
        # 双正向 = 均值、胜率、盈亏比都 > 基线，且亏本率下降
        positive = (st['avg'] > bst['avg'] and st['win'] > bst['win']
                    and st['pl'] > bst['pl'] and loss_rate < 100*len(bloss)/len(base))
        verdict = ('互斥排除' if overlap < 30 else
                   ('正向补充-加入' if positive else '非正向-排除'))
        results[name] = {'overlap_pct': round(overlap,1), 'n': st['n'],
                         'avg': st['avg'], 'win': st['win'], 'pl': st['pl'],
                         'loss_rate': round(loss_rate, 2), 'verdict': verdict}
        print('%-14s 重叠%.1f%% n=%-6d avg=%+.3f win=%.2f pl=%.2f 亏本率%.1f%% → %s' % (
            name, overlap, st['n'], st['avg'], st['win'], st['pl'], loss_rate, verdict))
        sys.stdout.flush()
    doc = {'ts': time.time(), 'name': 'loss_filter_bt', 'universe': len(codes),
           'base': bst, 'base_loss_n': len(bloss),
           'elapsed': round(time.time()-t0,1), 'rows': results,
           'conclusion': 'A2新基线+走平类过滤：重叠<30%互斥排除；均值/胜率/盈亏比/亏本率四维同时改善才加入'}
    json.dump(doc, io.open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT, '耗时', doc['elapsed'], 's')


if __name__ == '__main__':
    run()
