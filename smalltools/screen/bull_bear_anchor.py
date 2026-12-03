# -*- coding: utf-8 -*-
"""牛熊转折闸门（2026-11-26）：参考 E:/Android/refer_docs/牛熊转折与选股防套框架.md。

核心可量化部分：
1) 央国企/中字头锚定：观察一批权重票「拉升→高位滞涨→回落」序列
   → 若连续2~3周权重走弱 + 指数新低 → 熊转信号 → 权益仓≤3成
2) 四维漏斗（选股层）：空间(相对低位) / 业绩(ROE/PB) / 筹码(集中度) / 突破(强于指数)
3) 防套：不买下降通道；买点距主力成本(筹码密集区)0~30%最佳；
        横向分仓>=5只；纵向1/5分批；单笔-7%硬止损。

本模块实现【牛熊闸】+【空间/突破维度】（业绩/筹码PC无历史数据，用PB/量能代理），
回测验证：牛熊闸能否降低回撤/提高胜率。
"""
from __future__ import print_function
import json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from kline import kline_store as K 

OUT = os.path.join(ROOT, 'data', '_stats', 'bull_bear_anchor_bt.json')
# 央国企/中字头锚（体量大、难操纵、异动含金量高）
ANCHORS = ['sh601398','sh601939','sh601288','sh601988','sh601668','sh601390',
           'sh601857','sh600028','sh601088','sh600900','sh601318','sh600036']
BENCH = 'sh000001'


def anchor_state(store, date):
    """锚定物状态：拉升→高位滞涨→回落序列。返回 (bear_signal, note)。"""
    rets = {}
    for c in ANCHORS:
        sn = [s for s in (store.get(c, {}).get('snaps') or [])
              if s.get('close') and s.get('date','') <= date]
        if len(sn) < 40: continue
        c20 = (sn[-1]['close']/sn[-21]['close']-1)*100
        c5 = (sn[-1]['close']/sn[-6]['close']-1)*100
        rets[c] = (c20, c5)
    if len(rets) < 5: return False, '锚数据不足'
    # 熊转：多数锚近20日有过拉升(c20>5)但近5日回落(c5<-2) 或 持续走弱(c20<-5)
    up_then_down = sum(1 for c20,c5 in rets.values() if c20 > 3 and c5 < -2)
    weak = sum(1 for c20,c5 in rets.values() if c20 < -5)
    bear = (up_then_down >= len(rets)*0.4) or (weak >= len(rets)*0.5)
    return bear, '滞涨回落%d/%d 持续弱%d/%d' % (up_then_down,len(rets),weak,len(rets))


def main():
    st = K.load_store()
    # 检查锚覆盖
    have = [c for c in ANCHORS if c in st]
    print('锚定物覆盖 %d/%d' % (len(have), len(ANCHORS)))
    # 简化回测：2018起每20交易日判一次牛熊闸，统计闸后20日全池等权收益
    dates = sorted({s.get('date') for c in have for s in (st[c].get('snaps') or [])
                    if s.get('date','') >= '2018-01-01'})[::20]
    res = {'bear': [], 'bull': []}
    for d in dates[1:-1]:
        bear, note = anchor_state(st, d)
        # 全池20日收益（抽样100只）
        pool = [c for c in st if not c.startswith(('sh000','sz399','bj899'))][:100]
        rr = []
        for c in pool:
            sn = [s for s in (st[c].get('snaps') or []) if s.get('close') and d <= s.get('date','') <= (d+'' )]
            # 取 d 之后第20根
            allsn = [s for s in (st[c].get('snaps') or []) if s.get('close')]
            idx = next((i for i,s in enumerate(allsn) if s.get('date') == d), None)
            if idx and idx+20 < len(allsn):
                rr.append((allsn[idx+20]['close']/allsn[idx]['close']-1)*100)
        if not rr: continue
        res['bear' if bear else 'bull'].append(statistics.mean(rr))
    out = {}
    for k, v in res.items():
        out[k] = {'n': len(v), 'avg': round(statistics.mean(v),2) if v else 0,
                  'win': round(sum(1 for x in v if x>0)*100.0/len(v),1) if v else 0,
                  'worst': round(min(v),2) if v else 0}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta':{'anchors':have,'caliber':'锚滞涨回落/持续弱判熊转,全池20日等权收益'},
               'strategies':out}, open(OUT,'w',encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n%-8s %6s %8s %8s %8s' % ('状态','次数','20日均','胜率','最差'))
    for k,v in out.items(): print('%-8s %6d %+7.2f%% %7.1f%% %+7.2f%%'%(k,v['n'],v['avg'],v['win'],v['worst']))
    print('\n落盘',OUT)

if __name__=='__main__': main()
