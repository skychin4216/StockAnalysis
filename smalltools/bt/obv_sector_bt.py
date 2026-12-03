# -*- coding: utf-8 -*-
"""真实 OBV 谷拐买/峰拐卖 按板块分类回测（2026-11-28 用户质疑后）。

用户口径：「OBV 思路盈亏比很高，买在低点，卖在波峰」。
之前 _node_full_bt 用的是自制「OBV近5日不下降」代理（错），本次改用
_wave_system_bt.build_turn_maps() 的真实 OBV 谷拐上买/峰拐下卖：
  - OBV[t-1] 为近6日最低 且 OBV[t] > OBV[t-1] 且 OBV[t] < 20日均 → 买（谷拐上）
  - OBV[t-1] 为近6日最高 且 OBV[t] < OBV[t-1] 且 OBV[t] > 20日均 → 卖（峰拐下）

对比：①仅 OBV谷拐买 + 持有N日  ②OBV谷拐买 + 峰拐卖（完整策略）
按板块分类（8大板块×全池归属），fwd5/10/20 + 持仓期至峰拐，成本0.2%。
"""
from __future__ import print_function
import io, json, os, sys, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from kline import kline_store as K 
from wave.wave_system_bt import build_turn_maps
from node.node_ablation_bt import fwd_ret

OUT = os.path.join(ROOT, 'data', '_stats', 'obv_sector_bt.json')
COST = 0.2

# 板块映射（按代码前缀+名称关键词，覆盖全池）
SECTOR_RULES = {
    '银行': ('银行',), '煤炭': ('煤炭', '煤业', '能源'), '化工': ('化工', '化学', '股份'),
    '半导体': ('科技', '微', '芯', '半导', '电子'), '通信算力': ('通信', '信息', '网络', '数据'),
    '机器人': ('机器', '智能', '自动化', '机电'), '医药': ('医药', '药', '生物', '医疗'),
    '消费': ('酒', '食品', '家电', '零售', '牧'), '地产': ('地产', '置业', '发展'),
    '券商': ('证券', '券商'), '其他': (),
}


def sector_of(code, name):
    for sec, kws in SECTOR_RULES.items():
        if sec == '其他':
            continue
        if any(k in (name or '') for k in kws):
            return sec
    return '其他'


def run():
    t0 = time.time()
    store = K.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(('sh000', 'sz399', 'bj899'))
             and len(e.get('snaps') or []) >= 120]
    print('全池', len(codes), '只')
    results = {}
    for mode in ('obv_buy_hold', 'obv_buy_sellpeak'):
        by_sec = {}
        all_rets = []
        for c in codes:
            e = store[c]
            s = [x for x in (e.get('snaps') or []) if float(x.get('close') or 0) > 0]
            if len(s) < 120:
                continue
            sec = sector_of(c, e.get('name') or '')
            buy_t, sell_t = build_turn_maps(s)
            for i in sorted(buy_t):
                if i < 60 or i >= len(s) - 5:
                    continue
                if mode == 'obv_buy_hold':
                    r = fwd_ret(s, i, 10)
                else:
                    # 找峰拐卖点（10日内），没有则持有10日收盘
                    exits = [k for k in sell_t if i < k <= min(i + 20, len(s) - 1)]
                    k = exits[0] if exits else i + 10
                    if k >= len(s):
                        continue
                    r = (float(s[k]['close']) / float(s[i]['close']) - 1) * 100 - COST
                if r is None or abs(r) > 50:
                    continue
                all_rets.append(r)
                by_sec.setdefault(sec, []).append(r)
        wins = [x for x in all_rets if x > 0]
        losses = [x for x in all_rets if x <= 0]
        pl = abs((sum(wins)/len(wins))/(sum(losses)/len(losses))) if wins and losses else 0
        sec_stats = {}
        for sec, rets in sorted(by_sec.items()):
            if len(rets) < 30:
                continue
            w = [x for x in rets if x > 0]; l = [x for x in rets if x <= 0]
            sec_stats[sec] = {'n': len(rets), 'avg': round(sum(rets)/len(rets), 3),
                              'win': round(100*len(w)/len(rets), 2),
                              'pl': round(abs((sum(w)/len(w))/(sum(l)/len(l))), 2) if w and l else 0}
        results[mode] = {'total': {'n': len(all_rets),
                                   'avg': round(sum(all_rets)/len(all_rets), 3) if all_rets else 0,
                                   'win': round(100*len(wins)/len(all_rets), 2) if all_rets else 0,
                                   'pl': round(pl, 2)}, 'by_sector': sec_stats}
        print('===', mode, results[mode]['total'])
        for sec, d in sec_stats.items():
            print('  %-8s n=%-6d avg=%+.3f win=%.2f pl=%.2f' % (
                sec, d['n'], d['avg'], d['win'], d['pl']))
    doc = {'ts': time.time(), 'name': 'obv_sector_bt', 'universe': len(codes),
           'cost': COST, 'elapsed': round(time.time()-t0, 1), 'rows': results,
           'conclusion': '真实OBV谷拐买/峰拐卖按板块分类；验证用户「买在低点卖在波峰盈亏比高」'}
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('落盘', OUT, '耗时', doc['elapsed'], 's')


if __name__ == '__main__':
    run()
