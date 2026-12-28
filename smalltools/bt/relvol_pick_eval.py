# -*- coding: utf-8 -*-
"""评估「相对大盘量能≥+10%」「5日最大/20日中位≥1.3x」用于选股 vs 做T的实证价值。

数据：data/kline_shards 全池分片（350 根日线，截至 2026-12-28），无未来函数：
  锚点 t 只用 <=t 的量价，前向收益取 t+5/t+10/t+20 收盘，超额减同期上证。
"""
import glob
import json
import os
import pickle
import statistics as st

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SHARDS = os.path.join(ROOT, 'data', 'kline_shards')
BENCH = 'sh000001'
REL_LEAD, SPIKE_MIN = 10.0, 1.30


def load(code):
    p = os.path.join(SHARDS, code + '.pkl')
    if not os.path.exists(p):
        return []
    with open(p, 'rb') as f:
        d = pickle.load(f)
    if isinstance(d, dict):
        return d.get('snaps') or []
    return d or []


def med(xs):
    return st.median(xs) if xs else 0.0


def vol_feat(snaps, i):
    """锚点 i 的量能特征（仅用 <=i 的数据）。"""
    if i < 26:
        return None
    v20 = med([float(x.get('volume') or 0) for x in snaps[i - 25:i - 5]])
    if v20 <= 0:
        return None
    v5 = med([float(x.get('volume') or 0) for x in snaps[i - 4:i + 1]])
    spike = max(float(x.get('volume') or 0) for x in snaps[i - 4:i + 1]) / v20
    return ((v5 / v20 - 1) * 100, spike)


def main():
    bench = load(BENCH)
    bmap = {str(x.get('date')): float(x.get('close') or 0) for x in bench}
    bdates = [str(x.get('date')) for x in bench]
    anchors = list(range(40, len(bench) - 20, 5))
    groups = {'A_双命中': [], 'B_仅相对强': [], 'C_仅月底放量': [], 'D_基准无信号': []}
    by_anchor = {}
    for p in sorted(glob.glob(os.path.join(SHARDS, '*.pkl'))):
        code = os.path.basename(p)[:-4]
        if code == BENCH or code.startswith(('sh000', 'sz399')):
            continue
        snaps = load(code)
        if len(snaps) < 70:
            continue
        dmap = {str(x.get('date')): j for j, x in enumerate(snaps)}
        for i in snaps and range(40, len(snaps) - 20, 5):
            dt = str(snaps[i].get('date'))
            if dt not in bmap or dt not in bdates:
                continue
            ai = bdates.index(dt)
            if ai not in anchors:
                continue
            c0 = float(snaps[i].get('close') or 0)
            if c0 <= 0:
                continue
            vf = vol_feat(snaps, i)
            if not vf:
                continue
            rel, spike = vf
            fwd = {}
            ok = True
            for h in (5, 10, 20):
                j = i + h
                aj = ai + h
                if j >= len(snaps) or aj >= len(bench) or bmap[bdates[aj]] <= 0:
                    ok = False
                    break
                c1 = float(snaps[j].get('close') or 0)
                if c1 <= 0:
                    ok = False
                    break
                fwd[h] = (c1 / c0 - 1) * 100 - (bmap[bdates[aj]] / bmap[dt] - 1) * 100
            if not ok:
                continue
            mom20 = (c0 / float(snaps[i - 20].get('close') or c0) - 1) * 100
            row = {'code': code, 'date': dt, 'rel': rel, 'spike': spike,
                   'mom20': mom20, **{'ex' + str(h): fwd[h] for h in (5, 10, 20)}}
            k = ('A_双命中' if rel >= REL_LEAD and spike >= SPIKE_MIN else
                 'B_仅相对强' if rel >= REL_LEAD else
                 'C_仅月底放量' if spike >= SPIKE_MIN else 'D_基准无信号')
            groups[k].append(row)
            by_anchor.setdefault(dt, []).append(row)

    def stats(rows):
        if not rows:
            return {'n': 0}
        out = {'n': len(rows)}
        for h in (5, 10, 20):
            xs = [r['ex' + str(h)] for r in rows]
            out['ex%d_mean' % h] = round(st.mean(xs), 3)
            out['ex%d_med' % h] = round(st.median(xs), 3)
            out['ex%d_win' % h] = round(100 * sum(1 for x in xs if x > 0) / len(xs), 1)
        return out

    result = {'anchors': len(by_anchor), 'universe': len(set(r['code'] for g in groups.values() for r in g)),
              'groups': {k: stats(v) for k, v in groups.items()}}
    print(json.dumps(result, ensure_ascii=False, indent=1))

    # 选股打分增量检验：mom20 排名 Top10 + 量能加分 vs 纯动量 Top10
    pure, bonus = [], []
    for dt, rows in sorted(by_anchor.items()):
        if len(rows) < 50:
            continue
        pure += sorted(rows, key=lambda r: r['mom20'], reverse=True)[:10]
        bonus += sorted(rows, key=lambda r: r['mom20'] + (
            6 if (r['rel'] >= REL_LEAD and r['spike'] >= SPIKE_MIN) else
            3 if r['rel'] >= REL_LEAD else
            2 if r['spike'] >= SPIKE_MIN else 0), reverse=True)[:10]
    print('TOP10 纯动量:', json.dumps(stats(pure), ensure_ascii=False))
    print('TOP10 动量+量能加分:', json.dumps(stats(bonus), ensure_ascii=False))
    result['top10_mom'] = stats(pure)
    result['top10_mom_vol'] = stats(bonus)
    outp = os.path.join(ROOT, 'data', 'stats_archive', 'relvol_pick_eval_20261228.json')
    result.update({'ts': '2026-12-28', 'name': '相对大盘量能/月底放量用于选股的实证评估',
                   'cmd': 'python tmp/eval_relvol_pick.py', 'n': len(by_anchor),
                   'rows': [result['groups'], result['top10_mom'], result['top10_mom_vol']],
                   'conclusion': '见 groups 与 top10 对照'})
    json.dump(result, open(outp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('saved', outp)


if __name__ == '__main__':
    main()
