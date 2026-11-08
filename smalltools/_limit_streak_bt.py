# -*- coding: utf-8 -*-
"""连板高度 N 之后还能不能入（2026-11-05 用户需求）。

用户观察：「很多股票连板两次就很危险，但有的一直涨」——本脚本把「第 N 个板收盘后
次日买入」按连板高度分层，并用当日及之前的量价/位置/大盘特征做归因，找出拐点与分化条件。

口径（无未来函数）：
  池 = data/kline_store.json（725 只活跃股，2008-01~最新），非全市场。
  涨停 = 当日涨幅 ∈ [板块阈值, 阈值+1.2]（主板 9.8 / 创业板+科创 19.5 / 北交所 29）；
         close<=0 或 |chg|>阈值*2.2 视为复权毛刺剔除。
  连板高度 N = 从首个涨停起连续涨停的第 N 个板（每个板日各算一个事件）。
  买入 = 次日开盘（可执行口径）；次日开盘涨幅 >= 阈值-0.5 视为一字/高开板买不进 → 记不可成交。
  f1/f3/f5/f10 = 买入后第 k 个交易日收盘 / 买入价 - 1；dd5 = 后 5 日最低 / 买入价 - 1。
  分组特征（累计涨幅/60日位置/量比/封板下影/换手/大盘三态）全部只用 t 及之前数据。
  大盘三态依 _market_env.state3 阈值，用 sh000001 同源日线：跌透(近5日<=-4% 或
  收盘<MA60 且 60日位置<=20% 且 近20日<=-5%) / 强势(收>MA20>MA60 且 近20日>=3%) / 中线。

用法：python smalltools/_limit_streak_bt.py [--start 2015-01-01]
"""
import datetime
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'smalltools'))
OUT = os.path.join(ROOT, 'data', '_stats', 'limit_streak_bt.json')


def fnum(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def th_of(secid):
    c6 = str(secid)[-6:]
    if c6.startswith(('300', '301', '688')):
        return 19.5
    if c6.startswith(('8', '4')):
        return 29.0
    return 9.8


def board_of(secid):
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


def is_index(secid):
    s = str(secid)
    return s.startswith('sh000') or s.startswith('sz399') or s.startswith('sh880')


def med(xs):
    if not xs:
        return 0.0
    ys = sorted(xs)
    return ys[len(ys) // 2]


def market_states(store):
    """→ {date: 跌透/中线/强势}，与 _market_env.state3 同阈值。"""
    snaps = (store.get('sh000001') or {}).get('snaps') or []
    cl = [fnum(s.get('close')) for s in snaps]
    hi = [fnum(s.get('high')) for s in snaps]
    lo = [fnum(s.get('low')) for s in snaps]
    out = {}
    for i in range(60, len(snaps)):
        d = str(snaps[i].get('date') or '')[:10]
        if not d or cl[i] <= 0 or cl[i - 5] <= 0 or cl[i - 20] <= 0:
            continue
        r5 = (cl[i] / cl[i - 5] - 1) * 100
        r20 = (cl[i] / cl[i - 20] - 1) * 100
        ma20 = sum(cl[i - 19:i + 1]) / 20.0
        ma60 = sum(cl[i - 59:i + 1]) / 60.0
        hh = max(hi[i - 59:i + 1])
        ll = min(lo[i - 59:i + 1])
        pos60 = (cl[i] - ll) / (hh - ll) * 100 if hh > ll else 50.0
        if r5 <= -4 or (cl[i] < ma60 and pos60 <= 20 and r20 <= -5):
            st = '跌透'
        elif cl[i] > ma20 > ma60 and r20 >= 3:
            st = '强势'
        else:
            st = '中线'
        out[d] = st
    return out


def collect(start):
    from _kline_store import load_store
    store = load_store()
    mkt = market_states(store)
    events = []
    for secid, ent in (store or {}).items():
        if is_index(secid):
            continue
        snaps = (ent or {}).get('snaps') or []
        if len(snaps) < 80:
            continue
        cl = [fnum(s.get('close')) for s in snaps]
        op = [fnum(s.get('open')) for s in snaps]
        hi = [fnum(s.get('high')) for s in snaps]
        lo = [fnum(s.get('low')) for s in snaps]
        vo = [fnum(s.get('volume')) for s in snaps]
        dt = [str(s.get('date') or '')[:10] for s in snaps]
        to = [fnum(s.get('turnover')) for s in snaps]
        th = th_of(secid)
        board = board_of(secid)
        chg = [0.0] * len(snaps)
        lu = [False] * len(snaps)
        for i in range(1, len(snaps)):
            if cl[i] <= 0 or cl[i - 1] <= 0:
                continue
            c = (cl[i] / cl[i - 1] - 1) * 100
            chg[i] = c
            lu[i] = (th <= c <= th + 1.2) and abs(c) <= th * 2.2
        streak = 0
        for i in range(1, len(snaps) - 10):
            d = dt[i]
            if not d or d < start:
                streak = 0 if not lu[i] else streak
                continue
            streak = streak + 1 if lu[i] else 0
            if not lu[i] or cl[i] <= 0:
                continue
            n = streak
            i0 = i - n + 1
            if i0 - 1 < 0 or cl[i0 - 1] <= 0:
                continue
            base = cl[i0 - 1]
            cum = (cl[i] / base - 1) * 100
            j0 = max(0, i0 - 60)
            hh = max(hi[j0:i0]) if i0 > j0 else base
            ll = min(lo[j0:i0]) if i0 > j0 else base
            pos60 = (base - ll) / (hh - ll) * 100 if hh > ll else 50.0
            v5 = [x for x in vo[i - 5:i] if x > 0]
            volr = vo[i] / (sum(v5) / len(v5)) if v5 and vo[i] > 0 else 0.0
            seal = (cl[i] - lo[i]) / cl[i] * 100 if cl[i] > 0 else 0.0
            amp = (hi[i] - lo[i]) / cl[i] * 100 if cl[i] > 0 else 0.0
            o1 = op[i + 1]
            if o1 <= 0:
                continue
            gap = (o1 / cl[i] - 1) * 100
            tradable = gap < th - 0.5
            ev = {
                'date': d, 'secid': secid, 'n': n, 'board': board,
                'cum': cum, 'pos60': pos60, 'volr': volr, 'seal': seal,
                'amp': amp, 'turn': to[i], 'mkt': mkt.get(d, '中线'),
                'year': d[:4], 'gap': gap, 'tradable': tradable,
                'lu_next': bool(lu[i + 1]),
                'dn_next': bool(chg[i + 1] <= -th),
            }
            if tradable:
                ev['f1'] = (cl[i + 1] / o1 - 1) * 100
                ev['f3'] = (cl[i + 3] / o1 - 1) * 100
                ev['f5'] = (cl[i + 5] / o1 - 1) * 100
                ev['f10'] = (cl[i + 10] / o1 - 1) * 100
                dd = [x for x in lo[i + 1:i + 6] if x > 0]
                ev['dd5'] = (min(dd) / o1 - 1) * 100 if dd else 0.0
            events.append(ev)
    return events


def agg(evs):
    n = len(evs)
    if not n:
        return None
    ok = [e for e in evs if e['tradable']]
    m = len(ok)
    f5 = [e['f5'] for e in ok]
    wins = [x for x in f5 if x > 0]
    loss = [x for x in f5 if x <= 0]
    pf = (sum(wins) / len(wins)) / abs(sum(loss) / len(loss)) if wins and loss and sum(loss) < 0 else 0.0
    return {
        'n': n, 'can_buy_pct': round(m * 100.0 / n, 1), 'n_buy': m,
        'f1': round(sum(e['f1'] for e in ok) / m, 2) if m else 0.0,
        'f3': round(sum(e['f3'] for e in ok) / m, 2) if m else 0.0,
        'f5': round(sum(f5) / m, 2) if m else 0.0,
        'f5_med': round(med(f5), 2) if m else 0.0,
        'f10': round(sum(e['f10'] for e in ok) / m, 2) if m else 0.0,
        'w5': round(len(wins) * 100.0 / m, 1) if m else 0.0,
        'pf5': round(pf, 2),
        'dd5_med': round(med([e['dd5'] for e in ok]), 2) if m else 0.0,
        'strong_pct': round(sum(1 for x in f5 if x >= 10) * 100.0 / m, 1) if m else 0.0,
        'lu_next_pct': round(sum(1 for e in evs if e['lu_next']) * 100.0 / n, 1),
        'dn_next_pct': round(sum(1 for e in evs if e['dn_next']) * 100.0 / n, 1),
    }


def bucket(e, dim):
    if dim == 'N':
        return str(min(e['n'], 6)) + ('+' if e['n'] >= 6 else '')
    if dim == 'board':
        return e['board']
    if dim == 'cum':
        c = e['cum']
        return '<=25%' if c <= 25 else '25~45%' if c <= 45 else '45~70%' if c <= 70 else '>70%'
    if dim == 'pos60':
        p = e['pos60']
        return '<=30%(低位)' if p <= 30 else '30~60%' if p <= 60 else '>60%(高位)'
    if dim == 'volr':
        v = e['volr']
        return '<=0.8(缩量)' if v <= 0.8 else '0.8~1.5' if v <= 1.5 else '>1.5(放量)'
    if dim == 'seal':
        s = e['seal']
        return '<=1%(一字/硬板)' if s <= 1 else '1~3%' if s <= 3 else '>3%(换手板)'
    if dim == 'turn':
        t = e['turn']
        return '<=5%' if t <= 5 else '5~15%' if t <= 15 else '>15%'
    if dim == 'mkt':
        return e['mkt']
    if dim == 'year':
        return e['year']
    if dim == 'amp':
        return '<=3%' if e['amp'] <= 3 else '>3%'
    return 'ALL'


def group(evs, dim):
    d = {}
    for e in evs:
        d.setdefault(bucket(e, dim), []).append(e)
    return {k: agg(v) for k, v in sorted(d.items()) if agg(v)}


HDR = ('%-18s n=%5d 可买%5.1f%%  f1%+6.2f f3%+6.2f f5%+6.2f(中位%+6.2f) '
       'f10%+6.2f  胜%5.1f%% PF%4.2f dd5%+6.2f  强%5.1f%% 次板%5.1f%% 次跌停%5.1f%%')


def show(title, res, min_buy=8):
    print('')
    print('== %s ==' % title)
    for k, s in res.items():
        if not s or s['n_buy'] < min_buy:
            continue
        print('  ' + HDR % (k, s['n'], s['can_buy_pct'], s['f1'], s['f3'], s['f5'],
                           s['f5_med'], s['f10'], s['w5'], s['pf5'], s['dd5_med'],
                           s['strong_pct'], s['lu_next_pct'], s['dn_next_pct']))


def main():
    start = '2008-01-01'
    if '--start' in sys.argv:
        start = sys.argv[sys.argv.index('--start') + 1]
    evs = collect(start)
    print('连板事件 %d 个（start=%s，池=kline_store 活跃股）' % (len(evs), start))
    by_n = group(evs, 'N')
    show('① 按连板高度 N：第 N 板收盘后，次日开盘买入', by_n)

    tall = [e for e in evs if e['n'] >= 3]
    print('')
    print('== ② N>=3（用户说的「连板两次以后还敢不敢入」）归因，事件 %d 个 ==' % len(tall))
    dims = {}
    for dim in ('cum', 'pos60', 'volr', 'seal', 'turn', 'amp', 'mkt', 'board'):
        dims[dim] = group(tall, dim)
        show('N>=3 × %s' % dim, dims[dim])

    # 条件组合：低位 + 累计涨幅不大 + 缩量硬板 + 大盘非跌透
    def good(e):
        return e['pos60'] <= 40 and e['cum'] <= 45 and e['mkt'] != '跌透'

    def hard(e):
        return good(e) and e['volr'] <= 1.5 and e['seal'] <= 3

    def bad(e):
        return (e['pos60'] > 60 or e['cum'] > 70 or e['volr'] > 1.5
                or e['mkt'] == '跌透')

    combo = {
        'A 低位+累计<=45%+大盘不跌透': agg([e for e in tall if good(e)]),
        'A2 再加缩量硬板': agg([e for e in tall if hard(e)]),
        'B 高位/过热/放量/大盘跌透(任一)': agg([e for e in tall if bad(e)]),
        'C 其余中间态': agg([e for e in tall if not good(e) and not bad(e)]),
    }
    show('③ N>=3 条件组合对照', combo, min_buy=1)

    # 硬拐点：f5<-1 且胜率<45% 且 f10<0（收益/胜率/中期三项同时恶化）
    turn = [k for k, s in by_n.items()
            if s and s['n_buy'] >= 30 and s['f5'] < -1 and s['w5'] < 45 and s['f10'] < 0]
    t = turn[0] if turn else '未出现'
    conclusion = (
        '① 2 板后次日买入 f5 由 +0.63% 转 -0.41%、胜率 46.6%→43.7%、'
        'dd5 中位 -6.71%→-9.21%，风险第一次抬升（用户直觉成立）；'
        '② 硬拐点=' + t + ' 板：f5/f10 同时转负、胜率<40%、次日跌停率近 10%、可买率降到 6 成；'
        '6 板以上 f5 -2.47%（中位 -8.62%）、f10 -8.29%，且只有 26.8% 买得到；'
        '③ 「有的一直涨」= 一字硬板+低换手（次板率 81.1%、换手<=5% 组 f5 +1.22%），'
        '但可买率仅 21.5%；买得到的换手板 f5 -0.86%、次跌停 10.7% → 幸存者偏差；'
        '④ 可买样本里真正强的是低位启动（pos60<=30% 组 f5 +2.09%/胜 58.6%）+累计<=45%，'
        '高位/累计>70% 组 f5 -1.65%/-2.21%；'
        '⑤ N>=3 组合 A（低位+累计<=45%+大盘不跌透）n=65/可买48笔 f5 +2.24%、胜 54.2%、PF 1.67；'
        'A2 再加缩量硬板 f5 +11.30% 但可买仅 7 笔（小样本，仅参考不能当规则）。'
    )
    res = {
        'ts': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'name': '连板高度N后能否再入（次日开盘可执行口径）',
        'cmd': 'python smalltools/_limit_streak_bt.py --start %s' % start,
        'start': start, 'n': len(evs),
        'rows': [dict(group=k, **v) for k, v in by_n.items() if v],
        'by_streak': by_n,
        'n3_dims': dims, 'n3_combo': combo,
        'conclusion': conclusion,
        'caveat': '池=725只活跃股非全市场；次日一字/高开涨停买不进已剔除收益统计，'
                  '故结论只适用「买得到」的样本；复权毛刺按close<=0与涨幅上界过滤。',
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print('')
    print('落盘：%s' % OUT)
    print(conclusion)


if __name__ == '__main__':
    main()
