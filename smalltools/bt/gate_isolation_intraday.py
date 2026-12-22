# -*- coding: utf-8 -*-
# 闸门隔离回测：generate_orders 的「趋势=下跌直接拦截」是否误杀日内形态票？（2026-10-25）
#
# 背景：三大周期 + 基金链最后都汇到 generate_orders，逐只过 trend/pattern/idiom 三重拦截
#       （usecase_pipeline.py:3825-3852）。用户问「被拦截是不是拦错了、能不能动态规划」。
# 本脚本把「趋势=下跌」的候选按**当日日内形态**拆开，对比前向收益，量化误杀。
#
# 口径：买入价 = t 日收盘（不用 low，避免理想化）；fwd1/3/5 = t+1/t+3/t+5 收盘相对买入价。
# 用法：python smalltools/gate_isolation_intraday.py [--start 2019-01-01] [--step 1]
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = _ROOT
for p in (os.path.join(ROOT, 'smalltools'), os.path.join(ROOT, 'app', 'src', 'main', 'assets', 'usecases')):
    if p not in sys.path:
        sys.path.insert(0, p)


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _stat(rows):
    n = len(rows)
    if not n:
        return None
    out = {'n': n}
    for h in (1, 3, 5):
        xs = [r[(h - 1) // 2] for r in rows]
        out['f%d' % h] = round(sum(xs) / n, 2)
        out['w%d' % h] = round(sum(1 for x in xs if x > 0) / n * 100, 1)
    return out


def main():
    start = '2019-01-01'
    if '--start' in sys.argv:
        start = sys.argv[sys.argv.index('--start') + 1]
    step = 1
    if '--step' in sys.argv:
        step = int(sys.argv[sys.argv.index('--step') + 1])

    import usecase_pipeline as up
    from kline.kline_store import load_store
    store = load_store()
    trend_fn = getattr(up, '_trend_match_3way')

    groups = {}
    n_evt = 0
    for secid, ent in (store or {}).items():
        snaps = (ent or {}).get('snaps') or []
        if len(snaps) < 70:
            continue
        closes = [_f(s.get('close')) for s in snaps]
        highs = [_f(s.get('high')) for s in snaps]
        lows = [_f(s.get('low')) for s in snaps]
        dates = [str(s.get('date') or '')[:10] for s in snaps]
        for i in range(61, len(snaps) - 6, step):
            if dates[i] and dates[i] < start:
                continue
            pc, lo, hi, cl = closes[i - 1], lows[i], highs[i], closes[i]
            if pc <= 0 or lo <= 0 or cl <= 0 or hi <= lo:
                continue
            w_hi = max(highs[i - 60:i])
            if w_hi <= 0:
                continue
            pos60 = (pc / w_hi - 1) * 100
            ret5 = (pc / closes[i - 6] - 1) * 100 if closes[i - 6] > 0 else 0.0
            if not (pos60 <= -20 or ret5 <= -8):
                continue
            chg = (cl / pc - 1) * 100
            rp = (cl - lo) / (hi - lo)
            if (lo / pc - 1) <= -0.02 and rp >= 0.60:
                shape = 'PULL_BACK'
            elif rp <= 0.33 and chg <= -3:
                shape = 'SELL_OFF'
            else:
                shape = 'NEUTRAL'
            try:
                tm = trend_fn(snaps[:i + 1])
                label = tm.get('label') or ''
            except Exception:
                continue
            if label != '下跌':
                continue
            rets = []
            for h in (1, 3, 5):
                c = closes[i + h]
                rets.append((c / cl - 1) * 100 if cl > 0 else 0.0)
            depth = 'deep(-35-)' if pos60 <= -35 else 'mid(-35~-20)'
            groups.setdefault((shape, depth), []).append(rets)
            groups.setdefault((shape, 'ALL'), []).append(rets)
            n_evt += 1

    print('趋势=下跌 且超跌 的候选事件：%d 个（start=%s step=%d）' % (n_evt, start, step))
    print('%-12s %-12s %7s %7s %6s %7s %6s %7s %6s' % (
        '日内形态', '超跌档', 'n', 'fwd1', 'w1%', 'fwd3', 'w3%', 'fwd5', 'w5%'))
    for shape in ('SELL_OFF', 'PULL_BACK', 'NEUTRAL'):
        for depth in ('ALL', 'deep(-35-)', 'mid(-35~-20)'):
            s = _stat(groups.get((shape, depth)) or [])
            if not s:
                continue
            print('%-12s %-12s %7d %7.2f %6.1f %7.2f %6.1f %7.2f %6.1f' % (
                shape, depth, s['n'], s['f1'], s['w1'], s['f3'], s['w3'], s['f5'], s['w5']))
    print('')
    print('判读：w1（次日收涨占比）> 50 且 fwd 为正 = 拦截在丢好票；反之拦截成立。')


if __name__ == '__main__':
    main()
