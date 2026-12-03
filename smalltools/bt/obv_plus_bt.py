# -*- coding: utf-8 -*-
"""OBV 前提 + 正向补充 消融（2026-11-28 用户纠正后重做）。

用户口径（铁律）：
  1. OBV谷拐买 + 峰拐卖 = 前提（基线）
  2. 其他条件只能做补充，且必须【正向】才加入
  3. 互斥条件（如「OBV近5日不下降」vs「OBV谷拐上」）根本不该拿来消融 —— 先查重叠率

方法：
  - 基线 = build_turn_maps() 的 OBV谷拐买，峰拐卖出场
  - 每个补充条件 c：
      a) 算与基线的重叠率（c 命中的信号里有多少也在基线中）
         重叠率 < 30% → 判为互斥，直接排除，不参与打分
      b) 在基线之上加 c（= 基线信号 且 c 成立），测增量 delta_avg / delta_win
      c) delta > 0 才是正向补充，给权重 >1；delta <= 0 权重 <1
  - 按板块分类输出

补充条件候选（全部无未来函数、可与谷拐共存）：
  stabilize  跌后企稳（low 连续抬高 + 不创新低）
  ma_squeeze MA粘合（≤1.8%，走平）
  flat_trough 波谷走平（trough_direction == FLAT）
  weave      窄幅小阳小阴
  rsi_lt30   RSI超卖（注意：可能与OBV谷拐位置接近但并非互斥）
  wr_gt80    WR超卖
  idiom_up   看涨K线形态（只取上升类，不取断头铡刀等看跌）
  low_pe     低位相对60日高<=0

输出 data/_stats/obv_plus_bt.json
"""
from __future__ import print_function
import io, json, statistics, time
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
from wave.wave_trough_bt import troughs, trough_direction
from node.node_ablation_bt import SECTORS, fwd_ret

OUT = _os.path.join(_ROOT, 'data', '_stats', 'obv_plus_bt.json')
COST = 0.2


def stabilize(snaps, i):
    """跌后企稳：近3日 low 连续抬高 且 近3日低点 > 前10日低点。"""
    if i < 15:
        return False
    lows = [float(s['low']) for s in snaps[:i+1]]
    c = [float(s['close']) for s in snaps[:i+1]]
    down = any(c[j] < c[j-1] < c[j-2] for j in range(i-4, max(i-12, 2), -1))
    rising = lows[-1] > lows[-2] > lows[-3]
    no_new = min(lows[-3:]) > min(lows[-13:-3])
    return down and rising and no_new


def ma_squeeze(snaps, i, tol=1.8):
    if i < 30:
        return False
    c = [float(s['close']) for s in snaps[:i+1]]
    vals = [sum(c[-n:])/n for n in (5, 10, 20, 30)]
    mid = sum(vals)/4
    return mid > 0 and (max(vals)-min(vals))/mid*100 <= tol


def flat_trough(snaps, i):
    h = [float(s['high']) for s in snaps[:i+1]]
    l = [float(s['low']) for s in snaps[:i+1]]
    c = [float(s['close']) for s in snaps[:i+1]]
    ts = troughs(h, l, c)
    ts = [t for t in ts if t <= i]
    if len(ts) < 3:
        return False
    direction = trough_direction(ts, l, i)
    return direction == 'FLAT'


def weave(snaps, i, win=10, amp_max=0.025, rev_ratio=0.5):
    if i < win:
        return False
    w = snaps[i-win+1:i+1]
    amps = [(float(s['high'])-float(s['low']))/max(1e-9, float(s['low'])) for s in w]
    if sum(amps)/len(amps) >= amp_max:
        return False
    c = [float(s['close']) for s in w]
    rev = sum(1 for k in range(1, len(c)) if (c[k]-c[k-1])*(c[k-1]-c[k-2] if k>=2 else 1) < 0)
    return rev >= win*rev_ratio


def rsi(snaps, i, n=6):
    if i < n:
        return 50
    g = l_ = 0.0
    for k in range(i-n+1, i+1):
        d = float(snaps[k]['close'])-float(snaps[k-1]['close'])
        g += max(d, 0); l_ += max(-d, 0)
    return 100 if l_ == 0 else 100-100/(1+g/l_)


def wr(snaps, i, n=10):
    if i < n:
        return 50
    hh = max(float(s['high']) for s in snaps[i-n+1:i+1])
    ll = min(float(s['low']) for s in snaps[i-n+1:i+1])
    c = float(snaps[i]['close'])
    return (hh-c)/(hh-ll)*100 if hh > ll else 50


def idiom_up(snaps, i):
    """看涨K线形态（上升类）：连续2阳 + 收盘创新高（近5日）。"""
    if i < 5:
        return False
    c = [float(s['close']) for s in snaps[:i+1]]
    o = [float(s['open']) for s in snaps[:i+1]]
    return c[i] > o[i] and c[i-1] > o[i-1] and c[i] >= max(c[-5:])


def low_pos(snaps, i):
    if i < 60:
        return False
    c = [float(s['close']) for s in snaps[:i+1]]
    h = [float(s['high']) for s in snaps[:i+1]]
    return c[i]/max(h[-60:]) - 1 <= 0.0


EXTRAS = {
    'stabilize': stabilize, 'ma_squeeze': ma_squeeze, 'flat_trough': flat_trough,
    'weave': weave, 'rsi_lt30': lambda s, i: rsi(s, i) < 30,
    'wr_gt80': lambda s, i: wr(s, i) > 80, 'idiom_up': idiom_up, 'low_pos': low_pos,
}


def run():
    t0 = time.time()
    store = K.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(('sh000', 'sz399', 'bj899'))
             and len(e.get('snaps') or []) >= 120]
    bars = {}
    for c in codes:
        s = [x for x in (store[c].get('snaps') or []) if float(x.get('close') or 0) > 0]
        if len(s) >= 120:
            bars[c] = s
    print('全池', len(bars), '只 | OBV谷拐买+峰拐卖为前提 | 补充条件先查互斥性')

    # 基线信号（OBV谷拐买 + 峰拐卖出场）
    base = {}
    for c, s in bars.items():
        buy_t, sell_t = build_turn_maps(s)
        seq = []
        for i in sorted(buy_t):
            if i < 60 or i >= len(s)-5:
                continue
            exits = [k for k in sell_t if i < k <= min(i+20, len(s)-1)]
            k = exits[0] if exits else i+10
            if k >= len(s):
                continue
            r = (float(s[k]['close'])/float(s[i]['close'])-1)*100 - COST
            if abs(r) < 50:
                seq.append((i, r))
        if seq:
            base[c] = seq
    all_base = [r for seq in base.values() for _, r in seq]
    bw = 100*sum(1 for x in all_base if x > 0)/len(all_base)
    ba = sum(all_base)/len(all_base)
    print('基线 n=%d avg=%+.3f win=%.2f' % (len(all_base), ba, bw))

    results = {}
    for name, fn in EXTRAS.items():
        hit_in_base = 0
        extras = []
        by_sec = {}
        for c, seq in base.items():
            s = bars[c]
            sec = '其他'
            for kws, sn in [(('银行',), '银行'), (('煤炭','能源','煤业'), '煤炭'),
                            (('科技','微','芯','半导','电子'), '半导体'),
                            (('通信','信息','网络','数据'), '通信算力'),
                            (('药','医疗','生物'), '医药'), (('机器','智能','机电'), '机器人')]:
                if any(k in (store[c].get('name') or '') for k in kws):
                    sec = sn; break
            for i, r in seq:
                if fn(s, i):
                    hit_in_base += 1
                    extras.append(r)
                    by_sec.setdefault(sec, []).append(r)
        overlap = 100.0*hit_in_base/max(1, len(all_base))
        if not extras:
            results[name] = {'overlap_pct': round(overlap, 1), 'n': 0,
                             'delta_avg': 0, 'delta_win': 0, 'verdict': '无命中'}
            print('%-12s 重叠%.1f%% 无命中' % (name, overlap)); continue
        ea = sum(extras)/len(extras)
        ew = 100*sum(1 for x in extras if x > 0)/len(extras)
        verdict = ('互斥-排除' if overlap < 30 else
                   ('正向补充-加入' if (ea > ba and ew > bw) else '非正向-降权'))
        results[name] = {'overlap_pct': round(overlap, 1), 'n': len(extras),
                         'avg': round(ea, 3), 'win': round(ew, 2),
                         'delta_avg': round(ea-ba, 3), 'delta_win': round(ew-bw, 2),
                         'verdict': verdict,
                         'by_sector': {k: {'n': len(v), 'avg': round(sum(v)/len(v), 3),
                                           'win': round(100*sum(1 for x in v if x>0)/len(v), 2)}
                                       for k, v in by_sec.items() if len(v) >= 20}}
        print('%-12s 重叠%.1f%% n=%-6d avg=%+.3f(%+.3f) win=%.2f(%+.2f) → %s' % (
            name, overlap, len(extras), ea, ea-ba, ew, ew-bw, verdict))
    doc = {'ts': time.time(), 'name': 'obv_plus_bt', 'universe': len(bars),
           'cost': COST, 'elapsed': round(time.time()-t0, 1),
           'base': {'n': len(all_base), 'avg': round(ba, 3), 'win': round(bw, 2)},
           'rows': results,
           'conclusion': 'OBV谷拐买+峰拐卖为前提；重叠<30%判互斥排除，仅正向补充加入'}
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT, '耗时', doc['elapsed'], 's')


if __name__ == '__main__':
    run()
