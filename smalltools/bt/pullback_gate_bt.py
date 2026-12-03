# -*- coding: utf-8 -*-
"""PULLBACK(趋势回踩)上的大盘闸门效果（2026-11-22）—— 验证用户判断"闸门针对中长线"。

对 pullback 信号同样做"保留 vs 砍掉"拆分，看闸门对顺势策略是否真的有效。
输出：data/_stats/pullback_gate_bt.json
"""
from __future__ import print_function
import json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from wave.wave_regime_gate_bt import index_states
from wave.wave_sector_atr_fit import exit_atr

OUT = os.path.join(ROOT, 'data', '_stats', 'pullback_gate_bt.json')
COST = 0.3


def stat(tr):
    if not tr:
        return {'n': 0, 'win': 0, 'avg': 0, 'pl': 0, 'sum': 0}
    p = [t['pnl'] for t in tr]
    w = [x for x in p if x > 0]; l = [abs(x) for x in p if x < 0]
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(l), 2) if w and l else 0,
            'sum': round(sum(p), 1)}


def scan_pullback(store, ist):
    """pullback信号 + 大盘状态。"""
    out = []
    for code, v in store.items():
        sn = [s for s in (v.get('snaps') or []) if s.get('close')]
        if len(sn) < 250:
            continue
        c = [s['close'] for s in sn]; h = [s.get('high') or s['close'] for s in sn]
        vv = [s.get('volume') or 0 for s in sn]
        n = len(c)
        ma20 = PI.sma(c, 20); ma60 = PI.sma(c, 60)
        atr = PI.compute(sn).get('atr14') or []
        i = 70
        while i < n - 25:
            m20 = ma20[i]; m60 = ma60[i]; m60p = ma60[i - 5] if i >= 5 else None
            if None in (m20, m60, m60p):
                i += 1; continue
            # 趋势向上 + 站上MA20
            if not (m20 > m60 and m60 > m60p and c[i] >= m20):
                i += 1; continue
            # 缩量回踩 2-8%
            hi10 = max(h[i - 9:i + 1])
            pull = (hi10 - c[i]) / hi10 * 100 if hi10 > 0 else 0
            if not (2.0 <= pull <= 8.0):
                i += 1; continue
            vol5 = sum(vv[i - 5:i]) / 5 if i >= 5 else 0
            vr = vv[i] / vol5 if vol5 > 0 else 1.0
            if vr > 1.0:
                i += 1; continue
            chg = (c[i] / c[i - 1] - 1) * 100 if c[i - 1] else 0
            if chg > 3.0:
                i += 1; continue
            # 出场
            buy = c[i]
            a = atr[i] if i < len(atr) and atr[i] else buy * 0.03
            pnl, d = _exit(buy, a, c, i, n, h)
            g = ist.get(sn[i]['date']) or {}
            out.append({'pnl': pnl - COST,
                        'no_low3': bool(g.get('no_new_low3')),
                        'above_ma20': bool(g.get('above_ma20'))})
            i += d + 1
    return out


def _exit(buy, a, c, i, n, h, first_k=3, trail_k=2, sl_k=2, hold=25):
    """ATR分批出场。"""
    first = buy + first_k * a; sl = buy - sl_k * a
    half = False; hp = 0.0; peak = buy
    for j in range(i + 1, min(i + hold, n)):
        peak = max(peak, c[j])
        if not half and c[j] >= first:
            hp = (first / buy - 1) * 100 * 0.5; half = True
            sl = max(sl, buy)
        if c[j] <= sl:
            rem = (sl / buy - 1) * 100 * (0.5 if half else 1.0)
            return max(-50, min(50, hp + rem if half else rem)), (j - i)
        if half and c[j] <= peak - trail_k * a:
            rem = (c[j] / buy - 1) * 100 * 0.5
            return max(-50, min(50, hp + rem)), (j - i)
    ex = min(i + hold, n - 1)
    rem = (c[ex] / buy - 1) * 100 * (0.5 if half else 1.0)
    return max(-50, min(50, hp + rem if half else rem)), (ex - i)


def main():
    store = K.load_store()
    ist = index_states(store)
    rows = scan_pullback(store, ist)
    base = stat(rows)
    print('=== PULLBACK 全部信号 ===')
    print('  n=%d 胜%.1f%% 期望%+.2f%% 盈亏比%.2f 累计%+.0f%%' % (
        base['n'], base['win'], base['avg'], base['pl'], base['sum']))
    for gname, key in [('三天不新低', 'no_low3'), ('站上MA20', 'above_ma20')]:
        keep = [t for t in rows if t[key]]
        cut = [t for t in rows if not t[key]]
        k = stat(keep); c_ = stat(cut)
        print('\n=== %s ===' % gname)
        print('  ✅保留 n=%d(%.0f%%) 胜%.1f%% 期望%+.2f%% 盈亏比%.2f 累计%+.0f%%' % (
            k['n'], k['n'] * 100.0 / max(1, base['n']), k['win'], k['avg'], k['pl'], k['sum']))
        print('  ❌砍掉 n=%d(%.0f%%) 胜%.1f%% 期望%+.2f%% 盈亏比%.2f 累计%+.0f%%' % (
            c_['n'], c_['n'] * 100.0 / max(1, base['n']), c_['win'], c_['avg'], c_['pl'], c_['sum']))
        if k['n'] and c_['n']:
            print('  → %s' % ('闸门有效(保留更好)' if k['avg'] > c_['avg'] else '闸门无效(砍掉的更好)'))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'base': base, 'rows_n': len(rows)}, open(OUT, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
