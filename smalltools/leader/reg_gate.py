# -*- coding: utf-8 -*-
"""REG 监管距离闸（v3.0 规则约束，2026-12-04）。

来源：`refer_docs/龙头识别算法_v3.0` 第一部分 §3。
**规则约束优先于概率判断**：异动/核查一旦触发，仓位与动作都被交易所规则锁死。

简化口径（用日线可观测的代理，避免依赖公告文本）：
  · 近 10 日涨停次数 n10、近 30 日涨幅 r30
  · REG = 2（触及/极高）: n10 ≥ 5 或 r30 ≥ 60%   → 仓位 ×0.50，**禁止新开**
  · REG = 1（预警/偏高）: n10 ≥ 4 或 r30 ≥ 40%   → 仓位 ×0.70，只减不加
  · REG = 0（安全）      : 其余                  → ×1.00

用法：
    from leader.reg_gate import reg_of, coef_of
    reg = reg_of(snaps, code)      # 0/1/2
"""
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)

N10_WARN, N10_HIT = 4, 5
R30_WARN, R30_HIT = 0.40, 0.60


def _limit_count(snaps, code, back=10):
    from leader import leader_score as LS
    n = 0
    start = max(1, len(snaps) - back)
    for i in range(start, len(snaps)):
        prev = float(snaps[i - 1].get('close') or 0)
        if prev > 0 and LS._is_limit(snaps[i], prev, code):
            n += 1
    return n


def reg_of(snaps, code="", back=10, days30=30):
    """返回 0/1/2 与读数。"""
    snaps = list(snaps or [])
    if len(snaps) < 35:
        return 0, {'n10': 0, 'r30': None}
    c = [float(s.get('close') or 0) for s in snaps]
    n10 = _limit_count(snaps, code, back)
    i = len(c) - 1
    base = c[max(0, i - days30)]
    r30 = (c[i] / base - 1.0) if base > 0 else None
    if n10 >= N10_HIT or (r30 is not None and r30 >= R30_HIT):
        return 2, {'n10': n10, 'r30': r30}
    if n10 >= N10_WARN or (r30 is not None and r30 >= R30_WARN):
        return 1, {'n10': n10, 'r30': r30}
    return 0, {'n10': n10, 'r30': r30}


def coef_of(reg):
    """仓位系数：0→1.0 / 1→0.7 / 2→0.5（REG=2 同时禁止新开）。"""
    return {0: 1.0, 1: 0.7, 2: 0.5}.get(int(reg), 1.0)


def label_of(reg, info=None):
    if reg == 2:
        return 'REG2·触及异动(禁新开)'
    if reg == 1:
        return 'REG1·预警(只减不加)'
    return ''


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='REG 监管距离')
    ap.add_argument('--code', required=True)
    a = ap.parse_args()
    from kline import kline_store as K
    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    snaps = (store.get(a.code) or {}).get('snaps') or []
    reg, info = reg_of(snaps, a.code)
    print(a.code, 'REG=%d' % reg, info, coef_of(reg), label_of(reg))
