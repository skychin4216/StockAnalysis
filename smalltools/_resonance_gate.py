# -*- coding: utf-8 -*-
"""个股「买点共振状态」闸（2026-11-17 用户需求，双端统一单一事实源）。

用户口径：短线选股只在「有买点共振信号、且买点共振出现之后还没有出现卖点共振」
的票里找。三要素：
  1. 买点共振：>=2 个不同信号在 ±TOL(2) 日内同向给出买点（与 APK 信号共振卡同口径）；
  2. 未被卖点共振抵消：买共振日 t0 之后 (t0, now] 未出现卖点共振；
  3. 保鲜期：买共振距今 <= FRESH(默认 10) 个交易日（最优时效由回测定）。

判据实现：`_watch_resonance_buy._signal_points`（7 信号 MACD/WR/RSI/OBV/SKDJ/BIAS/BOLL，
与 Kotlin TechSignalEngine 逐条同判据）+ **不压缩**扩散计数（末根档位与 APK
TechChartKit.resonanceStrengthRaw 对齐；压缩版会把末根并进前簇 → 档位读 0）。

调用方：
  · PC 选股 DAG：usecase_pipeline 节点 `resonance_gate`（mode=off/report/boost/filter）
  · PC 脚本/回测：state_of_snaps / state_from_store
  · APK：strategy/gate/ResonanceGate.kt 镜像（阈值/判据必须同步改）
"""
from __future__ import print_function

TOL = 2          # 共振聚类窗口（与 APK 一致）
MIN_STRONG = 3   # 买共振最低档（>=3 才算有效买共振；回测可校准）
FRESH = 10       # 买共振保鲜期（交易日）
LOOKBACK = 120   # 与 APK 端窗口一致（否则 EMA/SMA 起点不同导致档位对不上）


def res_maps(snaps, tol=TOL):
    """全窗口逐日共振强度（不压缩）。

    @return (buy_m, sell_m)：{idx: 参与共振的不同信号数(>=2 才收录)}
    """
    from _watch_resonance_buy import _signal_points  # noqa: PLC0415 延迟导入避免循环
    n = len(snaps)
    sig = _signal_points(snaps)

    def one(is_buy):
        cnt = {}
        for name, (bb, ss) in sig.items():
            for idx in (bb if is_buy else ss):
                if idx is None:
                    continue
                for dd in range(max(0, idx - tol), min(n - 1, idx + tol) + 1):
                    cnt.setdefault(dd, set()).add(name)
        return {d: len(s) for d, s in cnt.items() if len(s) >= 2}

    return one(True), one(False)


def state_of_snaps(snaps, min_strong=MIN_STRONG, fresh=FRESH, tol=TOL, lookback=LOOKBACK):
    """个股买共振状态（只用当日及之前 K 线，无未来函数）。数据不足返回 None。

    @return dict(buy_strength, sell_strength, active_buy, freshness,
                 last_buy_idx, days_to_sell, n)
      - buy_strength：末根(含)往前 tol 日内最大买共振档；
      - sell_strength：末根档（卖点共振）；
      - active_buy：窗口内存在 t0 使 buy_m[t0]>=min_strong 且 (t0, 末根] 无卖点共振；
      - freshness：最近一次有效买共振距末根几个交易日（0=当日）。
    """
    if not snaps or len(snaps) < 40:
        return None
    if lookback and len(snaps) > lookback:
        snaps = snaps[-lookback:]
    n = len(snaps)
    try:
        buy_m, sell_m = res_maps(snaps, tol)
    except Exception:  # noqa: BLE001
        return None
    hi = n - 1
    start = max(0, hi - tol)
    last_buy = max([buy_m[i] for i in range(start, hi + 1) if i in buy_m] or [0])
    last_sell = max([sell_m[i] for i in range(start, hi + 1) if i in sell_m] or [0])

    # active_buy：最近的满足条件的买共振 t0（往前找 fresh 日）
    active = False
    freshness = None
    for t0 in range(hi, max(0, hi - fresh) - 1, -1):
        if buy_m.get(t0, 0) < min_strong:
            continue
        # (t0, hi] 内不得出现卖点共振
        if any(sell_m.get(t, 0) >= min_strong for t in range(t0 + 1, hi + 1)):
            continue
        active = True
        freshness = hi - t0
        break

    days_to_sell = None
    for t in range(hi, -1, -1):
        if sell_m.get(t, 0) >= min_strong:
            days_to_sell = hi - t
            break

    return {
        "buy_strength": last_buy,
        "sell_strength": last_sell,
        "active_buy": active,
        "freshness": freshness,
        "days_to_sell": days_to_sell,
        "n": n,
    }


def state_from_store(store, code, **kw):
    """从 kline_store / DAG cache（code → {snaps}）取个股状态。"""
    snaps = (store.get(code) or {}).get("snaps") or []
    return state_of_snaps(snaps, **kw)


def text_of(st):
    if not st:
        return "无日线"
    tag = "🟢活跃买共振" if st["active_buy"] else "⚪无买共振"
    return "%s 强%d 距今%s日 卖共振%s" % (
        tag, st["buy_strength"],
        st["freshness"] if st["freshness"] is not None else "-",
        st["days_to_sell"] if st["days_to_sell"] is not None else "-")


if __name__ == "__main__":
    import os
    import sys

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT)
    sys.path.insert(0, os.path.join(ROOT, "smalltools"))
    from _kline_store import load_store  # noqa: PLC0415

    store = load_store()
    codes = sys.argv[1:] or ["sh600141", "sh600188", "sz300502", "sh601001", "sz000998"]
    for c in codes:
        d = store.get(c) or {}
        st = state_from_store(store, c)
        print("%-10s %-8s %s" % (c, d.get("name") or "", text_of(st)))
