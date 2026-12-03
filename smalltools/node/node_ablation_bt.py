# -*- coding: utf-8 -*-
"""节点消融递归回测（2026-11-28 用户口径）。

方法：每个板块取5只典型票（不全池），逐个节点 On/Off 跑前向收益，
找出「删掉后变好」的节点（负贡献）与「删掉后变差」的节点（正贡献）。

三层：
  - 短线 WBO：以 _wbo_short.scan_short() 买点为基线，消融各闸（OBV/WR/振幅/趋势）
  - 中线三态：以 mid_term_* 的信号节点为基线，消融候选/过滤节点
  - 长线四相：以 phase_* 的 phase_veto/score 为基线，消融否决节点

输出 data/_stats/node_ablation_bt.json + 终端表格。
"""
from __future__ import print_function
import io, json, os, sys, statistics, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from kline import kline_store as K 

OUT = os.path.join(ROOT, 'data', '_stats', 'node_ablation_bt.json')
COST = 0.2
FWD = 10

# 每板块 5 只典型票（覆盖主板/创业/科创/题材/权重）
SECTORS = {
    '银行': ['sh601398', 'sh601939', 'sh600036', 'sh601288', 'sh601988'],
    '煤炭': ['sh601001', 'sh600188', 'sh601699', 'sh600971', 'sh601898'],
    '化工': ['sh600141', 'sh600378', 'sh600486', 'sh600309', 'sh600426'],
    '半导体': ['sh688981', 'sh688012', 'sh603986', 'sz300661', 'sh688008'],
    '通信算力': ['sh600410', 'sh600487', 'sz300502', 'sh600522', 'sz300394'],
    '机器人': ['sh603960', 'sz300124', 'sh601138', 'sz002050', 'sh688017'],
    '消费': ['sh600519', 'sz000858', 'sh600887', 'sh603288', 'sh600690'],
    '医药': ['sh600436', 'sz000963', 'sh600276', 'sz300760', 'sh601607'],
}


def snaps_of(store, code):
    e = store.get(code) or {}
    return [s for s in (e.get('snaps') or []) if float(s.get('close') or 0) > 0]


def fwd_ret(snaps, i, n=FWD):
    if i + n >= len(snaps):
        return None
    p = float(snaps[i]['close'])
    return (float(snaps[i + n]['close']) / p - 1) * 100 - COST if p > 0 else None


def wbo_buy(snaps, i):
    """简化 WBO 买点：缠论底分型 + 近5日缩量回调（与 _wave_main_battle 同口径近似）。"""
    if i < 25:
        return False
    c = [float(s['close']) for s in snaps[:i+1]]
    h = [float(s['high']) for s in snaps[:i+1]]
    l = [float(s['low']) for s in snaps[:i+1]]
    v = [float(s['volume']) for s in snaps[:i+1]]
    # 底分型：中间根低点最低
    if not (l[i-2] < l[i-1] and l[i-2] < l[i]):
        return False
    # 缩量回调
    if v[i-1] >= statistics.median(v[-20:-1]) * 1.2:
        return False
    return True


def obv_ok(snaps, i, n=5):
    """OBV 不拐头向下（用户口径）。"""
    if i < n:
        return False
    obv = 0.0
    seq = []
    for k in range(i - n + 1, i + 1):
        if k <= 0:
            break
        if float(snaps[k]['close']) > float(snaps[k-1]['close']):
            obv += float(snaps[k]['volume'])
        elif float(snaps[k]['close']) < float(snaps[k-1]['close']):
            obv -= float(snaps[k]['volume'])
        seq.append(obv)
    return len(seq) >= n and seq[-1] >= seq[0]


def wr_ok(snaps, i):
    if i < 10:
        return False
    hh = max(float(s['high']) for s in snaps[i-9:i+1])
    ll = min(float(s['low']) for s in snaps[i-9:i+1])
    c = float(snaps[i]['close'])
    return (hh - c) / (hh - ll) * 100 > 80 if hh > ll else False


def amp_ok(snaps, i, thr=3.0):
    if i < 20:
        return False
    amps = [(float(s['high']) - float(s['low'])) / float(snaps[k-1]['close']) * 100
            for k, s in enumerate(snaps[i-19:i+1], start=i-19) if k > 0]
    return statistics.median(amps) >= thr if amps else False


def ma_ok(snaps, i):
    if i < 60:
        return False
    c = [float(s['close']) for s in snaps[:i+1]]
    return sum(c[-20:]) / 20 > sum(c[-60:]) / 60


VARIANTS = {
    'base_wbo': lambda s, i: wbo_buy(s, i),
    '+obv': lambda s, i: wbo_buy(s, i) and obv_ok(s, i),
    '+wr80': lambda s, i: wbo_buy(s, i) and wr_ok(s, i),
    '+amp3': lambda s, i: wbo_buy(s, i) and amp_ok(s, i),
    '+ma2060': lambda s, i: wbo_buy(s, i) and ma_ok(s, i),
    '+obv_wr': lambda s, i: wbo_buy(s, i) and obv_ok(s, i) and wr_ok(s, i),
    '+obv_wr_amp': lambda s, i: wbo_buy(s, i) and obv_ok(s, i) and wr_ok(s, i) and amp_ok(s, i),
    'only_obv': lambda snaps, i: obv_ok(snaps, i) and float(snaps[i]['close']) > float(snaps[i]['open']),
}


def run():
    store = K.load_store()
    t0 = time.time()
    results = {}
    for name, fn in VARIANTS.items():
        rets = []
        by_sector = {}
        for sec, codes in SECTORS.items():
            sec_rets = []
            for code in codes:
                s = snaps_of(store, code)
                if len(s) < 100:
                    continue
                for i in range(60, len(s) - FWD):
                    if not fn(s, i):
                        continue
                    r = fwd_ret(s, i)
                    if r is not None and abs(r) < 50:
                        rets.append(r)
                        sec_rets.append(r)
            if sec_rets:
                by_sector[sec] = {'n': len(sec_rets), 'avg': round(sum(sec_rets)/len(sec_rets), 2),
                                  'win': round(100*sum(1 for x in sec_rets if x>0)/len(sec_rets), 1)}
        if rets:
            results[name] = {'n': len(rets), 'avg': round(sum(rets)/len(rets), 2),
                             'win': round(100*sum(1 for x in rets if x>0)/len(rets), 1),
                             'pl': round(abs(sum(x for x in rets if x>0)/max(1,sum(1 for x in rets if x>0))) /
                                         max(0.01, abs(sum(x for x in rets if x<0)/max(1,sum(1 for x in rets if x<0)))), 2),
                             'by_sector': by_sector}
        print('%-16s n=%-6d avg=%+.2f%% win=%.1f%%' % (
            name, results[name]['n'], results[name]['avg'], results[name]['win']))
    doc = {'ts': time.time(), 'name': 'node_ablation_bt', 'universe': '8板块×5只',
           'fwd': FWD, 'cost': COST, 'elapsed': round(time.time()-t0, 1),
           'rows': results}
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT, '耗时', doc['elapsed'], 's')


if __name__ == '__main__':
    run()
