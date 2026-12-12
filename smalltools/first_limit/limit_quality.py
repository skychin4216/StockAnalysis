# -*- coding: utf-8 -*-
"""首板质量打分（2026-12-04 回测落地）。

把两个全市场回测结论变成可调用规则（`benign_shakeout_bt.py` / `ma_slope_limit_bt.py`）：

| 情形 | fwd5 | fwd10 | 结论 |
|---|---|---|---|
| 首板前均线已缓升（MA20 连续 10 日不减） | +0.38% | +0.84% | **减分**（已被市场发现，追买吃亏） |
| 首板前 MA20 5 日上升 | −0.43% | +0.63% | 减分 |
| 首板前均线平淡/下行（plain） | **+1.48%** | **+2.42%** | 加分（首次被资金选中） |
| 首板后 3 日良性震荡（不破实体+缩量+站 MA5） | +1.35% | +2.39% | 加分（低吸点） |

用法：
    from first_limit.limit_quality import score_of
    d = score_of(snaps, code)   # {'delta': +3, 'tags': ['plain首板','良性震荡'], ...}
    # 选股/雷达打分直接 `score += d['delta']`
"""
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)

# 分值（来自上表：plain vs 缓升 差 ~+1.9pp fwd5；良性震荡 vs 不满足 差 ~+0.23pp fwd5/+1.0pp fwd10）
W_PLAIN = 3.0        # 首板前均线平淡/下行
W_MA_UP = -1.5       # 首板前 MA20 5 日上升
W_SLOW_UP = -2.5     # 首板前 MA20 连续 10 日不减（更明确的"已启动"）
W_BENIGN = 2.0       # 首板后良性震荡（低吸确认）


def _ma(vals, i, n):
    if i + 1 < n:
        return None
    return sum(vals[i + 1 - n:i + 1]) / n


def _first_limit_index(snaps, code, lookback=20):
    """返回最近一个「首板」下标（当日涨停且前 lookback 日无涨停），没有则 None。"""
    from leader import leader_score as LS
    for i in range(len(snaps) - 1, max(lookback, len(snaps) - 6), -1):
        prev = float(snaps[i - 1].get('close') or 0)
        if prev <= 0:
            continue
        if not LS._is_limit(snaps[i], prev, code):
            continue
        if any(LS._is_limit(snaps[j], float(snaps[j - 1].get('close') or 0), code)
               for j in range(i - lookback, i) if float(snaps[j - 1].get('close') or 0) > 0):
            continue
        return i
    return None


def score_of(snaps, code="", recent=5):
    """首板质量打分。只在近期（默认 5 个交易日内）出现首板时给分，否则 0。"""
    snaps = list(snaps or [])
    if len(snaps) < 40:
        return {'delta': 0.0, 'tags': [], 'reason': '日线不足'}
    i = _first_limit_index(snaps, code)
    if i is None or (len(snaps) - 1 - i) > recent:
        return {'delta': 0.0, 'tags': [], 'reason': '近期无首板'}

    closes = [float(s.get('close') or 0) for s in snaps]
    lows = [float(s.get('low') or 0) or float(s.get('close') or 0) for s in snaps]
    opens = [float(s.get('open') or 0) or float(s.get('close') or 0) for s in snaps]
    vols = [float(s.get('volume') or 0) for s in snaps]

    tags, delta = [], 0.0
    m_now, m5 = _ma(closes, i, 20), _ma(closes, i - 5, 20)
    ma_up = bool(m_now and m5 and m_now > m5)
    slow = ma_up and all((_ma(closes, i - k, 20) or 0) >= (_ma(closes, i - k - 1, 20) or 0)
                         for k in range(0, 10))
    if slow:
        delta += W_SLOW_UP
        tags.append('缓升首板(减)')
    elif ma_up:
        delta += W_MA_UP
        tags.append('均线上行首板(减)')
    else:
        delta += W_PLAIN
        tags.append('plain首板(加)')

    # 首板后 3 日良性震荡（需已有 4 根）
    if i + 4 <= len(snaps) - 1:
        win_low = min(lows[i + 1:i + 4])
        win_vol = sum(vols[i + 1:i + 4]) / 3.0
        ma5 = _ma(closes, i + 3, 5)
        if (win_low >= closes[i] * 0.96 and vols[i] > 0
                and win_vol <= vols[i] * 0.7 and ma5 and closes[i + 3] >= ma5):
            delta += W_BENIGN
            tags.append('良性震荡(加)')

    return {'delta': round(delta, 1), 'tags': tags,
            'first_limit_date': str(snaps[i].get('date') or '')[:10],
            'days_ago': len(snaps) - 1 - i}


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='首板质量打分')
    ap.add_argument('--code', required=True)
    a = ap.parse_args()
    from kline import kline_store as K
    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    snaps = (store.get(a.code) or {}).get('snaps') or []
    print(a.code, score_of(snaps, a.code))
