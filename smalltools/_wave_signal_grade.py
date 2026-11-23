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

HERE = os.path.dirname(os.path.abspath(__file__))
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


def _kc_dev(store, date):
    """科创50 距MA20 偏离%。"""
    try:
        from _kechuang_gate_verify import kc_states
        st = kc_states(store) or {}
        return (st.get(date) or {}).get('dev')
    except Exception:
        return None


def grade_signal(store, code, date, disc):
    """给单条 wave 信号打级。

    disc: 该票实际折价%（板块自适应算出来的那个值）
    返回 {'grade','label','win','avg','action','reason','kc_dev','disc'}
    """
    kc = _kc_dev(store, date)
    kc_ok = (kc is not None and kc < -5.0)
    d = float(disc or 0)

    if kc_ok and d >= 5.0:
        g = 'S'
    elif kc_ok and d >= 4.0:
        g = 'A'
    elif kc_ok and d >= 3.0:
        g = 'B'
    else:
        g = 'C'

    meta = GRADES[g]
    if kc_ok:
        reason = '折价%.1f%% + 科创50跌%.1f%%（双底）' % (d, kc)
    elif kc is not None:
        reason = '折价%.1f%%，科创50仅%.1f%%（未深跌）' % (d, kc)
    else:
        reason = '折价%.1f%%（科创50无数据）' % d
    return {'grade': g, **meta, 'reason': reason, 'kc_dev': kc, 'disc': d}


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
    from _kline_store import load_store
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
