# -*- coding: utf-8 -*-
"""选股成败统一判定（用户 2026-10-12 指令）。

规则：无论 短线 / 中线 / 长线 / ETF 选股，若入选后 5 个交易日内，
任一日最高价未触及「买入价 × (1 + 手续费)」，则判定为「选股失败」。
手续费默认 0.1%（即最高价需比买入价高 0.1% 以上才不亏本）。

这是「选股成败」的唯一判定源，smalltools / exe（同一份代码）/ APK(Kotlin PickEval) 共用同一口径：
  - Python：from _pick_eval import pick_failure, reached_breakeven, PICK_FEE_RATE
  - Kotlin：com.chin.stockanalysis.strategy.backtest.PickEval
"""

# ── 规则速记（2026-10-13 新增，原描述不变）──
# 最多持有 5 个交易日；入选后 5 日内任一日最高价若从未达到「买入价 × (1 + 手续费)」
# 即判定为「选股失败」。代码口径 = PICK_FEE_RATE（0.1% → 1.001×，见下方常量），
# 与上方原描述一致，未改动任何判定逻辑。
import bisect

PICK_FEE_RATE = 0.001  # 0.1%


def max_high_window(snaps, idx, n=5):
    """snaps 升序；返回 snaps[idx+1 .. idx+n] 的 high 列表（缺失记 0）。不足返回 []。

    2026-11-19：high 离群钳制——单根 high 若偏离当根 close>21%（涨跌停极限），
    视为串码/分时价脏点（如平安银行 11-13 high=3634 vs close=12），钳到 close，
    否则「N日最高」会算出 +30000% 假收益。
    """
    if idx < 0 or idx + n >= len(snaps):
        return []
    out = []
    for s in snaps[idx + 1: idx + n + 1]:
        try:
            h = float(s.get("high") or 0.0)
            c = float(s.get("close") or 0.0)
        except (TypeError, ValueError):
            out.append(0.0)
            continue
        if c > 0 and h > c * 1.21:
            h = c                 # 脏 high 钳到当根收盘
        out.append(h)
    return out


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
