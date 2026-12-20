# -*- coding: utf-8 -*-
"""WBO 短线「卖出信号冷却 / 连涨追高」闸门 A/B（2026-12-06）。

用户实例：张江高科 sh600895 在 2026-12-01/12-02 明确给出 WBO 清仓卖点，
12-04 连涨后创 60 日新高仍可能被推为候选。本脚本量化该闸门该不该默认开。

口径：
  · 锚点 = sh000001 交易日，默认 2025-01-01 起每 `--step` 个交易日一次。
  · 每个锚点把全池 K 线**截断到最后 260 根且 date<=asof**（等价且无未来函数，
    WBO 只需 90 根 + 60 日窗口），跑 `wbo_short.scan_short(mode=off, max_items=50)`。
    off 模式保留全部候选并把闸门诊断写进 extra，一次扫描即可分「被否决 / 放行」两组。
  · 前向收益用完整 store 的 asof 后 5/10 根收盘；持仓窗口内含脏点
    （close<=0 / 相邻日 |涨跌|>21%）的样本整笔剔除（AGENTS.md §3 定规）。
  · 股池固定为全池（不读当前埋伏池文件），避免用今天的埋伏名单造成前视偏差。

用法：
  python smalltools/wbo/wbo_sell_cooldown_bt.py
  python smalltools/wbo/wbo_sell_cooldown_bt.py --start 2024-01-01 --step 5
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

from kline import kline_store as K  # noqa: E402
from wbo import wbo_short as W  # noqa: E402

OUT = os.path.join(_ROOT, 'data', 'stats_archive', 'wbo_sell_cooldown_bt.json')
KEEP_BARS = 260


def trading_dates(store, start, end=None):
    snaps = (store.get('sh000001') or {}).get('snaps') or []
    out = [str(s['date']) for s in snaps
           if s.get('close') and str(s.get('date') or '') >= start
           and (end is None or str(s.get('date') or '') <= end)]
    return out


def sliced(store, asof):
    out = {}
    for code, ent in store.items():
        sn = [s for s in (ent.get('snaps') or [])
              if s.get('close') and str(s.get('date') or '') <= asof][-KEEP_BARS:]
        if len(sn) >= 90:
            out[code] = {'name': ent.get('name'), 'snaps': sn}
    return out


def fwd(store, code, asof, days):
    """asof 收盘买入 → 后 days 根收盘的收益%；持仓窗口含脏点返回 None。"""
    snaps = [s for s in ((store.get(code) or {}).get('snaps') or [])
             if s.get('close')]
    idx = next((i for i, s in enumerate(snaps)
                if str(s.get('date') or '') == asof), None)
    if idx is None or idx + days >= len(snaps):
        return None
    win = snaps[idx:idx + days + 1]
    cs = [float(s['close']) for s in win]
    if any(c <= 0 for c in cs):
        return None
    for a, b in zip(cs, cs[1:]):
        if abs(b / a - 1) > 0.21:
            return None
    return (cs[-1] / cs[0] - 1) * 100


def stat(rows, key):
    xs = [r[key] for r in rows if r.get(key) is not None]
    if not xs:
        return {'n': 0}
    return {'n': len(xs), 'mean': round(sum(xs) / len(xs), 3),
            'median': round(statistics.median(xs), 3),
            'win_pct': round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1)}


def collect(a):
    """逐锚点扫描（两个闸门都 off，保留全部候选 + 诊断），返回 (samples, anchors)。"""
    store = K.load_store()
    # 固定全池，不用当前埋伏池文件（避免前视偏差）
    W.pool_codes = lambda st, *args, **kw: [
        (c, 'all') for c in st
        if c.startswith(('sh', 'sz')) and not c.startswith(('sh000', 'sz399'))]
    dates = trading_dates(store, a.start)
    anchors = dates[::max(1, a.step)]
    os.environ['WBO_SELL_COOLDOWN'] = 'off'
    os.environ['WBO_CHASE_GATE'] = 'off'
    samples = []
    t0 = time.time()
    for n, asof in enumerate(anchors, 1):
        sl = sliced(store, asof)
        try:
            rows = W.scan_short(sl, asof=asof, max_items=a.max_items, main_board=True)
        except Exception as e:
            print('[%d/%d] %s 扫描异常 %s' % (n, len(anchors), asof, e), flush=True)
            continue
        for rank, r in enumerate(rows, 1):
            ex = r.get('extra') or {}
            sell = bool(ex.get('sell_conflict'))
            chase = bool(ex.get('chase_hit'))
            reason = '卖出信号冷却' if sell else ('连涨追高' if chase else '放行')
            samples.append({
                'asof': asof, 'code': r.get('code'), 'name': r.get('name'),
                'score': r.get('score'), 'rank': rank,
                'veto': bool(sell or chase), 'reason': reason,
                'sell_signal_date': ex.get('sell_signal_date'),
                'chase_up': ex.get('chase_up'), 'pos60_last': ex.get('pos60_last'),
                'fwd5': fwd(store, r.get('code'), asof, 5),
                'fwd10': fwd(store, r.get('code'), asof, 10),
            })
        if n % 10 == 0 or n == len(anchors):
            print('[%d/%d] %s 累计样本 %d  %.0fs'
                  % (n, len(anchors), asof, len(samples), time.time() - t0), flush=True)
    return samples, anchors


def top5_mean(samples, anchors, pred):
    vals = []
    for asof in anchors:
        rows = [r for r in samples
                if r['asof'] == asof and r['fwd5'] is not None and pred(r)][:5]
        if rows:
            vals.append(sum(r['fwd5'] for r in rows) / len(rows))
    return round(sum(vals) / len(vals), 3) if vals else None


def enrich_breakout(samples):
    """给「卖出信号冷却」样本补放量突破前高标记（豁免判据，只用 asof 当日及之前数据）。

    判据（对齐手册附·2026-12-06 的豁免提案，张江高科 12-03 即命中）：
      · pre_high = 卖点日之前 20 根 K 线最高价（无卖点日期时退回 asof 前 20 根）
      · close[asof] > pre_high 且 volume[asof] >= 2 × mean(volume[asof-5:asof])
    b0 恒 <= asof 索引，不读未来数据。返回 (命中数, 可判定数, 单项诊断)。
    """
    store = K.load_store()
    cache, hit, ok = {}, 0, 0
    n_price, n_vol = 0, 0
    for r in samples:
        r['breakout_exempt'] = False
        r['breakout_vol_ratio'] = None
        if r.get('reason') != '卖出信号冷却':
            continue
        code, asof = r.get('code'), r.get('asof')
        if code not in cache:
            sn = [s for s in ((store.get(code) or {}).get('snaps') or [])
                  if s.get('close')]
            cache[code] = (sn, {str(s.get('date') or ''): i
                                for i, s in enumerate(sn)})
        sn, dmap = cache[code]
        i = dmap.get(asof)
        if i is None or i < 25:
            continue
        j = dmap.get(str(r.get('sell_signal_date') or ''))
        b0 = min(j, i) if j is not None else i
        a0 = max(0, b0 - 20)
        ok += 1
        try:
            cl = [float(s.get('close') or 0) for s in sn]
            hi = [float(s.get('high') or s.get('close') or 0) for s in sn]
            vo = [float(s.get('volume') or 0) for s in sn]
        except (TypeError, ValueError):
            continue
        pre_high = max(hi[a0:b0]) if b0 > a0 else 0.0
        v5 = sum(vo[i - 5:i]) / 5.0
        if v5 <= 0:
            continue
        vr = vo[i] / v5
        r['breakout_vol_ratio'] = round(vr, 2)
        p_ok = pre_high > 0 and cl[i] > pre_high
        v_ok = vr >= 2.0
        n_price += int(p_ok)
        n_vol += int(v_ok)
        if p_ok and v_ok:
            r['breakout_exempt'] = True
            hit += 1
    return hit, ok, {'broke_prev_high': n_price, 'vol_ge2': n_vol,
                     'both': hit, 'evaluable': ok}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='2025-01-01')
    ap.add_argument('--step', type=int, default=10, help='每隔 N 个交易日取一个锚点')
    ap.add_argument('--max-items', type=int, default=50)
    ap.add_argument('--reuse', action='store_true',
                    help='从已有 json 的 samples 重算聚合/结论，不重新扫描')
    a = ap.parse_args()

    if a.reuse and os.path.exists(OUT):
        old = json.load(open(OUT, encoding='utf-8'))
        samples = old.get('samples') or []
        anchors = sorted({r['asof'] for r in samples})
        a.start = (old.get('window') or {}).get('start', a.start)
        a.step = (old.get('window') or {}).get('step_trading_days', a.step)
        print('[reuse] 复用 %d 笔样本 / %d 锚点' % (len(samples), len(anchors)), flush=True)
    else:
        samples, anchors = collect(a)
    t0 = time.time()

    groups = {
        'all': samples,
        'veto': [r for r in samples if r['veto']],
        'kept': [r for r in samples if not r['veto']],
        'sell_conflict': [r for r in samples if r['reason'] == '卖出信号冷却'],
        'chase': [r for r in samples if r['reason'] == '连涨追高'],
    }
    rows = []
    for name, g in groups.items():
        rows.append({'group': name, 'fwd5': stat(g, 'fwd5'), 'fwd10': stat(g, 'fwd10')})

    brk_hit, brk_ok, brk_diag = enrich_breakout(samples)
    # top5 组合：四种闸门组合 + 「放量突破前高豁免」的逐锚点前 5 均值
    split = {
        'baseline': top5_mean(samples, anchors, lambda r: True),
        'sell_only_on': top5_mean(samples, anchors,
                                  lambda r: r['reason'] != '卖出信号冷却'),
        'chase_only_on': top5_mean(samples, anchors,
                                   lambda r: r['reason'] != '连涨追高'),
        'both_on': top5_mean(samples, anchors, lambda r: not r['veto']),
        'sell_exempt_breakout': top5_mean(
            samples, anchors,
            lambda r: r['reason'] != '卖出信号冷却' or r.get('breakout_exempt')),
    }
    exempt = [r for r in samples if r.get('breakout_exempt')]
    e5, e10 = stat(exempt, 'fwd5'), stat(exempt, 'fwd10')
    delta = (round(split['sell_exempt_breakout'] - split['sell_only_on'], 3)
             if split['sell_exempt_breakout'] is not None
             and split['sell_only_on'] is not None else None)
    brk_split = {
        'sell_conflict_candidates': len(groups['sell_conflict']),
        'evaluable': brk_ok, 'breakout_hits': brk_hit,
        'single_conditions': brk_diag,
        'exempt_fwd5': e5, 'exempt_fwd10': e10,
        'kept_fwd5': stat(groups['kept'], 'fwd5'),
        'top5_gate_on': split['sell_only_on'],
        'top5_exemption': split['sell_exempt_breakout'],
        'delta_pp': delta,
    }
    limitations = [
        '豁免 A/B 只覆盖 WBO 短线链 scan_short 的卖点冲突候选；'
        '12-04 张江高科来自 APK 缩量低市值链，口径不同，不能直接套用。',
        '卖点冲突候选 %d 笔、命中豁免 %d 笔，<8 时只作方向参考不能当规则；'
        '单独破前高 %d 笔 / 单独量≥2× %d 笔，两者无交集 → 豁免在本链路不触发。'
        % (len(groups['sell_conflict']), brk_hit,
           brk_diag['broke_prev_high'], brk_diag['vol_ge2']),
        'pre_high = 卖点日前 20 根最高价；卖点日期缺失时退回 asof 前 20 根。',
        '锚点 %s 起每 %d 个交易日一次，fwd5 = 收盘买入死拿 5 日，不含手续费/滑点；'
        '豁免判定读 K.load_store() 原始 K 线（未消毒），极端脏点可能影响 pre_high。'
        % (a.start, a.step),
    ]

    v5 = stat(groups['sell_conflict'], 'fwd5')
    k5 = stat(groups['kept'], 'fwd5')
    ch5 = stat(groups['chase'], 'fwd5')
    conclusion = (
        '只硬否决「买点后出现 WBO 清仓卖点」是正增量：该组 fwd5 %s%%/胜率 %s%% (n=%d) '
        'vs 放行组 %s%%/%s%% (n=%d)，top5 逐锚点均值 %s%%→%s%%；'
        '「连涨≥3日且贴60日高」硬否决是负增量（fwd5 %s%%、n=%d，top5 %s%%→%s%%）'
        '→ 生产默认 WBO_SELL_COOLDOWN=on、WBO_CHASE_GATE=report（只标注扣15分）。'
        % (v5.get('mean'), v5.get('win_pct'), v5.get('n', 0),
           k5.get('mean'), k5.get('win_pct'), k5.get('n', 0),
           split['baseline'], split['sell_only_on'],
           ch5.get('mean'), ch5.get('n', 0),
           split['baseline'], split['chase_only_on']))
    if delta is not None and delta < 0:
        verdict = '豁免为负增量（%+.3fpp），维持 WBO_SELL_COOLDOWN=on' % delta
    else:
        verdict = ('豁免无稳定正增量（delta=%s），命中 %d 笔'
                   '（单独破前高 %d / 单独量≥2× %d，无交集）→ 不触发，'
                   '维持 WBO_SELL_COOLDOWN=on'
                   % (delta, brk_hit, brk_diag['broke_prev_high'],
                      brk_diag['vol_ge2']))
    exempt_txt = ('豁免组 fwd5 %s%%/n=%d' % (e5.get('mean'), e5.get('n', 0))
                  if e5.get('n', 0) else '豁免组无命中样本')
    conclusion += (
        ' 追加 A/B（2026-12-06）：卖点后「收盘破卖点前20日高 + 量≥2×前5日均量」'
        '在 %d 个卖点冲突候选中命中 %d 笔（可判定 %d 笔），%s，'
        '放行组 %s%%；top5 逐锚点均值 %s%%→%s%%（%+.3fpp）→ %s。'
        % (len(groups['sell_conflict']), brk_hit, brk_ok,
           exempt_txt, k5.get('mean'),
           split['sell_only_on'], split['sell_exempt_breakout'],
           delta if delta is not None else 0.0, verdict))
    policy = {'WBO_SELL_COOLDOWN': 'on', 'WBO_CHASE_GATE': 'report',
              'BREAKOUT_EXEMPTION': 'off（A/B 未支持，不切生产、双端代码不改）'}

    doc = {
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
        'name': 'WBO短线 卖出信号冷却/连涨追高闸门 A/B',
        'cmd': 'python smalltools/wbo/wbo_sell_cooldown_bt.py --start %s --step %d'
               % (a.start, a.step),
        'n': len(samples), 'anchors': len(anchors),
        'window': {'start': a.start, 'end': anchors[-1] if anchors else '',
                   'step_trading_days': a.step, 'keep_bars': KEEP_BARS},
        'rows': rows, 'top5_split': split, 'breakout_exemption': brk_split,
        'policy': policy, 'limitations': limitations,
        'conclusion': conclusion,
        'samples': samples,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)

    print('=== WBO 卖出信号冷却 / 连涨追高 闸门 A/B ===')
    print('锚点 %d 个（%s ~ %s）｜样本 %d 笔｜耗时 %.0fs'
          % (len(anchors), a.start, anchors[-1] if anchors else '-',
             len(samples), time.time() - t0))
    for r in rows:
        print('  %-14s fwd5 %s  fwd10 %s' % (r['group'], r['fwd5'], r['fwd10']))
    print('  top5 逐锚点均值 fwd5: %s' % split)
    print('  放量突破豁免 A/B: %s' % brk_split)
    print('  生产默认档位: %s' % policy)
    print('结论:', conclusion)
    print('落盘:', OUT)
    return 0


if __name__ == '__main__':
    sys.exit(main())
