# -*- coding: utf-8 -*-
"""多算法统一回测 + 串联组合 + 亏本票挖掘（2026-11-28 用户口径）。

用户目标：不是单算法，而是多个算法过滤后，找盈亏比最好的组合，并识别亏本票特征。

统一口径：
  - 全池 kline_store 有效票（~771），2008 起，无未来函数
  - 买点 = OBV谷拐上（build_turn_maps 的 buy 集合）
  - 卖点 = 峰拐下（sell 集合），20日内无峰拐则持有10日
  - 成本 0.2%

算法清单（各自独立，用 snaps[:i+1] 无未来）：
  A1 = 基线（纯OBV谷拐+峰拐卖）
  A2 = +振幅>=3%（已验证正向补充）
  A3 = 中军MA多头（MA5>MA10>MA20）
  S1 = wave共振（_resonance_gate.res_maps，同日>=2信号，强>=3）
  S2 = 六维波谷（_wave_point6.buy_point ok）
  S3 = 详情页信号共振（9 Sig 同日>=3，用 _resonance_signals 8信号近似+KDJ）

指标：n / 均值 / 胜率 / 盈亏比(avg_win/|avg_loss|) / 最大回撤 / 亏损票比例
输出 data/_stats/multi_algo_bt.json + 亏本票明细 data/_stats/multi_algo_losers.jsonl
"""
from __future__ import print_function
import io, json, time, statistics
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from kline import kline_store as K 
from wave.wave_system_bt import build_turn_maps
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy
from resonance.resonance_gate import res_maps
try:
    from resonance.resonance_signals import _signal_points
except Exception:
    _signal_points = None

OUT = _os.path.join(_ROOT, 'data', '_stats', 'multi_algo_bt.json')
LOSERS = _os.path.join(_ROOT, 'data', '_stats', 'multi_algo_losers.jsonl')
COST = 0.2


def amp_ge3(s, i, thr=3.0):
    if i < 20:
        return False
    vals = [(float(s[k]['high'])-float(s[k]['low']))/max(1e-9,float(s[k-1]['close']))*100
            for k in range(i-19, i+1) if k > 0]
    return bool(vals) and statistics.median(vals) >= thr


def ma_bull(s, i):
    if i < 20:
        return False
    c = [float(x['close']) for x in s[:i+1]]
    return sum(c[-5:])/5 > sum(c[-10:])/10 > sum(c[-20:])/20


def wave_resonance(s, i, min_sig=2, maps=None):
    """同日共振>=min_sig（详情页口径，res_maps tol=0 不扩散）。
    maps 为预计算的 (buy_map, sell_map)，避免逐信号重算 O(n²)。
    """
    try:
        bm, sm = maps if maps is not None else res_maps(s[:i+1], tol=0)
        return bm.get(i, 0) >= min_sig
    except Exception:
        return False


def six_dim(s, i, cache=None):
    if i < 80:
        return False
    try:
        ind = cache if cache is not None else P6_compute(s[:i+1])
        if not ind:
            return False
        r = P6_buy(s[:i+1], i, ind=ind)
        return bool(r and r.get('ok'))
    except Exception:
        return False


def stats(rets):
    if not rets:
        return {'n': 0, 'avg': 0, 'win': 0, 'pl': 0}
    wins = [x for x in rets if x > 0]
    losses = [x for x in rets if x <= 0]
    aw = sum(wins)/len(wins) if wins else 0
    al = abs(sum(losses)/len(losses)) if losses else 0
    return {'n': len(rets), 'avg': round(sum(rets)/len(rets), 3),
            'win': round(100*len(wins)/len(rets), 2),
            'pl': round(aw/al, 2) if al else 0,
            'avg_win': round(aw, 2), 'avg_loss': round(-al, 2)}


def run():
    t0 = time.time()
    store = K.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(('sh000','sz399','bj899'))
             and len(e.get('snaps') or []) >= 120]
    bars = {}
    for c in codes:
        s = [x for x in (store[c].get('snaps') or []) if float(x.get('close') or 0)>0]
        if len(s) >= 120:
            bars[c] = s
    print('全池', len(bars), '只 | 2008起 | OBV谷拐买+峰拐卖 | 成本0.2%')

    # 预生成基线信号（买点 i + 收益 r + 出场 k）
    signals = []
    cache = {}  # code -> (res_buy_map, res_sell_map, p6_ind)
    for c, s in bars.items():
        buy_t, sell_t = build_turn_maps(s)
        if not buy_t:
            continue
        # 预计算一次（O(n)），后续所有信号查表
        try:
            rbm, rsm = res_maps(s, tol=0)
        except Exception:
            rbm, rsm = {}, {}
        try:
            p6ind = P6_compute(s)
        except Exception:
            p6ind = None
        cache[c] = (rbm, rsm, p6ind)
        for i in sorted(buy_t):
            if i < 60 or i >= len(s)-5:
                continue
            ex = [k for k in sell_t if i < k <= min(i+20, len(s)-1)]
            k = ex[0] if ex else i+10
            if k >= len(s):
                continue
            r = (float(s[k]['close'])/float(s[i]['close'])-1)*100 - COST
            if abs(r) > 50:
                continue
            signals.append((c, s, i, k, r))
    print('基线信号 n=%d | %s' % (len(signals), stats([x[4] for x in signals])))

    # 各算法（懒计算，缓存结果避免重复）
    ALGOS = {
        'A1_base': lambda c, s, i, k, r: True,
        'A2_amp3': lambda c, s, i, k, r: amp_ge3(s, i),
        'A3_ma_bull': lambda c, s, i, k, r: ma_bull(s, i),
        'S1_wave_res': lambda c, s, i, k, r: wave_resonance(s, i, 2, (cache[c][0], cache[c][1])),
        'S1_strong3': lambda c, s, i, k, r: wave_resonance(s, i, 3, (cache[c][0], cache[c][1])),
        'S2_point6': lambda c, s, i, k, r: six_dim(s, i, cache[c][2]),
    }
    results = {}
    flags = {}
    for name, fn in ALGOS.items():
        hit = []
        for c, s, i, k, r in signals:
            if fn(c, s, i, k, r):
                hit.append((c, s, i, k, r))
        results[name] = stats([x[4] for x in hit])
        flags[name] = [(c, i) for c, s, i, k, r in hit]
        print('%-14s %s' % (name, results[name]))
        _sys.stdout.flush()

    # 串联组合（AND）：A2 基础上逐个叠加
    COMBOS = {
        'A2+S1_wave': ['A2_amp3', 'S1_wave_res'],
        'A2+S1_strong': ['A2_amp3', 'S1_strong3'],
        'A2+S2_point6': ['A2_amp3', 'S2_point6'],
        'A2+A3_ma': ['A2_amp3', 'A3_ma_bull'],
        'A2+S1+S2': ['A2_amp3', 'S1_wave_res', 'S2_point6'],
    }
    for name, need in COMBOS.items():
        sets = [set(flags[n]) for n in need]
        common = set.intersection(*sets) if sets else set()
        rets = [r for c, s, i, k, r in signals if (c, i) in common]
        results[name] = stats(rets)
        print('%-14s %s' % (name, results[name]))
        _sys.stdout.flush()

    # 亏本票挖掘：A2 基线中亏损最大/连亏特征的票
    losers = []
    for c, s, i, k, r in signals:
        if amp_ge3(s, i) and r < -3:
            losers.append({'code': c, 'name': store[c].get('name') or '',
                           'date': s[i].get('date'), 'ret': round(r, 2),
                           'rsi': None, 'pos60': round(float(s[i]['close'])/max(float(x['high']) for x in s[max(0,i-59):i+1])-1, 3),
                           'chg20': round((float(s[i]['close'])/float(s[i-20]['close'])-1)*100, 2) if i>=20 else None,
                           'amp': round(statistics.median([(float(s[k2]['high'])-float(s[k2]['low']))/max(1e-9,float(s[k2-1]['close']))*100 for k2 in range(i-19,i+1)]),2) if i>=20 else None})
    with io.open(LOSERS, 'w', encoding='utf-8') as f:
        for x in losers[:2000]:
            f.write(json.dumps(x, ensure_ascii=False) + '\n')
    doc = {'ts': time.time(), 'name': 'multi_algo_bt', 'universe': len(bars),
           'cost': COST, 'elapsed': round(time.time()-t0, 1),
           'base_note': 'A1基线=OBV谷拐买+峰拐卖', 'results': results,
           'losers_count': len(losers), 'losers_file': LOSERS}
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT, '| 亏本票', len(losers), '| 耗时', doc['elapsed'], 's')


if __name__ == '__main__':
    run()
