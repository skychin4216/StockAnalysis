# -*- coding: utf-8 -*-
# 日内「低点被拉高 vs 一路拉低」超跌反弹概率回溯（2026-10-25）
#
# 用户问题：对超跌股，交易日被打到低点又拉回来，vs 一路被砸低，反弹概率各多高？
#           考虑 T+0 / T+1 两种持有口径回溯一下。
#
# 口径（全部只用 t 日收盘及之前可见数据，无未来函数）：
#   超跌前置（t-1 收盘即可判定）：
#        pos60 = 距60日最高收盘的跌幅 <= -20%   或   ret5（前5日涨幅）<= -8%
#   当日形态（t 日收盘可见）：
#        PULL_BACK 低点被拉高：low 相对昨收 <= -2%  且  收盘位于当日振幅上 40% 以上
#                              （(close-low)/(high-low) >= 0.60）
#        SELL_OFF  一路拉低  ：收盘位于振幅下 1/3（<=0.33） 且 当日跌幅 <= -3%
#        NEUTRAL   其余
#   收益口径：
#        T0  = (close-low)/low         当日低点买、当日收盘卖（T+0，理想上限，A股需底仓做T）
#        T1  = (next_close-low)/low    当日低点买、次日收盘卖（T+1）
#        T1H = (next_high-low)/low     当日低点买、次日最高卖（T+1 上限）
#        NX  = next_close/close-1      今收买、明收卖 —— 最贴近「明天会不会反弹」的直觉
#
# 用法： python smalltools/intraday_pull_backtest.py [--start 2015-01-01] [--json]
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
import json

ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, 'smalltools'))
sys.path.insert(0, os.path.join(ROOT, 'app', 'src', 'main', 'assets', 'usecases'))
OUT_JSON = os.path.join(ROOT, 'data', 'stats', '_intraday_pull_stats.json')

SHAPES = ['PULL_BACK', 'SELL_OFF', 'NEUTRAL']
BUCKETS = ['A_pos60<=-35', 'B_-35<pos60<=-20', 'C_ret5<=-8']


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _stat(rows):
    n = len(rows)
    if not n:
        return None
    t0 = sorted(r[0] for r in rows)
    t1 = sorted(r[1] for r in rows)
    nx = [r[3] for r in rows]
    wins = [x for x in nx if x > 0]
    loss = [x for x in nx if x <= 0]
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(loss) / len(loss)) if loss else 0.0
    return {
        'n': n,
        't0_mean': round(sum(t0) / n, 2),
        't1_mean': round(sum(t1) / n, 2),
        't1_med': round(t1[n // 2], 2),
        't1h_mean': round(sum(r[2] for r in rows) / n, 2),
        'nx_mean': round(sum(nx) / n, 2),
        'nx_win': round(len(wins) / n * 100, 1),
        'pl_ratio': round(avg_win / avg_loss, 2) if avg_loss > 0 else 0.0,
        't1_pos': round(sum(1 for x in t1 if x > 0) / n * 100, 1),
    }


def run(start='2015-01-01', min_bars=70):
    from kline.kline_store import load_store
    store = load_store()
    groups = {}
    n_days = 0
    n_evt = 0
    for secid, ent in (store or {}).items():
        snaps = (ent or {}).get('snaps') or []
        if len(snaps) < min_bars + 1:
            continue
        closes = [_f(s.get('close')) for s in snaps]
        highs = [_f(s.get('high')) for s in snaps]
        lows = [_f(s.get('low')) for s in snaps]
        dates = [str(s.get('date') or '')[:10] for s in snaps]
        n_days += len(snaps)
        for i in range(61, len(snaps) - 1):
            if dates[i] and dates[i] < start:
                continue
            pc = closes[i - 1]
            lo, hi, cl = lows[i], highs[i], closes[i]
            if pc <= 0 or lo <= 0 or cl <= 0 or hi <= lo:
                continue
            w_hi = max(highs[i - 60:i])
            w_cl = closes[i - 60:i]
            if w_hi <= 0 or not w_cl or min(w_cl) <= 0:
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
            if pos60 <= -35:
                bucket = 'A_pos60<=-35'
            elif pos60 <= -20:
                bucket = 'B_-35<pos60<=-20'
            else:
                bucket = 'C_ret5<=-8'
            nc, nh = closes[i + 1], highs[i + 1]
            if nc <= 0:
                continue
            rec = ((cl - lo) / lo * 100, (nc - lo) / lo * 100,
                   (nh - lo) / lo * 100, (nc / cl - 1) * 100)
            groups.setdefault((shape, bucket), []).append(rec)
            groups.setdefault((shape, 'ALL'), []).append(rec)
            n_evt += 1
    return groups, n_days, n_evt


def run_rp(start='2015-01-01', min_bars=70):
    # 收盘位置 rp=(close-low)/(high-low) 分桶：回答「拉回到什么程度做T/博次日最划算」
    from kline.kline_store import load_store
    store = load_store()
    buckets = {}
    for secid, ent in (store or {}).items():
        snaps = (ent or {}).get('snaps') or []
        if len(snaps) < min_bars + 1:
            continue
        closes = [_f(s.get('close')) for s in snaps]
        highs = [_f(s.get('high')) for s in snaps]
        lows = [_f(s.get('low')) for s in snaps]
        dates = [str(s.get('date') or '')[:10] for s in snaps]
        for i in range(61, len(snaps) - 1):
            if dates[i] and dates[i] < start:
                continue
            pc = closes[i - 1]
            lo, hi, cl = lows[i], highs[i], closes[i]
            if pc <= 0 or lo <= 0 or cl <= 0 or hi <= lo:
                continue
            w_hi = max(highs[i - 60:i])
            if w_hi <= 0:
                continue
            pos60 = (pc / w_hi - 1) * 100
            if pos60 > -20:
                continue
            rp = (cl - lo) / (hi - lo)
            k = min(int(rp * 5), 4)
            depth = 'deep' if pos60 <= -35 else 'mid'
            nc = closes[i + 1]
            if nc <= 0:
                continue
            rec = ((cl - lo) / lo * 100, (nc - lo) / lo * 100,
                   (highs[i + 1] - lo) / lo * 100, (nc / cl - 1) * 100)
            buckets.setdefault((k, depth), []).append(rec)
            buckets.setdefault((k, 'all'), []).append(rec)
    print('')
    print('== 收盘位置 rp 分桶（超跌 pos60<=-20 前提下）==')
    print('%-8s %-6s %7s %7s %7s %7s %7s' % ('rp桶', '深度', 'n', 'T0均', 'T1均', 'NX均', 'N涨%'))
    for k in range(5):
        for depth in ('all', 'deep', 'mid'):
            s = _stat(buckets.get((k, depth)) or [])
            if not s:
                continue
            print('%.1f-%.1f %-6s %7d %7.2f %7.2f %7.2f %7.1f' % (
                k * 0.2, (k + 1) * 0.2, depth, s['n'], s['t0_mean'],
                s['t1_mean'], s['nx_mean'], s['nx_win']))


def main():
    start = '2015-01-01'
    if '--start' in sys.argv:
        start = sys.argv[sys.argv.index('--start') + 1]
    if "--rp" in sys.argv:
        run_rp(start)
        return
    groups, n_days, n_evt = run(start)
    print('样本：%d 个交易日快照，超跌事件 %d 个（start=%s）' % (n_days, n_evt, start))
    print('')
    head = '%-12s %-18s %6s %7s %7s %7s %7s %7s %6s %6s' % (
        '形态', '超跌档', 'n', 'T0均', 'T1均', 'T1中位', 'T1H均', 'NX均', 'N涨%', '盈亏比')
    for shape in SHAPES:
        print(head if shape == SHAPES[0] else '')
        for b in ['ALL'] + BUCKETS:
            s = _stat(groups.get((shape, b)) or [])
            if not s:
                continue
            print('%-12s %-18s %6d %7.2f %7.2f %7.2f %7.2f %7.2f %6.1f %6.2f' % (
                shape, b, s['n'], s['t0_mean'], s['t1_mean'], s['t1_med'],
                s['t1h_mean'], s['nx_mean'], s['nx_win'], s['pl_ratio']))
    res = {'start': start, 'days': n_days, 'events': n_evt,
           'groups': {'%s|%s' % k: _stat(v) for k, v in groups.items() if _stat(v)}}
    with open(OUT_JSON, 'w', encoding='utf-8') as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print('')
    print('落盘：%s' % OUT_JSON)


if __name__ == '__main__':
    main()
