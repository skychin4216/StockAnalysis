# -*- coding: utf-8 -*-
"""WBO 短线「信号日贴顶闸」**组合级** A/B（2026-12-15）。

## 为什么要有这个脚本

`smalltools/bt/wbo_pos60_gate_bt.py` 测的是**信号级**效应（把贴顶信号整笔剔除后
逐笔统计），和生产差一层：生产是「每轮取前 N 只」，剔掉一只会被**下一只补位**。
所以这里用**生产同款** `wbo_short.scan_short(asof=...)` 跑真实候选池，再在
候选集上离线模拟三种贴顶闸档位，重排取 top5 做组合口径比较。

## 归因背景（smalltools/bt/loss_attribution.py，141 锚点 / 599 笔 / 2015-2026）

「选到跌的票」的真实机制是**选到涨太多的票（追高）**：

| 买入日 pos60（近 60 日收盘区间位置 0~100） | n | 胜率 | 均收益 | PF |
|---|---|---|---|---|
| 极低 0~30 | 168 | 66.7% | +8.68% | 4.46 |
| 中低 30~60 | 162 | 58.0% | +6.88% | 3.25 |
| 偏高 60~85 | 86 | 58.1% | +7.74% | 4.23 |
| **贴顶 85~100** | 182 | **44.0%** | **+2.41%** | **1.90** |

短线 A 档在强势大盘时 81% 的选中票 pos60>85（跌透时仅 17%）→
「短线低吸」在强势市场里实际变成了「追高」。

## 口径

  · 锚点 = sh000001 交易日，start 起每 step 个交易日一次；每锚点把全池 K 线截断到
    asof 且只保留最后 keep-bars 根（无未来函数），跑 `wbo_short.scan_short(asof=...)`。
  · 扫描时三个闸全部置 off（卖出冷却 / 连涨追高 / 贴顶），拿到**干净基础分**候选集；
    再离线模拟各档位（含生产默认的「连涨追高 report 扣 15 分」）并重排取 top5。
  · 前向：asof 收盘买入 → 后 5 根收盘收益（持仓窗口含脏点整笔剔除，AGENTS.md §3 定规）；
    同时统计持有期最高涨幅（兑现≥3% 口径）。

## 档位

  base_off     无任何标注（对照下界）
  base_chase   = 生产现状（连涨追高 report 扣 15 分，卖出冷却 on 硬否决）
  p60_report   = 生产现状 + 贴顶标注（扣 15 分，不删票）
  p60_on       = 生产现状 + 贴顶硬否决（贴顶票直接剔除，由下一只补位）

用法：
    python smalltools/wbo/wbo_pos60_gate_prod_bt.py --start 2008-01-01 --step 5
产物：data/stats/wbo_pos60_gate_prod_bt.json
"""
from __future__ import print_function
import argparse
import json
import os
import statistics
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kline import kline_store as K          # noqa: E402
from wbo import wbo_short as W              # noqa: E402

OUT = os.path.join(_ROOT, 'data', 'stats', 'wbo_pos60_gate_prod_bt.json')


# ── 档位定义 ───────────────────────────────────────────────────────────
# 每个档位：name → (drop_fn, penalty_fn)；作用于扫描得到的候选 dict。
# 生产 report 口径：只要有任何标注（追高 or 贴顶）就扣 15 分（合计一次，不是每条 15）。
MODES = {
    'base_off':     {'drop': lambda r: False,
                     'pen': lambda r: 0},
    'base_chase':   {'drop': lambda r: False,
                     'pen': lambda r: 15 if r.get('chase_hit') else 0},
    'p60_report':   {'drop': lambda r: False,
                     'pen': lambda r: 15 if (r.get('chase_hit') or r.get('p60_flag')) else 0},
    'p60_on':       {'drop': lambda r: bool(r.get('p60_flag')),
                     'pen': lambda r: 15 if r.get('chase_hit') else 0},
}


def trading_dates(store, start, end=None):
    snaps = (store.get('sh000001') or {}).get('snaps') or []
    return [str(s['date']) for s in snaps
            if s.get('close') and str(s.get('date') or '') >= start
            and (end is None or str(s.get('date') or '') <= end)]


def sliced(store, asof, keep):
    out = {}
    for code, ent in store.items():
        sn = [s for s in (ent.get('snaps') or [])
              if s.get('close') and str(s.get('date') or '') <= asof][-keep:]
        if len(sn) >= 90:
            out[code] = {'name': ent.get('name'), 'snaps': sn}
    return out


def fwd(store, code, asof, days=5):
    """asof 收盘买入 → 后 days 根收盘收益% + 期间最高涨幅%；脏点返回 (None, None)。"""
    snaps = [s for s in ((store.get(code) or {}).get('snaps') or []) if s.get('close')]
    idx = next((i for i, s in enumerate(snaps) if str(s.get('date') or '') == asof), None)
    if idx is None or idx + days >= len(snaps):
        return None, None
    win = snaps[idx:idx + days + 1]
    cs = [float(s['close']) for s in win]
    if any(c <= 0 for c in cs):
        return None, None
    for a, b in zip(cs, cs[1:]):
        if abs(b / a - 1) > 0.21:
            return None, None
    ret = (cs[-1] / cs[0] - 1) * 100
    hs = [float(s.get('high') or s.get('close') or 0) for s in snaps[idx:idx + days + 1]]
    peak = (max(hs) / cs[0] - 1) * 100 if hs and cs[0] > 0 else None
    return ret, peak


def _stat(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {'n': 0, 'mean': 0.0, 'median': 0.0, 'win_pct': 0.0, 'pf': 0.0}
    g = sum(x for x in xs if x > 0)
    l = -sum(x for x in xs if x < 0)
    return {'n': len(xs), 'mean': round(sum(xs) / len(xs), 3),
            'median': round(statistics.median(xs), 3),
            'win_pct': round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
            'pf': round(g / l, 2) if l > 0 else 99.9}


def collect(a):
    store = K.load_store()
    # 固定全池，不用当前埋伏池文件（避免前视偏差）
    W.pool_codes = lambda st, *args, **kw: [
        (c, 'all') for c in st
        if c.startswith(('sh', 'sz')) and not c.startswith(('sh000', 'sz399'))]
    dates = trading_dates(store, a.start, a.end)
    anchors = dates[::max(1, a.step)]
    # 三个闸全 off → 干净基础分候选集，档位差异在离线模拟里做
    os.environ['WBO_SELL_COOLDOWN'] = a.sell_mode
    os.environ['WBO_CHASE_GATE'] = 'off'
    os.environ['WBO_POS60_GATE'] = 'off'
    rows = []
    t0 = time.time()
    for n, asof in enumerate(anchors, 1):
        sl = sliced(store, asof, a.keep)
        try:
            picks = W.scan_short(sl, asof=asof, max_items=a.max_items, main_board=True)
        except Exception as e:                                    # noqa: BLE001
            print('[%d/%d] %s 扫描异常 %s' % (n, len(anchors), asof, e), flush=True)
            continue
        for p in picks:
            ex = p.get('extra') or {}
            ret, peak = fwd(store, p.get('code'), asof, a.hold)
            rows.append({
                'asof': asof, 'code': p.get('code'), 'name': p.get('name'),
                'score': p.get('score'),
                'scheme': str(ex.get('wbo_scheme') or ''),
                'chase_hit': bool(ex.get('chase_hit')),
                'p60_sig': ex.get('pos60_sig'),
                'p60_flag': bool(ex.get('pos60_sig_flag')),
                'fwd5': ret, 'peak5': peak,
            })
        if n % 20 == 0 or n == len(anchors):
            print('[%d/%d] %s 候选 %d  %.0fs' % (n, len(anchors), asof, len(rows),
                                                time.time() - t0), flush=True)
    return rows, anchors


def _rank(cands, mode):
    """按档位重排（复刻生产排序：分数降序 + 同分按代码；L3 龙头置顶）。"""
    spec = MODES[mode]
    kept = []
    for r in cands:
        if spec['drop'](r):
            continue
        sc = r['score'] - spec['pen'](r)
        kept.append((sc, r))
    leaders = [x for x in kept if x[1].get('scheme') == 'LEADER_L3']
    rest = [x for x in kept if x[1].get('scheme') != 'LEADER_L3']
    rest.sort(key=lambda x: (-x[0], x[1].get('code') or ''))
    return [r for _, r in leaders] + [r for _, r in rest]


def eval_mode(cands, anchors, mode, top=5):
    per_anchor = []
    trades = []
    for asof in anchors:
        cs = [r for r in cands if r['asof'] == asof]
        sel = _rank(cs, mode)[:top]
        if not sel:
            continue
        rs = [r['fwd5'] for r in sel if r.get('fwd5') is not None]
        if not rs:
            continue
        per_anchor.append(sum(rs) / len(rs))
        trades.extend(sel)
    port = {
        'anchors': len(per_anchor),
        'anchor_mean': round(sum(per_anchor) / len(per_anchor), 4) if per_anchor else None,
        'anchor_median': round(statistics.median(per_anchor), 4) if per_anchor else None,
        'anchor_win_pct': round(100.0 * sum(1 for x in per_anchor if x > 0) / len(per_anchor), 1)
                          if per_anchor else None,
        'trade_fwd5': _stat([r['fwd5'] for r in trades]),
        'trade_peak5': _stat([r['peak5'] for r in trades]),
        'cash3_pct': round(100.0 * sum(1 for r in trades
                                       if r.get('peak5') is not None and r['peak5'] >= 3)
                           / max(1, len(trades)), 1),
    }
    return port, trades


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='2008-01-01')
    ap.add_argument('--end', default=None)
    ap.add_argument('--step', type=int, default=5)
    ap.add_argument('--hold', type=int, default=5)
    ap.add_argument('--max-items', type=int, default=50)
    ap.add_argument('--keep', type=int, default=600, help='每票保留最近 K 线根数')
    ap.add_argument('--sell-mode', default='on', help='卖出信号冷却档（生产 on）')
    ap.add_argument('--out', default=OUT)
    a = ap.parse_args()

    rows, anchors = collect(a)
    print('\n=== WBO 信号日贴顶闸 组合级 A/B ===')
    print('锚点 %d 个（%s ~ %s）｜候选 %d 笔'
          % (len(anchors), a.start, anchors[-1] if anchors else '-', len(rows)))

    res = {}
    for mode in MODES:
        port, trades = eval_mode(rows, anchors, mode)
        res[mode] = port
        print('%-12s 轮均 %+6.3f%% 轮胜 %5.1f%% | 逐笔 n=%-5d 均%+6.2f%% 胜%5.1f%% PF%5.2f | 兑现>=3%% %5.1f%%'
              % (mode, port['anchor_mean'] or 0, port['anchor_win_pct'] or 0,
                 port['trade_fwd5']['n'], port['trade_fwd5']['mean'], port['trade_fwd5']['win_pct'],
                 port['trade_fwd5']['pf'], port['cash3_pct']))

    base = res['base_chase']
    print('\n── 相对生产现状 base_chase 的增量 ──')
    for mode in ('p60_report', 'p60_on'):
        p = res[mode]
        print('%-12s 轮均 %+0.3fpp | 逐笔胜率 %+0.1fpp | PF %+0.2f | 兑现>=3%% %+0.1fpp'
              % (mode, (p['anchor_mean'] or 0) - (base['anchor_mean'] or 0),
                 p['trade_fwd5']['win_pct'] - base['trade_fwd5']['win_pct'],
                 p['trade_fwd5']['pf'] - base['trade_fwd5']['pf'],
                 p['cash3_pct'] - base['cash3_pct']))

    # 分档位看：贴顶闸是否该对某些档位豁免（E 右侧确认 PF6.77、D 直达）
    print('\n── 分档位（top5 选中的逐笔，base vs p60_on）──')
    by_scheme = {}
    for mode in ('base_chase', 'p60_on'):
        _, trades = eval_mode(rows, anchors, mode)
        for r in trades:
            by_scheme.setdefault(r.get('scheme') or '?', {}).setdefault(mode, []).append(r)
    for sch in sorted(by_scheme):
        g = by_scheme[sch]
        b = _stat([x['fwd5'] for x in g.get('base_chase', [])])
        o = _stat([x['fwd5'] for x in g.get('p60_on', [])])
        print('%-8s base n=%-4d 均%+6.2f%% 胜%5.1f%% PF%5.2f  →  p60_on n=%-4d 均%+6.2f%% 胜%5.1f%% PF%5.2f'
              % (sch, b['n'], b['mean'], b['win_pct'], b['pf'],
                 o['n'], o['mean'], o['win_pct'], o['pf']))

    # 贴顶组 vs 非贴顶组（原始候选层面）
    topg = [r for r in rows if r.get('p60_flag')]
    lowg = [r for r in rows if not r.get('p60_flag')]
    print('\n── 候选层面：贴顶组 vs 非贴顶组（fwd5）──')
    for name, g in (('贴顶', topg), ('非贴顶', lowg)):
        s = _stat([r['fwd5'] for r in g])
        print('%-6s n=%-5d 均%+6.2f%% 胜%5.1f%% PF%5.2f' % (name, s['n'], s['mean'],
                                                             s['win_pct'], s['pf']))

    doc = {
        'built_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'name': 'WBO 信号日贴顶闸 组合级 A/B',
        'cmd': 'python smalltools/wbo/wbo_pos60_gate_prod_bt.py --start %s --step %d --keep %d'
               % (a.start, a.step, a.keep),
        'window': {'start': a.start, 'end': anchors[-1] if anchors else '',
                   'step_trading_days': a.step, 'keep_bars': a.keep,
                   'hold': a.hold, 'sell_mode': a.sell_mode},
        'candidates': len(rows), 'anchors': len(anchors),
        'modes': res,
        'scheme_split': {sch: {m: _stat([x['fwd5'] for x in g.get(m, [])])
                               for m in ('base_chase', 'p60_on')}
                         for sch, g in by_scheme.items()},
        'top_vs_low': {'贴顶': _stat([r['fwd5'] for r in topg]),
                       '非贴顶': _stat([r['fwd5'] for r in lowg])},
        'rows': rows,
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print('\n产物 → %s' % a.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
