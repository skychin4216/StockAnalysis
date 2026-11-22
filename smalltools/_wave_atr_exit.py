# -*- coding: utf-8 -*-
"""Wave ATR自适应止盈/止损（2026-11-22）—— 替代固定百分比止盈。

回测结论(data/_stats/atr_adaptive_tp.json)：
- 固定0.6%止盈：期望-0.10%（扣0.3%成本后-0.40%）❌
- 分批2段(3×ATR卖半+2×ATR追踪+2×ATR止损)：期望+14.05%（扣成本+13.75%）✅

接口：
  exit_signal(snaps, cost, peak_price) -> {action: HOLD|SELL_HALF|SELL_ALL, reason, ...}
  - 未达 2×ATR 止损且未到 3×ATR → HOLD
  - 达 3×ATR 且未减半过 → SELL_HALF（卖一半，止损上移到成本）
  - 已减半且从最高价回撤 2×ATR → SELL_ALL
  - 跌破 2×ATR 止损 → SELL_ALL
"""
from __future__ import print_function
import sys,os
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
import _phase4_indicators as PI


def exit_signal(snaps, cost, half_sold=False, peak_price=0.0, hold_days=0,
                first_k=3.0, trail_k=2.0, sl_k=2.0, max_hold=25):
    """按ATR自适应规则判断卖出。cost=持仓成本价。"""
    if not snaps or len(snaps)<20 or cost<=0:
        return {'action':'HOLD','reason':'数据不足'}
    ind=PI.compute(snaps)
    c=ind['close']; n=len(c)
    cur=c[n-1]
    _atr_arr=ind.get('atr14') or []
    atr=_atr_arr[n-1] if len(_atr_arr)>n-1 and _atr_arr[n-1] else cur*0.03
    peak=max(peak_price or cur, cur)
    gain=(cur/cost-1)*100
    # 止损（未减半时才用初始止损；减半后止损上移到成本）
    if not half_sold and cur<=cost-sl_k*atr:
        return {'action':'SELL_ALL','reason':'ATR止损-%.1f%%(%.1f×ATR)'%(gain,sl_k),
                'gain':round(gain,2),'atr':round(atr,3)}
    if half_sold and cur<=cost:
        return {'action':'SELL_ALL','reason':'保本止损回落(%.1f%%)'%gain,'gain':round(gain,2)}
    # 分批止盈
    if not half_sold and cur>=cost+first_k*atr:
        return {'action':'SELL_HALF','reason':'到%.1f×ATR止盈+%.1f%%，卖半仓'%(first_k,gain),
                'gain':round(gain,2),'atr':round(atr,3)}
    # 追踪止盈
    if half_sold and cur<=peak-trail_k*atr:
        return {'action':'SELL_ALL','reason':'追踪止盈(距高点回撤%.1f×ATR)持%d日'%(trail_k,hold_days),
                'gain':round(gain,2),'atr':round(atr,3)}
    if hold_days>=max_hold:
        return {'action':'SELL_ALL','reason':'持有到期%d日'%max_hold,'gain':round(gain,2)}
    return {'action':'HOLD','reason':'持有中+%.1f%%(峰值%.1f%%)'%(gain,(peak/cost-1)*100),
            'gain':round(gain,2),'atr':round(atr,3),'peak':round(peak,2)}


if __name__=='__main__':
    import json
    from _kline_store import load_store
    st=load_store()
    for code in ['sh600188','sz000651','sh601225']:
        sn=[s for s in (st.get(code,{}).get('snaps') or []) if s.get('close')]
        if not sn: continue
        cost=sn[-30]['close'] if len(sn)>30 else sn[0]['close']
        print(code,'cost',round(cost,2),json.dumps(exit_signal(sn,cost),ensure_ascii=False))
