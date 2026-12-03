# -*- coding: utf-8 -*-
"""暴跌熔断清仓 + 恢复买入（2026-11-20）——算法单一事实源。

用户口径：7月暴跌现在是「减仓0.5+不加仓」导致-20.8%大亏，要在暴跌启动时**立刻清仓**，
等买点信号（站上MA5+共振）再买入。统计验证 data/_stats/crash_circuit_bt.json：
  R1现状 +1.6%/回撤-20.8% → R2熔断清仓 +2.9%/回撤-2.3%（改善18.5pp）。

规则（R2，已验证）：
  熔断清仓：科创50或创业板 单日跌幅<=-3% 或 近3日累计<=-6%
  恢复买入：熔断后，科创50站上MA5 且 个股有买共振信号（has_signal=True）→ 恢复半仓
  严格模式(R3,未采用)：单日<=-2.5%，恢复需站上MA20+连2阳（误触发多、收益反降）

接口：
  state(idx_snaps, has_signal=False, mode='r2', prev_halted=False, abc_action=None, bb_action=None) -> dict
    {clear: bool, resume: bool, halted: bool, reason: str, weight: float}
  idx_snaps: 指数日K旧→新 [{close,date,...}]（科创50 sh000688 / 创业板 sz399006，可传两者）
无未来函数：只用当日及之前数据，次日执行。
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

def _chg(cs, n):
    return (cs[-1]/cs[-1-n]-1)*100 if len(cs)>n and cs[-1-n]>0 else 0.0


def state(idx_snaps, has_signal=False, mode='r2', prev_halted=False, abc_action=None, bb_action=None):
    """判断当前是否该清仓/恢复。idx_snaps 可为单指数list 或 {code:list}。"""
    # 兼容单指数 / 双指数
    if isinstance(idx_snaps, dict):
        series = list(idx_snaps.values())
    else:
        series = [idx_snaps]
    series = [[s for s in seq if s.get('close')] for seq in series if seq]
    if not series or any(len(s)<6 for s in series):
        return {'clear': False, 'resume': False, 'halted': prev_halted,
                'reason': '数据不足', 'weight': 0.5 if not prev_halted else 0.0}

    day_thr = -3.0 if mode == 'r2' else -2.5
    d3_thr = -6.0 if mode == 'r2' else -6.0
    crash = False; reasons = []
    for seq in series:
        cs = [s['close'] for s in seq]
        d1 = _chg(cs, 1); d3 = _chg(cs, 3)
        if d1 <= day_thr:
            crash = True; reasons.append('单日%.1f%%<=%.1f%%' % (d1, day_thr))
        if d3 <= d3_thr:
            crash = True; reasons.append('3日%.1f%%<=%.1f%%' % (d3, d3_thr))

    if crash:
        return {"clear": True, "resume": False, "halted": True,
                'reason': '暴跌熔断清仓:' + ','.join(reasons), 'weight': 0.0}

    # 2026-11-21 BB乖离率(BIAS6)(BIAS6)：BB拐头向下=趋势转弱，常态清仓信号
    if bb_action and bb_action.get("action") == "SELL":
        return {"clear": True, "resume": False, "halted": True,
                "reason": "BB拐头清仓:" + bb_action.get("reason", ""), "weight": 0.0}
    # 2026-11-21 BB乖离率(BIAS6)(BIAS6) BUY：买点信号优先，覆盖熔断/常态闸允许开仓
    if bb_action and bb_action.get("action") == "BUY" and not crash:
        return {"clear": False, "resume": True, "halted": False,
                "reason": "BB买点放行:" + bb_action.get("reason", ""),
                "weight": 0.5 if bb_action.get("strength", 0) < 2 else 1.0}



    # 未熔断：判断能否从 halted 恢复
    kc = series[0]
    cs = [s['close'] for s in kc]
    ma5 = sum(cs[-5:])/5.0
    if mode == 'r2':
        recover = cs[-1] > ma5 and has_signal
        rec_reason = '站上MA5且有买共振'
        # 2026-11-20 ABC浪闸：若提供 abc_action，则必须 C浪BUY 才恢复；A/B浪CLEAR强制不恢复
        if abc_action is not None:
            if abc_action.get('action') in ('CLEAR',):
                # 2026-11-20 修：ABC下跌通道CLEAR只作提示，不硬拦恢复
                # （否则一处CLEAR会让熔断永久无法恢复；恢复仍由MA5+共振决定）
                rec_reason = 'ABC浪%s提示:%s(恢复仍看MA5+共振)' % (abc_action.get('wave'), abc_action.get('reason'))
            elif abc_action.get('action') == 'BUY' and abc_action.get('fresh'):
                recover = recover and True
                rec_reason = '站上MA5+共振+C浪末端新鲜买点'
            elif abc_action.get('action') == 'HOLD':
                recover = False
                rec_reason = 'ABC浪HOLD(非C浪末端),不恢复'
    else:
        ma20 = sum(cs[-20:])/20.0
        recover = (cs[-1] > ma20 and len(cs)>2 and cs[-1]>cs[-2]>cs[-3])
        rec_reason = '站上MA20且连2阳'
    if prev_halted and recover:
        return {'clear': False, 'resume': True, 'halted': False,
                'reason': '恢复买入:' + rec_reason, 'weight': 0.5}
    if prev_halted:
        return {'clear': False, 'resume': False, 'halted': True,
                'reason': '熔断中,未满足' + rec_reason, 'weight': 0.0}
    return {'clear': False, 'resume': False, 'halted': False,
            'reason': '正常', 'weight': 1.0 if mode == 'r1' else 0.5}


if __name__ == '__main__':
    import json, os, sys
    ROOT = ROOT
    sys.path.insert(0, TOOLS)
    from kline import kline_store as K 
    store = K.load_store()
    kc = [s for s in (store.get('sh000688', {}).get('snaps') or []) if s.get('close')]
    for d in ['2026-07-02', '2026-07-17', '2026-07-30', '2026-08-06']:
        sub = [s for s in kc if s['date'] <= d][-60:]
        print(d, json.dumps(state(sub, has_signal=True), ensure_ascii=False))
