# -*- coding: utf-8 -*-
# Down-streak scanner (2026-10-10): scan kline_store for stocks with >= min_streak consecutive down-close days.
# Output data/_down_streak_picks.json, pushed to phone via cloud_sync, shown in SectorAmbushFragment mode 3.
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import _kline_store as ks


def down_streak_of(snaps):
    if not snaps or len(snaps) < 2:
        return 0, 0.0, 0.0
    closes = [float(s.get('close', 0) or 0) for s in snaps if s.get('close')]
    if len(closes) < 2:
        return 0, 0.0, 0.0
    n = len(closes)
    s = 1
    for i in range(n - 1, 0, -1):
        if closes[i] < closes[i - 1]:
            s += 1
        else:
            break
    if s < 2:
        return 0, 0.0, 0.0
    seg = closes[-s:]
    first = seg[0]
    last = seg[-1]
    drop = (first - last) / first * 100.0 if first > 0 else 0.0
    low = min(seg)
    return s, drop, low


def vol_ratio(snaps, streak):
    if len(snaps) < streak + 10:
        return 0.0
    seg_v = [float(s.get('volume', 0) or 0) for s in snaps[-streak:]]
    start = -(streak + 20)
    pre = snaps[start:-streak] if len(snaps) >= streak + 20 else snaps[:max(0, len(snaps) - streak)]
    pre_v = [float(s.get('volume', 0) or 0) for s in pre]
    seg_avg = sum(seg_v) / len(seg_v) if seg_v else 0.0
    pre_avg = sum(pre_v) / len(pre_v) if pre_v else 0.0
    return seg_avg / pre_avg if pre_avg > 0 else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--min-streak', type=int, default=8)
    ap.add_argument('--top', type=int, default=60)
    args = ap.parse_args()

    store = ks.load_store()
    out = []
    as_of = ''
    for code, ent in store.items():
        if not isinstance(ent, dict):
            continue
        snaps = ent.get('snaps') or []
        if snaps and snaps[-1].get('date', '') > as_of:
            as_of = snaps[-1].get('date', '')
        if len(snaps) < args.min_streak + 5:
            continue
        streak, drop, low = down_streak_of(snaps)
        if streak < args.min_streak:
            continue
        closes = [float(s.get('close', 0) or 0) for s in snaps if s.get('close')]
        last_close = closes[-1] if closes else 0.0
        vr = vol_ratio(snaps, streak)
        out.append({
            'code': code,
            'name': ent.get('name', code),
            'industry': ent.get('industry', '-') or '-',
            'streak': streak,
            'drop_pct': round(drop, 2),
            'close': round(last_close, 2),
            'vr': round(vr, 2),
            'recent_low': round(low, 2),
        })
    out.sort(key=lambda x: (x['streak'], -x['drop_pct']), reverse=True)
    out = out[:args.top]
    result = {
        'as_of': as_of,
        'min_streak': args.min_streak,
        'count': len(out),
        'down_streak': out,
    }
    dst = os.path.abspath(os.path.join(HERE, '..', 'data', '_down_streak_picks.json'))
    with open(dst, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print('down_streak min>=' + str(args.min_streak) + ' count=' + str(len(out)) + ' -> ' + dst)


if __name__ == '__main__':
    main()
