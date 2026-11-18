# -*- coding: utf-8 -*-
"""共振信号算法单一事实源（2026-11-19 从 _watch_resonance_buy.py 拆出）。

用户口径：明天重点关注 7 只票（格力/美的/海尔/伊利/陕煤/晋控/兖矿），
**符合共振建仓就 PC 端买入并发送通知到 APK**。

判据（全部满足才算「符合共振建仓」）：
  1. 买点共振强度 >= MIN_STRONG(默认 3) —— ±2 日聚类压缩（⚠️ 2026-11-18 口径澄清：
     本脚本是独立的"关注池建仓"旧用途，APK 埋伏/详情页与 _resonance_executor 已统一为
     **真实同日不压缩**（TechChartKit.resonanceOf / _signal_points raw）；两者不是同一算法。
     本脚本≠埋伏主链，勿把它的"共振N档"当成埋伏/交易口径。）
  2. pos60 <= 0.55（低位；追高不买）
  3. 现价 <= 当日均价（不追高）
  4. 不在模拟盘持仓里（避免重复买）
  5. 该票今日未建过仓（状态文件去重）
  6. 单日最多 max_items_per_day 只

安全默认：
  - 网关 = PaperGateway 模拟盘（落 data/_paper_account.json），零风险；
    要真单必须同满足「--live + TRADE_LIVE=1」，否者不报单。
  - 推送经 push_channel（微信群 + APK 中继箱）。

用法：
  python smalltools/_watch_resonance_buy.py --check    # 只检测（不下单、不推送）
  python smalltools/_watch_resonance_buy.py --run      # 检测→下单→推送 APK（默认模拟盘）
  python smalltools/_watch_resonance_buy.py --status   # 看今日状态
  python smalltools/_watch_resonance_buy.py --install-task / --remove-task
"""
from __future__ import print_function

import argparse
import datetime as _dt
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_HERE, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

POOL_PATH = os.path.join(_ROOT, "data", "_watch_pool.json")
STATE_PATH = os.path.join(_ROOT, "data", "_watch_pool_state.json")

MIN_STRONG = 3          # 强共振门槛（>=3 个信号同向）
MIN_BENCH_STRONG = 2    # 大盘买点共振门槛（比个股低一档；不满足则要求站上 MA20）
MAX_POS60 = 0.55        # 低位门槛
TOL = 2                 # 共振聚类窗口（与 APK 一致）


# ══════════════════════════ 基础指标（与 TechSignalEngine 同口径） ══════════════════════════

def _ema(v, p):
    out = [None] * len(v)
    k = 2.0 / (p + 1)
    e = None
    for i, x in enumerate(v):
        e = x if e is None else x * k + e * (1 - k)
        if i >= p - 1:
            out[i] = e
    return out


def _sma(v, p):
    out = [None] * len(v)
    s = 0.0
    for i, x in enumerate(v):
        s += x
        if i >= p:
            s -= v[i - p]
        if i >= p - 1:
            out[i] = s / p
    return out


def _wr(h, l, c, p):
    out = [None] * len(c)
    for t in range(p - 1, len(c)):
        hh = max(h[t - p + 1:t + 1])
        ll = min(l[t - p + 1:t + 1])
        out[t] = (hh - c[t]) / (hh - ll) * 100 if hh > ll else 50.0
    return out


def _rsi(c, p):
    out = [None] * len(c)
    if len(c) <= p:
        return out
    ag = al = 0.0
    for i in range(1, p + 1):
        d = c[i] - c[i - 1]
        if d >= 0:
            ag += d
        else:
            al -= d
    ag /= p
    al /= p
    out[p] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(p + 1, len(c)):
        d = c[i] - c[i - 1]
        g = d if d > 0 else 0.0
        lo = -d if d < 0 else 0.0
        ag = (ag * (p - 1) + g) / p
        al = (al * (p - 1) + lo) / p
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def _skdj(h, l, c, n=9):
    k = [None] * len(c)
    d = [None] * len(c)
    pk = pd = 50.0
    for t in range(n - 1, len(c)):
        hh = max(h[t - n + 1:t + 1])
        ll = min(l[t - n + 1:t + 1])
        rsv = (c[t] - ll) / (hh - ll) * 100 if hh > ll else 50.0
        pk = (2 * pk + rsv) / 3
        pd = (2 * pd + pk) / 3
        k[t] = pk
        d[t] = pd
    return k, d


def _signal_points(snaps):
    """返回 {信号名: (买点下标, 卖点下标)}，与 Kotlin TechSignalEngine 同判据。"""
    n = len(snaps)
    c = [s["close"] for s in snaps]
    h = [s["high"] for s in snaps]
    l = [s["low"] for s in snaps]
    v = [s.get("volume") or 0 for s in snaps]
    sig = {}

    dif = [a - b if (a is not None and b is not None) else None for a, b in zip(_ema(c, 6), _ema(c, 13))]
    dea = _ema([x if x is not None else 0.0 for x in dif], 9)
    bar = [((dif[i] - dea[i]) * 2 if (dif[i] is not None and dea[i] is not None) else None) for i in range(n)]
    b, s = [], []
    for t in range(2, n):
        if bar[t] is None or bar[t - 1] is None or bar[t - 2] is None:
            continue
        if bar[t - 1] < 0 and bar[t] > bar[t - 1] and bar[t - 1] <= bar[t - 2]:
            b.append(t)
        if bar[t - 1] > 0 and bar[t] < bar[t - 1] and bar[t - 1] >= bar[t - 2]:
            s.append(t)
    sig["MACD"] = (b, s)

    w1, w2 = _wr(h, l, c, 1), _wr(h, l, c, 2)
    b, s = [], []
    for t in range(1, n):
        if None in (w1[t], w2[t], w1[t - 1], w2[t - 1]):
            continue
        if w1[t - 1] > 65 and w2[t - 1] > 65 and min(w1[t], w2[t]) < 65:
            b.append(t)
        if min(w1[t - 1], w2[t - 1]) < 20 and min(w1[t], w2[t]) > 20:
            s.append(t)
    sig["WR"] = (b, s)

    r = _rsi(c, 6)
    b, s = [], []
    for t in range(1, n):
        if r[t] is None or r[t - 1] is None:
            continue
        if r[t - 1] <= 50 < r[t]:
            b.append(t)
        if r[t - 1] >= 50 > r[t]:
            s.append(t)
    sig["RSI"] = (b, s)

    obv = [0.0] * n
    for t in range(1, n):
        obv[t] = obv[t - 1] + (v[t] if c[t] > c[t - 1] else (-v[t] if c[t] < c[t - 1] else 0))
    mo = _sma(obv, 30)
    b, s = [], []
    for t in range(1, n):
        if mo[t] is None or mo[t - 1] is None:
            continue
        if obv[t - 1] <= mo[t - 1] < obv[t]:
            b.append(t)
        if obv[t - 1] >= mo[t - 1] > obv[t]:
            s.append(t)
    sig["OBV"] = (b, s)

    k, d = _skdj(h, l, c)
    b, s = [], []
    for t in range(1, n):
        if k[t] is None or k[t - 1] is None:
            continue
        if k[t - 1] <= d[t - 1] and k[t] > d[t]:
            b.append(t)
        if k[t - 1] >= d[t - 1] and k[t] < d[t]:
            s.append(t)
    sig["SKDJ"] = (b, s)

    ma6 = _sma(c, 6)
    bias = [((c[i] - ma6[i]) / ma6[i] * 100 if (ma6[i] is not None and ma6[i]) else None) for i in range(n)]
    bma = _sma([x if x is not None else 0.0 for x in bias], 6)
    b, s = [], []
    for t in range(1, n):
        if None in (bias[t], bias[t - 1], bma[t], bma[t - 1]):
            continue
        if bias[t - 1] <= bma[t - 1] < bias[t]:
            b.append(t)
        # 2026-11-18 双端一致性：APK TechSignalEngine BIAS 卖=金叉后自高点回落（bias[t]>bma[t]
        # 且 bias[t-1]>=bias[t-2] 且 bias[t]<bias[t-1]）。此前 PC 完全无卖点，导致卖共振少1信号、
        # PC 建仓而 APK 排除。必须双端同口径。
        if (t >= 2 and None not in (bias[t - 2],) and bias[t] > bma[t]
                and bias[t - 1] >= bias[t - 2] and bias[t] < bias[t - 1]):
            s.append(t)
    sig["BIAS"] = (b, s)

    mid = _sma(c, 20)
    sd = [None] * n
    for i in range(19, n):
        w = c[i - 19:i + 1]
        m = sum(w) / 20.0
        sd[i] = (sum((x - m) ** 2 for x in w) / 20.0) ** 0.5
    up = [(mid[i] + 2 * sd[i]) if sd[i] is not None else None for i in range(n)]
    lo = [(mid[i] - 2 * sd[i]) if sd[i] is not None else None for i in range(n)]
    b, s = [], []
    for t in range(1, n):
        if None in (lo[t], lo[t - 1], up[t], up[t - 1], mid[t], mid[t - 1]):
            continue
        if c[t - 1] < lo[t - 1] and c[t] >= lo[t]:
            b.append(t)
        if c[t - 1] <= mid[t - 1] < c[t]:
            b.append(t)
        if c[t - 1] > up[t - 1] and c[t] <= up[t]:
            s.append(t)
        if c[t - 1] >= mid[t - 1] > c[t]:
            s.append(t)
    sig["BOLL"] = (b, s)
    return sig


def _compress(m):
    """相邻交易日聚成一簇，每簇只留强度最高的一天（与 APK compress 同口径）。"""
    if len(m) <= 1:
        return m
    keys = sorted(m)
    out = {}
    i = 0
    while i < len(keys):
        j = i
        while j + 1 < len(keys) and keys[j + 1] - keys[j] <= 1:
            j += 1
        mid = keys[(i + j) // 2]
        best, bestv = mid, -1
        for t in range(i, j + 1):
            v = m[keys[t]]
            if v > bestv or (v == bestv and abs(keys[t] - mid) < abs(best - mid)):
                bestv, best = v, keys[t]
        out[best] = bestv
        i = j + 1
    return out


def _resonance(snaps, tol=TOL):
    """返回 (买点强度 {idx: n}, 卖点强度 {idx: n})，已压缩。"""
    n = len(snaps)
    sig = _signal_points(snaps)

    def one(is_buy):
        cnt = {}
        for name, (bb, ss) in sig.items():
            for idx in (bb if is_buy else ss):
                for dd in range(max(0, idx - tol), min(n - 1, idx + tol) + 1):
                    cnt.setdefault(dd, set()).add(name)
        return _compress({d: len(s) for d, s in cnt.items() if len(s) >= 2})

    return one(True), one(False)


# ══════════════════════════ 大盘闸（2026-11-16 用户口径） ══════════════════════════
# 「个股共振买入亏本，多半是没看大盘」——传统/高息/能源看上证，
# 科技（半导体/软件/新能源/算力等）看创业板/科创50。大盘不走强就不建仓，
# 因为股价跌的时候做T的价差很难弥补持仓亏损。

BENCH_TECH_KEYS = ("科技", "半导体", "芯片", "软件", "通信", "电子", "计算机",
                   "新能源", "光伏", "锂", "军工", "算力", "人工智能", "机器人", "消费电子")
BENCH_OF_CODE = {"sh000001": "上证", "sz399006": "创业板", "sh000688": "科创50"}


def _bench_code_of(code, name="", note=""):
    """按个股代码/名称/备注选基准指数：688→科创50，300/301→创业板，其余→上证。"""
    s = (name or "") + (note or "")
    if code.startswith("sh688") or code.startswith("sz688"):
        return "sh000688"
    if code.startswith("sz300") or code.startswith("sz301"):
        return "sz399006"
    if any(k in s for k in BENCH_TECH_KEYS):
        return "sz399006"
    return "sh000001"


def _bench_state(store, bench_code):
    """大盘状态 → (买点共振强度, 是否站上MA20, 收盘, MA20)；数据不足返回 None。

    2026-11-16：口径下沉到 `_bench_gate.state_of_snaps`（唯一实现）。
    旧实现用 `_resonance()`（内部 `_compress` 每簇只留一天），最后一根常被并进前一天
    的簇 → 当日档位读成 0，与 APK/大盘闸对不上；新实现按 idx∈[n-1-tol, n-1] 直接数信号。
    """
    d = store.get(bench_code) or {}
    snaps = list(d.get("snaps") or [])
    if len(snaps) < 40:
        return None
    try:
        from _bench_gate import state_of_snaps
        st = state_of_snaps(snaps)
    except Exception:  # noqa: BLE001
        st = None
    if not st:
        return None
    return st["strength"], st["above"], st["close"], st["ma20"]


def _pos60(snaps, w=60):
    tail = snaps[-w:]
    if not tail:
        return 0.0
    hi = max(s["high"] for s in tail)
    lo = min(s["low"] for s in tail)
    if hi <= lo:
        return 0.0
    return (tail[-1]["close"] - lo) / (hi - lo)


# ══════════════════════════ 数据 ══════════════════════════
