# -*- coding: utf-8 -*-
# 涨停后 5 个工作日还有没有更高价？附带最大回撤/T+5 实际收益（2026-10-25 用户需求）
#
# 问题：涨停个股后面 5 个工作日，最高价是否比涨停当天高？概率多少？
#       结合大盘（上证/深证成指/创业板指/科创50）能否分层？
#
# 口径：
#   涨停 = 当日涨幅落在 [板块阈值, 阈值+1.2]（主板 9.8 / 创业板+科创板 19.5 / 北交所 29），
#          上界用于剔除复权/复牌/拆分造成的虚假跳变；
#   基准 = 涨停日收盘价（涨停价）；
#   ex   = max(high[t+1..t+5]) / 基准 - 1   后5日最高价涨幅（用户问的指标）
#   dd   = min(low[t+1..t+5])  / 基准 - 1   后5日最大回撤（同期最大浮亏，防只看最高价）
#   r5   = close[t+5] / 基准 - 1            后5日实际持有收益
#   连板 = t-1 日也涨停。
# 池：kline_store 714 只（精选活跃池，非全市场 —— 结论只适用这批票）。
#
# 用法：python data/limit_up_followup.py [--start 2015-01-01]
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import os
import sys
import json

ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, 'smalltools'))
OUT = os.path.join(ROOT, 'data', '_limit_up_followup.json')

INDICES = [('上证', 'sh000001'), ('深证成指', 'sz399001'),
           ('创业板指', 'sz399006'), ('科创50', 'sh000688')]


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _th(secid):
    c6 = str(secid)[-6:]
    if c6.startswith(('300', '301', '688')):
        return 19.5
    if c6.startswith(('8', '4')):
        return 29.0
    return 9.8


def _board(secid):
    c6 = str(secid)[-6:]
    if c6.startswith(('300', '301')):
        return '创业板'
    if c6.startswith('688'):
        return '科创板'
    if c6.startswith(('8', '4')):
        return '北交所'
    if c6.startswith('6'):
        return '沪主板'
    return '深主板'


def _is_index(secid):
    s = str(secid)
    return s.startswith('sh000') or s.startswith('sz399') or s.startswith('sh880')


def _stat(rows):
    n = len(rows)
    if not n:
        return None
    xs = sorted(r[0] for r in rows)
    dds = sorted(r[1] for r in rows)
    r5s = sorted(r[2] for r in rows)
    return {'n': n,
            'p0': round(sum(1 for x in xs if x > 0) / n * 100, 1),
            'p5': round(sum(1 for x in xs if x > 5) / n * 100, 1),
            'p10': round(sum(1 for x in xs if x > 10) / n * 100, 1),
            'mean': round(sum(xs) / n, 2),
            'med': round(xs[n // 2], 2),
            'dd_med': round(dds[n // 2], 2),
            'r5_med': round(r5s[n // 2], 2),
            'r5_pos': round(sum(1 for x in r5s if x > 0) / n * 100, 1)}


HDR = '%-10s n=%6d  >0:%5.1f%%  >5%%:%5.1f%%  >10%%:%5.1f%%  最高均=%+6.2f%%  ' \
      '最高中位=%+6.2f%%  回撤中位=%+6.2f%%  T+5中位=%+6.2f%%  T+5收涨:%5.1f%%'


def main():
    start = '2015-01-01'
    if '--start' in sys.argv:
        start = sys.argv[sys.argv.index('--start') + 1]
    from kline.kline_store import load_store
    store = load_store()

    idx_daily = {}
    for nm, sid in INDICES:
        snaps = (store.get(sid) or {}).get('snaps') or []
        closes = [_f(s.get('close')) for s in snaps]
        m = {}
        for i in range(6, len(snaps)):
            d = str(snaps[i].get('date') or '')[:10]
            if not d or closes[i - 1] <= 0:
                continue
            m[d] = ((closes[i] / closes[i - 1] - 1) * 100,
                    (closes[i] / closes[i - 5] - 1) * 100 if closes[i - 5] > 0 else 0.0)
        idx_daily[nm] = m

    groups = {}
    n_evt = 0
    for secid, ent in (store or {}).items():
        if _is_index(secid):
            continue
        snaps = (ent or {}).get('snaps') or []
        if len(snaps) < 30:
            continue
        closes = [_f(s.get('close')) for s in snaps]
        highs = [_f(s.get('high')) for s in snaps]
        lows = [_f(s.get('low')) for s in snaps]
        dates = [str(s.get('date') or '')[:10] for s in snaps]
        th = _th(secid)
        for i in range(1, len(snaps) - 5):
            d = dates[i]
            if not d or d < start or closes[i - 1] <= 0:
                continue
            chg = (closes[i] / closes[i - 1] - 1) * 100
            if chg < th or chg > th + 1.2:
                continue
            base = closes[i]
            if base <= 0:
                continue
            mx = max(highs[i + 1:i + 6])
            mn = min(lows[i + 1:i + 6])
            c5 = closes[i + 5]
            if mx <= 0 or mn <= 0 or c5 <= 0:
                continue
            ex = (mx / base - 1) * 100
            if ex > 60:
                continue
            rec = (ex, (mn / base - 1) * 100, (c5 / base - 1) * 100)
            prev_lu = (i >= 2 and closes[i - 2] > 0
                       and (closes[i - 1] / closes[i - 2] - 1) * 100 >= th)
            keys = [('全部', 'ALL'), ('板块', _board(secid)), ('年份', d[:4]),
                    ('连板', '连板' if prev_lu else '首板')]
            for nm, _sid in INDICES:
                v = (idx_daily.get(nm) or {}).get(d)
                if not v:
                    continue
                ichg, iret5 = v
                keys += [('%s当日' % nm,
                          '跌>1' if ichg < -1 else '跌0~1' if ichg < 0
                          else '涨0~1' if ichg <= 1 else '涨>1'),
                         ('%s5日' % nm, '指数5日涨' if iret5 > 0 else '指数5日跌')]
            for k in keys:
                groups.setdefault(k, []).append(rec)
            n_evt += 1

    print('涨停事件：%d 个（start=%s，池=714 只精选活跃股，非全市场）' % (n_evt, start))
    dims = [('全部', 'ALL'), ('板块', None), ('年份', None), ('连板', None)]
    for nm, _sid in INDICES:
        dims += [('%s当日' % nm, None), ('%s5日' % nm, None)]
    for dim, _fixed in dims:
        subs = sorted({v for (k, v) in groups if k == dim})
        if not subs:
            continue
        print('')
        print('== %s ==' % dim)
        for sub in subs:
            s = _stat(groups.get((dim, sub)) or [])
            if s:
                print('  ' + HDR % (sub, s['n'], s['p0'], s['p5'], s['p10'], s['mean'],
                                    s['med'], s['dd_med'], s['r5_med'], s['r5_pos']))
    res = {'start': start, 'events': n_evt,
           'groups': {'%s|%s' % k: _stat(v) for k, v in groups.items() if _stat(v)}}
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print('')
    print('落盘：%s' % OUT)


if __name__ == '__main__':
    main()
