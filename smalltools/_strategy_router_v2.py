# -*- coding: utf-8 -*-
"""双策略路由（2026-11-22）—— wave(逆势低吸) 与 pullback(趋势回踩) 完全独立。

用户定案：两套策略不共用过滤条件（wave是逆势、pullback是顺势，逻辑互斥）。
- WAVE：下跌趋势 + 深折价 + 共振≥2 + 次日走弱市价买 + ATR分批出场
- PULLBACK：MA20>MA60上升 + 站上MA20 + 缩量回踩2-8% + ATR分批出场

接口：
  wave_candidates(store)      -> list
  pullback_candidates(store)  -> list
  all_candidates(store)       -> {'wave':[...], 'pullback':[...]}
  exit_signal(snaps, cost, strategy, ...)  按策略参数出场
"""
from __future__ import print_function
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import _phase4_indicators as PI

# 两套独立参数
WAVE_PARAMS = {'disc_min': 3.0, 'res_min': 2, 'entry': 'weak',
               'first_atr': 3.0, 'trail_atr': 2.0, 'stop_atr': 2.0, 'hold_max': 25}
PULLBACK_PARAMS = {'max_pull': 8.0, 'vol_cap': 1.0, 'chg_cap': 3.0,
                   'first_atr': 3.0, 'trail_atr': 2.0, 'stop_atr': 2.0, 'hold_max': 25}


def _arrays(snaps):
    c = [s['close'] for s in snaps]
    h = [s.get('high') or s['close'] for s in snaps]
    l = [s.get('low') or s['close'] for s in snaps]
    v = [s.get('volume') or 0 for s in snaps]
    return c, h, l, v


def wave_signal(snaps, params=None):
    """wave逆势低吸信号（最后一日）。返回 dict 或 None。"""
    p = dict(WAVE_PARAMS, **(params or {}))
    if len(snaps) < 80:
        return None
    c, h, l, v = _arrays(snaps)
    n = len(c)
    i = n - 1
    ma10 = PI.sma(c, 10)
    if ma10[i] is None or ma10[i - 5] is None:
        return None
    if not (c[i] < ma10[i] and ma10[i] < ma10[i - 5]):
        return None
    avg5 = sum(c[i - 4:i + 1]) / 5
    disc = (1 - c[i] / avg5) * 100 if avg5 > 0 else 0
    if disc < p['disc_min']:
        return None
    return {'strategy': 'WAVE', 'price': round(c[i], 3), 'disc': round(disc, 2),
            'buy_mode': 'weak', 'first_atr': p['first_atr'], 'trail_atr': p['trail_atr'],
            'stop_atr': p['stop_atr'], 'hold_max': p['hold_max']}


def pullback_signal(snaps, params=None):
    """pullback趋势回踩信号（最后一日）。"""
    p = dict(PULLBACK_PARAMS, **(params or {}))
    if len(snaps) < 80:
        return None
    c, h, l, v = _arrays(snaps)
    n = len(c)
    i = n - 1
    ma20 = PI.sma(c, 20)
    ma60 = PI.sma(c, 60)
    if None in (ma20[i], ma60[i], ma60[i - 5]):
        return None
    if not (ma20[i] > ma60[i] and ma60[i] > ma60[i - 5]):
        return None
    if c[i] < ma20[i]:
        return None
    hi10 = max(h[i - 9:i + 1])
    pull = (hi10 - c[i]) / hi10 * 100 if hi10 > 0 else 0
    if not (2.0 <= pull <= p['max_pull']):
        return None
    vol5 = sum(v[i - 5:i]) / 5 if i >= 5 else 0
    vr = v[i] / vol5 if vol5 > 0 else 1.0
    if vr > p['vol_cap']:
        return None
    chg = (c[i] / c[i - 1] - 1) * 100 if c[i - 1] else 0
    if chg > p['chg_cap']:
        return None
    return {'strategy': 'PULLBACK', 'price': round(c[i], 3), 'pull': round(pull, 2),
            'vr': round(vr, 2), 'buy_mode': 'close', 'first_atr': p['first_atr'],
            'trail_atr': p['trail_atr'], 'stop_atr': p['stop_atr'], 'hold_max': p['hold_max']}


def _scan(store, codes, fn, key, reverse, limit):
    out = []
    for code in (codes or list(store.keys())):
        sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
        if len(sn) < 80:
            continue
        sig = fn(sn)
        if sig:
            sig['code'] = code
            out.append(sig)
    out.sort(key=lambda x: (-x[key] if reverse else x[key]))
    return out[:limit]


def _is_main_board(code):
    b = str(code)[-6:]
    return b.startswith(('600', '601', '603', '605', '000', '001', '002'))


def wave_candidates(store, codes=None, limit=10, main_board_only=False):
    if main_board_only and codes is None:
        codes = [c for c in store.keys() if _is_main_board(c)]
    return _scan(store, codes, wave_signal, 'disc', True, limit)


def pullback_candidates(store, codes=None, limit=10, main_board_only=False):
    if main_board_only and codes is None:
        codes = [c for c in store.keys() if _is_main_board(c)]
    return _scan(store, codes, pullback_signal, 'pull', False, limit)


def all_candidates(store, codes=None, limit=10, main_board_only=False):
    """两套策略各自独立产出（main_board_only=True 只回主板，用户目前只能买主板）。"""
    return {'wave': wave_candidates(store, codes, limit, main_board_only),
            'pullback': pullback_candidates(store, codes, limit, main_board_only)}


def exit_signal(snaps, cost, strategy='WAVE', half_sold=False, peak_price=0.0, hold_days=0):
    """按策略参数出场（两套独立，参数可在各自PARAMS改）。"""
    try:
        import _wave_atr_exit as W
        p = WAVE_PARAMS if strategy == 'WAVE' else PULLBACK_PARAMS
        return W.exit_signal(snaps, cost, half_sold=half_sold, peak_price=peak_price,
                             hold_days=hold_days, first_k=p['first_atr'],
                             trail_k=p['trail_atr'], sl_k=p['stop_atr'],
                             max_hold=p['hold_max'])
    except Exception:
        return {'action': 'HOLD', 'reason': '出场异常'}


if __name__ == '__main__':
    from _kline_store import load_store
    st = load_store()
    r = all_candidates(st, limit=5)
    print('WAVE 候选', len(r['wave']))
    for x in r['wave'][:5]:
        print('  %s disc=%.1f%%' % (x['code'], x['disc']))
    print('PULLBACK 候选', len(r['pullback']))
    for x in r['pullback'][:5]:
        print('  %s pull=%.1f%% vr=%.2f' % (x['code'], x['pull'], x['vr']))
