# -*- coding: utf-8 -*-
"""选股成败统一判定（用户 2026-10-12 指令）。

规则：无论 短线 / 中线 / 长线 / ETF 选股，若入选后 5 个交易日内，
任一日最高价未触及「买入价 × (1 + 手续费)」，则判定为「选股失败」。
手续费默认 0.1%（即最高价需比买入价高 0.1% 以上才不亏本）。

这是「选股成败」的唯一判定源，smalltools / exe（同一份代码）/ APK(Kotlin PickEval) 共用同一口径：
  - Python：from _pick_eval import pick_failure, reached_breakeven, PICK_FEE_RATE
  - Kotlin：com.chin.stockanalysis.strategy.backtest.PickEval
"""

# ── 规则速记（2026-10-13 用户口述，原描述不变）──
# 最多持有 5 个交易日；入选后 5 日内任一日最高价若从未达到「买入价 × (1 + 手续费)」
# 即判定为「选股失败」。代码口径见 PICK_FEE_RATE（当前 0.1% → 1.001×，见下方常量）。
# 用户口述为「买入价 1.01 倍」(≈1%)；如需把阈值从 0.1% 收紧到 1%，
# 仅改 PICK_FEE_RATE = 0.01 一行即可（研究脚本与 apk/exe 共用同一常量，自动生效）。
# 本段为新增描述，未改动上方原描述与任何判定逻辑。
import bisect

PICK_FEE_RATE = 0.001  # 0.1%


def max_high_window(snaps, idx, n=5):
    """snaps 升序；返回 snaps[idx+1 .. idx+n] 的 high 列表（缺失记 0）。不足返回 []。"""
    if idx < 0 or idx + n >= len(snaps):
        return []
    return [float(s.get("high") or 0.0) for s in snaps[idx + 1: idx + n + 1]]


def reached_breakeven(snaps, idx, entry=None, n=5, fee=PICK_FEE_RATE):
    """5 日内最高价是否 >= entry*(1+fee)。entry 缺省取 snaps[idx].close。数据不足返回 None。"""
    if entry is None:
        entry = float(snaps[idx].get("close") or 0.0)
    if not entry:
        return None
    hs = max_high_window(snaps, idx, n)
    if not hs:
        return None
    return max(hs) >= entry * (1 + fee)


def pick_failure(cache, code, asof, entry=None, n=5, fee=PICK_FEE_RATE):
    """cache 形态 {code: {"snaps": [...]}}。True=失败 / False=未失败 / None=数据不足。"""
    snaps = (cache.get(code) or {}).get("snaps") or []
    dates = [s.get("date") for s in snaps]
    i = bisect.bisect_right(dates, asof) - 1
    if i < 0:
        return None
    r = reached_breakeven(snaps, i, entry, n, fee)
    return (not r) if r is not None else None
