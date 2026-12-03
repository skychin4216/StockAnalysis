# -*- coding: utf-8 -*-
"""五维分档 vs 三轨止盈 中长线回测验证 (2026-11-29, task signal-bt).
口径: 全池 kline_store, step=10 锚点, fwd 5/10/20/60, 日频收盘驱动(无日内路径/无未来函数).
A=三轨止盈(_dynamic_sell MID/LONG) B=五维分档(grade逐日调仓) C=仅硬信号 D=三轨+吊灯ATR.
不改生产源码, 仅落 data/_stats/position_signal_bt.json.
"""
import os, sys, json, time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import deque
HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
from kline import kline_store as K 
from tools.position_signal import grade
from t.dynamic_sell import DAY_TABLE_LONG

STEP = 10
HORIZONS = (5, 10, 20, 60)
MAXH = max(HORIZONS)
CAP_MAIN = 1.0
TRAIL_MAIN = 3.0
ATR_MID, ATR_STRONG = 2.0, 3.0
HARD_SL = -12.0


def _sma_arr(c):
    n = len(c); out = [0.0] * n; s = 0.0
    for i, x in enumerate(c):
        s += x
        if i >= 5: s -= c[i - 5]
        out[i] = s / min(i + 1, 5)
    return out


def precompute(snaps):
    """O(N) 增量复刻 score_snapshot 逐日口径 -> sig[i] dict (i>=60)."""
    n = len(snaps)
    c = [float(s['close']) for s in snaps]
    h = [float(s['high']) for s in snaps]
    l = [float(s['low']) for s in snaps]
    v = [float(s.get('volume') or 0) for s in snaps]
    try:
        from wave.wave_fractal_bt import chan3, fractal5
        from wave.wave_system_bt import build_turn_maps
        _trA, pkA = chan3(h, l)
        trB, _pkB = fractal5(h, l)
        buy_set, sell_set = build_turn_maps(snaps)
    except Exception:
        pkA = set(); trB = set(); buy_set = set(); sell_set = set()
    psc = [0.0] * (n + 1)
    psv = [0.0] * (n + 1)
    posd = [0.0] * (n + 1); negd = [0.0] * (n + 1)
    obv = [0.0] * n
    for i in range(n):
        psc[i + 1] = psc[i] + c[i]
        psv[i + 1] = psv[i] + v[i]
        if i > 0:
            d = c[i] - c[i - 1]
            posd[i] = posd[i - 1] + (d if d > 0 else 0.0)
            negd[i] = negd[i - 1] + (-d if d < 0 else 0.0)
            obv[i] = obv[i - 1] + (v[i] if d > 0 else (-v[i] if d < 0 else 0))
    ma5arr = _sma_arr(c)
    hiq = deque()
    sig = [None] * n
    ef = es = c[0] if n else 0.0
    Kd = Dd = 50.0
    kf = 2.0 / 13; ks = 2.0 / 27
    for i in range(n):
        ma10 = (psc[i + 1] - psc[i - 9]) / 10 if i >= 9 else psc[i + 1] / (i + 1)
        ma20 = (psc[i + 1] - psc[i - 19]) / 20 if i >= 19 else psc[i + 1] / (i + 1)
        ma60 = (psc[i + 1] - psc[i - 59]) / 60 if i >= 59 else psc[i + 1] / (i + 1)
        ma20_prev = (psc[i - 4] - psc[i - 24]) / 20 if i >= 24 else ma20
        ef = c[i] * kf + ef * (1 - kf)
        es = c[i] * ks + es * (1 - ks)
        dif = ef - es
        ma5 = ma5arr[i]
        if i >= 8:
            hh = max(h[i - 8:i + 1]); ll = min(l[i - 8:i + 1])
            rsv = (c[i] - ll) / (hh - ll) * 100 if hh > ll else 50.0
            Kd = (2 * Kd + rsv) / 3; Dd = (2 * Dd + Kd) / 3
        jj = 3 * Kd - 2 * Dd
        if i >= 14:
            g = posd[i] - posd[i - 14]; ls = negd[i] - negd[i - 14]
            rsi = 100 * g / (g + ls) if g + ls else 50.0
        else:
            rsi = 50.0
        amt20 = (psv[i + 1] - psv[i - 19]) / 20 if i >= 19 else psv[i + 1] / (i + 1)
        amt = v[i] / amt20 if amt20 else 1.0
        chg = (c[i] / c[i - 1] - 1) * 100 if i > 0 else 0.0
        obvtd = False
        if i >= 30:
            win = obv[i - 6:i + 1]
            obvtd = obv[i - 1] >= max(win) and obv[i] < obv[i - 1]
        if i >= 19:
            w = c[i - 19:i + 1]; hi = max(w); lo = min(w)
            pb = (c[i] - lo) / (hi - lo) * 100 if hi > lo else 50.0
        else:
            pb = 50.0
        while hiq and hiq[0] <= i - 60: hiq.popleft()
        while hiq and h[hiq[-1]] <= h[i]: hiq.pop()
        hiq.append(i)
        hi60 = h[hiq[0]]
        pos60 = c[i] / hi60 - 1 if hi60 else 0.0
        atr = (sum(h[k] - l[k] for k in range(i - 13, i + 1)) / 14) if i >= 13 else 0.0
        if i < 60:
            continue
        T = 2 if (ma5 > ma10 > ma20 > ma60 and ma20 > ma20_prev and dif > 0) else (
            -2 if (ma20 < ma20_prev and c[i] < ma20 and dif < 0) else 0)
        M = 2 if (jj < 20 and rsi < 35 and T >= 0) else (-2 if (jj > 100 or rsi > 70) else 0)
        V = -2 if ((amt > 1.5 and chg < 1) or obvtd) else (2 if (1.0 <= amt <= 1.5 and T >= 0) else 0)
        P = 2 if (pb <= 35 and pos60 < 0) else (-2 if (pb >= 65 and pos60 >= 0.2) else 0)
        ws = ((i - 2) in pkA or (i - 1) in pkA) and any(k in sell_set for k in (i - 2, i - 1, i))
        wb = ((i - 2) in trB) and (i in buy_set)
        W = 2 if (wb and not ws) else 0
        S = T + M + V + P + W
        dims = {'T': T, 'M': M, 'V': V, 'P': P, 'W': W,
                'rsi': round(rsi, 1), 'j': round(jj, 1), 'amt': round(amt, 2),
                'pb': round(pb, 0), 'pos60': round(pos60 * 100, 1)}
        sig[i] = {'S': S, 'dims': dims, 'hw': bool(ws), 'atr': atr,
                  'ma20': ma20, 'close': c[i], 'high': h[i], 'low': l[i], 'dif': dif,
                  'rsi': rsi, 'pb': pb, 'pos60': pos60, 'obvtd': obvtd, 'amt': amt}
    return sig, c


def simulate(i0, c, sig, strategy, n, cap=CAP_MAIN, trail=TRAIL_MAIN, rebal=1):
    """Return dict H -> ret (nav path capped at MAXH)."""
    cost = c[i0]
    p = 1.0; nav = 1.0; peak = cost
    peak_nav = 1.0; mdd_now = 0.0
    out = {Hv: None for Hv in HORIZONS}
    for t in range(i0 + 1, min(i0 + MAXH, n - 1) + 1):
        day = t - 1 - i0
        prev = t - 1
        peak = max(peak, c[prev])
        s = sig[prev] if prev < len(sig) else None
        cl = c[prev]
        if rebal == 1 or (day % rebal == 0):
            if strategy == 'A':
                stp, _, tphi = DAY_TABLE_LONG[min(day, 4)]
                gain = cl / cost - 1
                if day >= 4:
                    p = 0.0
                elif gain * 100 <= stp:
                    p = 0.0
                elif peak > cost and cl <= peak * (1 - TRAIL_MAIN / 100.0) and p > 0.5:
                    p = 0.5
                elif gain * 100 >= tphi and p > 0:
                    p = max(0.0, p - 1.0 / 3.0)
            elif strategy == 'B':
                hard = []
                if s and s['hw']:
                    hard.append('WAVE_PEAK_SELL')
                atr = s['atr'] if s else 0.0
                if atr > 0 and cl < peak - ATR_MID * atr:
                    hard.append('CHANDELIER_BREAK')
                pullback = (cl / peak - 1) * 100
                if s:
                    g, ratio, _ = grade(s['S'], s['dims'], hard, pullback=pullback,
                                        hold_days=day, period='MID')
                    p = min(ratio, cap)
                if trail and peak > cost and cl <= peak * (1 - trail / 100.0):
                    p = min(p, 0.5)
            elif strategy == 'C':
                hard = bool(s and s['hw'])
                atr = s['atr'] if s else 0.0
                if atr > 0 and cl < peak - ATR_MID * atr:
                    hard = True
                pullback = (cl / peak - 1) * 100
                p = 0.0 if (hard or pullback <= HARD_SL) else 1.0
            elif strategy == 'D':
                stp, _, tphi = DAY_TABLE_LONG[min(day, 4)]
                gain = cl / cost - 1
                k = ATR_STRONG if (s and s['dims'].get('T', 0) >= 1) else ATR_MID
                atr = s['atr'] if s else 0.0
                chandelier = atr > 0 and cl < peak - k * atr
                if day >= 4 or (gain * 100 <= stp) or chandelier:
                    p = 0.0
                elif peak > cost and cl <= peak * (1 - TRAIL_MAIN / 100.0) and p > 0.5:
                    p = 0.5
                elif gain * 100 >= tphi and p > 0:
                    p = max(0.0, p - 1.0 / 3.0)
        r = c[t] / c[t - 1] - 1.0
        nav *= (1.0 + p * r)
        peak_nav = max(peak_nav, nav)
        mdd_now = min(mdd_now, nav / peak_nav - 1.0)
        for Hv in HORIZONS:
            if t - i0 == Hv and out[Hv] is None:
                out[Hv] = (nav - 1.0, mdd_now)
    return out


def metrics(rows):
    rows = [x for x in rows if x is not None]
    if not rows:
        return {'n': 0}
    rets = [x[0] for x in rows]; mdds = sorted(x[1] for x in rows)
    wins = [x for x in rets if x > 0]; loss = [x for x in rets if x <= 0]
    return {'n': len(rets), 'mean': round(sum(rets) / len(rets) * 100, 3),
            'win': round(len(wins) / len(rets) * 100, 2),
            'payoff': round((sum(wins) / len(wins)) / abs(sum(loss) / len(loss)), 3) if wins and loss else None,
            'mdd_median': round(mdds[len(mdds) // 2] * 100, 2),
            'mdd_mean': round(sum(mdds) / len(mdds) * 100, 2),
            'mdd_worst5pct': round(mdds[max(0, int(len(mdds) * 0.05))] * 100, 2)}


def run():
    t0 = time.time()
    st = K.load_store()
    codes = [k for k, e in st.items() if len(e.get('snaps') or []) >= 61]
    acc = {s: {Hv: [] for Hv in HORIZONS} for s in ('A', 'B', 'C', 'D')}
    n_anchor = 0
    year_anchor = {}
    for ci, code in enumerate(codes):
        snaps = [x for x in st[code]['snaps'] if float(x.get('close') or 0) > 0]
        if len(snaps) < 61:
            continue
        sig, c = precompute(snaps)
        yr = str(snaps[0].get('date') or '')[:4]
        anchors = list(range(60, len(snaps) - MAXH - 1, STEP))
        for i0 in anchors:
            n_anchor += 1
            year_anchor[yr] = year_anchor.get(yr, 0) + 1
            for s in ('A', 'B', 'C', 'D'):
                out = simulate(i0, c, sig, s, len(snaps))
                for Hv in HORIZONS:
                    if out[Hv] is not None:
                        acc[s][Hv].append(out[Hv])
        if (ci + 1) % 200 == 0:
            print('progress %d/%d codes, %d anchors, %.1fs' % (ci + 1, len(codes), n_anchor, time.time() - t0))
    res = {'baseline': {}, 'variants': {}}
    for s in ('A', 'B', 'C', 'D'):
        block = {}
        for Hv in HORIZONS:
            block['fwd%d' % Hv] = metrics(acc[s][Hv])
        if s == 'A':
            res['baseline']['A_三轨止盈'] = block
        else:
            name = {'B': 'B_五维分档', 'C': 'C_硬信号only', 'D': 'D_三轨+吊灯ATR'}[s]
            res['variants'][name] = block
    sens_rows = {}
    combos = [(cap, trail, rb) for cap in (1.0, 1.5) for trail in (None, 3.0, 6.0) for rb in (1, 5)]
    for cap, trail, rb in combos:
        key = 'cap' + str(cap) + '_trail' + str(trail) + '_rebal' + str(rb)
        sens_rows[key] = {20: [], 60: []}
    for code in codes:
        snaps = [x for x in st[code]['snaps'] if float(x.get('close') or 0) > 0]
        if len(snaps) < 61:
            continue
        sig, c = precompute(snaps)
        for i0 in range(60, len(snaps) - MAXH - 1, STEP * 2):
            for cap, trail, rb in combos:
                key = 'cap' + str(cap) + '_trail' + str(trail) + '_rebal' + str(rb)
                out = simulate(i0, c, sig, 'B', len(snaps), cap=cap, trail=trail, rebal=rb)
                for Hv in (20, 60):
                    if out[Hv] is not None:
                        sens_rows[key][Hv].append(out[Hv])
    sens = {}
    for key in sens_rows:
        sens[key] = {}
        for Hv in (20, 60):
            sens[key]['fwd' + str(Hv)] = metrics(sens_rows[key][Hv])
    def _sk(kv):
        m20 = kv[1]['fwd20'].get('mean')
        m60 = kv[1]['fwd60'].get('mean')
        return (m20 if m20 is not None else -99, m60 if m60 is not None else -99)
    best = max(sens.items(), key=_sk)
    res['sensitivity'] = {'grid': sens, 'best_key': best[0], 'best': best[1]}
    res['meta'] = {'n_codes': len(codes), 'n_anchors': n_anchor, 'step': STEP,
                   'horizons': list(HORIZONS),
                   'freq': '日频收盘口径, 无日内路径, 无未来函数',
                   'start_year_anchor_dist': dict(sorted(year_anchor.items())),
                   'elapsed_sec': round(time.time() - t0, 1)}
    A = res['baseline']['A_三轨止盈']; B = res['variants']['B_五维分档']
    d20 = B['fwd20'].get('mean', 0) - A['fwd20'].get('mean', 0)
    d60 = B['fwd60'].get('mean', 0) - A['fwd60'].get('mean', 0)
    verdict = 'B优于基线' if (d20 > 0 and d60 > 0) else (
        'B部分占优' if (d20 > 0 or d60 > 0) else 'B不如基线, 不建议替换')
    # 找全策略 fwd60 最优
    allv = [('A_三轨止盈', A)] + [(k, v) for k, v in res['variants'].items()]
    top60 = max(allv, key=lambda kv: kv[1]['fwd60'].get('mean', -99))
    res['conclusion'] = (
        'A_三轨止盈是5日短线工具(第4日强制清仓), 其fwd10/20/60恒等于fwd5, 不适合中长线; '
        '五维分档B vs 三轨A(仅fwd5同口径可比): fwd5 %+.2f%% vs %+.2f%%. '
        '中长线fwd60四策略均值: A %+.2f%% / B %+.2f%% / C硬信号 %+.2f%% / D三轨+吊灯 %+.2f%%; '
        '最优=%s. B相对A在fwd20差%+.2f%%/fwd60差%+.2f%%(但A非同级工具). %s' % (
        B['fwd5'].get('mean', 0), A['fwd5'].get('mean', 0),
        A['fwd60'].get('mean', 0), B['fwd60'].get('mean', 0),
        res['variants']['C_硬信号only']['fwd60'].get('mean', 0),
        res['variants']['D_三轨+吊灯ATR']['fwd60'].get('mean', 0),
        top60[0], d20, d60, verdict))
    res['top_fwd60'] = {'strategy': top60[0], 'mean': top60[1]['fwd60'].get('mean')}
    res['recommended_params'] = {
        'best_sensitivity_key': best[0],
        'fwd20_mean': best[1]['fwd20'].get('mean'),
        'fwd60_mean': best[1]['fwd60'].get('mean'),
        'note': '若B不优于A, 保留三轨止盈为主线, 五维分档仅作辅助调仓参考'}
    outp = os.path.join(ROOT, 'data', '_stats', 'position_signal_bt.json')
    with open(outp, 'w', encoding='utf-8') as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print('WROTE', outp)
    print('CONCLUSION', res['conclusion'])
    for s in res['baseline']:
        print('BASE', s, {h: res['baseline'][s][h].get('mean') for h in ('fwd5', 'fwd10', 'fwd20', 'fwd60')})
    for s in res['variants']:
        print('VAR', s, {h: res['variants'][s][h].get('mean') for h in ('fwd5', 'fwd10', 'fwd20', 'fwd60')})
    print('SENS_BEST', best[0], best[1]['fwd20'].get('mean'), best[1]['fwd60'].get('mean'))
    print('ELAPSED', res['meta']['elapsed_sec'])


if __name__ == '__main__':
    run()
