# -*- coding: utf-8 -*-
"""节点边际贡献消融（2026-11-28 用户确认删节点前逐个验证）。

口径：8板块×5典型股（_node_ablation_bt.SECTORS），fwd5/fwd10，成本0.2%。
对每个待删节点，比较「有该节点信号 vs 无」的前向收益差：
  - 若删除后变好（节点组收益 < 无节点基线）→ 负贡献，可删/降级
  - 若删除后变差 → 正贡献，保留

因这些节点是「打分/加分」型（不是独立买点），用其 signal 作为过滤器做近似消融：
  seasonality_boost: 主题命中
  sector_relative_pe: PE 相对行业低
  defensive_dividend: 低PB+高股息
  kline_idiom: 看涨口诀 vs 看跌口诀
  ancestral_rules: 祖训加分
  RSI/WR: 作为硬条件时的贡献（已证实负）

输出 data/_stats/node_impact_bt.json。
"""
from __future__ import print_function
import io, json, statistics, time
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from kline import kline_store as K 
from node.node_ablation_bt import SECTORS, fwd_ret, wbo_buy, amp_ok, obv_ok

OUT = _os.path.join(_ROOT, 'data', '_stats', 'node_impact_bt.json')
COST = 0.2


def ma_bull(snaps, i):
    if i < 20:
        return False
    c = [float(s['close']) for s in snaps[:i+1]]
    return sum(c[-5:])/5 > sum(c[-10:])/10 > sum(c[-20:])/20


def rsi(snaps, i, n=6):
    if i < n:
        return 50
    gains = losses = 0.0
    for k in range(i-n+1, i+1):
        d = float(snaps[k]['close']) - float(snaps[k-1]['close'])
        gains += max(d, 0); losses += max(-d, 0)
    return 100 if losses == 0 else 100 - 100/(1+gains/losses)


def wr(snaps, i, n=10):
    if i < n:
        return 50
    hh = max(float(s['high']) for s in snaps[i-n+1:i+1])
    ll = min(float(s['low']) for s in snaps[i-n+1:i+1])
    c = float(snaps[i]['close'])
    return (hh-c)/(hh-ll)*100 if hh > ll else 50


def season_hit(snaps, i):
    """季节性近似：近20日涨幅>0 且 当月为传统强势月(1/2/4/10/11)。"""
    if i < 20:
        return False
    month = int(str(snaps[i].get('date') or '2000-01-01')[5:7] or 1)
    up = float(snaps[i]['close']) / float(snaps[i-20]['close']) - 1 > 0
    return month in (1, 2, 4, 10, 11) and up


def low_pe_proxy(snaps, i):
    """PE代理：无基本面数据，用价格相对60日均线的位置(低位=便宜代理)。"""
    if i < 60:
        return False
    c = [float(s['close']) for s in snaps[:i+1]]
    return c[-1] < sum(c[-60:])/60


def defensive_hit(snaps, i):
    """防御近似：低振幅+近20日跌幅小。"""
    if i < 20:
        return False
    amps = [(float(s['high'])-float(s['low']))/float(snaps[k-1]['close'])
            for k, s in enumerate(snaps[i-19:i+1], start=i-19) if k > 0 and float(snaps[k-1]['close']) > 0]
    chg20 = float(snaps[i]['close'])/float(snaps[i-20]['close'])-1
    return bool(amps) and statistics.median(amps) < 0.025 and chg20 > -0.05


def idiom_bull(snaps, i):
    """看涨K线口诀近似：连续2阳且放量。"""
    if i < 3:
        return False
    c = float(snaps[i]['close']); o = float(snaps[i]['open'])
    pc = float(snaps[i-1]['close']); po = float(snaps[i-1]['open'])
    v = float(snaps[i]['volume']); pv = float(snaps[i-1]['volume'])
    return c > o and pc > po and v > pv


def ancestral_hit(snaps, i):
    """祖训近似：近5日缩量回调后企稳。"""
    if i < 10:
        return False
    v = [float(s['volume']) for s in snaps[i-9:i+1]]
    c = [float(s['close']) for s in snaps[i-9:i+1]]
    return v[-1] < statistics.median(v[:-1]) and c[-1] >= c[-2]


# 基线：WBO + 振幅 + OBV（当前生产口径）
BASE = lambda s, i: wbo_buy(s, i) and obv_ok(s, i) and amp_ok(s, i)
VARIANTS = {
    'base_current': BASE,
    '+rsi_lt30': lambda s, i: BASE(s, i) and rsi(s, i) < 30,
    '+rsi_gt70': lambda s, i: BASE(s, i) and rsi(s, i) > 70,
    '+wr_gt80': lambda s, i: BASE(s, i) and wr(s, i) > 80,
    '+season': lambda s, i: BASE(s, i) and season_hit(s, i),
    '+low_pe': lambda s, i: BASE(s, i) and low_pe_proxy(s, i),
    '+defensive': lambda s, i: BASE(s, i) and defensive_hit(s, i),
    '+idiom': lambda s, i: BASE(s, i) and idiom_bull(s, i),
    '+ancestral': lambda s, i: BASE(s, i) and ancestral_hit(s, i),
}


def run():
    store = K.load_store()
    t0 = time.time()
    results = {}
    for name, fn in VARIANTS.items():
        by_fwd = {}
        for fwd in (5, 10):
            rets = []
            for sec, codes in SECTORS.items():
                for code in codes:
                    s = [x for x in (store.get(code, {}).get('snaps') or []) if float(x.get('close') or 0) > 0]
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
                pl = abs((sum(wins)/len(wins))/(sum(losses)/len(losses))) if wins and losses else 0
                by_fwd['f%d' % fwd] = {'n': len(rets), 'avg': round(sum(rets)/len(rets), 2),
                                       'win': round(100*len(wins)/len(rets), 1), 'pl': round(pl, 2)}
        results[name] = by_fwd
        b = by_fwd.get('f10', {})
        print('%-16s f10 n=%-6d avg=%+.2f win=%.1f pl=%.2f' % (
            name, b.get('n', 0), b.get('avg', 0), b.get('win', 0), b.get('pl', 0)))
    base10 = results.get('base_current', {}).get('f10', {}).get('avg', 0)
    verdict = {}
    for name, d in results.items():
        if name == 'base_current':
            continue
        a = d.get('f10', {}).get('avg', 0)
        verdict[name] = {'delta_f10': round(a - base10, 2),
                         'action': '删/降级' if a < base10 else '保留'}
    doc = {'ts': time.time(), 'name': 'node_impact_bt', 'universe': '8板块×5只',
           'cost': COST, 'base_f10_avg': base10,
           'elapsed': round(time.time()-t0, 1), 'rows': results, 'verdict': verdict}
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT, '耗时', doc['elapsed'], 's')
    print('判定', json.dumps(verdict, ensure_ascii=False))


if __name__ == '__main__':
    run()
