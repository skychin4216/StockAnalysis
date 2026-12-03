# -*- coding: utf-8 -*-
"""均线+MACD / 均线+ADX 组合验证（2026-11-23）—— 回答"这两个组合有没有用"。

DeepSeek 建议：先用「均线+MACD」或「均线+ADX」框定趋势大环境，
再用「RSI」或「量能/OBV」评估健康度；多维一致时可靠性提升。

本脚本严格验证（不是照抄建议）：
C0 基线：全样本（无条件下买入）
C1 均线多头（MA20>MA60 且 MA60上行）
C2 C1 + MACD水上（DIF>0 且 DEA>0）
C3 C1 + ADX>25（趋势够强）
C4 C2 + RSI 50~70（健康不超买）
C5 C2 + OBV>MAOBV（资金支持）
C6 C3 + OBV>MAOBV
C7 C2 + C3（双组合）

买入：信号日收盘价；持有 5/10/20 日；扣 0.3% 成本
输出：data/_stats/trend_combo_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from sector.sector_extra_map import EXTRA_SECTORS

OUT = os.path.join(ROOT, 'data', '_stats', 'trend_combo_bt.json')
COST = 0.3


def adx(h, l, c, period=14):
    """ADX（Wilder）。返回 (adx_arr, pdi_arr, mdi_arr)。"""
    n = len(c)
    tr = [0.0] * n; pdm = [0.0] * n; mdm = [0.0] * n
    for i in range(1, n):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        up = h[i] - h[i - 1]
        dn = l[i - 1] - l[i]
        pdm[i] = up if (up > dn and up > 0) else 0.0
        mdm[i] = dn if (dn > up and dn > 0) else 0.0
    atr = [None] * n; spdm = [None] * n; smdm = [None] * n
    if n > period:
        atr[period] = sum(tr[1:period + 1]) / period
        spdm[period] = sum(pdm[1:period + 1]) / period
        smdm[period] = sum(mdm[1:period + 1]) / period
        for i in range(period + 1, n):
            atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period
            spdm[i] = (spdm[i - 1] * (period - 1) + pdm[i]) / period
            smdm[i] = (smdm[i - 1] * (period - 1) + mdm[i]) / period
    pdi = [None] * n; mdi = [None] * n; dx = [None] * n
    for i in range(period, n):
        if atr[i] and atr[i] > 0:
            pdi[i] = 100 * spdm[i] / atr[i]
            mdi[i] = 100 * smdm[i] / atr[i]
            s = pdi[i] + mdi[i]
            dx[i] = 100 * abs(pdi[i] - mdi[i]) / s if s > 0 else 0.0
    adx_arr = [None] * n
    first = None
    for i in range(period, n):
        if dx[i] is not None:
            first = i
            break
    if first is not None and first + period < n:
        adx_arr[first + period - 1] = sum(dx[first:first + period]) / period
        for i in range(first + period, n):
            if adx_arr[i - 1] is not None and dx[i] is not None:
                adx_arr[i] = (adx_arr[i - 1] * (period - 1) + dx[i]) / period
    return adx_arr, pdi, mdi


def build(code, sn):
    ind = PI.compute(sn)
    c = ind['close']; h = ind['high']; l = ind['low']; v = ind['volume']
    n = len(c)
    if n < 150:
        return None
    ma20 = PI.sma(c, 20); ma60 = PI.sma(c, 60)
    adx_a, pdi, mdi = adx(h, l, c, 14)
    obv = [0.0] * n
    for i in range(1, n):
        obv[i] = obv[i - 1] + (v[i] if c[i] > c[i - 1] else (-v[i] if c[i] < c[i - 1] else 0))
    obvma = PI.sma(obv, 30)
    return {'c': c, 'n': n, 'ma20': ma20, 'ma60': ma60, 'adx': adx_a,
            'dif': ind.get('dif'), 'dea': ind.get('dea'),
            'rsi': ind.get('rsi14'), 'obv': obv, 'obvma': obvma}


def fwd(c, i, d):
    return (c[i + d] / c[i] - 1) * 100 - COST if i + d < len(c) else None


def stat(arr):
    if len(arr) < 30:
        return None
    return {'n': len(arr), 'win': round(sum(1 for x in arr if x > 0) * 100.0 / len(arr), 1),
            'avg': round(statistics.mean(arr), 2),
            'median': round(statistics.median(arr), 2)}


def main():
    store = K.load_store()
    codes = [c for b in EXTRA_SECTORS.values() for c in b]
    conds = {k: {5: [], 10: [], 20: []} for k in
             ('C0基线', 'C1均线多头', 'C2+C1MACD水上', 'C3+C1ADX>25',
              'C4C2+RSI健康', 'C5C2+OBV线上', 'C6C3+OBV线上', 'C7C2+C3双组合')}
    for code in codes:
        sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
        A = build(code, sn)
        if not A:
            continue
        c = A['c']; n = A['n']
        for i in range(80, n - 21):
            m20 = A['ma20'][i]; m60 = A['ma60'][i]; m60p = A['ma60'][i - 5] if i >= 5 else None
            dif = (A['dif'] or [None])[i] if A['dif'] and i < len(A['dif']) else None
            dea = (A['dea'] or [None])[i] if A['dea'] and i < len(A['dea']) else None
            rsi = (A['rsi'] or [None])[i] if A['rsi'] and i < len(A['rsi']) else None
            ax = A['adx'][i]
            obv_ok = A['obvma'][i] is not None and A['obv'][i] > A['obvma'][i]
            ma_ok = m20 and m60 and m60p and m20 > m60 and m60 > m60p
            macd_ok = dif is not None and dea is not None and dif > 0 and dea > 0
            adx_ok = ax is not None and ax > 25
            rsi_ok = rsi is not None and 50 <= rsi <= 70

            hits = {
                'C0基线': True,
                'C1均线多头': ma_ok,
                'C2+C1MACD水上': ma_ok and macd_ok,
                'C3+C1ADX>25': ma_ok and adx_ok,
                'C4C2+RSI健康': ma_ok and macd_ok and rsi_ok,
                'C5C2+OBV线上': ma_ok and macd_ok and obv_ok,
                'C6C3+OBV线上': ma_ok and adx_ok and obv_ok,
                'C7C2+C3双组合': ma_ok and macd_ok and adx_ok,
            }
            for k, ok in hits.items():
                if not ok:
                    continue
                for d in (5, 10, 20):
                    r = fwd(c, i, d)
                    if r is not None:
                        conds[k][d].append(r)

    out = {}
    print('%-18s %-22s %-22s %s' % ('组合', '后5日', '后10日', '后20日'))
    print('-' * 96)
    for k in conds:
        row = {}
        cells = []
        for d in (5, 10, 20):
            s = stat(conds[k][d])
            row[d] = s
            cells.append('n%-6s胜%4.1f%%%+6.2f%%' % (s['n'], s['win'], s['avg']) if s else '样本不足')
        out[k] = row
        print('%-18s %-22s %-22s %s' % (k, cells[0], cells[1], cells[2]))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
