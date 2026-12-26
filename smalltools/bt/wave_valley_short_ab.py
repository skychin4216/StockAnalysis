# -*- coding: utf-8 -*-
"""wave谷双拐接入短线 WBO 的组合级配对 A/B（2026-12-24）。

问题：⑫wave谷双拐 在 `bt/ambush_compare_bt.py` 全池统计里胜率 56.7%/PF1.35 最优，
但**接入短线 usecase 能否提升**必须用生产链验证（短线每轮只取 5 只，候选常常不足）。

口径（同数据、同候选、只差加分）：
  1. 每个 asof 调一次生产 `wbo/wbo_short.py::scan_short(store, asof, max_items=999)`，
     `WBO_WAVE_VALLEY_BONUS=20` 使 `extra.wave_valley_bonus` 带上加分；
  2. 基线 top5 = 按 `score - wave_valley_bonus` 排序；处理组 top5 = 按 `score` 排序；
     两组候选完全相同 → 真正的配对 A/B，不受扫描随机性影响；
  3. 历史锚点回测需绕过「K线必须到当日」推送硬门槛（monkeypatch 该模块 check）；
  4. 前向：信号日(asof)收盘入场，D+1~D+5 最高/最低、D+5 收盘收益（同 ambush_compare_bt）。

输出：data/stats_archive/wave_valley_short_ab.json
用法：python smalltools/bt/wave_valley_short_ab.py --start 2023-01-01 --step 10
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(ROOT, 'smalltools'), ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, 'data', 'stats_archive', 'wave_valley_short_ab.json')
os.environ.setdefault('WBO_WAVE_VALLEY_BONUS', '20')


def _fwd(store, code, asof, n=5):
    """asof 收盘入场 → 未来 n 根的最高/最低/末根收盘收益（%）。"""
    sn = [s for s in ((store.get(code) or {}).get('snaps') or [])
          if float(s.get('close') or 0) > 0]
    idx = -1
    for i, s in enumerate(sn):
        if str(s.get('date') or '')[:10] <= asof:
            idx = i
    if idx < 0 or idx + n >= len(sn):
        return None
    base = float(sn[idx]['close'])
    if base <= 0:
        return None
    fut = sn[idx + 1:idx + 1 + n]
    hi = max(float(x.get('high') or x.get('close') or 0) for x in fut)
    lo = min(float(x.get('low') or x.get('close') or base) for x in fut)
    close5 = float(fut[-1]['close'])
    return {'d5': (close5 / base - 1) * 100.0,
            'maxhi': (hi / base - 1) * 100.0,
            'minlo': (lo / base - 1) * 100.0}


def _agg(vals):
    vals = [x for x in vals if x is not None]
    if not vals:
        return {'n': 0}
    win = [x for x in vals if x > 0]
    loss = [x for x in vals if x <= 0]
    gp = sum(win)
    gl = -sum(loss)
    return {'n': len(vals), 'win_pct': round(len(win) / len(vals) * 100, 1),
            'avg_pct': round(sum(vals) / len(vals), 3),
            'pf': round(gp / gl, 3) if gl > 0 else None,
            'avg_win': round(gp / len(win), 2) if win else 0.0,
            'avg_loss': round(-gl / len(loss), 2) if loss else 0.0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='2023-01-01')
    ap.add_argument('--step', type=int, default=10, help='每隔多少个交易日取一个锚点')
    ap.add_argument('--bonus', type=float, default=20.0)
    ap.add_argument('--top', type=int, default=5)
    a = ap.parse_args()
    os.environ['WBO_WAVE_VALLEY_BONUS'] = str(a.bonus)
    from kline import kline_store as KS
    import push.pick_quality_gate as PQG
    PQG.check = lambda *args, **kw: {'ok': True}   # 历史锚点无「当日 K 线」概念
    from wbo import wbo_short as W
    t0 = time.time()
    store = KS.load_store()
    dates = [str(s.get('date') or '')[:10]
             for s in ((store.get('sh000001') or {}).get('snaps') or [])]
    dates = sorted(set(d for d in dates if d >= a.start and d <= '2026-12-23'))
    anchors = dates[::max(1, a.step)]
    print('store=%d 锚点=%d (%s~%s, step=%d)' % (
        len(store), len(anchors), anchors[0] if anchors else '-',
        anchors[-1] if anchors else '-', a.step), flush=True)
    rows = []
    for ai, asof in enumerate(anchors):
        try:
            cand = W.scan_short(store, asof=asof, max_items=999)
        except Exception as e:  # noqa: BLE001
            print('  %s 扫描失败 %s' % (asof, e), flush=True)
            continue
        def _key(x, use_bonus):
            return (-(float(x.get('score') or 0) -
                      (0 if use_bonus else float((x.get('extra') or {}).get('wave_valley_bonus') or 0))),
                    str(x.get('code')))
        base = sorted(cand, key=lambda x: _key(x, False))[:a.top]
        test = sorted(cand, key=lambda x: _key(x, True))[:a.top]
        def _stats(picks):
            out = []
            for x in picks:
                f = _fwd(store, x.get('code'), asof)
                if f:
                    out.append((x.get('code'), f))
            return {'codes': [p.get('code') for p in picks],
                    'n': len(out),
                    'avg_d5': round(sum(v['d5'] for _, v in out) / len(out), 3) if out else None,
                    'avg_maxhi': round(sum(v['maxhi'] for _, v in out) / len(out), 3) if out else None,
                    'd5': [v['d5'] for _, v in out],
                    'maxhi': [v['maxhi'] for _, v in out]}
        b, t = _stats(base), _stats(test)
        rows.append({'asof': asof, 'cand_n': len(cand),
                     'wave_n': sum(1 for x in cand if (x.get('extra') or {}).get('wave_valley')),
                     'changed': b['codes'] != t['codes'],
                     'base': b, 'test': t})
        if (ai + 1) % 10 == 0:
            print('  ... %d/%d (%.0fs)' % (ai + 1, len(anchors), time.time() - t0), flush=True)
    bd = [v for r in rows for v in r['base']['d5']]
    td = [v for r in rows for v in r['test']['d5']]
    bh = [v for r in rows for v in r['base']['maxhi']]
    th = [v for r in rows for v in r['test']['maxhi']]
    pair = [r['test']['avg_d5'] - r['base']['avg_d5'] for r in rows
            if r['test']['avg_d5'] is not None and r['base']['avg_d5'] is not None]
    doc = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
           'cmd': 'python smalltools/bt/wave_valley_short_ab.py --start %s --step %d --bonus %g'
                  % (a.start, a.step, a.bonus),
           'method': '生产 wbo_short.scan_short 每锚点一次扫描；基线/处理组同候选仅差 wave 加分；'
                     'asof 收盘入场，D+1~D+5 最高/最低、D+5 收盘收益',
           'anchors': len(rows), 'secs': round(time.time() - t0, 1),
           'cand_n_avg': round(sum(r['cand_n'] for r in rows) / len(rows), 1) if rows else 0,
           'cand_gt_top': sum(1 for r in rows if r['cand_n'] > a.top),
           'wave_hit_anchors': sum(1 for r in rows if r['wave_n'] > 0),
           'changed_anchors': sum(1 for r in rows if r['changed']),
           'base': {'d5': _agg(bd), 'maxhi': _agg(bh)},
           'test': {'d5': _agg(td), 'maxhi': _agg(th)},
           'pair_diff_pp': {'n': len(pair), 'avg': round(sum(pair) / len(pair), 3) if pair else 0,
                            'win_anchors': sum(1 for x in pair if x > 0),
                            'lose_anchors': sum(1 for x in pair if x < 0)},
           'rows': rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    print('=== 基线', doc['base']['d5'], '=== 处理组', doc['test']['d5'])
    print('配对差', doc['pair_diff_pp'], '候选>top锚点', doc['cand_gt_top'],
          'wave命中锚点', doc['wave_hit_anchors'], '改变成分锚点', doc['changed_anchors'])
    print('耗时 %.0fs -> %s' % (doc['secs'], OUT))


if __name__ == '__main__':
    main()
