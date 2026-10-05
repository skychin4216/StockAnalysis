# -*- coding: utf-8 -*-
"""形态趋势分析 + 画线（Task A, 2026-10-01）
把图片 4 种主观形态（硬吃货/边吃边洗/趁清淡进攻/出货尾声）量化成特征（不硬编码），
从历史 K 线找带这些形态的窗口，画日K蜡烛图，交叉统计 形态 x 控盘标签 x 前向收益，得出判断规则。
用法：
  python _morph_chart.py --rule --start 2021-01-01 --step 5
  python _morph_chart.py --label 高控盘(单主力) --out data/morph/hc
"""
import argparse, json, os, sys
from collections import defaultdict
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
plt.rcParams['font.sans-serif'] = ['SimHei', 'Microsoft YaHei', 'Arial']
plt.rcParams['axes.unicode_minus'] = False

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import _control_identify as ci   # noqa: E402

MIN_LOOK = 120
FWD = (5, 20, 60)


def morph_features(snaps):
    bars = snaps[-60:]
    n = len(bars)
    if n < 21:
        return None
    c = [float(b['close']) for b in bars]
    h = [float(b['high']) for b in bars]
    l = [float(b['low']) for b in bars]
    v = [float(b['volume']) for b in bars]
    pc = [float(bars[i-1]['close']) if i > 0 else c[i] for i in range(n)]
    gain20 = (c[-1] / (c[-21] or 1) - 1) * 100
    v1 = sum(v[-20:]) / 20.0
    v2 = sum(v[-60:-20]) / 20.0
    volr = v1 / v2 if v2 > 0 else 1.0
    amp = sum((h[i]-l[i]) / (pc[i] or 1) for i in range(n-20, n)) / 20.0 * 100
    hi = max(c[-20:]); lo = min(c[-20:]); rng = (hi - lo) if hi > lo else 1e-9
    pull = (hi - c[-1]) / rng
    if gain20 > 12 and volr > 1.2 and pull < 0.5:
        pat = 'hard_eat'
    elif gain20 > 6 and volr < 0.95:
        pat = 'light_attack'
    elif volr > 1.15 and (gain20 < 2 or pull > 0.6):
        pat = 'dist_end'
    elif abs(gain20) < 9 and volr > 1.15 and amp > 3.0:
        pat = 'eat_wash'
    else:
        pat = 'other'
    return dict(gain20=gain20, volr=volr, amp=amp, pull=pull, pattern=pat)


PAT_CN = {'hard_eat': '硬吃货', 'light_attack': '趁清淡进攻',
          'dist_end': '出货尾声', 'eat_wash': '边吃边洗', 'other': '其它'}


def pos60_of(win):
    hi = max(float(b['high']) for b in win[-60:])
    c0 = float(win[-1]['close'])
    return (c0 / hi - 1) * 100 if hi else 0.0


def draw_candle(path, snaps, meta):
    bars = snaps[-120:]
    fig, ax = plt.subplots(2, 1, figsize=(11, 6), gridspec_kw={'height_ratios': [3, 1]})
    m = len(bars)
    for i, b in enumerate(bars):
        o = float(b['open']); c = float(b['close']); lo = float(b['low']); hi = float(b['high'])
        col = '#C62828' if c >= o else '#1B7A3D'
        ax[0].plot([i, i], [lo, hi], color=col, lw=0.7)
        ax[0].plot([i-0.3, i+0.3], [o, o], color=col, lw=0.7)
        ax[0].plot([i-0.3, i+0.3], [c, c], color=col, lw=0.7)
    ax[0].set_title(meta, fontsize=10)
    ticks = range(0, m, 20)
    ax[0].set_xticks(list(ticks)); ax[0].set_xticklabels([bars[i]['date'][5:] for i in ticks])
    ax[0].grid(alpha=0.25)
    vol = [float(b['volume']) for b in bars]
    cols = ['#C62828' if float(bars[i]['close']) >= float(bars[i]['open']) else '#1B7A3D' for i in range(m)]
    ax[1].bar(range(m), vol, color=cols, width=0.8)
    ax[1].set_xticks(list(ticks)); ax[1].set_xticklabels([bars[i]['date'][5:] for i in ticks])
    ax[1].set_title('volume', fontsize=8)
    plt.tight_layout()
    plt.savefig(path, dpi=90)
    plt.close(fig)


def _load():
    store = json.load(open(os.path.join(ROOT, 'data', 'kline_store.json'), encoding='utf-8'))
    snap = {}
    p = os.path.join(ROOT, 'data', '_market_snapshot.json')
    if os.path.exists(p):
        try:
            snap = json.load(open(p, encoding='utf-8'))
        except Exception:
            snap = {}
    codes = [c for c in store if not c.startswith(('sh000', 'sz399'))]
    return store, snap, codes


def scan_rule(step, start, dump):
    store, snap, codes = _load()
    g = defaultdict(list)
    raw = []
    ne = 0
    for idx, code in enumerate(codes):
        ent = store.get(code) or {}
        snaps = ent.get('snaps') or []
        if len(snaps) < MIN_LOOK + max(FWD) + 1:
            continue
        name = ent.get('name') or ''
        closes = [float(b['close']) for b in snaps]
        highs = [float(b['high']) for b in snaps]
        lows = [float(b['low']) for b in snaps]
        dates = [b['date'] for b in snaps]
        mvn = (snap.get(code) or {}).get('mv_total_yi')
        cnow = closes[-1] or 1.0
        for t in range(MIN_LOOK - 1, len(snaps) - max(FWD), step):
            if start and dates[t][:10] < start:
                continue
            win = snaps[t - MIN_LOOK + 1:t + 1]
            mv_t = (mvn * closes[t] / cnow) if mvn else None
            fstore = {code: {'snaps': win, 'name': name}}
            fsnap = {code: {'mv_total_yi': mv_t}} if mv_t else {}
            try:
                r = ci.classify(code, fstore, fsnap, {})
            except Exception:
                continue
            if not r:
                continue
            mf = morph_features(win)
            if not mf:
                continue
            c0 = closes[t]
            f = [(closes[t + k] / c0 - 1) * 100 for k in FWD]
            p60 = pos60_of(win)
            amps = [(highs[t + k] - lows[t + k]) / (closes[t + k - 1] or 1) * 100 for k in range(1, 21)]
            amp20 = sum(amps) / 20.0
            key = (r['label'], mf['pattern'])
            g[key].append((f[0], f[1], f[2]))
            raw.append(dict(code=code, date=dates[t], label=r['label'], pattern=mf['pattern'],
                            pos60=round(p60, 1), volr=round(mf['volr'], 2), gain20=round(mf['gain20'], 2),
                            amp20=round(amp20, 2), f5=round(f[0], 2), f20=round(f[1], 2), f60=round(f[2], 2)))
            ne += 1
        if (idx + 1) % 100 == 0:
            print('  ...%d/%d | %d' % (idx + 1, len(codes), ne), flush=True)
    print('\n=== morph x ctrl_label fwd (N>=30) ===')
    print('%-10s %-16s %7s %6s %7s %7s %7s' % ('morph', 'ctrl', 'N', 'win5', 'mean20', 'mean60', 'amp20'))
    rows = []
    for (lab, pat), vals in g.items():
        if len(vals) < 30:
            continue
        n = len(vals)
        win = sum(1 for x in vals if x[0] > 0) / n * 100
        m20 = sum(x[1] for x in vals) / n
        m60 = sum(x[2] for x in vals) / n
        ampf = sum(r['amp20'] for r in raw if r['label'] == lab and r['pattern'] == pat) / n
        rows.append(((lab, pat), n, win, m20, m60, ampf))
    rows.sort(key=lambda x: -x[4])
    for (lab, pat), n, win, m20, m60, ampf in rows:
        print('%-10s %-16s %7d %6.1f %7.2f %7.2f %7.2f' % (PAT_CN[pat], lab, n, win, m20, m60, ampf))
    if dump:
        op = os.path.join(ROOT, 'data', '_morph_raw.jsonl')
        with open(op, 'w', encoding='utf-8') as fo:
            for r in raw:
                fo.write(json.dumps(r, ensure_ascii=False) + '\n')
        print('\n-> raw %d -> %s' % (len(raw), op))
    return raw


def render_label(label, out, top):
    os.makedirs(out, exist_ok=True)
    store, snap, codes = _load()
    buckets = defaultdict(list)
    for code in codes:
        ent = store.get(code) or {}
        snaps = ent.get('snaps') or []
        if len(snaps) < MIN_LOOK + max(FWD) + 1:
            continue
        name = ent.get('name') or ''
        closes = [float(b['close']) for b in snaps]
        dates = [b['date'] for b in snaps]
        mvn = (snap.get(code) or {}).get('mv_total_yi')
        cnow = closes[-1] or 1.0
        for t in range(MIN_LOOK - 1, len(snaps) - max(FWD), 5):
            win = snaps[t - MIN_LOOK + 1:t + 1]
            mv_t = (mvn * closes[t] / cnow) if mvn else None
            fstore = {code: {'snaps': win, 'name': name}}
            fsnap = {code: {'mv_total_yi': mv_t}} if mv_t else {}
            try:
                r = ci.classify(code, fstore, fsnap, {})
            except Exception:
                continue
            if not r or r['label'] != label:
                continue
            mf = morph_features(win)
            if not mf:
                continue
            c0 = closes[t]
            if c0 <= 0:
                continue
            f20 = (closes[t + 20] / c0 - 1) * 100
            f60 = (closes[t + 60] / c0 - 1) * 100
            buckets[mf['pattern']].append((code, t, f20, f60, mf))

    cnt = 0
    for pat, items in buckets.items():
        items.sort(key=lambda x: x[2])
        picks = items[len(items)//2:len(items)//2+1] + [items[-1], items[0]] if len(items) >= 3 else items
        for (code, t, f20, f60, mf) in picks[:3]:
            win = store[code]['snaps'][t - MIN_LOOK + 1:t + 1]
            path = os.path.join(out, code + '_' + win[-1]['date'] + '_' + pat + '.png')
            draw_candle(path, win, pat)
            cnt += 1
            if cnt >= top:
                break
        if cnt >= top:
            break
    print('rendered', cnt, out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--rule', action='store_true')
    ap.add_argument('--label')
    ap.add_argument('--out', default='data/morph')
    ap.add_argument('--top', type=int, default=9)
    ap.add_argument('--step', type=int, default=5)
    ap.add_argument('--start')
    ap.add_argument('--no-dump', action='store_true')
    a = ap.parse_args()
    if a.rule:
        scan_rule(a.step, a.start, not a.no_dump)
    elif a.label:
        render_label(a.label, a.out, a.top)
    else:
        ap.print_help()


if __name__ == '__main__':
    main()
