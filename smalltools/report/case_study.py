# -*- coding: utf-8 -*-
"""Case 研究：控盘主体 x 相位 切片，逐 case 优化买卖点（Task 2, 2026-10-02）
复用 _phase_trace 的 ctrl/phase 判定，对每个 (ctrl, phase) cell 做网格搜索：
  持有期 H in {5,10,20,60} x 止损 sl in {0,-3,-5,-8}
求各 cell 的最佳 (H, sl) 及对应 胜率/均值/盈亏比。无未来函数。
用法：
  python case_study.py --limit 120            # 小样本验证
  python case_study.py                        # 全样本
  python case_study.py --min-n 40 --top 25
"""
import argparse, json, os, sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from util import bootstrap as _bootstrap # noqa: E402
_bootstrap.ensure_path()  # 2026-12-02：_phase_trace 迁入 trace/ 后仍需裸名可解析
import phase_trace as pt

HORIZONS = (5, 10, 20, 60)
STOPS = (0, -3, -5, -8)
MIN_LOOK = 120


def collect(limit, step):
    pt._load()
    codes = [c for c in pt.STORE if not c.startswith(('sh000', 'sz399'))]
    if limit:
        codes = codes[:limit]
    # acc[cell][(H,sl)] = [n, s_ret, n_win, s_win, s_loss_abs]
    acc = defaultdict(lambda: defaultdict(lambda: [0, 0.0, 0, 0.0, 0.0]))
    ne = 0
    for idx, code in enumerate(codes):
        ent = pt.STORE.get(code) or {}
        snaps = ent.get('snaps') or []
        if len(snaps) < MIN_LOOK + 61:
            continue
        name = ent.get('name') or ''
        closes = [float(b['close']) for b in snaps]
        lows = [float(b['low']) for b in snaps]
        highs = [float(b['high']) for b in snaps]
        dates = [b['date'] for b in snaps]
        mvn = (pt.SNAP.get(code) or {}).get('mv_total_yi')
        cnow = closes[-1] or 1.0
        for t in range(MIN_LOOK - 1, len(snaps) - 61, step):
            win = snaps[t - MIN_LOOK + 1:t + 1]
            mv_t = (mvn * closes[t] / cnow) if mvn else None
            ctrl, mstage = pt._classify_window(win, code, mv_t)
            if not ctrl:
                continue
            mf_feat = pt.morph_features(win)
            if not mf_feat:
                continue
            au, ad, ushare = pt.vol_profile(win)
            pos60 = pt.pos60_of(win)
            inst, trapped, cost, typ = pt.fund_state(code, dates[t][:10], closes[t])
            phase, advice = pt.phase_of(ctrl, mstage, pos60, mf_feat['gain20'],
                                         mf_feat['pull'], mf_feat['volr'], ushare, trapped, inst)
            cell = (ctrl, phase)
            entry = closes[t]
            # 前向 1..60 日 close/low
            fcl = closes[t + 1:t + 61]
            flo = lows[t + 1:t + 61]
            for H in HORIZONS:
                if len(fcl) < H:
                    continue
                for sl in STOPS:
                    stopped = False
                    ret = 0.0
                    if sl < 0:
                        for k in range(H):
                            if flo[k] <= entry * (1 + sl / 100.0):
                                ret = sl / 100.0
                                stopped = True
                                break
                    if not stopped:
                        ret = fcl[H - 1] / entry - 1.0
                    a = acc[cell][(H, sl)]
                    a[0] += 1
                    a[1] += ret
                    if ret > 0:
                        a[2] += 1
                        a[3] += ret
                    else:
                        a[4] += -ret
            ne += 1
        if (idx + 1) % 50 == 0:
            print('  ...%d/%d | %d' % (idx + 1, len(codes), ne), flush=True)
    print('windows %d cells %d' % (ne, len(acc)))
    return acc


def optimize(acc, min_n, top):
    rows = []
    for cell, cfgs in acc.items():
        best = None
        for (H, sl), a in cfgs.items():
            n = a[0]
            if n < min_n:
                continue
            mean = a[1] / n
            win = a[2] / n
            if a[2] > 0 and (a[0] - a[2]) > 0 and a[4] > 0:
                pl = (a[3] / a[2]) / (a[4] / (a[0] - a[2]))
            else:
                pl = 99.0 if a[2] > 0 and a[4] <= 0 else 0.0
            if best is None or pl > best[0]:
                best = (pl, H, sl, n, mean, win)
        if best:
            rows.append((cell, best))
    rows.sort(key=lambda x: -x[1][0])
    print('\n=== 逐 case 最佳买卖点（按盈亏比排序） ===')
    print('%-20s %-10s %4s %5s %6s %6s %7s %8s' % ('控盘主体', '相位', 'H', '止损', 'N', '胜率%', '盈亏比', '均值%'))
    for (ctrl, phase), (pl, H, sl, n, mean, win) in rows[:top]:
        print('%-20s %-10s %4d %5d %6d %6.1f %7.2f %8.2f' % (ctrl, phase, H, sl, n, win * 100, pl, mean * 100))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--min-n', type=int, default=30)
    ap.add_argument('--top', type=int, default=25)
    ap.add_argument('--step', type=int, default=5)
    a = ap.parse_args()
    acc = collect(a.limit, a.step)
    optimize(acc, a.min_n, a.top)


if __name__ == '__main__':
    main()
