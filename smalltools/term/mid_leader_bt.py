# -*- coding: utf-8 -*-
"""中军（连续大涨龙头）识别 + 卖点优化回测（2026-11-28 用户口径）。

用户纠正：中军 ≠ MA多头。中军 = 连续涨≥5日且持续约1个月的强势龙头，
市值不是最大、盈利可能亏损；破位代表板块要下跌（板块锚）。

买点组合（沿用 L3 成功口径）：
  L0 涨停
  L1 涨停 + WBO（近3日 buy_t）
  L3 涨停 + WBO + 六维ok（近3日 any）
  M1 中军(连涨≥5日+20日持续上行) + WBO
  M2 中军 + WBO + 六维ok
  M3 中军 + WBO + 六维ok + pos60<=-30%（深跌加分，注意中军通常高位，可能互斥）

卖点对比（用户问：死拿5日 vs 加指标卖）：
  S0 持有5日收盘（现实口径）
  S1 OBV峰拐下（build_turn_maps sell_t，20日内）
  S2 ATR出场（3倍，25日上限）
  S3 目标+8%止盈 / 止损-5%

全池771只，2008起，成本0.2%，无未来函数。
输出 data/_stats/mid_leader_bt.json
"""
from __future__ import print_function
import io, json, os, sys, time, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from kline import kline_store as K 
from wave.wave_system_bt import build_turn_maps
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy

OUT = os.path.join(ROOT, 'data', '_stats', 'mid_leader_bt.json')
COST = 0.2


def limitup(s, i):
    if i < 1:
        return False
    chg = (float(s[i]['close'])/float(s[i-1]['close'])-1)*100
    return chg >= 9.5


def mid_leader(s, i, run=5, period=20):
    """中军：连续涨>=run日（允许1日小回调）且 period 日内整体涨幅>=15%。"""
    if i < period:
        return False
    c = [float(x['close']) for x in s[:i+1]]
    # 连续上涨天数（允许小阴但不跌破前收*0.99）
    streak = 0
    for k in range(i, max(0, i-run-3), -1):
        if c[k] > c[k-1] * 0.99:
            streak += 1
        else:
            break
    if streak < run:
        return False
    # 持续约1个月的上行
    return c[i]/c[i-period] - 1 >= 0.15


def wbo_hit(buy_t, i, win=3):
    return any(k in buy_t for k in range(max(0, i-win), i+1))


def pos60(s, i):
    if i < 60:
        return 0
    h = [float(x['high']) for x in s[max(0,i-59):i+1]]
    return float(s[i]['close'])/max(h)-1


def exit_price(s, i, sell_t, mode):
    if mode == 'S0_close5':
        k = min(i+5, len(s)-1)
        return float(s[k]['close']), '持有5日'
    if mode == 'S1_peak':
        ex = [k for k in sell_t if i < k <= min(i+20, len(s)-1)]
        k = ex[0] if ex else min(i+10, len(s)-1)
        return float(s[k]['close']), '峰拐卖' if ex else '10日兜底'
    if mode == 'S3_sl_tp':
        entry = float(s[i]['close'])
        for k in range(i+1, min(i+20, len(s))):
            r = (float(s[k]['close'])/entry-1)*100
            if r >= 8:
                return float(s[k]['close']), '止盈8%'
            if r <= -5:
                return float(s[k]['close']), '止损5%'
        return float(s[min(i+20, len(s)-1)]['close']), '20日兜底'
    return float(s[min(i+5, len(s)-1)]['close']), '默认'


def stats(rets):
    if not rets:
        return {'n': 0, 'avg': 0, 'win': 0, 'pl': 0}
    w = [x for x in rets if x > 0]; l = [x for x in rets if x <= 0]
    aw = sum(w)/len(w) if w else 0; al = abs(sum(l)/len(l)) if l else 0
    return {'n': len(rets), 'avg': round(sum(rets)/len(rets), 3),
            'win': round(100*len(w)/len(rets), 2), 'pl': round(aw/al, 2) if al else 0}


def run():
    t0 = time.time()
    store = K.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(('sh000','sz399','bj899'))
             and len(e.get('snaps') or []) >= 120]
    print('全池', len(codes), '只 | 2008起 | 成本0.2%')

    # 预计算每个 code 的指标
    sigs = []
    for c in codes:
        e = store[c]
        s = [x for x in (e.get('snaps') or []) if float(x.get('close') or 0)>0]
        if len(s) < 120:
            continue
        buy_t, sell_t = build_turn_maps(s)
        try:
            p6ind = P6_compute(s)
        except Exception:
            p6ind = None
        p6ok = {}
        if p6ind:
            for k in range(45, len(s)):
                try:
                    p6ok[k] = bool(P6_buy(s, k, ind=p6ind).get('ok'))
                except Exception:
                    pass
        for i in range(30, len(s)-21):
            lu = limitup(s, i)
            mid = mid_leader(s, i)
            if not (lu or mid):
                continue
            wbo = wbo_hit(buy_t, i)
            six = any(p6ok.get(k) for k in range(max(0,i-2), i+1))
            if not (wbo or six):
                continue
            entry = float(s[i]['close'])
            if entry <= 0:
                continue
            tags = []
            if lu:
                tags.append('L0')
                if wbo: tags.append('L1')
                if wbo and six: tags.append('L3')
            if mid:
                if wbo: tags.append('M1')
                if wbo and six: tags.append('M2')
                if wbo and six and pos60(s, i) <= -0.30: tags.append('M3')
            if not tags:
                continue
            sigs.append((c, s, i, sell_t, tags))
    print('候选信号', len(sigs))

    results = {}
    for tag in ('L0', 'L1', 'L3', 'M1', 'M2', 'M3'):
        for mode in ('S0_close5', 'S1_peak', 'S3_sl_tp'):
            rets = []
            for c, s, i, sell_t, tags in sigs:
                if tag not in tags:
                    continue
                px, _why = exit_price(s, i, sell_t, mode)
                r = (px/float(s[i]['close'])-1)*100 - COST
                if abs(r) < 50:
                    rets.append(r)
            st = stats(rets)
            results['%s_%s' % (tag, mode)] = st
            print('%-14s %s' % ('%s/%s' % (tag, mode), st))
        sys.stdout.flush()
    doc = {'ts': time.time(), 'name': 'mid_leader_bt', 'universe': len(codes),
           'cost': COST, 'elapsed': round(time.time()-t0,1), 'results': results,
           'conclusion': '中军=连涨>=5日+20日涨幅>=15%; L3涨停+WBO+六维对照; 卖点S0/S1/S3对比'}
    json.dump(doc, io.open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT, '耗时', doc['elapsed'], 's')


if __name__ == '__main__':
    run()
