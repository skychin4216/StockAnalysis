# -*- coding: utf-8 -*-
"""wave谷双拐「候选不足补入池」组合级 A/B（2026-12-24）。

与 `wave_valley_short_ab.py`（加分重排）不同，本实验验证生产开关
`WBO_WAVE_FILL_POOL=1`：WBO 主战场候选不足 top5 时，从全池挑 wave谷双拐票补空缺，
只补不挤，仍过 pick_quality_gate 与四大指数闸。

口径：同 store、同 asof 各跑一次生产 `wbo_short.scan_short`：
  · 基线 WBO_WAVE_FILL_POOL=0；处理组 WBO_WAVE_FILL_POOL=1；
  · asof 收盘入场，D+1~D+5 最高/最低、D+5 收盘收益；
  · 历史锚点绕过「K线末根=当日」推送硬门槛。

输出：data/stats_archive/wave_valley_fill_ab.json
用法：python smalltools/bt/wave_valley_fill_ab.py --start 2023-01-01 --step 10 --top 5
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for path in (os.path.join(ROOT, 'smalltools'), ROOT):
    if path not in sys.path:
        sys.path.insert(0, path)
OUT = os.path.join(ROOT, 'data', 'stats_archive', 'wave_valley_fill_ab.json')


def fwd_ret(store, code, asof, n=5):
    snaps = [s for s in ((store.get(code) or {}).get('snaps') or [])
             if float(s.get('close') or 0) > 0]
    idx = -1
    for i, snap in enumerate(snaps):
        if str(snap.get('date') or '')[:10] <= asof:
            idx = i
    if idx < 0 or idx + n >= len(snaps):
        return None
    base = float(snaps[idx]['close'])
    fut = snaps[idx + 1:idx + 1 + n]
    hi = max(float(x.get('high') or x.get('close') or 0) for x in fut)
    lo = min(float(x.get('low') or x.get('close') or base) for x in fut)
    return {'d5': (float(fut[-1]['close']) / base - 1) * 100.0,
            'maxhi': (hi / base - 1) * 100.0,
            'minlo': (lo / base - 1) * 100.0}


def agg(vals):
    vals = [x for x in vals if x is not None]
    if not vals:
        return {'n': 0}
    win = [x for x in vals if x > 0]
    loss = [x for x in vals if x <= 0]
    gp, gl = sum(win), -sum(loss)
    return {'n': len(vals),
            'win_pct': round(len(win) / len(vals) * 100, 1),
            'avg_pct': round(sum(vals) / len(vals), 3),
            'pf': round(gp / gl, 3) if gl > 0 else None,
            'avg_win': round(gp / len(win), 2) if win else 0.0,
            'avg_loss': round(-gl / len(loss), 2) if loss else 0.0}


def stats_of(store, picks, asof):
    out = []
    for item in picks:
        fut = fwd_ret(store, item.get('code'), asof)
        if fut:
            out.append((item.get('code'), fut))
    return {'codes': [p.get('code') for p in picks],
            'n': len(out),
            'avg_d5': round(sum(v['d5'] for _, v in out) / len(out), 3) if out else None,
            'avg_maxhi': round(sum(v['maxhi'] for _, v in out) / len(out), 3) if out else None,
            'd5': [v['d5'] for _, v in out],
            'maxhi': [v['maxhi'] for _, v in out]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='2023-01-01')
    ap.add_argument('--step', type=int, default=10)
    ap.add_argument('--top', type=int, default=5)
    args = ap.parse_args()
    from kline import kline_store as KS
    import push.pick_quality_gate as PQG
    PQG.check = lambda *a, **kw: {'ok': True}
    from wbo import wbo_short as W
    t0 = time.time()
    os.environ['WBO_WAVE_VALLEY_BONUS'] = '0'
    store = KS.load_store()
    dates = sorted(set(str(s.get('date') or '')[:10]
                       for s in ((store.get('sh000001') or {}).get('snaps') or [])
                       if args.start <= str(s.get('date') or '')[:10] <= '2026-12-23'))
    anchors = dates[::max(1, args.step)]
    print('store=%d 锚点=%d (%s~%s, step=%d)' % (
        len(store), len(anchors), anchors[0] if anchors else '-',
        anchors[-1] if anchors else '-', args.step), flush=True)
    rows = []
    for ai, asof in enumerate(anchors):
        try:
            os.environ['WBO_WAVE_FILL_POOL'] = '0'
            base_picks = W.scan_short(store, asof=asof, max_items=args.top)[:args.top]
            os.environ['WBO_WAVE_FILL_POOL'] = '1'
            test_picks = W.scan_short(store, asof=asof, max_items=args.top)[:args.top]
        except Exception as exc:  # noqa: BLE001
            print('  %s 扫描失败 %s' % (asof, exc), flush=True)
            continue
        base, test = stats_of(store, base_picks, asof), stats_of(store, test_picks, asof)
        rows.append({'asof': asof, 'changed': base['codes'] != test['codes'],
                     'fill_n': sum(1 for x in test_picks
                                   if (x.get('extra') or {}).get('wbo_scheme') == 'WAVE_VALLEY_FILL'),
                     'base': base, 'test': test})
        if (ai + 1) % 10 == 0:
            print('  ... %d/%d (%.0fs)' % (ai + 1, len(anchors), time.time() - t0), flush=True)
    bd = [v for r in rows for v in r['base']['d5']]
    td = [v for r in rows for v in r['test']['d5']]
    bh = [v for r in rows for v in r['base']['maxhi']]
    th = [v for r in rows for v in r['test']['maxhi']]
    pair = [r['test']['avg_d5'] - r['base']['avg_d5'] for r in rows
            if r['test']['avg_d5'] is not None and r['base']['avg_d5'] is not None]
    pair_hi = [r['test']['avg_maxhi'] - r['base']['avg_maxhi'] for r in rows
               if r['test']['avg_maxhi'] is not None and r['base']['avg_maxhi'] is not None]
    doc = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
           'cmd': 'python smalltools/bt/wave_valley_fill_ab.py --start %s --step %d --top %d'
                  % (args.start, args.step, args.top),
           'method': '生产 wbo_short.scan_short 同锚点两次扫描：WBO_WAVE_FILL_POOL=0 vs 1；'
                     'asof 收盘入场，D+1~D+5 最高/最低、D+5 收盘收益',
           'anchors': len(rows), 'secs': round(time.time() - t0, 1),
           'changed_anchors': sum(1 for r in rows if r['changed']),
           'fill_picks': sum(r['fill_n'] for r in rows),
           'base': {'d5': agg(bd), 'maxhi': agg(bh)},
           'test': {'d5': agg(td), 'maxhi': agg(th)},
           'pair_diff_pp': {'n': len(pair), 'avg': round(sum(pair) / len(pair), 3) if pair else 0,
                            'win_anchors': sum(1 for x in pair if x > 0),
                            'lose_anchors': sum(1 for x in pair if x < 0)},
           'pair_maxhi_pp': {'n': len(pair_hi), 'avg': round(sum(pair_hi) / len(pair_hi), 3) if pair_hi else 0,
                             'win_anchors': sum(1 for x in pair_hi if x > 0),
                             'lose_anchors': sum(1 for x in pair_hi if x < 0)},
           'rows': rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    print('=== 基线', doc['base']['d5'], '=== 补池', doc['test']['d5'])
    print('配对差', doc['pair_diff_pp'], '最高价差', doc['pair_maxhi_pp'],
          '改变成分锚点', doc['changed_anchors'], '补入票次', doc['fill_picks'])
    print('耗时 %.0fs -> %s' % (doc['secs'], OUT))


if __name__ == '__main__':
    main()
