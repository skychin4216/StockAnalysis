# -*- coding: utf-8 -*-
"""Wave 信号质量分级 + 加仓提醒（2026-11-23 用户要求）。

用户口径："不要单独改成某一档，而是都支持；出现高胜率条件时提醒我多买点。"

分级依据（data/_stats/deep_final_bt.json 实测，折价 + 科创50<-5% 双底）：
| 级别 | 条件                          | 胜率  | 期望    | 建议     |
|------|-------------------------------|-------|---------|----------|
| S 极好 | 折价>=5% 且 科创50<-5%        | 74.2% | +9.78%  | 重仓     |
| A 很好 | 折价>=4% 且 科创50<-5%        | 69.1% | +7.16%  | 多买     |
| B 较好 | 折价>=3% 且 科创50<-5%        | 63.9% | +5.62%  | 正常     |
| C 普通 | 其他（板块自适应折价）         | ~55%  | +4.1%   | 小仓观察 |
"""
from __future__ import print_function
import os
import sys
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, HERE)

GRADES = {
    'S': {'label': '⚡ 极好', 'win': 74.2, 'avg': 9.78, 'action': '建议重仓（3成）',
          'color': '#D32F2F'},
    'A': {'label': '🔥 很好', 'win': 69.1, 'avg': 7.16, 'action': '建议多买（2成）',
          'color': '#F57C00'},
    'B': {'label': '✅ 较好', 'win': 63.9, 'avg': 5.62, 'action': '正常仓位（1成）',
          'color': '#1976D2'},
    'C': {'label': '○ 普通', 'win': 55.0, 'avg': 4.10, 'action': '小仓观察',
          'color': '#757575'},
}


def _index_state(store, code, date):
    """按个股对应市场取指数状态（2026-11-24 用户明确要求：不能只用科创50）。

    沪主板60→上证 / 深主板000-002→深证 / 创业300-301→创业板指 / 科创688→科创50
    返回 (market, idx_name, dev, nolow3)
    """
    try:
        from market.market_gate_prod import index_state
        st = index_state(store, code, date)
        return (st.get('market'), st.get('idx_name'), st.get('dev'), st.get('nolow3'))
    except Exception:
        return (None, '', None, False)


def _favorable(market, dev):
    """对应指数环境是否有利（方向相反，实测 §87.2）。"""
    if dev is None:
        return False
    if market == 'sh':
        return dev > 5.0          # 上证涨>5% 胜81.6%
    if market == 'cyb':
        return -10.0 <= dev < -5.0  # 创业板跌5-10% 胜71.1%
    if market == 'sz':
        return dev < -10.0        # 深证跌>10% 胜66.7%
    if market == 'kcb':
        return -10.0 <= dev < -5.0  # 科创50跌5-10%
    return False


def grade_signal(store, code, date, disc):
    """给单条 wave 信号打级（按个股对应指数，非统一科创50）。

    disc: 该票实际折价%
    返回 {'grade','label','win','avg','action','reason','kc_dev','disc',
          'market','idx_name','idx_dev','favorable'}
    """
    market, idx_name, dev, nolow3 = _index_state(store, code, date)
    fav = _favorable(market, dev)
    d = float(disc or 0)

    if fav and d >= 5.0:
        g = 'S'
    elif fav and d >= 4.0:
        g = 'A'
    elif fav and d >= 3.0:
        g = 'B'
    else:
        g = 'C'

    meta = GRADES[g]
    if fav:
        reason = '折价%.1f%% + %s%s%%（对应指数有利）' % (
            d, idx_name or market, ('涨' if dev > 0 else '跌') + '%.1f' % abs(dev))
    elif dev is not None:
        reason = '折价%.1f%%，%s%.1f%%（非最有利区间）' % (d, idx_name or market, dev)
    else:
        reason = '折价%.1f%%（对应指数无数据）' % d

    return {'grade': g, **meta, 'reason': reason, 'kc_dev': dev,
            'disc': d, 'market': market, 'idx_name': idx_name,
            'idx_dev': dev, 'favorable': fav}


def alert_text(g, code, name=''):
    """给用户看的提醒文案（推送/日志用）。"""
    if g['grade'] in ('S', 'A'):
        return ('%s %s %s\n   %s\n   历史胜率%.1f%% / 每笔期望%+.2f%% → %s' % (
            g['label'], code, name, g['reason'], g['win'], g['avg'], g['action']))
    return ('%s %s %s | %s | 胜率%.1f%% %s' % (
        g['label'], code, name, g['reason'], g['win'], g['action']))


def should_alert(g):
    """是否值得单独提醒（S/A 级才弹提醒，B/C 只在列表里显示）。"""
    return g.get('grade') in ('S', 'A')


if __name__ == '__main__':
    from kline.kline_store import load_store
    st = load_store()
    # 造几条样例验证分级
    samples = [
        ('sh600188', 5.5), ('sh600188', 4.2), ('sh600188', 3.2), ('sh600188', 2.5),
    ]
    dates = sorted((st.get('sh000688', {}).get('snaps') or [{}])[-1:], key=lambda x: x.get('date', ''))
    dt = dates[-1].get('date') if dates else None
    for code, disc in samples:
        g = grade_signal(st, code, dt, disc)
        print(alert_text(g, code, '兖矿能源'))
