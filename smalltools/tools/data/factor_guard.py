# -*- coding: utf-8 -*-
"""技术因子闸门（用户 2026-09-24 ①+②，阈值来自 _factor_gate_backtest 实证，非通用文档拍脑袋）：
  ① 距60日高回撤 dd60 = 收盘 / max(近60日收盘) - 1 ；剔除 dd60 < DD60_FLOOR
     （深度破位毒尾：实证 dd60<-0.50 桶 65458 样本中均值 -38.74%，典型接飞刀/退市风险）
  ② 量比 vratio = 成交量 / 近5日均量 ；剔除 vratio >= VRATIO_CEIL
     （巨量异动派发：实证 vratio>=3.0 桶均值 -3.46%，异动后回落）

两阈值均来自本项目 6.5 万条历史信号「无未来函数 5 日路径」回测，组合后期望收益
+0.71% → +1.11%（相对 +57%），胜率持平。

用法（被 _publish_candidates.build_candidates 调用，score 池中统一剔除）：
  score, stats = apply_factor_guards(score, cache)
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import os
import sys
DD60_FLOOR = -0.50    # 距60高低于 -50% → 深度破位，剔除
VRATIO_CEIL = 3.0     # 量比 >= 3.0 → 巨量异动，剔除
WIN = 60


def dd60_of(snaps, idx):
    """入场(=idx 收盘) 距近 60 日最高收盘回撤。idx<WIN-1 返回 None（数据不足）。"""
    if idx < WIN - 1:
        return None
    hi = max(s["close"] for s in snaps[idx - WIN + 1: idx + 1])
    return snaps[idx]["close"] / hi - 1.0 if hi else 0.0


def vratio_of(snaps, idx):
    """量比 = 当日量 / 近 5 日均量。idx<5 返回 None。"""
    if idx < 5:
        return None
    v_today = snaps[idx]["volume"]
    v_avg = sum(s["volume"] for s in snaps[idx - 5: idx]) / 5.0
    return (v_today / v_avg) if v_avg else 1.0


def apply_factor_guards(score, cache, dd_floor=DD60_FLOOR, vr_ceil=VRATIO_CEIL):
    """对 score_pool 的 {secid: rec} 施加技术因子闸门（基于最新一根 K 线）：
      - dd60 < dd_floor → 剔除（深度破位）
      - vratio >= vr_ceil → 剔除（巨量异动）
    返回 (新score字典, 统计dict)。cache 须含 {secid: {"snaps": [...]}}。"""
    out, stats = {}, dict(dropped_dd60=0, dropped_vratio=0, kept=0)
    for code, rec in score.items():
        snaps = (cache.get(code, {}) or {}).get("snaps") or []
        if len(snaps) < WIN:
            out[code] = rec          # 数据不足不误删
            stats["kept"] += 1
            continue
        idx = len(snaps) - 1
        dd = dd60_of(snaps, idx)
        vr = vratio_of(snaps, idx)
        if dd is not None and dd < dd_floor:
            stats["dropped_dd60"] += 1
            continue
        if vr is not None and vr >= vr_ceil:
            stats["dropped_vratio"] += 1
            continue
        out[code] = rec
        stats["kept"] += 1
    return out, stats
