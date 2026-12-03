# -*- coding: utf-8 -*-
"""大盘闸（2026-11-16 用户口径，**双端统一单一事实源**）。

口径：
  1. 基准选择：688→科创50(sh000688)、300/301→创业板(sz399006)、
     其余（传统/高息/能源）→上证(sh000001)；本机缺该指数日线 → 回落上证。
  2. 放行条件：**基准买点共振 ≥ min_strong(默认2) 档** 或 **基准收盘站上 MA20**；
     两者都不满足 → 该只票不建仓。
  3. 共振口径与 APK TechChartKit / `_resonance_signals._signal_points` 完全一致
     （7 信号 MACD/WR/RSI/OBV/SKDJ/BIAS/BOLL，raw 同日计数不压缩，>=2 个不同信号算共振），
     且**只用当日及之前**的 K 线（无未来函数）。
     注：旧 `_resonance._compress`（±2日聚类压缩）已废弃，勿再引用。

调用方：
  · PC 选股 DAG：`usecase_pipeline.generate_orders`（benchGate=on/report/off）
  · PC 脚本：`gate_from_store(load_store(), code, name)` / `gate_from_cache(ctx.cache, ...)`
  · APK：`strategy/gate/BenchGate.kt` 同构镜像（阈值/回落逻辑必须同步改）

理由（用户 2026-11-16）：「个股共振买入亏本，多半是没看大盘」——
股价下跌时做 T 的价差补不回持仓亏损，所以大盘不走强就不建仓。
"""
from __future__ import print_function

import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

BENCH_OF_CODE = {"sh000001": "上证", "sz399006": "创业板", "sh000688": "科创50"}

# 名称/板块里出现这些词 → 视为科技成长，基准改用创业板
BENCH_TECH_KEYS = ("科技", "半导体", "芯片", "软件", "通信", "电子", "计算机",
                   "新能源", "光伏", "锂", "军工", "算力", "人工智能", "机器人", "消费电子")

DEFAULT_MIN_STRONG = 2
TOL = 2


def bench_of(code, name="", sector=""):
    """按代码选基准指数（与 APK `PositionAdvice.boardIndex` 完全一致，只看代码）。

    用户 2026-11-16 口径：688→科创50、300/301→创业板、其余→上证。
    名称/板块关键词兜底默认关闭（两端不一致会导致同一只票两端判不同基准）。
    """
    c = str(code or "")
    if c.startswith(("sh688", "sz688", "sh689", "sz689")):
        return "sh000688"
    if c.startswith(("sz300", "sz301")):
        return "sz399006"
    if os.environ.get("BENCH_TECH_BY_NAME") == "1":
        s = str(name or "") + str(sector or "")
        if any(k in s for k in BENCH_TECH_KEYS):
            return "sz399006"
    return "sh000001"


def _signal_points(snaps):
    from resonance.resonance_signals import _signal_points as f  # noqa: PLC0415  延迟导入避免循环
    return f(snaps)


LOOKBACK = 120   # 与 APK `dao.getByCode(idxCode, 120)` 同窗口


def state_of_snaps(snaps, min_strong=DEFAULT_MIN_STRONG, tol=TOL, lookback=LOOKBACK):
    """基准指数状态 → dict(strength, above, close, ma20, n)；数据不足返回 None。

    strength = 最后一天（含）往前 tol 日内出现过的**不同信号个数**（>=2 才算共振档）。
    ⚠ 只取最近 lookback(默认120) 根 —— 与 APK 端窗口一致，否则 EMA/SMA 起点不同会让
    两端「同一天算出的共振档」对不上（实测全历史 vs 120 根可差 2~3 档）。
    """
    if not snaps or len(snaps) < 40:
        return None
    if lookback and len(snaps) > lookback:
        snaps = snaps[-lookback:]
    n = len(snaps)
    try:
        closes = [float(s.get("close") or 0) for s in snaps]
    except Exception:  # noqa: BLE001
        return None
    if closes[-1] <= 0:
        return None
    try:
        sig = _signal_points(snaps)
    except Exception:  # noqa: BLE001
        return None
    start = max(0, n - 1 - tol)
    names = set()
    for nm, (bb, _ss) in sig.items():
        for idx in bb:
            if idx >= start:
                names.add(nm)
                break
    ma20 = sum(closes[-20:]) / 20.0
    return {"strength": len(names), "above": closes[-1] >= ma20,
            "close": closes[-1], "ma20": ma20, "n": n}


def decide(strength, above, min_strong=DEFAULT_MIN_STRONG):
    """放行判定：共振 >= 门槛 或 站上 MA20。"""
    return bool(int(strength or 0) >= int(min_strong) or above)


def text_of(code, bench, st, min_strong=DEFAULT_MIN_STRONG):
    bname = BENCH_OF_CODE.get(bench, bench)
    if not st:
        return "%s 无本地日线" % bname
    ok = decide(st["strength"], st["above"], min_strong)
    return "%s %.2f · 买点共振%d档 · %sMA20(%.2f) → %s" % (
        bname, st["close"], st["strength"], "站上" if st["above"] else "跌破",
        st["ma20"], "可建仓" if ok else "建议不建仓")


def gate_from_cache(cache, code, name="", sector="", min_strong=DEFAULT_MIN_STRONG,
                    state_cache=None):
    """从 DAG 的 cache（code → {snaps,name}）取基准状态并判定。

    @param state_cache 可选 dict，跨候选复用（同一轮的 3 个基准只算一次）。
    @return (allow, text, bench, st)
    """
    cache = cache or {}
    bench = bench_of(code, name, sector)
    sc = state_cache if state_cache is not None else {}
    st = sc.get(bench, "unset")
    if st == "unset":
        snaps = (cache.get(bench) or {}).get("snaps") or []
        if not snaps:
            # 本机缺该指数日线 → 回落上证（用户口径）
            alt = "sh000001"
            if alt != bench:
                snaps = (cache.get(alt) or {}).get("snaps") or []
                if snaps:
                    bench = alt
        st = state_of_snaps(snaps, min_strong) if snaps else None
        sc[bench] = st
    allow = True if st is None else decide(st["strength"], st["above"], min_strong)
    return allow, text_of(code, bench, st, min_strong), bench, st


def gate_from_store(store, code, name="", sector="", min_strong=DEFAULT_MIN_STRONG,
                    state_cache=None):
    """从 kline_store（code → {snaps}）取基准状态并判定，供脚本/回测使用。"""
    return gate_from_cache(store, code, name, sector, min_strong, state_cache)


if __name__ == "__main__":
    import io
    import json
    import os
    import sys

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT)
    sys.path.insert(0, os.path.join(ROOT, "smalltools"))
    from kline.kline_store import load_store  # noqa: PLC0415

    store = load_store()
    sc = {}
    codes = sys.argv[1:] or ["sh600887", "sh600141", "sz300750", "sh688981", "sh601088"]
    for c in codes:
        d = store.get(c) or {}
        allow, txt, bench, st = gate_from_store(store, c, d.get("name") or "", state_cache=sc)
        print("%-10s %-6s %s %s" % (c, d.get("name") or "", "✅" if allow else "⛔", txt))
    # 三个基准当前状态
    for b in ("sh000001", "sz399006", "sh000688"):
        d = store.get(b) or {}
        st = state_of_snaps(d.get("snaps") or [])
        print("[基准] %-9s %s" % (b, json.dumps(st, ensure_ascii=False)))
