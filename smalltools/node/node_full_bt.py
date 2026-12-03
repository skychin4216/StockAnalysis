# -*- coding: utf-8 -*-
"""全池节点消融回测（2026-11-28 用户要求）：839只 × 2008起 × 逐node增删。

与 _node_impact_bt（8板块×5票抽样）不同，本脚本用**全池**：
  - 宇宙 = kline_store 全部有效票（~839）
  - 时间 = 2008-01-02 起（kline_store 全历史）
  - 采样 = 每 STEP 个交易日取一个锚点（默认10，避免 839×4594×N 组合爆炸）
  - 前向 = fwd5/fwd10/fwd20，成本0.2%
  - 变体 = 基线 + 每增删一个 node（RSI/WR/振幅/MA/季节/估值/口诀/祖训）

输出 data/_stats/node_full_bt.json。
"""
from __future__ import print_function
import io, json, os, sys, statistics, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from kline import kline_store as K 
from node_impact_bt import (BASE, rsi, wr, season_hit, low_pe_proxy,
                             defensive_hit, idiom_bull, ancestral_hit)
from node.node_ablation_bt import fwd_ret, wbo_buy, obv_ok, amp_ok

OUT = os.path.join(ROOT, 'data', '_stats', 'node_full_bt.json')
STEP = 10
COST = 0.2


def variants():
    return {
        'base_none': lambda s, i: wbo_buy(s, i),
        'base_current_obv_amp': BASE,
        '+rsi_lt30': lambda s, i: BASE(s, i) and rsi(s, i) < 30,
        '+rsi_gt70': lambda s, i: BASE(s, i) and rsi(s, i) > 70,
        '+wr_gt80': lambda s, i: BASE(s, i) and wr(s, i) > 80,
        '+ma_bull': lambda s, i: BASE(s, i) and (
            sum(float(x['close']) for x in s[i-4:i+1])/5 >
            sum(float(x['close']) for x in s[i-9:i+1])/10 >
            sum(float(x['close']) for x in s[i-19:i+1])/20 if i >= 20 else False),
        '+season': lambda s, i: BASE(s, i) and season_hit(s, i),
        '+low_pe': lambda s, i: BASE(s, i) and low_pe_proxy(s, i),
        '+idiom': lambda s, i: BASE(s, i) and idiom_bull(s, i),
        '+ancestral': lambda s, i: BASE(s, i) and ancestral_hit(s, i),
        '-obv': lambda s, i: wbo_buy(s, i) and amp_ok(s, i),
        '-amp': lambda s, i: wbo_buy(s, i) and obv_ok(s, i),
    }


def run():
    t0 = time.time()
    store = K.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(('sh000', 'sz399', 'bj899'))
             and len(e.get('snaps') or []) >= 120]
    print('宇宙', len(codes), '只 | step', STEP, '| fwd', (5, 10, 20))
    # 预加载 snaps（避免重复过滤）
    bars = {}
    for c in codes:
        s = [x for x in (store[c].get('snaps') or []) if float(x.get('close') or 0) > 0]
        if len(s) >= 120:
            bars[c] = s
    print('有效', len(bars), '只，加载耗时 %.1fs' % (time.time()-t0))

    VS = variants()
    results = {}
    for name, fn in VS.items():
        by_fwd = {}
        for fwd in (5, 10, 20):
            rets = []
            for c, s in bars.items():
                for i in range(60, len(s)-fwd, STEP):
                    if not fn(s, i):
                        continue
                    r = fwd_ret(s, i, fwd)
                    if r is not None and abs(r) < 50:
                        rets.append(r)
            if rets:
                wins = [x for x in rets if x > 0]
                losses = [x for x in rets if x <= 0]
                pl = abs((sum(wins)/len(wins))/(sum(losses)/len(losses))) if wins and losses else 0
                by_fwd['f%d' % fwd] = {'n': len(rets), 'avg': round(sum(rets)/len(rets), 3),
                                       'win': round(100*len(wins)/len(rets), 2), 'pl': round(pl, 2)}
        results[name] = by_fwd
        b = by_fwd.get('f10', {})
        print('%-24s f10 n=%-8d avg=%+.3f win=%.2f pl=%.2f' % (
            name, b.get('n', 0), b.get('avg', 0), b.get('win', 0), b.get('pl', 0)))
        sys.stdout.flush()
    doc = {'ts': time.time(), 'name': 'node_full_bt', 'universe': len(bars),
           'since': '2008-01-01', 'step': STEP, 'cost': COST,
           'elapsed': round(time.time()-t0, 1), 'rows': results}
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT, '耗时', doc['elapsed'], 's')


if __name__ == '__main__':
    run()
