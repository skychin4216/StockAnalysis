# -*- coding: utf-8 -*-
"""不仓促删节点 回测（2026-11-28，任务3只读独立脚本）。

用户反悔「不能仓促删除节点」，要验证三件事：
  1) KDJ 在 A2 新基线（OBV谷拐买+峰拐卖+振幅≥3%）上的增量，分市场（强势/中线/跌透）。
  2) 详情页共振（TechChartKit.resonanceOf 9 Sig 同日≥2/强≥3，PC 用 res_maps tol=0 近似）
     是否已用于当前短线链，以及在 A2 基线上共振≥3 的增量。
  3) 上升趋势延续：个股已涨（近20日>10%）时，哪些信号能预测继续涨（fwd5/10），分三市场。

方法论 §120：任何补充条件先查与 A2 的重叠率（<30% 互斥排除），再看均值+胜率双正向。
不改任何现有源码/docs，只落 data/_stats/keep_nodes_20261128.json。
"""
from __future__ import print_function
import io, json, os, sys, time, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from kline import kline_store as K 
from wave.wave_system_bt import build_turn_maps
from multi_algo_bt import amp_ge3, stats
from market.market_env import state3
from resonance.resonance_gate import res_maps
try:
    from wave.wave_point6 import compute_all as P6_compute, sell_point as P6_sell
except Exception:
    P6_compute = P6_sell = None

OUT = os.path.join(ROOT, 'data', '_stats', 'keep_nodes_20261128.json')
SINCE = '2016-01-01'
COST = 0.2
MKTMAP = {'强势': '牛市', '中线': '震荡', '跌透': '熊市'}
GROUPS = ['全市场', '牛市', '震荡', '熊市']


def kdj(h, l, c, n=9):
    """标准 KDJ(9,3,3)：RSV→K(2/3)→D(2/3)→J=3K-2D。无未来函数。"""
    m = len(c)
    KK = [50.0] * m; DD = [50.0] * m; JJ = [50.0] * m
    for t in range(n - 1, m):
        hh = max(h[t - n + 1:t + 1]); ll = min(l[t - n + 1:t + 1])
        rsv = (c[t] - ll) / (hh - ll) * 100 if hh > ll else 50.0
        KK[t] = (2.0 * KK[t - 1] + rsv) / 3.0
        DD[t] = (2.0 * DD[t - 1] + KK[t]) / 3.0
        JJ[t] = 3.0 * KK[t] - 2.0 * DD[t]
    return KK, DD, JJ


def delta(st, bs):
    return {'d_avg': round(st['avg'] - bs['avg'], 3),
            'd_win': round(st['win'] - bs['win'], 2)}


def verdict(overlap, st, bs):
    if overlap < 30:
        return '互斥排除'
    if st['avg'] > bs['avg'] and st['win'] > bs['win']:
        return '正向-可加入'
    return '非正向-排除'


def group_stats(arr, key):
    """arr: list of tuple，按 key 取收益。返回 (n, stats)。"""
    rets = [x[key] for x in arr]
    return (len(rets), stats(rets))


def main():
    t0 = time.time()
    store = K.load_store()

    # ---- 市场状态：sh000001 每个交易日用截至当日的 state3（无未来函数） ----
    sh = [s for s in (store.get('sh000001', {}).get('snaps') or [])
          if float(s.get('close') or 0) > 0]
    idx = {}
    for k in range(len(sh)):
        idx[sh[k].get('date')] = state3(sh[:k + 1])['label']

    def regime_of(date):
        return MKTMAP.get(idx.get(date, '中线'), '震荡')

    def load(code):
        return [x for x in (store[code].get('snaps') or [])
                if float(x.get('close') or 0) > 0 and x.get('date', '') >= SINCE]

    codes = [c for c, e in store.items()
             if not c.startswith(('sh000', 'sz399', 'bj899'))
             and len(e.get('snaps') or []) >= 120]

    # ---- A2 新基线信号：OBV谷拐买 + 峰拐卖 + 振幅≥3% ----
    base = []           # (code, snaps, i, exit_i, ret, market)
    cache = {}          # code -> (res_buy_map, res_sell_map, (K,D,J))
    for ci, c in enumerate(codes):
        s = load(c)
        if len(s) < 120:
            continue
        buy_t, sell_t = build_turn_maps(s)
        if not buy_t:
            continue
        try:
            rbm, rsm = res_maps(s, tol=0)
        except Exception:
            rbm, rsm = {}, {}
        c_arr = [float(x['close']) for x in s]
        h_arr = [float(x['high']) for x in s]
        l_arr = [float(x['low']) for x in s]
        kd = kdj(h_arr, l_arr, c_arr)
        cache[c] = (rbm, rsm, kd)
        for i in sorted(buy_t):
            if i < 60 or i >= len(s) - 5 or not amp_ge3(s, i):
                continue
            ex = [k for k in sell_t if i < k <= min(i + 20, len(s) - 1)]
            k = ex[0] if ex else i + 10
            if k >= len(s):
                continue
            r = (c_arr[k] / c_arr[i] - 1) * 100 - COST
            if abs(r) > 50:
                continue
            base.append((c, s, i, k, r, regime_of(s[i].get('date'))))
        if (ci + 1) % 150 == 0:
            sys.stdout.write('  A2基线 %d/%d\n' % (ci + 1, len(codes)))
            sys.stdout.flush()
    bst = stats([x[4] for x in base])
    print('A2新基线 n=%d avg=%+.3f win=%.2f pl=%.2f' %
          (bst['n'], bst['avg'], bst['win'], bst['pl']))

    # 分组容器
    by_mkt = {g: [] for g in GROUPS}
    for x in base:
        by_mkt['全市场'].append(x)
        by_mkt[x[5]].append(x)

    # ════════ 1. KDJ 增量（分市场，§120：重叠率 + 双正向） ════════
    def kdj_flag(c, i, which):
        KK, DD, JJ = cache[c][2]
        if i < 1:
            return False
        if which == 'KDJ金叉':
            return KK[i - 1] <= DD[i - 1] and KK[i] > DD[i]
        if which == 'J超卖(J<20)':
            return JJ[i] < 20
        if which == 'J超买(J>80)':
            return JJ[i] > 80
        if which == '排除J超买':
            return JJ[i] <= 80
        return False

    kdj_names = ['KDJ金叉', 'J超卖(J<20)', 'J超买(J>80)', '排除J超买']
    kdj_res = {}
    for g in GROUPS:
        arr = by_mkt[g]
        if not arr:
            continue
        bs = stats([x[4] for x in arr])
        row = {'base_n': len(arr), 'base': bs, 'signals': {}}
        for nm in kdj_names:
            hit = [x[4] for x in arr if kdj_flag(x[0], x[2], nm)]
            if not hit:
                row['signals'][nm] = {'n': 0, 'verdict': '无命中'}
                continue
            st = stats(hit)
            ov = 100.0 * len(hit) / len(arr)
            row['signals'][nm] = dict(
                overlap_pct=round(ov, 1), n=st['n'], avg=st['avg'],
                win=st['win'], pl=st['pl'], **delta(st, bs),
                verdict=verdict(ov, st, bs))
        kdj_res[g] = row
        print('KDJ[%s] base avg=%+.2f/win=%.1f' % (g, bs['avg'], bs['win']))
        for nm in kdj_names:
            r = row['signals'][nm]
            print('   %-14s 重叠%.1f%% n=%-6d avg=%+.2f(%+.2f) win=%.1f(%+.1f) → %s' % (
                nm, r.get('overlap_pct', 0), r['n'], r.get('avg', 0),
                r.get('d_avg', 0), r.get('win', 0), r.get('d_win', 0), r.get('verdict')))

    # ════════ 2. 详情页共振：是否已用于短线链 + res_maps≥3 增量 ════════
    detail_note = (
        'APK TechChartKit.resonanceOf 用 9 个 Sig(MACD/WR/RSI/SKDJ/KDJ/BIAS/BOLL/OBV/TREND) '
        '同日真实计数(≥2 画圈/强共振≥3)，只用于详情页展示与共振埋伏扫描；'
        '当前短线链 app/src/main/assets/usecases/short_term_{bullish,oscillation,bearish}_pipeline.xml '
        '已改为 WBO 三节点链(wbo_load→wbo_scan→wbo_output, 2026-11-26)，**不接共振闸**，'
        '即详情页共振信号尚未用于短线选股/做T决策。PC 近似用 _resonance_gate.res_maps(snaps,tol=0)。')
    detail_res = {'wired_note': detail_note, 'groups': {}}
    for g in GROUPS:
        arr = by_mkt[g]
        if not arr:
            continue
        bs = stats([x[4] for x in arr])
        row = {'base_n': len(arr), 'base': bs, 'levels': {}}
        for lv in (2, 3):
            hit = [x[4] for x in arr if cache[x[0]][0].get(x[2], 0) >= lv]
            if not hit:
                row['levels']['共振>=%d' % lv] = {'n': 0, 'verdict': '无命中'}
                continue
            st = stats(hit)
            ov = 100.0 * len(hit) / len(arr)
            row['levels']['共振>=%d' % lv] = dict(
                overlap_pct=round(ov, 1), n=st['n'], avg=st['avg'],
                win=st['win'], pl=st['pl'], **delta(st, bs),
                verdict=verdict(ov, st, bs))
        detail_res['groups'][g] = row
        print('详情页共振[%s]: >=2 %s | >=3 %s' % (
            g, row['levels'].get('共振>=2', {}), row['levels'].get('共振>=3', {})))

    # ════════ 3. 上升趋势延续：个股近20日>10%，哪些信号预测继续涨 ════════
    # 事件 (fwd5, fwd10, flags_dict)；每5日采样，无未来函数。
    events = {g: [] for g in ('牛市', '震荡', '熊市')}
    for ci, c in enumerate(codes):
        s = load(c)
        if len(s) < 90:
            continue
        c_arr = [float(x['close']) for x in s]
        h_arr = [float(x['high']) for x in s]
        l_arr = [float(x['low']) for x in s]
        v_arr = [float(x.get('volume') or 0) for x in s]
        n = len(c_arr)
        KK, DD, JJ = kdj(h_arr, l_arr, c_arr)
        obv = [0.0] * n
        for t in range(1, n):
            obv[t] = obv[t - 1] + (v_arr[t] if c_arr[t] > c_arr[t - 1]
                                   else (-v_arr[t] if c_arr[t] < c_arr[t - 1] else 0))
        p6ind = None
        if P6_compute is not None:
            try:
                p6ind = P6_compute(s)
            except Exception:
                p6ind = None
        for i in range(60, n - 12, 5):
            if c_arr[i - 20] <= 0:
                continue
            chg20 = (c_arr[i] / c_arr[i - 20] - 1) * 100
            if chg20 <= 10:
                continue
            mkt = regime_of(s[i].get('date'))
            f5 = (c_arr[i + 5] / c_arr[i] - 1) * 100
            f10 = (c_arr[i + 10] / c_arr[i] - 1) * 100
            v20 = sum(v_arr[i - 19:i + 1]) / 20.0
            ma5 = sum(c_arr[i - 4:i + 1]) / 5.0
            ma10 = sum(c_arr[i - 9:i + 1]) / 10.0
            ma20 = sum(c_arr[i - 19:i + 1]) / 20.0
            p6peak = False
            if p6ind is not None and P6_sell is not None:
                try:
                    p6peak = bool(P6_sell(s, i, ind=p6ind).get('ok'))
                except Exception:
                    p6peak = False
            flags = {
                '动量_近5日涨': c_arr[i] > c_arr[i - 5],
                '强动量_近5日>3%': (c_arr[i] / c_arr[i - 5] - 1) * 100 > 3,
                '放量_量比>1.2': v20 > 0 and v_arr[i] > 1.2 * v20,
                '缩量_量比<0.8': v20 > 0 and v_arr[i] < 0.8 * v20,
                'OBV同步新高': obv[i] >= max(obv[max(0, i - 20):i + 1]),
                'KDJ高位钝化': KK[i] > 80 and DD[i] > 80,
                '六维波峰卖点': p6peak,
                '均线多头': ma5 > ma10 > ma20,
            }
            events[mkt].append((f5, f10, flags))
        if (ci + 1) % 150 == 0:
            sys.stdout.write('  上升趋势 %d/%d\n' % (ci + 1, len(codes)))
            sys.stdout.flush()

    sig_names = ['动量_近5日涨', '强动量_近5日>3%', '放量_量比>1.2', '缩量_量比<0.8',
                 'OBV同步新高', 'KDJ高位钝化', '六维波峰卖点', '均线多头']
    trend_res = {}
    for mkt in ('牛市', '震荡', '熊市'):
        arr = events[mkt]
        b5 = stats([x[0] for x in arr]) if arr else stats([])
        b10 = stats([x[1] for x in arr]) if arr else stats([])
        row = {'base_n': len(arr), 'base_fwd5': b5, 'base_fwd10': b10, 'signals': {}}
        for nm in sig_names:
            hit = [x for x in arr if x[2].get(nm)]
            if not hit:
                row['signals'][nm] = {'n': 0, 'verdict': '无命中'}
                continue
            s5 = stats([x[0] for x in hit])
            s10 = stats([x[1] for x in hit])
            row['signals'][nm] = dict(
                overlap_pct=round(100.0 * len(hit) / len(arr), 1), n=len(hit),
                fwd5={'avg': s5['avg'], 'win': s5['win'], 'pl': s5['pl'],
                      'd_avg': round(s5['avg'] - b5['avg'], 3),
                      'd_win': round(s5['win'] - b5['win'], 2)},
                fwd10={'avg': s10['avg'], 'win': s10['win'], 'pl': s10['pl'],
                       'd_avg': round(s10['avg'] - b10['avg'], 3),
                       'd_win': round(s10['win'] - b10['win'], 2)},
                verdict=('正向-延续' if s5['avg'] > b5['avg'] and s5['win'] > b5['win']
                         else '非正向'))
        trend_res[mkt] = row
        print('上升趋势[%s] base n=%d fwd5 avg=%+.2f/win=%.1f' % (
            mkt, len(arr), b5['avg'], b5['win']))
        for nm in sig_names:
            r = row['signals'][nm]
            if r['n']:
                print('   %-16s n=%-6d fwd5 %+.2f(%+.2f)/%.1f(%+.1f) → %s' % (
                    nm, r['n'], r['fwd5']['avg'], r['fwd5']['d_avg'],
                    r['fwd5']['win'], r['fwd5']['d_win'], r['verdict']))

    # ---- 建议（从结果自动提炼） ----
    advice = []
    for g, row in kdj_res.items():
        pos = [nm for nm, r in row['signals'].items()
               if r.get('verdict') == '正向-可加入']
        if pos:
            advice.append('KDJ[%s] 正向补充：%s（重叠≥30%%且均值/胜率双升），可挂回；'
                          '其余 KDJ 条件非正向或互斥，保持删除。' % (g, '/'.join(pos)))
        else:
            advice.append('KDJ[%s] 无任何条件双正向 → 删除 KDJ 相关节点无损失。' % g)
    s3 = detail_res['groups'].get('全市场', {}).get('levels', {}).get('共振>=3', {})
    if s3.get('n'):
        advice.append('详情页共振≥3 在 A2 基线上 avg %+.2f（基线 %+.2f，%+.2f）/win %.1f%%（%+.1fpp）'
                      '→ %s；当前短线 WBO 链未接共振闸，若要提升胜率可在 wbo_scan 后加共振≥3 过滤。' % (
                          s3['avg'], detail_res['groups']['全市场']['base']['avg'],
                          s3['d_avg'], s3['win'], s3['d_win'], s3['verdict']))
    for mkt, row in trend_res.items():
        pos = sorted([(nm, r['fwd5']['d_avg']) for nm, r in row['signals'].items()
                      if r.get('verdict') == '正向-延续'], key=lambda x: -x[1])
        if pos:
            advice.append('上升趋势延续[%s]：有效信号 %s（按 fwd5 增量排序），'
                          '只在大盘%s档用；无效信号不追。' % (
                              mkt, '、'.join('%s(%+.2f)' % x for x in pos[:4]), mkt))
        else:
            advice.append('上升趋势延续[%s]：无信号能提升继续涨概率 → 已涨>10%%时以减仓/持有为主，不加仓。' % mkt)

    doc = {
        'ts': time.time(), 'name': 'keep_nodes_bt', 'since': SINCE,
        'universe': len(codes), 'cost': COST,
        'baseline': 'A2 = OBV谷拐买 + 峰拐卖 + 振幅≥3%（§120 已验证正向补充）',
        'method': '§120：补充条件先查与A2重叠率(<30%互斥排除)，再看均值+胜率双正向；'
                  '分市场用 _market_env.state3(sh000001 截至当日) 强势=牛市/中线=震荡/跌透=熊市',
        'KDJ增量': kdj_res,
        '详情页共振': detail_res,
        '上升趋势延续': trend_res,
        '建议': advice,
        'elapsed': round(time.time() - t0, 1),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('\n落盘', OUT, '耗时', doc['elapsed'], 's')
    print('\n'.join(advice))


if __name__ == '__main__':
    main()
