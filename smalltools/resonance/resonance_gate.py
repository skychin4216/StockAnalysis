# -*- coding: utf-8 -*-
"""个股「买点共振状态」闸（2026-11-17 用户需求，双端统一单一事实源）。

用户口径（2026-12-26 三次修正 — 时间差模型）：
  · 不是要求「整个交易日买点=0 / 卖点=0」，而是**出现买共振 / 卖共振的那个时刻**，
    在自定义时间差 Δ（TIME_DELTA_MIN，默认 10 分钟 ≈ 2 根 5min K）内没有反向信号；
  · 过了 Δ 之后，同一交易日可以同时存在买点和卖点，只是时刻不同 ——
    Δ 外的反向信号属于另一段日内节奏，不否决先前共振，作为独立的退出/反T信号；
  · 分钟级实现见 `resonance_time_gate.py`（QMT 60s DAT 重采样 + 同 7 信号判据）；
    日线无时间戳时 `signal_day_ok / state_of_snaps` 保守保留当日反向=0 作为兜底。
  · 次日失效：信号日次日若出现卖点信号 **且价格下跌**（次日收盘 < 信号日收盘）→ 前一日买点失效；
  · 保鲜期：买共振距今 <= FRESH(默认 10) 个交易日（最优时效由回测定）。

判据实现：`_resonance_signals._signal_points`（7 信号 MACD/WR/RSI/OBV/SKDJ/BIAS/BOLL，
与 Kotlin TechSignalEngine 逐条同判据）+ **不压缩**扩散计数（末根档位与 APK
TechChartKit.resonanceStrengthRaw 对齐；压缩版会把末根并进前簇 → 档位读 0）。

调用方：
  · PC 选股 DAG：usecase_pipeline 节点 `resonance_gate`（mode=off/report/boost/filter）
  · PC 脚本/回测：state_of_snaps / state_from_store
  · APK：strategy/gate/ResonanceGate.kt 镜像（阈值/判据必须同步改）
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

TOL = 2          # 共振聚类窗口（与 APK 一致）
MIN_STRONG = 3   # 买共振最低档（>=3 才算有效买共振；回测可校准）
FRESH = 10       # 买共振保鲜期（交易日）
LOOKBACK = 120   # 与 APK 端窗口一致（否则 EMA/SMA 起点不同导致档位对不上）
TIME_DELTA_MIN = int(os.environ.get("RES_TIME_DELTA_MIN") or "10")  # 共振时刻 ±Δ 分钟内无反向信号


def signal_day_ok(buy_n, sell_n, min_strong=MIN_STRONG):
    """2026-12-26 信号日口径（细化）：卖=0 且 买>=min。

    同日一旦出现卖点即视为「买点之后当天又出卖点」→ 买点失效（日线无先后时刻，保守判失效）。
    """
    return int(sell_n or 0) == 0 and int(buy_n or 0) >= int(min_strong)


def signal_ok_timed(same_events, opp_events, t_min, delta=TIME_DELTA_MIN, min_strong=MIN_STRONG):
    """分钟级时间差口径（有信号时刻时优先使用，覆盖 signal_day_ok）：
    t_min±delta 分钟内同向不同信号>=min_strong 且反向信号=0 → 有效；
    同日超过 delta 的反向信号不否决本簇。
    @param same_events/opp_events: [(minute, sig_name), ...]
    """
    same = {n for t, n in (same_events or []) if abs(t - t_min) <= delta}
    opp = {n for t, n in (opp_events or []) if abs(t - t_min) <= delta}
    return len(same) >= int(min_strong) and len(opp) == 0


def next_day_invalid(snaps, d, sell_at_next, min_strong=MIN_STRONG):
    """次日失效：d+1 存在卖点信号数>0 且 次日收盘 < 信号日收盘 → 前一日买点失效。"""
    try:
        if d < 0 or d + 1 >= len(snaps):
            return False
        c0 = float(snaps[d].get("close") or 0)
        c1 = float(snaps[d + 1].get("close") or 0)
        return (int(sell_at_next or 0) > 0 and c0 > 0 and c1 > 0 and c1 < c0)
    except (TypeError, ValueError):
        return False


def _res_maps(snaps, tol=TOL, min_cnt=2):
    from resonance.resonance_signals import _signal_points  # noqa: PLC0415 延迟导入避免循环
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
        return {d: len(s) for d, s in cnt.items() if len(s) >= min_cnt}

    return one(True), one(False)


def res_maps(snaps, tol=TOL):
    """全窗口逐日共振强度（不压缩）。

    @return (buy_m, sell_m)：{idx: 参与共振的不同信号数(>=2 才收录)}
    """
    return _res_maps(snaps, tol, 2)


def state_of_snaps(snaps, min_strong=MIN_STRONG, fresh=FRESH, tol=TOL, lookback=LOOKBACK):
    """个股买共振状态（只用当日及之前 K 线，无未来函数）。数据不足返回 None。

    @return dict(buy_strength, sell_strength, active_buy, freshness,
                 last_buy_idx, days_to_sell, n, signal_buy, signal_sell)
      - buy_strength：末根(含)往前 tol 日内最大买共振原始信号数；
      - sell_strength：末根(含)往前 tol 日内最大卖共振原始信号数；
      - active_buy：窗口内存在 t0 满足信号日当天口径（当天卖=0且买>=min_strong），
                    且次日未出现「有卖点且下跌」的失效；
      - freshness：最近一次有效买共振距末根几个交易日（0=当日）；
      - signal_buy / signal_sell：生效信号日 t0 的买/卖原始信号数（无 active 时为 0）。
    """
    if not snaps or len(snaps) < 40:
        return None
    if lookback and len(snaps) > lookback:
        snaps = snaps[-lookback:]
    n = len(snaps)
    try:
        buy_m, sell_m = _res_maps(snaps, tol, 1)     # 展示/保鲜用（±tol 扩散强度）
        day_buy, day_sell = _res_maps(snaps, 0, 1)   # 信号日当天判定用（同日原始计数）
    except Exception:  # noqa: BLE001
        return None
    hi = n - 1
    start = max(0, hi - tol)
    last_buy = max([buy_m[i] for i in range(start, hi + 1) if i in buy_m] or [0])
    last_sell = max([sell_m[i] for i in range(start, hi + 1) if i in sell_m] or [0])

    # active_buy：最近的有效买共振 t0（往前找 fresh 日）
    #   ① 信号日当天：卖=0 且 买>=min_strong（同日有卖点→买点失效）
    #   ② 次日若出现卖点且价格下跌（次日收盘<信号日收盘）→ 前一日买点失效
    active = False
    freshness = None
    sig_buy = 0
    sig_sell = 0
    for t0 in range(hi, max(0, hi - fresh) - 1, -1):
        b0 = day_buy.get(t0, 0)
        s0 = day_sell.get(t0, 0)
        if not signal_day_ok(b0, s0, min_strong):
            continue
        if next_day_invalid(snaps, t0, day_sell.get(t0 + 1, 0), min_strong):
            continue
        active = True
        freshness = hi - t0
        sig_buy, sig_sell = b0, s0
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
        "signal_buy": sig_buy,
        "signal_sell": sig_sell,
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

    ROOT = ROOT
    sys.path.insert(0, ROOT)
    sys.path.insert(0, os.path.join(ROOT, "smalltools"))
    from kline.kline_store import load_store  # noqa: PLC0415

    store = load_store()
    codes = sys.argv[1:] or ["sh600141", "sh600188", "sz300502", "sh601001", "sz000998"]
    for c in codes:
        d = store.get(c) or {}
        st = state_from_store(store, c)
        print("%-10s %-8s %s" % (c, d.get("name") or "", text_of(st)))
