# -*- coding: utf-8 -*-
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from kline.kline_store import load_store

FWD = [5, 20, 60]
MIN_LOOK = 60

def features(snaps, t):
    win = snaps[t - MIN_LOOK + 1: t + 1]
    c = [float(b['close']) for b in win]
    if min(c) <= 0:
        return None
    h = [float(b['high']) for b in win]
    l = [float(b['low']) for b in win]
    v = [float(b['volume']) for b in win]
    pc = [float(win[i-1]['close']) if i > 0 else c[i] for i in range(len(win))]
    hi60 = max(h[-60:]); c0 = c[-1]
    pos60 = (c0 / hi60 - 1) * 100 if hi60 > 0 else 0.0
    gain20 = (c[-1] / c[-21] - 1) * 100
    amp = sum((h[i] - l[i]) / max(pc[i], 1e-9) for i in range(len(win)-20, len(win))) / 20.0 * 100
    v1 = sum(v[-20:]) / 20.0; v2 = sum(v[-60:-20]) / 20.0
    volr = v1 / v2 if v2 > 0 else 1.0
    return dict(pos60=pos60, gain20=gain20, amp=amp, volr=volr, c0=c0)

def rec_idx(f):
    # 个股口诀：高位热门->短线(5d idx0)；低位冷门->长线(60d idx2)；否则中线(20d idx1)
    if f['pos60'] > -5 and f['gain20'] > 8 and f['volr'] > 1.2:
        return 0
    if f['pos60'] < -15 and f['amp'] < 3.0:
        return 2
    return 1

def main():
    store = load_store()
    start = '2020-01-01'
    hits = 0; total = 0; regret = 0.0
    per = {0: [], 1: [], 2: []}
    for secid, ent in store.items():
        snaps = ent.get('snaps') or []
        if len(snaps) < MIN_LOOK + max(FWD) + 1:
            continue
        closes = [float(b['close']) for b in snaps]
        dates = [b['date'] for b in snaps]
        for t in range(MIN_LOOK - 1, len(snaps) - max(FWD), 5):
            if dates[t][:10] < start:
                continue
            f = features(snaps, t)
            if f is None:
                continue
            c0 = f['c0']
            if c0 <= 0:
                continue
            fws = [(closes[t + k] / c0 - 1) * 100 for k in FWD]
            best = 0
            for i in range(1, 3):
                if fws[i] > fws[best]:
                    best = i
            chosen = rec_idx(f)
            per[chosen].append(fws[chosen])
            total += 1
            if chosen == best:
                hits += 1
            regret += (fws[best] - fws[chosen])
    def mean(x):
        return sum(x) / len(x) if x else 0.0
    print('windows =', total)
    print('命中率(选对最优周期) = %.1f%%  (随机基准约33.3%%)' % (hits * 100.0 / total if total else 0))
    print('平均遗憾 = %.3f%%  (oracle最大 - 选中)' % (regret / total if total else 0))
    for i, name in enumerate(['短线5d', '中线20d', '长线60d']):
        n = len(per[i])
        w = sum(1 for v in per[i] if v > 0) * 100.0 / n if n else 0
        print('  选中%s: n=%d mean=%.3f%% win=%.1f%%' % (name, n, mean(per[i]), w))

if __name__ == '__main__':
    main()
