# -*- coding: utf-8 -*-
"""BB家族信号 → 选股加分（2026-11-21）—— bonus 全部来自 data/_stats/bb_family_bt.json 统计。

依据《BB指标全解手册》三信号 + 背离，bonus 按"相对基准5日收益优势"标定(谨慎取整)：
  %B超卖<0        5日+1.17%/胜52.5%  vs 全样本~+0.4% → +5
  %B中轨穿越上     5日+0.76%/胜49.6%  → +3
  BBIBOLL变盘启动   5日+0.59%/胜48.2%  → +2
  BB底背离        5日+0.57%/胜49.4%  → +1
  BBW突破确认      5日+0.48%/胜49.9%  → +2
  (负向) %B弱势0-0.2 5日-0.06% → -2；顶背离 5日+0.38%胜46.9% → -1

接口：boost(snaps) -> {delta:int, parts:[...], bb:dict}
"""
from __future__ import print_function
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
import bb_family as BF


def boost(snaps, verbose=False):
    if not snaps or len(snaps) < 60:
        return {'delta': 0, 'parts': ['数据不足'], 'bb': {}}
    c = [float(s['close']) for s in snaps]
    pb = BF.percent_b(snaps)
    t = len(c) - 1
    cur = pb[t] if t < len(pb) else None
    sig = BF.signal(snaps)
    sq = sig.get('bbw') or {}
    div = sig.get('divergence') or {}
    delta = 0
    parts = []
    # %B
    if cur is not None:
        if cur < 0:
            delta += 5; parts.append('%B超卖<0+5')
        elif cur <= 0.2:
            delta -= 2; parts.append('%B弱势-2')
        elif cur >= 0.8:
            pass  # 超买≠卖(手册§九)，不罚
    if t > 0 and pb[t-1] is not None and cur is not None and pb[t-1] <= 0.5 < cur:
        delta += 3; parts.append('%B中轨穿越上+3')
    # BBIBOLL变盘
    if sq.get('state') == 'breakout':
        bbi = sig.get('bbi')
        if bbi and c[-1] > bbi:
            delta += 2; parts.append('BBIBOLL向上变盘+2')
        else:
            delta -= 2; parts.append('BBIBOLL向下变盘-2')
    # 背离（signal 里 div 是末尾快照）
    if div.get('bottom'):
        delta += 1; parts.append('底背离+1')
    if div.get('top'):
        delta -= 1; parts.append('顶背离-1')
    return {'delta': delta, 'parts': parts or ['无BB加成'],
            'bb': {'pb': round(cur, 3) if cur is not None else None,
                   'bbw_state': sq.get('state'), 'bbi': sig.get('bbi'),
                   'action': sig.get('action')}}


if __name__ == '__main__':
    import json
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from kline import kline_store as K 
    st = K.load_store()
    for code in sys.argv[1:] or ['sz000823', 'sz000593']:
        sn = [s for s in (st.get(code, {}).get('snaps') or []) if s.get('close')][-260:]
        print(code, json.dumps(boost(sn), ensure_ascii=False))
