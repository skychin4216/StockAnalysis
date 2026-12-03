# -*- coding: utf-8 -*-
"""短线龙头选股回测 + 中长线WBO优化（2026-11-26 用户待办2/3）。

用户点名龙头：金健米业/凯莱英/哈三联/九阳股份/青山纸业/机器人/中京电子/德龙汇能。
口径：板块封板带动(个股涨停) + 六维波谷 + 主战场(WBO) + 均线趋势向上。
对照组：
  L0 仅涨停后持有5日
  L1 涨停 + 主战场买(近3日波谷+谷拐上)
  L2 涨停 + 六维买点
  L3 涨停 + 主战场 + 六维
  L4 涨停 + MA20向上 + 主战场（替代六维，因为六维对短线有害）
  L5 反包形态(跌后重新涨停) + 主战场
输出 data/_stats/leaders_wbo_bt.json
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
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
ROOT = os.path.dirname(TOOLS)
from kline import kline_store as K 
from wave.wave_main_battle import is_buy as wbo_buy
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy

OUT = os.path.join(ROOT, 'data', '_stats', 'leaders_wbo_bt.json')
POLICIES = ('L0_limitup', 'L1_wbo', 'L2_6d', 'L3_wbo_6d', 'L4_ma20_wbo', 'L5_rebound_wbo')
LEADERS = {
    'sh600127': '金健米业', 'sz002821': '凯莱英', 'sz002900': '哈三联',
    'sz002242': '九阳股份', 'sh600103': '青山纸业', 'sz300024': '机器人',
    'sz002579': '中京电子', 'sz000593': '德龙汇能',
}


def is_limitup(c, i):
    if i < 1 or c[i-1] <= 0: return False
    return (c[i]/c[i-1]-1)*100 >= 9.5


def rebound(c, i):
    """反包：前5日有下跌，今日涨停重新站上5日均线。"""
    if i < 6: return False
    if not is_limitup(c, i): return False
    down = sum(1 for k in range(i-5, i) if c[k] < c[k-1])
    ma5 = sum(c[i-4:i+1])/5
    return down >= 2 and c[i] > ma5


def ma_up(c, i, n=20):
    if i < n+5: return False
    ma_now = sum(c[i-n+1:i+1])/n
    ma_prev = sum(c[i-n-4:i-4])/n
    return ma_now > ma_prev


def main():
    st = K.load_store()
    agg = {p: [] for p in POLICIES}
    used = []
    for code, name in LEADERS.items():
        snaps = [s for s in (st.get(code, {}).get('snaps') or []) if s.get('close')]
        if len(snaps) < 80:
            print('%s %s 数据不足(%d)' % (code, name, len(snaps)))
            continue
        used.append((code, name, len(snaps)))
        c = [float(s['close']) for s in snaps]
        ind = P6_compute(snaps)
        cache6 = {}
        if ind:
            cache6 = {i: bool(P6_buy(snaps, i, ind=ind).get('ok')) for i in range(len(snaps))}
        for i in range(30, len(c)-6):
            if not is_limitup(c, i): continue
            wbo = any(wbo_buy(snaps, k) for k in range(max(0,i-2), i+1))
            six = any(cache6.get(k, False) for k in range(max(0,i-2), i+1))
            ok = {
                'L0_limitup': True,
                'L1_wbo': wbo,
                'L2_6d': six,
                'L3_wbo_6d': wbo and six,
                'L4_ma20_wbo': ma_up(c, i) and wbo,
                'L5_rebound_wbo': rebound(c, i) and wbo,
            }
            for p in POLICIES:
                if not ok[p]: continue
                entry = c[i]
                # 持有5日，取最高价收益(用户口径D+1~D+5最高价)
                hi5 = max(float(snaps[i+k].get('high') or c[i+k]) for k in range(1,6))
                agg[p].append((hi5/entry-1)*100)
    res = {}
    for p, v in agg.items():
        if not v: res[p] = {'n':0}; continue
        res[p] = {'n': len(v), 'avg': round(statistics.mean(v),2),
                  'win': round(sum(1 for x in v if x>0)*100.0/len(v),1),
                  'max': round(max(v),2)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta':{'leaders':used,'hold':5,'caliber':'涨停日收盘买,D+1~D+5最高价/买入价-1,未扣成本'},
               'strategies':res}, open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n%-16s %6s %8s %8s %8s' % ('策略','笔数','均值%','胜率%','最大%'))
    for p in POLICIES:
        s=res[p]
        print('%-16s %6d %+7.2f%% %7.1f%% %+7.2f%%' % (p,s.get('n',0),s.get('avg',0),s.get('win',0),s.get('max',0)))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
