# -*- coding: utf-8 -*-
"""Wave ATR自适应止盈/止损 + 动态仓位（2026-11-23 用户要求）。

回测结论(data/_stats/atr_adaptive_tp.json)：
- 固定0.6%止盈：期望-0.10%（扣0.3%成本后-0.40%）❌
- 分批2段(3×ATR卖半+2×ATR追踪+2×ATR止损)：期望+14.05%（扣成本+13.75%）✅

2026-11-23 用户要求：不要固定半仓，按行情强度决定卖 1/5 ~ 4/5，必要时清仓。
强度评分（0~100，越高越强势→卖越少）：
  +25 趋势：MA20上行且收盘>MA20
  +20 动能：MACD零轴上 + 柱放大
  +15 量能：量比 0.8~1.5（温和放量，没爆量滞涨）
  +15 位置：%B 40~85（不在超买区）
  +15 摆动：RSI50~75（强势不超买）
  +10 OBV在均线上
卖出比例映射：
  >=80 → 卖1/5（20%），强势留大仓
  60~80 → 卖1/3（33%）
  40~60 → 卖1/2（50%）
  20~40 → 卖2/3（67%）
  <20  → 卖4/5（80%）或清仓100%（若同时触及止损/破位）

接口：
  exit_signal(snaps,cost,half_sold,peak_price,hold_days,...) -> {action,ratio,strength,reason}
    action: HOLD | SELL_PARTIAL | SELL_ALL
    ratio:  卖出比例（0~1）
"""
from __future__ import print_function
import sys, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = TOOLS
sys.path.insert(0, HERE)
from phase import phase4_indicators as PI 


def strength_score(ind, i):
    """行情强度评分 0~100（越高越强）。"""
    c = ind['close']
    s = 0
    parts = []
    n = len(c)
    # 趋势 25
    ma20 = ind.get('ma20') or PI.sma(c, 20)
    if i >= 20 and ma20[i] and ma20[i - 5] and ma20[i] > ma20[i - 5] and c[i] > ma20[i]:
        s += 25; parts.append('趋势向上')
    # 动能 20
    dif = (ind.get('dif') or [])[i] if i < len(ind.get('dif') or []) else None
    dea = (ind.get('dea') or [])[i] if i < len(ind.get('dea') or []) else None
    macd = (ind.get('macd') or [])[i] if i < len(ind.get('macd') or []) else None
    macd_p = (ind.get('macd') or [])[i - 1] if i >= 1 and i - 1 < len(ind.get('macd') or []) else None
    if dif is not None and dea is not None and dif > 0 and dea > 0:
        s += 12; parts.append('MACD水上')
        if macd is not None and macd_p is not None and macd > macd_p:
            s += 8; parts.append('柱放大')
    # 量能 15
    vr = (ind.get('vol_ratio') or [])[i] if i < len(ind.get('vol_ratio') or []) else None
    if vr is not None and 0.8 <= vr <= 1.5:
        s += 15; parts.append('量能温和')
    # 位置 15
    pb = (ind.get('percent_b') or [])[i] if i < len(ind.get('percent_b') or []) else None
    if pb is not None and 40 <= pb <= 85:
        s += 15; parts.append('位置健康')
    # 摆动 15
    rsi = (ind.get('rsi14') or [])[i] if i < len(ind.get('rsi14') or []) else None
    if rsi is not None and 50 <= rsi <= 75:
        s += 15; parts.append('RSI强势')
    # OBV 10（2026-11-23 修：PI.compute 不返回 obv，需自算，否则该项永久失效）
    obv = ind.get('obv')
    if obv is None:
        try:
            v = ind.get('volume') or []
            cc = c
            obv = [0.0] * len(cc)
            for k in range(1, len(cc)):
                obv[k] = obv[k - 1] + (v[k] if cc[k] > cc[k - 1]
                                       else (-v[k] if cc[k] < cc[k - 1] else 0))
        except Exception:  # noqa: BLE001
            obv = None
    if obv and i >= 20:
        ma = sum(obv[i - 19:i + 1]) / 20
        if obv[i] > ma:
            s += 10; parts.append('OBV线上')
    return s, parts


def ratio_by_strength(score):
    """强度→卖出比例。"""
    if score >= 80:
        return 0.2
    if score >= 60:
        return 1.0 / 3
    if score >= 40:
        return 0.5
    if score >= 20:
        return 2.0 / 3
    return 0.8


def exit_signal(snaps, cost, half_sold=False, peak_price=0.0, hold_days=0,
                first_k=3.0, trail_k=2.0, sl_k=2.0, max_hold=25, sold_ratio=0.0,
                t_keep=False, hard_sl_pct=None):
    """按ATR自适应 + 动态仓位规则判断卖出。cost=持仓成本价。

    sold_ratio: 已卖出比例（0~1，之前累计卖出），避免重复卖。
    t_keep: 2026-11-25 双向 wave 留仓做 T 标记。True 时跳过「回撤追踪/保本」
            清仓，避免刚留的 3 成被立刻清掉；止损与到期纪律仍生效。
    """
    if not snaps or len(snaps) < 20 or cost <= 0:
        return {'action': 'HOLD', 'ratio': 0.0, 'strength': 0, 'reason': '数据不足'}
    ind = PI.compute(snaps)
    c = ind['close']; n = len(c)
    cur = c[n - 1]
    _atr_arr = ind.get('atr14') or []
    atr = _atr_arr[n - 1] if len(_atr_arr) > n - 1 and _atr_arr[n - 1] else cur * 0.03
    peak = max(peak_price or cur, cur)
    gain = (cur / cost - 1) * 100
    remain = max(0.0, 1.0 - sold_ratio)

    # ⓪ 2026-11-27 回测定稿：固定百分比硬止损（中长线传 5.0）
    # data/_stats/wbo_exit_opt.json：-5%硬止损 胜22.5% 但盈亏比3.52（均盈+26.26/均亏-7.47）
    # 比 ATR 止损更严格时优先生效，这是「大盈亏比」的核心。
    if hard_sl_pct and gain <= -hard_sl_pct:
        return {'action': 'SELL_ALL', 'ratio': remain, 'strength': 0,
                'reason': '硬止损-%.1f%%(回测盈亏比3.52)清仓' % hard_sl_pct,
                'gain': round(gain, 2), 'atr': round(atr, 3)}

    # ① 止损：跌破 2×ATR → 清仓（无条件）
    if cur <= cost - sl_k * atr:
        return {'action': 'SELL_ALL', 'ratio': remain, 'strength': 0,
                'reason': 'ATR止损-%.1f%%(%.1f×ATR)清仓' % (gain, sl_k),
                'gain': round(gain, 2), 'atr': round(atr, 3)}

    # ② 追踪止盈：从高点回撤 2×ATR → 清仓剩余（留仓做 T 除外）
    if not t_keep and sold_ratio > 0 and cur <= peak - trail_k * atr:
        return {'action': 'SELL_ALL', 'ratio': remain, 'strength': 0,
                'reason': '追踪止盈(距高点回撤%.1f×ATR)清仓' % trail_k,
                'gain': round(gain, 2), 'atr': round(atr, 3)}

    # ③ 到 3×ATR 盈利区 → 按强度动态减仓（1/5~4/5）
    if cur >= cost + first_k * atr and sold_ratio < 0.99:
        sc, parts = strength_score(ind, n - 1)
        ratio = ratio_by_strength(sc)
        # 清仓特例：弱势(强度<20) + 已赚到3ATR → 全清
        if sc < 20:
            return {'action': 'SELL_ALL', 'ratio': remain, 'strength': sc,
                    'reason': '到3×ATR但强势度仅%d(%s)→清仓' % (sc, ','.join(parts) or '无'),
                    'gain': round(gain, 2), 'atr': round(atr, 3)}
        ratio = min(ratio, remain)
        return {'action': 'SELL_PARTIAL', 'ratio': round(ratio, 2), 'strength': sc,
                'reason': '到%.1f×ATR盈利%.1f%%，强度%d(%s)→卖%.0f%%' % (
                    first_k, gain, sc, ','.join(parts) or '无', ratio * 100),
                'gain': round(gain, 2), 'atr': round(atr, 3)}

    # ④ 到期
    if hold_days >= max_hold:
        return {'action': 'SELL_ALL', 'ratio': remain, 'strength': 0,
                'reason': '持有到期%d日清仓' % max_hold, 'gain': round(gain, 2)}

    # ⑤ 跌破成本(保本线)且之前减过半仓 → 清剩余（留仓做 T 除外）
    if not t_keep and sold_ratio > 0 and cur <= cost:
        return {'action': 'SELL_ALL', 'ratio': remain, 'strength': 0,
                'reason': '保本止损回落清仓(%.1f%%)' % gain, 'gain': round(gain, 2)}

    sc, _ = strength_score(ind, n - 1)
    return {'action': 'HOLD', 'ratio': 0.0, 'strength': sc,
            'reason': '持有中+%.1f%%(峰值%.1f%%,强度%d)' % (gain, (peak / cost - 1) * 100, sc),
            'gain': round(gain, 2), 'atr': round(atr, 3), 'peak': round(peak, 2)}


if __name__ == '__main__':
    import json
    from kline.kline_store import load_store
    st = load_store()
    for code in ['sh600188', 'sz000651', 'sh601225']:
        sn = [s for s in (st.get(code, {}).get('snaps') or []) if s.get('close')]
        if not sn:
            continue
        cost = sn[-30]['close'] if len(sn) > 30 else sn[0]['close']
        r = exit_signal(sn, cost)
        print(code, 'cost', round(cost, 2), json.dumps(r, ensure_ascii=False))
