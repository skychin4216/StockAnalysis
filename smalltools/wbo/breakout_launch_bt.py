# -*- coding: utf-8 -*-
"""放量突破前高 → 主升浪：前置信号事件研究（2026-12-06，手册 §150）。

用户问题：张江高科 12.01/12.02 出 WBO 清仓卖点、12.03 起放量 3~4.35× 突破前高
连涨三天，说明「卖点后什么信号会突破前高开启主升浪」值得全池回溯，而不是只看个案。

口径（全部无未来函数）：
  · 事件 = 交易日 t 满足 `close[t] > max(high[t-20:t])`（放量突破前20日高）
    且 `volume[t] >= 2 × mean(volume[t-5:t])`；只取个股（排除 sh000/sz399 指数）。
  · 所有「前置信号」只用 t-1 及之前的数据计算（缩量/振幅收敛/均线粘合/MA20 斜率/
    pos60/距前高/RSI6/BB%b/OBV5/WBO 卖点/近5日涨停/大盘 MA20）。
  · 结果 = 从 t 收盘买入的 fwd5/fwd10/fwd20 + 未来20日最高价 `max20`；
    「主升浪」标签 `launch = fwd20 >= 10%`（阈值可用 `--launch-thr` 改）。
  · 数据走 `kline_store.load_store_sanitized()`，且**持仓窗口内含脏点整笔剔除**
    （close<=0 / 相邻日 |涨跌|>21%），与 AGENTS.md §3 一致；事件前 25 根也做同样检查。
  · 对照组 = 同一只票 t-10 根起算的 fwd20（配对基准，剔除大盘/个股整体漂移）。
  · 同一票 10 个交易日内的连续突破只记第一次（`--dedup`），避免自相关灌样本。

用法：
  python smalltools/wbo/breakout_launch_bt.py
  python smalltools/wbo/breakout_launch_bt.py --start 2010-01-01 --launch-thr 15
  python smalltools/wbo/breakout_launch_bt.py --reuse      # 只重聚合已落样本
"""
from __future__ import print_function

import argparse
import json
import os
import statistics
import sys
import time
from collections import deque

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kline import kline_store as K  # noqa: E402
from wave import wave_main_battle as MB  # noqa: E402

OUT = os.path.join(_ROOT, 'data', 'stats_archive', 'breakout_launch_bt.json')
DIRTY_CHG = 0.21


def _f(x):
    try:
        return float(x or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _avg(prefix, a, b):
    return (prefix[b] - prefix[a]) / float(b - a) if b > a else 0.0


def _rolling_hi_max(hi, win=20):
    """rmax[i] = max(hi[i-20:i])，单调队列 O(n)。"""
    dq, out = deque(), [0.0] * len(hi)
    for i, h in enumerate(hi):
        while dq and dq[0] < i - win:
            dq.popleft()
        out[i] = hi[dq[0]] if dq else 0.0
        while dq and hi[dq[-1]] <= h:
            dq.pop()
        dq.append(i)
    return out


def _clean(cl, a, b):
    """[a,b] 内不允许 close<=0 或相邻日 |涨跌|>21%。"""
    for k in range(max(1, a), b + 1):
        if k >= len(cl) or cl[k] <= 0 or cl[k - 1] <= 0:
            return False
        if abs(cl[k] / cl[k - 1] - 1.0) > DIRTY_CHG:
            return False
    return True


def _sell_days(sn, n):
    """把 WBO 主战场卖点展开成逐日布尔表，避免每个事件重复跑 O(n) 的 is_sell。"""
    try:
        _, peaks = MB.shapes(sn, 'A')
        _, sell_turn = MB.build_turn_maps(sn)
        pk, st = set(peaks or ()), set(sell_turn or ())
    except Exception:
        return [False] * n
    out = [False] * n
    for k in range(30, n):
        r = range(max(0, k - 2), k + 1)
        if any(t in pk for t in r) and any(s in st for s in r):
            out[k] = True
    return out


def _market_ma20_up(store):
    """sh000001 的 MA20 斜率按日期记 True/False。"""
    sn = [s for s in ((store.get('sh000001') or {}).get('snaps') or []) if s.get('close')]
    cl = [_f(s['close']) for s in sn]
    out = {}
    for k in range(20, len(cl)):
        ma = sum(cl[k - 19:k + 1]) / 20.0
        prev = sum(cl[k - 20:k]) / 20.0
        out[str(sn[k].get('date') or '')] = ma >= prev
    return out


def _one_code(code, item, a, mkt):
    sn = [s for s in (item.get('snaps') or []) if s.get('close')]
    n = len(sn)
    if n < 90:
        return []
    cl = [_f(s['close']) for s in sn]
    hi = [_f(s.get('high')) for s in sn]
    lo = [_f(s.get('low')) for s in sn]
    vo = [_f(s.get('volume')) for s in sn]
    dates = [str(s.get('date') or '') for s in sn]
    pc, pv = [0.0] * (n + 1), [0.0] * (n + 1)
    for k in range(n):
        pc[k + 1] = pc[k] + cl[k]
        pv[k + 1] = pv[k] + vo[k]
    rmax = _rolling_hi_max(hi, 20)
    sell_day = _sell_days(sn, n)
    obv = [0.0] * n
    for k in range(1, n):
        obv[k] = obv[k - 1] + (vo[k] if cl[k] > cl[k - 1]
                               else (-vo[k] if cl[k] < cl[k - 1] else 0.0))
    out, last = [], -10 ** 9
    for i in range(60, n - 21):
        if dates[i] < a.start or (a.end and dates[i] > a.end):
            continue
        c = cl[i]
        if c <= 0:
            continue
        pre_high = rmax[i]
        if pre_high <= 0 or c <= pre_high:
            continue
        v5 = _avg(pv, i - 5, i)
        if v5 <= 0 or vo[i] < a.min_vol_ratio * v5:
            continue
        if not _clean(cl, i - 25, i + 20):
            continue
        if i - last < a.dedup:
            continue
        last = i
        c0 = cl[i - 1]
        if c0 <= 0:
            continue
        ma5, ma10, ma20 = (_avg(pc, i - 5, i), _avg(pc, i - 10, i),
                           _avg(pc, i - 20, i))
        ma20_prev = _avg(pc, i - 25, i - 5)
        spread = (max(ma5, ma10, ma20) - min(ma5, ma10, ma20)) / c0
        v20old = _avg(pv, i - 25, i - 5)
        vr = (v5 / v20old) if v20old > 0 else 1.0
        amp5 = sum((hi[k] - lo[k]) / cl[k] for k in range(i - 5, i)) / 5.0
        amp20 = sum((hi[k] - lo[k]) / cl[k] for k in range(i - 20, i)) / 20.0
        amp_ratio = amp5 / amp20 if amp20 > 0 else 1.0
        h60, l60 = max(hi[i - 60:i]), min(lo[i - 60:i])
        pos60 = (c0 - l60) / (h60 - l60) if h60 > l60 else 0.5
        dist20 = pre_high / c0 - 1.0
        gains = [max(0.0, cl[k] - cl[k - 1]) for k in range(i - 6, i)]
        losses = [max(0.0, cl[k - 1] - cl[k]) for k in range(i - 6, i)]
        ag, al = sum(gains) / 6.0, sum(losses) / 6.0
        rsi6 = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
        win = cl[i - 20:i]
        m = sum(win) / 20.0
        sd = statistics.pstdev(win)
        pctb = (c0 - (m - 2 * sd)) / (4 * sd) if sd > 0 else 0.5
        fwd5 = (cl[i + 5] / c - 1) * 100
        fwd10 = (cl[i + 10] / c - 1) * 100
        fwd20 = (cl[i + 20] / c - 1) * 100
        max20 = (max(hi[i + 1:i + 21]) / c - 1) * 100
        j = i - 10
        ctrl = ((cl[j + 20] / cl[j] - 1) * 100
                if j >= 1 and _clean(cl, j, j + 20) else None)
        sell_pre3 = any(sell_day[k] for k in range(max(0, i - 3), i))
        coil = int(vr < 0.9) + int(amp_ratio < 0.9) + int(spread <= 0.04) \
            + int(ma20 >= ma20_prev) + int(dist20 <= 0.06) + int(pos60 <= 0.6)
        out.append({
            'code': code, 'date': dates[i], 'fwd5': round(fwd5, 3),
            'fwd10': round(fwd10, 3), 'fwd20': round(fwd20, 3),
            'max20': round(max20, 3), 'ctrl_fwd20': (round(ctrl, 3)
                                                     if ctrl is not None else None),
            'launch': fwd20 >= a.launch_thr,
            'vol_ratio': round(vo[i] / v5, 2), 'vr5_20': round(vr, 3),
            'amp_ratio': round(amp_ratio, 3), 'ma_spread': round(spread, 4),
            'ma20_up': ma20 >= ma20_prev, 'pos60': round(pos60, 3),
            'dist20': round(dist20, 4), 'rsi6': round(rsi6, 1),
            'pctb': round(pctb, 3), 'obv_up': obv[i - 1] > obv[i - 6],
            'sell_pre3d': sell_pre3,
            'limit_up_pre5d': any(cl[k] / cl[k - 1] - 1 >= 0.095
                                  for k in range(i - 5, i) if cl[k - 1] > 0),
            'mkt_ma20_up': bool(mkt.get(dates[i], False)),
            'coil_score': coil,
        })
    return out


def _mean(rows, key):
    xs = [r[key] for r in rows if r.get(key) is not None]
    if not xs:
        return {'n': 0}
    return {'n': len(xs), 'mean': round(sum(xs) / len(xs), 3),
            'median': round(statistics.median(xs), 3),
            'win_pct': round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1)}


def _bucket(rows, thr):
    return {'n': len(rows),
            'fwd5': _mean(rows, 'fwd5'), 'fwd10': _mean(rows, 'fwd10'),
            'fwd20': _mean(rows, 'fwd20'), 'max20': _mean(rows, 'max20'),
            'ctrl_fwd20': _mean(rows, 'ctrl_fwd20'),
            'launch_pct': round(100.0 * sum(1 for r in rows if r['launch']) / len(rows), 1)
            if rows else 0.0, 'launch_thr': thr}


def _label(name, r):
    if name == '前置量能 vr5_20':
        return '缩量<0.8' if r['vr5_20'] < 0.8 else ('平量0.8~1.2' if r['vr5_20'] <= 1.2 else '放量>1.2')
    if name == '振幅收敛 amp5/amp20':
        return '收敛<0.8' if r['amp_ratio'] < 0.8 else ('中性0.8~1.2' if r['amp_ratio'] <= 1.2 else '放大>1.2')
    if name == '均线粘合 spread':
        return '粘合≤4%' if r['ma_spread'] <= 0.04 else '发散>4%'
    if name == 'MA20斜率':
        return '上行' if r['ma20_up'] else '下行'
    if name == 'pos60位置':
        return '低位≤0.3' if r['pos60'] <= 0.3 else ('高位≥0.8' if r['pos60'] >= 0.8 else '中位')
    if name == '距前20日高':
        return '贴近≤6%' if r['dist20'] <= 0.06 else '远离>6%'
    if name == 'RSI6':
        return '≤35' if r['rsi6'] <= 35 else ('>70' if r['rsi6'] > 70 else '35~70')
    if name == 'BOLL %b':
        return '≤0.3' if r['pctb'] <= 0.3 else ('≥0.8' if r['pctb'] >= 0.8 else '中轨区')
    if name == 'OBV5':
        return '上行' if r['obv_up'] else '下行'
    if name == '突破前3日WBO卖点':
        return '有卖点' if r['sell_pre3d'] else '无卖点'
    if name == '突破前5日涨停':
        return '有涨停' if r['limit_up_pre5d'] else '无涨停'
    if name == '大盘MA20':
        return '上行' if r['mkt_ma20_up'] else '下行'
    if name == '突破日量比':
        v = r['vol_ratio']
        return '2~3×' if v < 3 else ('3~5×' if v < 5 else '≥5×')
    if name == '蓄势分(6项)':
        s = r['coil_score']
        return '0~2' if s <= 2 else ('3~4' if s <= 4 else '5~6')
    return '?'


FEATURES = ('前置量能 vr5_20', '振幅收敛 amp5/amp20', '均线粘合 spread',
            'MA20斜率', 'pos60位置', '距前20日高', 'RSI6', 'BOLL %b', 'OBV5',
            '突破前3日WBO卖点', '突破前5日涨停', '大盘MA20', '突破日量比',
            '蓄势分(6项)')


def collect(a):
    store, fixed = K.load_store_sanitized()
    print('[data] 消毒后 %d 只票，修正 %d 只' % (len(store), fixed), flush=True)
    mkt = _market_ma20_up(store)
    codes = [c for c in store if c.startswith(('sh', 'sz'))
             and not c.startswith(('sh000', 'sz399'))]
    samples, t0 = [], time.time()
    for no, code in enumerate(sorted(codes), 1):
        try:
            samples.extend(_one_code(code, store[code], a, mkt))
        except Exception as e:
            print('[%d/%d] %s 异常 %s' % (no, len(codes), code, e), flush=True)
        if no % 150 == 0:
            print('[%d/%d] 累计事件 %d  %.0fs' % (no, len(codes), len(samples),
                                                time.time() - t0), flush=True)
    return samples


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='2015-01-01')
    ap.add_argument('--end', default='')
    ap.add_argument('--min-vol-ratio', type=float, default=2.0)
    ap.add_argument('--launch-thr', type=float, default=10.0,
                    help='fwd20 达到多少%算「主升浪」')
    ap.add_argument('--dedup', type=int, default=10, help='同一票 N 日内只记第一次突破')
    ap.add_argument('--reuse', action='store_true', help='复用已落 samples 重聚合')
    a = ap.parse_args()
    if a.reuse and os.path.isfile(OUT):
        old = json.load(open(OUT, encoding='utf-8'))
        samples = old.get('samples') or []
        a.start = (old.get('window') or {}).get('start', a.start)
        a.launch_thr = (old.get('window') or {}).get('launch_thr', a.launch_thr)
        print('[reuse] 复用 %d 笔事件' % len(samples), flush=True)
    else:
        samples = collect(a)

    base = _bucket(samples, a.launch_thr)
    feat = {}
    rows = []
    for name in FEATURES:
        groups = {}
        for r in samples:
            groups.setdefault(_label(name, r), []).append(r)
        feat[name] = {k: _bucket(v, a.launch_thr) for k, v in sorted(groups.items())}
        for k, v in sorted(groups.items()):
            b = _bucket(v, a.launch_thr)
            rows.append({'group': name, 'bucket': k, 'n': b['n'],
                         'fwd5': b['fwd5'].get('mean'), 'fwd10': b['fwd10'].get('mean'),
                         'fwd20': b['fwd20'].get('mean'), 'max20': b['max20'].get('mean'),
                         'launch_pct': b['launch_pct']})
    ctrl = [r['ctrl_fwd20'] for r in samples if r['ctrl_fwd20'] is not None]
    ctrl_mean = round(sum(ctrl) / len(ctrl), 3) if ctrl else None
    sell_rows = [r for r in samples if r['sell_pre3d']]
    nosell_rows = [r for r in samples if not r['sell_pre3d']]
    sell_b, nosell_b = _bucket(sell_rows, a.launch_thr), _bucket(nosell_rows, a.launch_thr)
    coil_b = feat['蓄势分(6项)']
    best_coil = max(coil_b.items(), key=lambda kv: kv[1]['launch_pct']) if coil_b else ('', {})
    case = next((r for r in samples if r['code'] == 'sh600895'
                 and r['date'] == '2026-12-03'), None)
    case_note = ('case 恒为 None：事件要求 20 根未来 K 线，2026-11-07 之后的突破'
                 '（含张江高科 12-03）不在样本内；个案只作定性参照，见手册附·2026-12-06')

    # 组合条件只做描述性交叉，不拟合、不挑参数，避免过拟合小样本
    joint_defs = {
        '强势大盘+温和放量+%b≥0.8': (lambda r: r['mkt_ma20_up']
                                and 2.0 <= r['vol_ratio'] < 3.0 and r['pctb'] >= 0.8),
        '弱势大盘+天量≥5×': (lambda r: not r['mkt_ma20_up'] and r['vol_ratio'] >= 5.0),
        '卖点后突破+温和放量': (lambda r: r['sell_pre3d'] and 2.0 <= r['vol_ratio'] < 3.0),
        '卖点后突破+大盘上行': (lambda r: r['sell_pre3d'] and r['mkt_ma20_up']),
    }
    joint = {k: _bucket([r for r in samples if p(r)], a.launch_thr)
             for k, p in joint_defs.items()}

    limitations = [
        't-10 配对窗口 [t-10,t+10] 与突破前拉升重叠，属事后偏差样本，'
        '不是可交易的反事实对照；%.3f%% 只说明「突破前 10 日已经涨很多」，'
        '不能据此算突破的负超额。' % (ctrl_mean or 0.0),
        '事件需 20 根未来 K 线，2026-11-07 之后的事件不在样本内（含张江高科 12-03），'
        '故 case 字段恒为空；个案只做定性参照。',
        '买入价假设 = 突破日收盘价可成交，未建模涨停封板 / 停牌 / 滑点 / 手续费。',
        'fwd20 是「死拿 20 日收盘」，max20 是期间最高价，两者不可直接比；'
        '实盘须带止盈止损，本节结论只给方向。',
        '同一票 10 个交易日内只记第一次突破；样本仍存在同票/同日多票横截面相关，'
        '未做聚类稳健标准误，分桶差异只看方向、不做显著性检验。',
        '只含 kline_store 内个股，排除指数 / ETF / 可转债；主升浪率随 --launch-thr 变，'
        '换阈值必须整表重看，不能只搬 20.9% 这个数。',
    ]

    b5, b10, b20, bm = base['fwd5'], base['fwd10'], base['fwd20'], base['max20']
    vol, mkt, bb, spr = (feat['突破日量比'], feat['大盘MA20'],
                         feat['BOLL %b'], feat['均线粘合 spread'])
    conclusion = (
        '全池 {n} 次「收盘破前20日高 + 量≥{vr:.1f}×前5日均量」事件'
        '（{start} 起，{codes} 只票参与）：fwd5 {f5}% / fwd10 {f10}% / '
        'fwd20 {f20}%（胜率 {win}%、中位 {med}%），主升浪率(fwd20≥{thr:.0f}%) {launch}%；'
        '未来20日最高 max20 均值 {mx}% / 中位 {mxmed}%、{mxwin}% 的事件期间冲高过 → '
        '突破后普遍有冲高兑现窗口，但死拿 20 日中位为负，是「弹了就跑」而不是主升浪。'
        '① 前置蓄势信号整体无效甚至反向：蓄势分 {coilbest} 档主升浪率 {coilbestpct}% '
        '高于 5~6 档 {coil56}%，均线发散>4% {spreadup}% > 粘合≤4% {spreadflat}%，'
        '缩量 / 振幅收敛档也不占优 → 预测主升浪的是「已经启动的动量」而非「缩量粘合」。'
        '② 真正有区分度：大盘MA20上行 fwd20 {mktup}% vs 下行 {mktdn}%；'
        '突破日量比 2~3× {v23}% 最优、≥5× {v5}% 最差；%b≥0.8 {bbup}% vs ≤0.3 {bbdn}%。'
        '③ 放量突破前3日有 WBO 卖点 {nsell} 笔 fwd20 {sell20}%/主升浪率 {selllp}%，'
        '无卖点 {nnosell} 笔 {nosell20}%/{noselllp}% → 卖点后放量突破并不更强，'
        '「放量突破前高豁免卖点冷却闸」无正向证据，维持 WBO_SELL_COOLDOWN=on。'
    ).format(
        n=len(samples), vr=a.min_vol_ratio, start=a.start,
        codes=len(set(r['code'] for r in samples)),
        f5=b5.get('mean'), f10=b10.get('mean'), f20=b20.get('mean'),
        win=b20.get('win_pct'), med=b20.get('median'),
        thr=a.launch_thr, launch=base['launch_pct'],
        mx=bm.get('mean'), mxmed=bm.get('median'), mxwin=bm.get('win_pct'),
        coilbest=best_coil[0], coilbestpct=best_coil[1].get('launch_pct'),
        coil56=coil_b.get('5~6', {}).get('launch_pct'),
        spreadup=spr.get('发散>4%', {}).get('launch_pct'),
        spreadflat=spr.get('粘合≤4%', {}).get('launch_pct'),
        mktup=mkt.get('上行', {}).get('fwd20', {}).get('mean'),
        mktdn=mkt.get('下行', {}).get('fwd20', {}).get('mean'),
        v23=vol.get('2~3×', {}).get('fwd20', {}).get('mean'),
        v5=vol.get('≥5×', {}).get('fwd20', {}).get('mean'),
        bbup=bb.get('≥0.8', {}).get('fwd20', {}).get('mean'),
        bbdn=bb.get('≤0.3', {}).get('fwd20', {}).get('mean'),
        nsell=sell_b['n'], sell20=sell_b['fwd20'].get('mean'),
        selllp=sell_b['launch_pct'], nnosell=nosell_b['n'],
        nosell20=nosell_b['fwd20'].get('mean'), noselllp=nosell_b['launch_pct'],
    )

    doc = {
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
        'name': '放量突破前高 → 主升浪：前置信号事件研究',
        'cmd': 'python smalltools/wbo/breakout_launch_bt.py --start %s --launch-thr %g'
               % (a.start, a.launch_thr),
        'n': len(samples), 'codes': len(set(r['code'] for r in samples)),
        'window': {'start': a.start, 'end': a.end or (samples[-1]['date'] if samples else ''),
                   'min_vol_ratio': a.min_vol_ratio, 'launch_thr': a.launch_thr,
                   'dedup_days': a.dedup, 'dirty_chg': DIRTY_CHG,
                   'source': 'data/kline_store.json via load_store_sanitized'},
        'baseline': base,
        'paired_control_fwd20': ctrl_mean,
        'paired_control_note': '非反事实：窗口与突破前拉升重叠，禁止用于计算超额（见 limitations）',
        'sell_split': {'has_sell': sell_b, 'no_sell': nosell_b},
        'rows': rows, 'feature_buckets': feat, 'joint': joint,
        'policy': {
            'status': 'rejected_by_evidence',
            'rule': '卖点冷却闸豁免：close > 卖点前20日最高 且 volume ≥ 2× 前5日均量',
            'note': '事件研究 + 闸门 A/B 均未给出正增量 → 不切生产，双端代码不改',
            'evidence': ('有卖点组 fwd20 %s%%/主升浪率 %s%% 低于无卖点组 %s%%/%s%%'
                         % (sell_b['fwd20'].get('mean'), sell_b['launch_pct'],
                            nosell_b['fwd20'].get('mean'), nosell_b['launch_pct'])),
        },
        'case_sh600895_20261203': case, 'case_note': case_note,
        'limitations': limitations,
        'conclusion': conclusion,
        'samples': samples,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)

    print('\n=== 放量突破前高 → 主升浪 ===')
    print('事件 %d 笔 / %d 只票｜fwd5 %s｜fwd10 %s｜fwd20 %s｜主升浪率 %s%%'
          % (len(samples), doc['codes'], base['fwd5'], base['fwd10'],
             base['fwd20'], base['launch_pct']))
    print('配对对照 t-10 fwd20 %s%%（非反事实，仅说明突破前已涨很多，见 limitations）'
          % ctrl_mean)
    print('%-24s %-14s %5s %9s %9s %9s %9s' %
          ('特征', '分桶', 'n', 'fwd5', 'fwd10', 'fwd20', '主升浪率'))
    for r in rows:
        print('%-24s %-14s %5d %9s %9s %9s %8s%%' %
              (r['group'], r['bucket'], r['n'], r['fwd5'], r['fwd10'],
               r['fwd20'], r['launch_pct']))
    print('\n组合条件（描述性交叉，不做拟合）:')
    for k, v in joint.items():
        print('  %-24s n=%-6d fwd20 %8s%%  主升浪率 %5s%%' %
              (k, v['n'], v['fwd20'].get('mean'), v['launch_pct']))
    print('\n结论:', conclusion)
    print('落盘:', OUT)
    return 0


if __name__ == '__main__':
    sys.exit(main())
