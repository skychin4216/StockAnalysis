# -*- coding: utf-8 -*-
"""看涨吞没(Engulfing Bullish)形态识别（2026-11-27 用户要求）。

定义（无未来函数，纯日K形态）：
  昨日阴线：prev_close < prev_open
  今日阳线：close > open
  实体包住：open <= prev_close 且 close >= prev_open（今日实体完全吞没昨日实体）
  放量确认：today.volume / MA5(prev) >= vol_ratio（默认1.0，不限涨停）
  非一字：high > low

统计（可回溯）：fwd 1/3/5/10/20 前向收益 + 胜率，供风控闸校准。
"""
from __future__ import print_function
import argparse, io, json, os, sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path: sys.path.insert(0, HERE)


def engulf_detect(snaps, i, vol_ratio=1.0):
    """snaps[t-1] 阴、snaps[t] 看涨吞没。返回 dict 或 None。"""
    if i < 6 or i >= len(snaps): return None
    p, c = snaps[i-1], snaps[i]
    po, pc = float(p.get('open') or 0), float(p.get('close') or 0)
    o, cl = float(c.get('open') or 0), float(c.get('close') or 0)
    h, l = float(c.get('high') or 0), float(c.get('low') or 0)
    if not (po > 0 and pc > 0 and o > 0 and cl > 0): return None
    if not (pc < po): return None            # 昨阴
    if not (cl > o): return None             # 今阳
    if not (o <= pc and cl >= po): return None  # 实体包住
    if not (h > l): return None              # 非一字
    vols = [float(s.get('volume') or 0) for s in snaps[max(0,i-6):i]]
    ma5 = sum(vols[-5:]) / 5 if len(vols) >= 5 else 0
    vr = (float(c.get('volume') or 0) / ma5) if ma5 else 0
    if vol_ratio and vr < vol_ratio: return None
    return {'date': c.get('date'), 'pct': round((cl/pc-1)*100, 2),
            'vr': round(vr, 2), 'close': cl, 'amp': round((h-l)/cl*100, 2)}


def scan_today(cache, asof, vol_ratio=1.0):
    out = []
    for code, ent in cache.items():
        if code.startswith(('sh000','sz399')): continue
        snaps = [s for s in (ent.get('snaps') or []) if s.get('date') <= asof and float(s.get('close') or 0)>0]
        if len(snaps) < 20 or snaps[-1].get('date') != asof: continue
        r = engulf_detect(snaps, len(snaps)-1, vol_ratio)
        if r:
            hi60 = max(float(s.get('high') or 0) for s in snaps[-60:])
            r.update(code=code, name=ent.get('name') or code,
                     pos60=round((r['close']/hi60-1)*100, 1) if hi60 else 0)
            out.append(r)
    out.sort(key=lambda x: (-x['vr'], x['pos60']))
    return out


def backtest(cache, vol_ratio=1.0, min_pos=-100):
    """全池回溯看涨吞没信号前向收益（无未来函数）。"""
    stats = {}
    for fwd in (1,3,5,10,20):
        rets = []
        for code, ent in cache.items():
            if code.startswith(('sh000','sz399')): continue
            snaps = [s for s in (ent.get('snaps') or []) if float(s.get('close') or 0)>0]
            for i in range(60, len(snaps)-fwd):
                r = engulf_detect(snaps, i, vol_ratio)
                if not r: continue
                hi60 = max(float(s.get('high') or 0) for s in snaps[i-59:i+1])
                pos = (r['close']/hi60-1)*100 if hi60 else 0
                if pos < min_pos: continue
                rets.append((float(snaps[i+fwd]['close'])/r['close']-1)*100)
        if rets:
            stats['f%d'%fwd] = {'n': len(rets), 'avg': round(sum(rets)/len(rets), 2),
                                'win': round(100*sum(1 for x in rets if x>0)/len(rets), 1)}
    return stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--asof', default='2026-11-27')
    ap.add_argument('--vol-ratio', type=float, default=1.0)
    ap.add_argument('--bt', action='store_true', help='回溯全样本前向收益')
    args = ap.parse_args()
    from kline.kline_store import load_store
    cache = load_store()
    if args.bt:
        res = backtest(cache, args.vol_ratio)
        print('看涨吞没回溯 vol_ratio>=%.1f:' % args.vol_ratio, json.dumps(res, ensure_ascii=False))
        return
    rows = scan_today(cache, args.asof, args.vol_ratio)
    print('=== %s 看涨吞没（vol_ratio>=%.1f）命中 %d 只 ===' % (args.asof, args.vol_ratio, len(rows)))
    for r in rows[:40]:
        print('  %-9s %-10s 涨%+.1f%% 量比%.2f pos60=%.0f%% 振%.1f%%' % (
            r['code'], r['name'], r['pct'], r['vr'], r['pos60'], r['amp']))


if __name__ == '__main__':
    main()
