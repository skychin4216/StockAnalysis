#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选股收益分档「单一事实源」（2026-11-07 用户口径：万1免五）。

用户口径：「以万1免五为基准，卖出价大概是买入价的多少倍才不亏本；
以这个为基准设置 亏损 / 合格(至少保本) / 良好(有一定收益) / 优秀(有可能的收益)」。

## 保本倍数（精确解，免5 = 无最低佣金）
按单笔买入金额 A，卖出价 / 买入价 = x：
  买：佣金 A×0.0001（万1，免5）+ 过户费 A×0.00001
  卖：佣金 xA×0.0001 + 印花税 xA×0.0005 + 过户费 xA×0.00001
  保本 x·A·(1 − 0.00061) = A·(1 + 0.00011)
  ⇒ x = 1.00011 / 0.99939 ≈ **1.0007205**（+0.072%）
取整含微滑点 → **1.001（+0.1%）**，与 `_pick_eval.PICK_FEE_RATE = 0.001` 一致。
注意：佣金「免5」只在**无最低佣金**时成立；若券商有 5 元最低，小额单笔
保本涨幅会显著上升（如 1 万元单有最低 5 元时约 +0.15%）。

## 四档（全部是「扣费前毛涨幅 %」）
| 档 | 区间 | 含义 |
|---|---|---|
| 亏损 | < 0.1% | 达不到 1.001 倍，扣费后必亏 |
| 合格 | 0.1% ~ 1% | 至少保本 + 微利 |
| 良好 | 1% ~ 3% | 有一定收益（约 14~42 倍成本） |
| 优秀 | ≥ 3% | 有可能的可观收益 |

阈值与 `_pick_hit_rate.THRESHOLDS = (0.1, 1.0, 3.0, 5.0)` 前三项对齐；
5% 作为「优秀」内的附加观察点，不单独占一档。

## 之前是否设置过（用户问「我们之前好像设置过吧」）
设置过，但**散在 4 处且标签不统一**：
  · `_pick_eval.py:19`      PICK_FEE_RATE = 0.001   ← 保本判定唯一事实源
  · `_stats_workbench.py:24` QUA_T = 0.1，注释写明「真实交易费≈盈亏平衡 0.07%~0.072%，取整 0.1% 含微滑点」
  · `_param_stats.py:42`    WIN_T=1.0 / QUA_T=0.1
  · `_pick_accuracy_real.py:55` / `_signal_ledger.py:43` 同上重复定义
  · `_bear_rebound_bt.py`  另有「<0.2 失败 / 0.2~1 合格 / 1~2 良 / >2 优秀」（阈值 0.2/1/2）
  · `_ambush_forward_bt.py`「≥3 良好 / ≥5 优秀 / ≥10 出色」
本模块把「成本 → 保本倍数 → 四档」收敛到一处，其余脚本应引用这里的常量。

⚠ 回测引擎另有 `_exchange.py` 的 **0.35%/笔** 成本模型（万2.5+最低5元+滑点0.1%/边），
那是「保守净值仿真」口径，**不是**用户实盘费率，两者不可混用。
"""
from __future__ import annotations

import math
from collections import OrderedDict

# ── 万1免五费率 ──────────────────────────────────────────────────────
COMMISSION_RATE = 0.0001      # 万1（买卖各一次）
COMMISSION_MIN = 0.0          # 免5 → 无最低佣金
STAMP_TAX = 0.0005            # 卖出印花税 0.05%
TRANSFER_FEE = 0.00001        # 过户费 0.001%（双边）
MICRO_SLIPPAGE = 0.00028      # 取整到 0.1% 所隐含的微滑点余量

BREAKEVEN_RATIO_EXACT = (1 + COMMISSION_RATE + TRANSFER_FEE) / (
    1 - COMMISSION_RATE - STAMP_TAX - TRANSFER_FEE)
BREAKEVEN_PCT_EXACT = (BREAKEVEN_RATIO_EXACT - 1) * 100
BREAKEVEN_RATIO = 1.001       # 实盘取整口径（与 _pick_eval.PICK_FEE_RATE 一致）
BREAKEVEN_PCT = 0.1

# ── 四档 ─────────────────────────────────────────────────────────────
QUA_T = 0.1                  # 合格（至少保本）
GOOD_T = 1.0                 # 良好下限
EXCELLENT_T = 3.0            # 优秀下限
OUTSTANDING_T = 5.0          # 附加观察点（不单独占档）

GRADES = (
    ("亏损", -math.inf, QUA_T),
    ("合格", QUA_T, GOOD_T),
    ("良好", GOOD_T, EXCELLENT_T),
    ("优秀", EXCELLENT_T, math.inf),
)
GRADE_NAMES = tuple(g[0] for g in GRADES)


def fee_breakdown():
    """费率明细（便于文档/推送直接引用）。"""
    return OrderedDict([
        ("买入佣金%", COMMISSION_RATE * 100),
        ("卖出佣金%", COMMISSION_RATE * 100),
        ("卖出印花税%", STAMP_TAX * 100),
        ("过户费双边%", TRANSFER_FEE * 2 * 100),
        ("合计保本%", round(BREAKEVEN_PCT_EXACT, 4)),
        ("取整保本%", BREAKEVEN_PCT),
    ])


def breakeven_ratio(amount=None):
    """保本卖出价 / 买入价。amount 给定时按「有/无最低佣金」精确计算。

    免5（COMMISSION_MIN=0）时与金额无关，恒为 BREAKEVEN_RATIO_EXACT。
    """
    if not amount or COMMISSION_MIN <= 0:
        return BREAKEVEN_RATIO_EXACT
    buy_fee = max(COMMISSION_MIN, amount * COMMISSION_RATE) + amount * TRANSFER_FEE
    # x*A*(1-0.0001-0.0005-0.00001) - max(5, x*A*0.0001) = A + buy_fee
    # 小额单通常命中最低佣金，用固定 5 元近似求解
    lo, hi = 1.0, 1.1
    for _ in range(60):
        x = (lo + hi) / 2
        sell = x * amount
        net = sell - max(COMMISSION_MIN, sell * COMMISSION_RATE) \
            - sell * STAMP_TAX - sell * TRANSFER_FEE - (amount + buy_fee)
        if net > 0:
            hi = x
        else:
            lo = x
    return (lo + hi) / 2


def net_return(gross_pct):
    """毛涨幅 % → 扣万1免五成本后的净涨幅 %（不含滑点）。"""
    return gross_pct - BREAKEVEN_PCT_EXACT


def grade(ret):
    """单笔毛涨幅 % → 档位名。None/非数返回 None。"""
    if ret is None or not isinstance(ret, (int, float)) or ret != ret:
        return None
    for name, lo, hi in GRADES:
        if lo <= ret < hi:
            return name
    return GRADES[-1][0]


def grade_dist(vals):
    """涨幅序列 → 四档分布（含保本率与净收益），供统计脚本直接落 JSON。"""
    raw = [v for v in vals if isinstance(v, (int, float)) and v == v
           and -120 <= v <= 120]
    if not raw:
        return {"n": 0}
    counts = OrderedDict((n, 0) for n in GRADE_NAMES)
    for v in raw:
        g = grade(v)
        if g:
            counts[g] += 1
    n = len(raw)
    return {
        "n": n,
        "counts": dict(counts),
        "pct": {k: round(v * 100.0 / n, 1) for k, v in counts.items()},
        "breakeven_or_better%": round(
            sum(1 for v in raw if v >= BREAKEVEN_PCT) * 100.0 / n, 1),
        "positive%": round(sum(1 for v in raw if v > 0) * 100.0 / n, 1),
        "outstanding_ge_5%": round(
            sum(1 for v in raw if v >= OUTSTANDING_T) * 100.0 / n, 1),
        "mean": round(sum(raw) / n, 2),
        "mean_net": round(sum(net_return(v) for v in raw) / n, 2),
    }


if __name__ == "__main__":
    import json
    print(json.dumps({
        "fee": fee_breakdown(),
        "breakeven_ratio_exact": round(BREAKEVEN_RATIO_EXACT, 7),
        "breakeven_ratio_used": BREAKEVEN_RATIO,
        "breakeven_pct_exact": round(BREAKEVEN_PCT_EXACT, 4),
        "grades": [{"name": n, "lo": None if lo == -math.inf else lo,
                    "hi": None if hi == math.inf else hi} for n, lo, hi in GRADES],
        "example": grade_dist([-2, 0, 0.05, 0.2, 0.8, 1.5, 2.9, 3.2, 7.0]),
    }, ensure_ascii=False, indent=2))
