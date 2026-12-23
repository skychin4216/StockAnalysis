# -*- coding: utf-8 -*-
"""PC 当日股池埋伏结果 + 各来源买卖点准确率统计（2026-12-23 用户诉求）。

把 PC 已落地的各来源埋伏结果聚合成一份 `data/ambush_source_stats.json`，
供远程页「股池埋伏结果」一行推送到 APK；同时给出各来源 D+5 胜率/均值/盈亏比排名，
便于后续多引用准确率高的来源。

来源：股池埋伏/雷达TOP10、共振埋伏、抄底、ETF、高息、因子、龙头、板块，
以及扫描股票池五条件（波段低吸/波段高抛/上升优先/下降优先/wave谷双拐）的 PC 镜像 A/B。
用法：python smalltools/ambush/ambush_source_stats.py
"""
import glob
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, 'data', 'ambush_source_stats.json')


def _load(rel, default=None):
    p = os.path.join(ROOT, rel) if not os.path.isabs(rel) else rel
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return default


def _norm(raw):
    s = str(raw or '').strip().lower()
    d = ''.join(ch for ch in s if ch.isdigit())[-6:]
    if len(d) != 6:
        return ''
    if s.startswith('sh') or s.endswith('.sh') or d[0] in '569':
        return 'sh' + d
    if s.startswith('bj') or s.endswith('.bj') or d[0] in '48':
        return 'bj' + d
    return 'sz' + d


def _row(code, name='', price=0.0, date=''):
    return {'code': _norm(code), 'name': name or _norm(code)[-6:],
            'price': float(price or 0), 'date': str(date or '')[:10]}


def today_sources():
    """各来源当日埋伏名单（全本地已落地数据）。"""
    out = {}

    def add(key, rows):
        seen, arr = set(), []
        for r in rows:
            c = r.get('code')
            if c and c not in seen:
                seen.add(c)
                arr.append(r)
        out[key] = arr

    # 股池埋伏 / 雷达TOP10
    a5 = _load('data/picks/ambush_top5.json') or {}
    add('股池埋伏(雷达TOP10)', [_row(x.get('code') or x.get('secid'), x.get('name'),
                                 x.get('price'), a5.get('generated_at')) for x in (a5.get('items') or [])])
    # 共振埋伏
    ra = _load('data/picks/resonance_ambush.json') or {}
    rrows = []
    for g in (ra.get('groups') or []):
        for x in (g.get('items') or g.get('hits') or []):
            rrows.append(_row(x.get('code'), x.get('name'), x.get('price') or x.get('close'), ra.get('updated')))
    for x in (ra.get('watching') or []):
        rrows.append(_row(x.get('code'), x.get('name'), x.get('price') or x.get('close'), ra.get('updated')))
    add('共振埋伏', rrows)
    # 抄底（ambush_rank 真实源 = data/dip_rebound_pick.json 的 rows）
    dip = _load('data/dip_rebound_pick.json') or _load('data/picks/dip_rebound_pick.json') or {}
    drows = dip.get('picks') or dip.get('rows') or dip.get('candidates') or []
    add('抄底', [_row(x.get('code'), x.get('name'), x.get('price') or x.get('close'),
                      dip.get('generated_at') or dip.get('as_of') or dip.get('asof'))
                 for x in drows if isinstance(x, dict)])
    # ETF（gate 不通过时 signal_today 为空属正常空仓）
    etf = _load('data/picks/etf_live_picks.json') or {}
    erows = etf.get('signal_today') or etf.get('picks') or etf.get('items') or etf.get('rows') or []
    add('ETF', [_row(x.get('code'), x.get('name'), x.get('price'), etf.get('as_of')) for x in erows if isinstance(x, dict)])
    # 高息
    div = _load('data/picks/dividend_selection.json') or {}
    add('高息', [_row(x.get('code'), x.get('name'), x.get('price'), div.get('updated')) for x in (div.get('picks') or [])])
    # 因子
    frows = []
    for p in sorted(glob.glob(os.path.join(ROOT, 'data', '*factor*.json')) +
                    glob.glob(os.path.join(ROOT, 'data', 'picks', '*factor*.json')))[-3:]:
        fdoc = _load(p) or {}
        for x in (fdoc.get('picks') or fdoc.get('rows') or fdoc.get('items') or []):
            if isinstance(x, dict):
                frows.append(_row(x.get('code'), x.get('name'), x.get('price'), fdoc.get('asof')))
    add('因子', frows)
    # 龙头
    dh = _load('data/dragon_head.json') or {}
    lrows = list(dh.get('short_picks') or [])
    for sector, arr in (dh.get('leaders_by_sector') or {}).items():
        for x in (arr if isinstance(arr, list) else []):
            lrows.append(x if isinstance(x, dict) else {'code': x})
    add('龙头', [_row(x.get('code'), x.get('name'), x.get('price'), dh.get('asof')) for x in lrows if isinstance(x, dict)])
    # 板块
    ip = _load('data/picks/inst_pool.json') or {}
    add('板块', [_row(x.get('code'), x.get('name'), x.get('price'), ip.get('asof')) for x in (ip.get('rows') or [])])
    return out


def hist_from_reviews():
    """从 signal_review_*.json + pick_round_ledger.jsonl 用本地日线补算 D+5，按 source 统计。"""
    from push import pick_quality_gate as PQG
    agg = {}
    seen = set()

    def _add(src, code, day, entry):
        full = _norm(code)
        snaps = PQG._merge_snaps(full, None)
        if not snaps or len(snaps) < 10:
            return
        idx = max((i for i, s in enumerate(snaps) if str(s.get('date') or '')[:10] <= str(day)[:10]), default=-1)
        if idx < 0 or idx + 5 >= len(snaps):
            return                      # 未结算，不计入
        base = float(entry or 0) or float(snaps[idx].get('close') or 0)
        if base <= 0:
            return
        key = (full, str(day)[:10], round(base, 3), src)
        if key in seen:
            return
        seen.add(key)
        v = (float(snaps[idx + 5].get('close') or 0) / base - 1) * 100
        a = agg.setdefault(src, {'n': 0, 'win': 0, 'sum': 0.0, 'gains': [], 'losses': []})
        a['n'] += 1
        a['win'] += 1 if v > 0 else 0
        a['sum'] += v
        (a['gains'] if v > 0 else a['losses']).append(v)

    for p in sorted(glob.glob(os.path.join(ROOT, 'data', 'stats_archive', 'signal_review_*.json'))):
        for r in ((_load(p) or {}).get('rows') or []):
            _add(r.get('source'), r.get('code'), str(r.get('time') or '')[:10], r.get('entry'))
    lp = os.path.join(ROOT, 'data', 'selection_records', 'engine_live', 'pick_round_ledger.jsonl')
    if os.path.isfile(lp):
        for ln in open(lp, encoding='utf-8').read().splitlines()[-300:]:
            try:
                d = json.loads(ln)
            except Exception:  # noqa: BLE001
                continue
            for x in (d.get('picks') or []):
                _add(x.get('source') or 'WBO主循环', x.get('code'), d.get('asof'), x.get('price'))
    return agg


def _summary(a):
    if not a or a['n'] <= 0:
        return {'n': 0, 'win5_pct': None, 'avg5_pct': None, 'pf': None, 'reliable': False}
    wins = a['gains']
    losses = a['losses']
    avg_up = sum(wins) / len(wins) if wins else 0.0
    avg_dn = abs(sum(losses) / len(losses)) if losses else 0.0
    pf = round(avg_up / avg_dn, 2) if avg_dn > 1e-9 else None
    return {'n': a['n'], 'win5_pct': round(100.0 * a['win'] / a['n'], 1),
            'avg5_pct': round(a['sum'] / a['n'], 2), 'pf': pf,
            'reliable': a['n'] >= 8}


def scan_conditions(names=('波段低吸', '波段高抛', '上升优先', '下降优先', 'wave谷双拐'),
                    max_codes=120, lookback=120):
    """PC 镜像扫描股票池五条件的近 120 日 D+5 胜率（全本地日线，仅作同口径对照）。"""
    try:
        from kline import kline_store as KS
        from push import pick_quality_gate as PQG
        from resonance import resonance_gate as RG
    except Exception:  # noqa: BLE001
        return {}
    try:
        codes = list((_load('data/qmt_bridge/kline_export.json') or {}).get('bars') or {})
    except Exception:  # noqa: BLE001
        codes = []
    codes = [_norm(x) for x in codes if not str(x).startswith(('000001', '399'))]
    codes = [x for x in codes if x][:max_codes]
    agg = {k: {'n': 0, 'win': 0, 'sum': 0.0, 'gains': [], 'losses': []} for k in names}
    for code in codes:
        snaps = PQG._merge_snaps(code, None)[-lookback - 25:]
        if len(snaps) < 80:
            continue
        cl = [float(s.get('close') or 0) for s in snaps]
        hi = [float(s.get('high') or 0) for s in snaps]
        lo = [float(s.get('low') or 0) for s in snaps]
        if min(cl) <= 0:
            continue
        vol = [float(s.get('volume') or 0) for s in snaps]
        obv = [0.0] * len(cl)
        for i in range(1, len(cl)):
            obv[i] = obv[i - 1] + (vol[i] if cl[i] > cl[i - 1] else (-vol[i] if cl[i] < cl[i - 1] else 0))
        buy_m, _sell_m = RG.res_maps(snaps[-120:])
        for t in range(25, len(cl) - 6):
            w = cl[t - 20:t]
            ma, sd = sum(w) / 20, (sum((x - sum(w) / 20) ** 2 for x in w) / 20) ** 0.5
            if sd <= 1e-9:
                continue
            up, dn = ma + 2 * sd, ma - 2 * sd
            hh20, ll20 = max(hi[t - 10:t + 1]), min(lo[t - 10:t + 1])
            wr = (hh20 - cl[t]) / (hh20 - ll20) * 100 if hh20 > ll20 else 50
            ma5, ma20, ma60 = sum(cl[t - 4:t + 1]) / 5, ma, sum(cl[t - 59:t + 1]) / 60
            hit = {
                '波段低吸': cl[t] <= dn * 1.01 and wr >= 75,
                '波段高抛': cl[t] >= up * 0.99 and wr <= 25,
                '上升优先': ma5 > ma20 > ma60 and cl[t] > ma5,
                '下降优先': ma5 < ma20 < ma60 and cl[t] < ma5,
                'wave谷双拐': (cl[t - 1] <= dn and cl[t] > dn and obv[t] > obv[t - 1]
                               and obv[t - 1] <= min(obv[t - 4:t]) and buy_m.get(t, 0) >= 3),
            }
            d5 = (cl[t + 5] / cl[t] - 1) * 100
            for k, ok in hit.items():
                if not ok:
                    continue
                a = agg[k]
                a['n'] += 1
                a['win'] += 1 if d5 > 0 else 0
                a['sum'] += d5
                (a['gains'] if d5 > 0 else a['losses']).append(d5)
    return {k: _summary(v) for k, v in agg.items()}


def main():
    today = today_sources()
    hist = hist_from_reviews()
    cond = scan_conditions()
    asof = time.strftime('%Y-%m-%d')
    sources = []
    for name, rows in today.items():
        st = _summary(hist.get(name) or {})
        sources.append({'name': name, 'today_n': len(rows), 'today': rows[:20],
                        'hist': st, 'score': (st['win5_pct'] or 0) * (1 if st['reliable'] else 0.5)})
    for name, st in cond.items():
        sources.append({'name': '扫描股票池·' + name, 'today_n': 0, 'today': [],
                        'hist': st, 'score': (st['win5_pct'] or 0) * (1 if st['reliable'] else 0.5)})
    ranked = sorted(sources, key=lambda x: (-x['score'], -x['hist']['n']))
    doc = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'asof': asof,
           'name': 'PC当日股池埋伏结果 + 各来源准确率',
           'cmd': 'python smalltools/ambush/ambush_source_stats.py',
           'sources': sources,
           'ranking': [{'name': x['name'], 'today_n': x['today_n'],
                        'win5_pct': x['hist']['win5_pct'],
                        'avg5_pct': x['hist']['avg5_pct'], 'pf': x['hist']['pf'],
                        'n': x['hist']['n'], 'reliable': x['hist']['reliable']} for x in ranked],
           'recommendation': ('优先引用：' + '、'.join(x['name'] for x in ranked[:3] if x['hist']['reliable']))
                             if any(x['hist']['reliable'] for x in ranked) else '可靠样本(n≥8)不足，仅作观察',
           'note': '今日名单=PC本地已落地埋伏产物；历史胜率=signal_review已结算D+5（n<8标仅参考）；'
                   '扫描股票池五条件为PC同口径镜像（本地日线，非APK实时扫描）。'}
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('asof', asof, 'sources', len(sources))
    for r in doc['ranking']:
        print('  %-28s n=%-5s win5=%-6s avg5=%-7s pf=%-5s %s' % (
            r['name'], r['n'], r['win5_pct'], r['avg5_pct'], r['pf'],
            '' if r['reliable'] else '(仅参考)'))
    print('推荐', doc['recommendation'])
    print('->', OUT)


if __name__ == '__main__':
    main()
