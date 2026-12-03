# -*- coding: utf-8 -*-
"""龙头中军 + OBV 选股优化回测（2026-11-28 用户口径）。

用户纠正：短线不该持有40天（那是选股差靠时间掩盖），
正确方向 = 提升选股质量：龙头中军 + OBV，持有期保持短线 5~10 日。

「龙头/中军」可量化代理（无未来函数，只用 asof 当日及之前）：
  - 中军：成交额前列 + 市值大（用 amount 代理）+ 均线多头(MA5>MA10>MA20)
  - 龙头：板块内动量 top（近5日涨幅）+ 放量突破 + 连板基因（近20日涨停）
  - OBV：近5日不拐头向下
  - 振幅：>=3%（消融回测证明最优单因子）

8板块×5典型票，fwd5/fwd10，成本0.2%，逐组合消融。
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import io, json, os, sys, statistics, time

# 2026-12-02：搬到 leader/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = TOOLS
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
ROOT = _ROOT

from kline import kline_store as K 
from node.node_ablation_bt import SECTORS, wbo_buy, obv_ok, amp_ok, fwd_ret

OUT = os.path.join(ROOT, 'data', '_stats', 'leader_obv_bt.json')
COST = 0.2


def ma_bull(snaps, i):
    if i < 20:
        return False
    c = [float(s['close']) for s in snaps[:i+1]]
    ma5, ma10, ma20 = sum(c[-5:])/5, sum(c[-10:])/10, sum(c[-20:])/20
    return ma5 > ma10 > ma20


def amount_top(snaps, i, ratio=1.2):
    """放量：当日成交额(用vol*close代理)>近20日中位*ratio。"""
    if i < 20:
        return False
    v = [float(s['volume'])*float(s['close']) for s in snaps[max(0,i-19):i+1]]
    return v[-1] > statistics.median(v[:-1]) * ratio if len(v) > 2 else False


def mom_top(snaps, i, thr=3.0):
    """龙头动量：近5日涨幅>=thr。"""
    if i < 6:
        return False
    return (float(snaps[i]['close'])/float(snaps[i-5]['close'])-1)*100 >= thr


def limit_gene(snaps, i):
    """连板基因：近20日出现≥1次涨停(主板9.8%/创业19.8%)。"""
    if i < 20:
        return False
    for k in range(i-19, i):
        chg = (float(snaps[k]['close'])/float(snaps[k-1]['close'])-1)*100
        if chg >= 9.5:
            return True
    return False


VARIANTS = {
    'wbo_base': lambda s, i: wbo_buy(s, i),
    'wbo_obv_amp': lambda s, i: wbo_buy(s, i) and obv_ok(s, i) and amp_ok(s, i),
    'wbo_obv_amp_ma': lambda s, i: wbo_buy(s, i) and obv_ok(s, i) and amp_ok(s, i) and ma_bull(s, i),
    'mid_obv_amp': lambda s, i: ma_bull(s, i) and obv_ok(s, i) and amp_ok(s, i),
    'mid_obv_amp_vol': lambda s, i: ma_bull(s, i) and obv_ok(s, i) and amp_ok(s, i) and amount_top(s, i),
    'leader_obv_amp': lambda s, i: ma_bull(s, i) and obv_ok(s, i) and amp_ok(s, i) and mom_top(s, i),
    'leader_obv_amp_gene': lambda s, i: ma_bull(s, i) and obv_ok(s, i) and amp_ok(s, i) and mom_top(s, i) and limit_gene(s, i),
    'obv_only': lambda s, i: obv_ok(s, i) and ma_bull(s, i),
}


def run():
    store = K.load_store()
    t0 = time.time()
    results = {}
    for name, fn in VARIANTS.items():
        for fwd in (5, 10):
            rets = []
            for sec, codes in SECTORS.items():
                for code in codes:
                    s = [x for x in (store.get(code, {}).get('snaps') or []) if float(x.get('close') or 0)>0]
                    if len(s) < 100:
                        continue
                    for i in range(60, len(s)-fwd):
                        if not fn(s, i):
                            continue
                        r = fwd_ret(s, i, fwd)
                        if r is not None and abs(r) < 50:
                            rets.append(r)
            if rets:
                wins = [x for x in rets if x > 0]
                losses = [x for x in rets if x <= 0]
                pl = abs((sum(wins)/len(wins)) / (sum(losses)/len(losses))) if wins and losses else 0
                key = 'f%d' % fwd
                results.setdefault(name, {})[key] = {
                    'n': len(rets), 'avg': round(sum(rets)/len(rets), 2),
                    'win': round(100*len(wins)/len(rets), 1), 'pl': round(pl, 2)}
        d = results.get(name, {})
        print('%-22s f5 n=%-5d avg=%+.2f win=%.1f | f10 n=%-5d avg=%+.2f win=%.1f' % (
            name, d.get('f5',{}).get('n',0), d.get('f5',{}).get('avg',0), d.get('f5',{}).get('win',0),
            d.get('f10',{}).get('n',0), d.get('f10',{}).get('avg',0), d.get('f10',{}).get('win',0)))
    doc = {'ts': time.time(), 'name': 'leader_obv_bt', 'universe': '8板块×5只',
           'cost': COST, 'elapsed': round(time.time()-t0, 1), 'rows': results,
           'conclusion': '短线5~10日口径：对比龙头中军+OBV vs 纯WBO，找真正有效的选股因子'}
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT, '耗时', doc['elapsed'], 's')


if __name__ == '__main__':
    run()
