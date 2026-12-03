# -*- coding: utf-8 -*-
"""按市场匹配指数的闸门（2026-11-23 用户纠错）—— 不同票看不同指数。

用户核心指正：兖矿能源(sh600188)是上证主板，不属于科创50，却用科创50闸门筛所有票 = 设计错误。

正确映射：
  沪主板 60xxxx      → 上证指数 sh000001
  深主板 000/001/002 → 深证成指 sz399001（或单独用深证）
  创业板 300/301     → 创业板指 sz399006
  科创板 688         → 科创50 sh000688
  北交所 8xxxxx/4xxxxx → 北证50 bj899050（若无数据则跳过）

同时区分"高息/周期板块"（银行/煤炭/电力/石油）—— 这类跟上证更相关，
且用户说"不同票不同操作"：高息票可能不需要指数深跌（它们抗跌）。

输出：各市场 × 各自指数状态 下的 wave 表现
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics

HERE = TOOLS
sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr

OUT = os.path.join(ROOT, 'data', '_stats', 'market_index_gate.json')
COST = 0.3

INDEXES = {
    'sh': ('sh000001', '上证指数'),
    'sz': ('sz399001', '深证成指'),
    'cyb': ('sz399006', '创业板指'),
    'kcb': ('sh000688', '科创50'),
    'bj': ('bj899050', '北证50'),
}

# 高息/防御板块（抗跌，可能不需要指数深跌）
HIGH_DIV_BOARDS = {'银行', '煤炭', '电力', '石油石化', '保险'}


def market_of(code):
    """返回市场键：sh/sz/cyb/kcb/bj。"""
    b = str(code)[-6:]
    if b.startswith('688'):
        return 'kcb'
    if b.startswith(('300', '301')):
        return 'cyb'
    if b.startswith(('8', '4')):
        return 'bj'
    if b.startswith('6'):
        return 'sh'
    return 'sz'


def index_states(store):
    """各指数每日状态：{idx_key: {date: {'dev':距MA20%, 'nolow3':三天不新低}}}"""
    out = {}
    for k, (code, name) in INDEXES.items():
        sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
        if len(sn) < 80:
            out[k] = {}
            continue
        c = [s['close'] for s in sn]
        lo = [s.get('low') or s['close'] for s in sn]
        ma20 = PI.sma(c, 20)
        st = {}
        for i in range(60, len(sn)):
            if not ma20[i]:
                continue
            dev = (c[i] / ma20[i] - 1) * 100
            nolow3 = all(lo[i - j] >= min(lo[max(0, i - j - 3):i - j]) for j in (1, 2, 3)) if i >= 4 else False
            st[sn[i]['date']] = {'dev': round(dev, 2), 'nolow3': nolow3}
        out[k] = st
    return out


def stat(tr):
    if len(tr) < 10:
        return None
    p = [t[0] for t in tr]
    w = [x for x in p if x > 0]
    l = [abs(x) for x in p if x < 0]
    return {'n': len(p), 'win': round(len(w) * 100.0 / len(p), 1),
            'avg': round(statistics.mean(p), 2),
            'median': round(statistics.median(p), 2),
            'pl': round(statistics.mean(w) / statistics.mean(l), 2) if w and l else 0}


def collect(store, ist):
    """收集所有wave信号 + 所属市场 + 对应指数状态。"""
    rows = []
    for board, codes in EXTRA_SECTORS.items():
        for code in codes:
            sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
            A = build(sn) if len(sn) >= 250 else None
            snaps = (A.get('snaps') if A else None) or sn
            if not A:
                continue
            mkt = market_of(code)
            idx = ist.get(mkt) or {}
            c = A['c']; n = A['n']; op = A['open']
            i = 60
            while i < n - 25 - 1:
                if not A['islow'][i] or A['res'][i] < 2 or A['disc'][i] < 3.0:
                    i += 1; continue
                if not (op[i + 1] < c[i]):
                    i += 1; continue
                pnl, d = exit_atr(A, i + 1, min(op[i + 1], c[i + 1]), 3, 2, 2, 25)
                g = idx.get(snaps[i]['date']) or {}
                rows.append({'pnl': pnl - COST, 'days': d, 'mkt': mkt, 'board': board,
                             'dev': g.get('dev'), 'nolow3': g.get('nolow3'),
                             'high_div': board in HIGH_DIV_BOARDS})
                i += d + 1
    return rows


def main():
    store = K.load_store()
    ist = index_states(store)
    print('指数可用:', {k: len(v) for k, v in ist.items()})
    rows = collect(store, ist)
    print('wave信号总数', len(rows))

    print('\n=== 按市场分（各自对应指数）===')
    out = {}
    for mkt, (code, name) in INDEXES.items():
        sub = [r for r in rows if r['mkt'] == mkt]
        s = stat([(r['pnl'], 0) for r in sub])
        if s:
            out[mkt] = {'index': name, 'all': s}
            print('  %-6s(%s) n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%%' % (
                mkt, name, s['n'], s['win'], s['avg'], s['median']))

    print('\n=== 各市场：自家指数 跌破MA20 分档 ===')
    for mkt in ('sh', 'sz', 'cyb', 'kcb'):
        sub = [r for r in rows if r['mkt'] == mkt and r['dev'] is not None]
        if len(sub) < 20:
            continue
        name = INDEXES[mkt][1]
        print('  【%s】n=%d' % (name, len(sub)))
        for lo, hi, lab in [(-999, -10, '跌>10%'), (-10, -5, '跌5-10%'), (-5, 0, '跌0-5%'),
                            (0, 5, '涨0-5%'), (5, 999, '涨>5%')]:
            seg = [r for r in sub if lo <= r['dev'] < hi]
            s = stat([(r['pnl'], 0) for r in seg])
            if s:
                print('    %-8s n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%%' % (
                    lab, s['n'], s['win'], s['avg'], s['median']))

    print('\n=== 高息/防御板块 vs 其他（各自指数-5%闸门）===')
    for flag, lab in ((True, '高息板块'), (False, '其他板块')):
        sub = [r for r in rows if r['high_div'] == flag and r['dev'] is not None]
        yes = [r for r in sub if r['dev'] < -5]
        no = [r for r in sub if r['dev'] >= -5]
        sy = stat([(r['pnl'], 0) for r in yes])
        sn2 = stat([(r['pnl'], 0) for r in no])
        if sy and sn2:
            print('  %-8s 指数<-5%%: n%-4d 胜%5.1f%% 期望%+6.2f%% | >=-5%%: n%-4d 胜%5.1f%% 期望%+6.2f%%' % (
                lab, sy['n'], sy['win'], sy['avg'], sn2['n'], sn2['win'], sn2['avg']))

    print('\n=== 匹配闸门（各市场用自家指数<-5%）===')
    keep = [r for r in rows if r['dev'] is not None and r['dev'] < -5]
    cut = [r for r in rows if r['dev'] is not None and r['dev'] >= -5]
    sk = stat([(r['pnl'], 0) for r in keep])
    sc = stat([(r['pnl'], 0) for r in cut])
    if sk and sc:
        print('  保留 n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%%' % (
            sk['n'], sk['win'], sk['avg'], sk['median']))
        print('  砍掉 n=%-4d 胜%5.1f%% 期望%+6.2f%% 中位%+5.2f%%' % (
            sc['n'], sc['win'], sc['avg'], sc['median']))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'markets': out}, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
