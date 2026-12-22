# -*- coding: utf-8 -*-
"""板块轮动闸门（2026-11-22）—— 验证用户"大盘>板块>个股"。

用户洞察：AI硬件热门时买低位其他板块，可能还会跌。板块间强弱比板块内排名更重要。

维度：
S0 无板块闸门（基线）
S1 板块20日涨幅 > 0（板块向上）
S2 板块20日涨幅 > 大盘20日涨幅（板块强于大盘=有超额）
S3 板块当日涨幅 > 0
S4 板块20日涨幅排名前1/3

同时叠加大盘闸门看组合效果。
输出：data/stats/sector_rotation_gate_bt.json
"""
from __future__ import print_function
import json, statistics
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr

OUT = _os.path.join(_ROOT, 'data', 'stats', 'sector_rotation_gate_bt.json')
COST = 0.3


def stat(tr):
    if len(tr) < 20:
        return None
    p = [t['pnl'] for t in tr]
    w = [x for x in p if x > 0]; l = [abs(x) for x in p if x < 0]
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(l), 2) if w and l else 0,
            'sum': round(sum(p), 1)}


def board_ret_series(store):
    """板块等权日收益序列 + 20日累计涨幅。{board: {date: {'d20':x,'d1':x}}}"""
    bs = {}
    for board, codes in EXTRA_SECTORS.items():
        series = {}   # date -> 板块等权涨幅
        # 收集所有票的 close
        allc = {}
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            if len(sn) < 30: continue
            allc[code] = {s['date']: s['close'] for s in sn}
        dates = sorted({d for m in allc.values() for d in m})
        for idx, d in enumerate(dates):
            prev = dates[idx - 1] if idx > 0 else None
            chgs = []
            for code, m in allc.items():
                if d in m and prev in m and m[prev]:
                    chgs.append((m[d] / m[prev] - 1) * 100)
            if chgs:
                series[d] = statistics.mean(chgs)
        # 20日累计
        dlist = sorted(series)
        cum = {}
        for i, d in enumerate(dlist):
            if i >= 20:
                acc = 1.0
                for j in range(i - 19, i + 1):
                    acc *= (1 + series[dlist[j]] / 100.0)
                cum[d] = {'d20': (acc - 1) * 100, 'd1': series[d]}
        bs[board] = cum
    return bs


def index_ret_series(store):
    """上证20日累计涨幅。"""
    sn = [s for s in (store.get('sh000001', {}).get('snaps') or []) if s.get('close')]
    c = [s['close'] for s in sn]
    out = {}
    for i in range(20, len(sn)):
        out[sn[i]['date']] = (c[i] / c[i - 20] - 1) * 100
    return out


def main():
    store = K.load_store()
    print('计算板块收益序列...')
    bret = board_ret_series(store)
    iret = index_ret_series(store)
    print('板块数', len(bret))

    rows = []
    for board, codes in EXTRA_SECTORS.items():
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            A = build(sn) if len(sn) >= 250 else None
            if not A: continue
            c = A['c']; n = A['n']; op = A['open']
            i = 60
            while i < n - 25 - 1:
                if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                    i += 1; continue
                if not (op[i + 1] < c[i]):
                    i += 1; continue
                entry = i + 1; buy = min(op[i + 1], c[i + 1])
                pnl, d = exit_atr(A, entry, buy, 3, 2, 2, 25)
                dt = sn[i]['date']
                b = (bret.get(board) or {}).get(dt) or {}
                rows.append({'pnl': pnl - COST,
                             'b_d20': b.get('d20'), 'b_d1': b.get('d1'),
                             'i_d20': iret.get(dt), 'board': board})
                i = entry + d + 1

    base = stat(rows)
    print('\n=== 基线(无板块闸门) ===')
    print('  n=%d 胜%.1f%% 期望%+.2f%% 盈亏比%.2f 累计%+.0f%%' % (
        base['n'], base['win'], base['avg'], base['pl'], base['sum']))

    gates = {
        'S1 板块20日涨幅>0': lambda t: t['b_d20'] is not None and t['b_d20'] > 0,
        'S2 板块强于大盘': lambda t: t['b_d20'] is not None and t['i_d20'] is not None and t['b_d20'] > t['i_d20'],
        'S3 板块当日涨>0': lambda t: t['b_d1'] is not None and t['b_d1'] > 0,
        'S1反 板块20日跌<0': lambda t: t['b_d20'] is not None and t['b_d20'] < 0,
        'S2反 板块弱于大盘': lambda t: t['b_d20'] is not None and t['i_d20'] is not None and t['b_d20'] < t['i_d20'],
    }
    print('\n=== 板块闸门效果 ===')
    out = []
    for name, fn in gates.items():
        sub = [t for t in rows if fn(t)]
        s = stat(sub)
        if not s: continue
        keep = s['n'] * 100.0 / base['n']
        out.append({'gate': name, **s, 'keep': round(keep, 1)})
        print('  %-18s n%-5d(留%4.0f%%) 胜%5.1f%%(%+5.1f) 期望%+6.2f%% 盈亏比%.2f' % (
            name, s['n'], keep, s['win'], s['win'] - base['win'], s['avg'], s['pl']))

    doc = {'base': base, 'gates': out}
    _os.makedirs(_os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
