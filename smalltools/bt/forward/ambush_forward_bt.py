# -*- coding: utf-8 -*-
"""雷达四路「共振」历史前向收益（2026-11-05，用户 #4）。

雷达 = 抄底 / ETF持仓低位 / 高息 / ETF低吸 四路聚合（`ambush_rank.py`）。
本脚本把这四路规则在历史上**逐日重放**，统计「命中 ≥2 路」的共振样本在
短线(5日) / 中线(20日) / 长线(60日) 的胜率、盈亏比与分档（良好/优秀/出色）。

口径（无未来函数；信号只用 t 及之前数据）：
  抄底   = 连跌≥5，或（连跌≥4 且 近5日≤-12% 且 RSI6≤25）
  ETF持仓低位 = code 在 `_etf_holdings.json` 成分名单 且 当日 pos60≤25
  高息   = code 在 `_dividend_watch.json` 名单 且 当日 pos60≤30（只低吸不追高）
  ETF低吸 = code 在 ETF 成分名单 且 当日跌幅≤-3%（回踩）
  共振   = 命中路数 ≥2；买入价 = 当日收盘（次日开盘另有偏差，这里保守用收盘）
  f5/f20/f60 = 持有 N 日收盘 / 买入价 - 1；胜率 = 收益>0 占比；
  盈亏比 = 平均盈利 / |平均亏损|；分档 = ≥3% 良好 / ≥5% 优秀 / ≥10% 出色。

⚠ 限制：ETF 成分与高息名单用的是**当前快照**（`_etf_holdings.json` 2026-09、
  `_dividend_watch.json` 2026-11-04），回看历史存在**幸存者/前视偏差**；
  抄底路可完整重放。结论只作方向参考，不能当严格样本外回测。

用法：python smalltools/ambush_forward_bt.py [--start 2018-01-01]
"""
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

import datetime
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, 'smalltools'))
OUT = os.path.join(ROOT, 'data', 'stats', 'ambush_forward_bt.json')

from first_limit.limit_streak_hint import is_index, norm_code  # noqa: E402


def f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def med(xs):
    ys = sorted(xs)
    return ys[len(ys) // 2] if ys else 0.0


def etf_codes():
    try:
        d = json.load(open(os.path.join(ROOT, 'data', '_etf_holdings.json'), encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return set()
    out = set()
    for fund in d.get('funds') or []:
        for it in fund.get('top') or []:
            c = str(it.get('code') or '').strip()
            if c:
                out.add(norm_code(c))
    for c in (d.get('stocks') or {}):
        out.add(norm_code(c))
    return out


def div_codes():
    try:
        d = json.load(open(os.path.join(ROOT, 'data', 'picks', '_dividend_watch.json'), encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return set()
    return {norm_code(r.get('code')) for r in (d.get('rows') or []) if r.get('code')}


def rsi6(cl, i):
    if i < 6:
        return 50.0
    gain = loss = 0.0
    for k in range(i - 5, i + 1):
        d = cl[k] - cl[k - 1]
        if d > 0:
            gain += d
        else:
            loss -= d
    if loss <= 0:
        return 100.0
    rs = (gain / 6.0) / (loss / 6.0)
    return 100.0 - 100.0 / (1.0 + rs)


def stats(xs):
    xs = [x for x in xs if isinstance(x, (int, float)) and abs(x) <= 300]
    n = len(xs)
    if not n:
        return None
    win = [x for x in xs if x > 0]
    loss = [x for x in xs if x <= 0]
    pf = (sum(win) / len(win)) / abs(sum(loss) / len(loss)) if win and loss and sum(loss) < 0 else 0.0
    return {
        'n': n,
        'mean': round(sum(xs) / n, 2),
        'med': round(med(xs), 2),
        'win': round(len(win) * 100.0 / n, 1),
        'pf': round(pf, 2),
        'good3': round(sum(1 for x in xs if x >= 3) * 100.0 / n, 1),
        'exc5': round(sum(1 for x in xs if x >= 5) * 100.0 / n, 1),
        'sup10': round(sum(1 for x in xs if x >= 10) * 100.0 / n, 1),
    }


def main():
    start = '2018-01-01'
    if '--start' in sys.argv:
        start = sys.argv[sys.argv.index('--start') + 1]
    from kline.kline_store import load_store
    store = load_store()
    etf, div = etf_codes(), div_codes()
    rows = {}
    n_scan = 0
    for secid, ent in (store or {}).items():
        if is_index(secid):
            continue
        snaps = (ent or {}).get('snaps') or []
        if len(snaps) < 90:
            continue
        cl = [f(s.get('close')) for s in snaps]
        hi = [f(s.get('high')) for s in snaps]
        lo = [f(s.get('low')) for s in snaps]
        dt = [str(s.get('date') or '')[:10] for s in snaps]
        in_etf = secid in etf
        in_div = secid in div
        if not (in_etf or in_div):
            continue
        down = 0
        for i in range(80, len(snaps) - 61):
            d = dt[i]
            if d < start or cl[i] <= 0 or cl[i - 1] <= 0:
                continue
            chg = (cl[i] / cl[i - 1] - 1) * 100
            down = down + 1 if chg < 0 else 0
            n_scan += 1
            hh = max(hi[i - 59:i + 1])
            ll = min(lo[i - 59:i + 1])
            pos60 = (cl[i] - ll) / (hh - ll) * 100 if hh > ll else 50.0
            seg5 = (cl[i] / cl[i - 5] - 1) * 100 if cl[i - 5] > 0 else 0.0
            dip = down >= 5 or (down >= 4 and seg5 <= -12 and rsi6(cl, i) <= 25)
            etf_low = in_etf and pos60 <= 25
            div_low = in_div and pos60 <= 30
            etf_dip = in_etf and chg <= -3
            hits = int(dip) + int(etf_low) + int(div_low) + int(etf_dip)
            if hits < 2:
                continue
            buy = cl[i]
            r = {
                'date': d, 'code': secid, 'hits': hits,
                'dip': dip, 'etf_low': etf_low, 'div_low': div_low, 'etf_dip': etf_dip,
                'f5': (cl[i + 5] / buy - 1) * 100,
                'f20': (cl[i + 20] / buy - 1) * 100,
                'f60': (cl[i + 60] / buy - 1) * 100,
            }
            key = (hits, d[:4])
            rows.setdefault(key, []).append(r)
            rows.setdefault((hits, 'ALL'), []).append(r)
            rows.setdefault((0, 'ALL'), []).append(r)

    res = {'ts': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
           'name': '雷达四路共振历史前向收益',
           'cmd': 'python smalltools/ambush_forward_bt.py --start %s' % start,
           'start': start, 'etf_pool': len(etf), 'div_pool': len(div),
           'scanned': n_scan, 'rows': [], 'by_year': {}}
    print('ETF名单 %d 只 / 高息名单 %d 只 / 扫描 %d 个股票-日' % (len(etf), len(div), n_scan))
    hdr = ('%-8s n=%5d  短线5日 均%+6.2f%% 中位%+6.2f%% 胜%5.1f%% PF%4.2f 良好%5.1f%% 优秀%5.1f%%  |'
           '  20日 均%+6.2f%% 胜%5.1f%% PF%4.2f  |  60日 均%+7.2f%% 胜%5.1f%% PF%4.2f')
    for hits in (2, 3, 4):
        group = rows.get((hits, 'ALL')) or []
        if len(group) < 8:
            continue
        s5 = stats([r['f5'] for r in group])
        s20 = stats([r['f20'] for r in group])
        s60 = stats([r['f60'] for r in group])
        if not (s5 and s20 and s60):
            continue
        print(hdr % ('共振%d路' % hits, s5['n'], s5['mean'], s5['med'], s5['win'], s5['pf'],
                     s5['good3'], s5['exc5'], s20['mean'], s20['win'], s20['pf'],
                     s60['mean'], s60['win'], s60['pf']))
        res['rows'].append({'hits': hits, 'f5': s5, 'f20': s20, 'f60': s60})
    # 分年稳定性（共振≥2 合并）
    allr = rows.get((0, 'ALL')) or []
    years = sorted({r['date'][:4] for r in allr})
    for y in years:
        g = [r for r in allr if r['date'][:4] == y]
        s5 = stats([r['f5'] for r in g])
        s20 = stats([r['f20'] for r in g])
        if s5 and s20 and s5['n'] >= 20:
            res['by_year'][y] = {'f5': s5, 'f20': s20}
            print('  %s n=%4d 5日%+6.2f%%(胜%4.1f%%) 20日%+6.2f%%(胜%4.1f%%)'
                  % (y, s5['n'], s5['mean'], s5['win'], s20['mean'], s20['win']))
    s5 = stats([r['f5'] for r in allr])
    s20 = stats([r['f20'] for r in allr])
    s60 = stats([r['f60'] for r in allr])
    res['all'] = {'f5': s5, 'f20': s20, 'f60': s60}
    res['conclusion'] = (
        '共振样本总计 %d；短线5日 胜率%s%%/PF%s/良好%s%%，20日 胜率%s%%/PF%s，60日 胜率%s%%/PF%s。'
        '⚠ ETF成分与高息名单为当前快照，历史重放含幸存者/前视偏差，结论仅作方向参考。'
        % (len(allr), s5['win'], s5['pf'], s5['good3'], s20['win'], s20['pf'],
           s60['win'], s60['pf']) if (s5 and s20 and s60) else '样本不足'
    )
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print('')
    print(res['conclusion'])
    print('落盘：%s' % OUT)


if __name__ == '__main__':
    main()
