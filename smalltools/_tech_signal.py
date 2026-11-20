"""技术指标多信号打分引擎（Python 镜像）

对齐 APK `strategy/techsignal/TechSignalEngine.kt`（maosheng 分支，2026-10-08）。

6 个技术信号各自可开关，每个信号"买入确认"计 20 分，满分 120（6 个全开）：

  1. MACD(6,13,9)：绿柱(负)绝对值见顶后首次收缩=买；红柱见顶后首次缩短=卖
  2. WR1/WR2：两者均 >65 后回落、任一跌破 65=买；均 <20 后回升、均站上 20=卖
  3. RSI6：>50=多，<50=空（买信号取 50 上穿）
  4. OBV + MAOBV(30)：OBV 在均线上方=多；回踩 ±3% = 可加仓
  5. SKDJ(9,3)：K 上穿 D 金叉=买，下穿=卖
  6. BIAS-QL：BIAS(6) 上穿 BIASMA(6)=买；金叉后 BIAS 自前高回落=卖

交叉类信号的"买入确认"允许在最近 RECENT_BARS(=3) 根内确认。

纯计算、无 IO、无未来函数：输入 bars 为旧→新升序，需 >= 35 根。
bars 元素可为 dict（date/open/high/low/close/volume）或 6 元序列。
"""

from __future__ import annotations

import sys

SCORE_PER_SIGNAL = 20
RECENT_BARS = 3
MIN_BARS = 35

SIGS = ("macd", "wr", "rsi", "obv", "skdj", "bias", "trend", "kdj")
SIG_LABELS = {
    "macd": "MACD(6,13,9)",
    "wr": "WR1/WR2",
    "rsi": "RSI6",
    "obv": "OBV/MAOBV",
    "skdj": "SKDJ(9,3)",
    "bias": "BIAS-QL",
    "trend": "经典多头排列",     # 2026-11-20：与 APK Sig.TREND 同口径
    "kdj": "KDJ(9,3,3)",          # 2026-11-20：与 APK Sig.KDJ 同口径（J值拐点）
}

_NAN = float("nan")

# Kotlin: Double.MIN_VALUE = 最小正数；Double.MAX_VALUE = 最大正数
_MIN_POS = sys.float_info.min
_MAX_POS = sys.float_info.max


def _isnan(x) -> bool:
    return x != x


def _get(bar, name, idx):
    """兼容 dict / tuple / list-of-list 的 OHLCV 取值"""
    if isinstance(bar, dict):
        v = bar.get(name)
        if v is None:
            v = bar.get(name.upper())
        return float(v) if v is not None else _NAN
    return float(bar[idx])


def to_bars(rows):
    """把 kline_store 的 bar 列表标准化成 (date, o, h, l, c, v) 元组列表"""
    out = []
    for b in rows:
        if isinstance(b, dict):
            out.append((
                str(b.get("date", "")),
                float(b.get("open", _NAN)),
                float(b.get("high", _NAN)),
                float(b.get("low", _NAN)),
                float(b.get("close", _NAN)),
                float(b.get("volume", 0.0) or 0.0),
            ))
        else:
            out.append((str(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5])))
    return out


# ═══════════════════════ 基础序列（对齐 Kotlin 实现） ═══════════════════════


def ema_series(v, period):
    out = [_NAN] * len(v)
    if not v:
        return out
    k = 2.0 / (period + 1)
    ema = _NAN
    for i, x in enumerate(v):
        if _isnan(x):
            continue
        ema = x if _isnan(ema) else x * k + ema * (1 - k)
        if i >= period - 1:
            out[i] = ema
    return out


def sma_series(v, period):
    out = [_NAN] * len(v)
    total = 0.0
    for i, x in enumerate(v):
        if _isnan(x):
            continue
        total += x
        if i >= period:
            old = v[i - period]
            if not _isnan(old):
                total -= old
        if i >= period - 1:
            ok = all(not _isnan(v[j]) for j in range(i - period + 1, i + 1))
            if ok:
                out[i] = total / period
    return out


def wr_series(high, low, close, period):
    n = len(close)
    out = [_NAN] * n
    for t in range(period - 1, n):
        hh = _MIN_POS
        ll = _MAX_POS
        for j in range(t - period + 1, t + 1):
            if high[j] > hh:
                hh = high[j]
            if low[j] < ll:
                ll = low[j]
        out[t] = (hh - close[t]) / (hh - ll) * 100 if hh > ll else 50.0
    return out


def rsi_series(close, period):
    n = len(close)
    out = [_NAN] * n
    if n <= period:
        return out
    avg_gain = 0.0
    avg_loss = 0.0
    for i in range(1, period + 1):
        diff = close[i] - close[i - 1]
        if diff >= 0:
            avg_gain += diff
        else:
            avg_loss -= diff
    avg_gain /= period
    avg_loss /= period
    out[period] = 100.0 if avg_loss == 0.0 else 100 - 100 / (1 + avg_gain / avg_loss)
    for i in range(period + 1, n):
        diff = close[i] - close[i - 1]
        g = diff if diff > 0 else 0.0
        l = -diff if diff < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
        out[i] = 100.0 if avg_loss == 0.0 else 100 - 100 / (1 + avg_gain / avg_loss)
    return out


def _recent_confirmed(buys, n):
    if not buys:
        return False
    return 0 <= (n - 1 - buys[-1]) <= RECENT_BARS


def _last_valid(seq, default=_NAN):
    for x in reversed(seq):
        if not _isnan(x):
            return x
    return default


# ═══════════════════════ 入口 ═══════════════════════


def evaluate(bars, enabled=None, weights=None):
    """返回 dict：
    {total, hit_count, enabled_count, evals:[{sig,label,enabled,bullish,score,state}], plots:{sig:{...}}}

    bars: to_bars() 后的元组列表（或 dict 列表），旧→新。
    enabled: 启用的信号 key 集合，默认全开。
    weights: {sig_key: 买入分}，2026-11-06 新增，来自 backtest_params.json 的
             tech_signal_weights（与 APK TechSignalEngine 同口径）。
             None/空 = 历史等权 20 分口径，所有旧调用点零影响。
    """
    if enabled is None:
        enabled = set(SIGS)
    else:
        enabled = set(enabled)
    if len(bars) < MIN_BARS:
        return None

    n = len(bars)
    close = [float(b[4]) for b in bars]
    high = [float(b[2]) for b in bars]
    low = [float(b[3]) for b in bars]
    vol = [float(b[5]) for b in bars]

    evals = []
    plots = {}

    # ── 1. MACD(6,13,9) ──
    dif = [(a - b) if not (_isnan(a) or _isnan(b)) else _NAN
           for a, b in zip(ema_series(close, 6), ema_series(close, 13))]
    dea = ema_series(dif, 9)
    macd_bar = [((dif[i] - dea[i]) * 2.0) if not (_isnan(dif[i]) or _isnan(dea[i])) else _NAN
                for i in range(n)]
    buys, sells = [], []
    for t in range(2, n):
        if _isnan(macd_bar[t]) or _isnan(macd_bar[t - 1]) or _isnan(macd_bar[t - 2]):
            continue
        if macd_bar[t - 1] < 0 and macd_bar[t] > macd_bar[t - 1] and macd_bar[t - 1] <= macd_bar[t - 2]:
            buys.append(t)
        if macd_bar[t - 1] > 0 and macd_bar[t] < macd_bar[t - 1] and macd_bar[t - 1] >= macd_bar[t - 2]:
            sells.append(t)
    bull = _recent_confirmed(buys, n)
    last_bar = macd_bar[-1]
    state = "绿柱收缩，买入确认" if bull else ("红柱多头" if (not _isnan(last_bar) and last_bar > 0) else "绿柱空头")
    plots["macd"] = {"lines": {"DIF": dif, "DEA": dea}, "bars": macd_bar, "buys": buys, "sells": sells}
    evals.append(_eval("macd", enabled, bull, state))

    # ── 2. WR1 / WR2 ──
    wr1 = wr_series(high, low, close, 1)
    wr2 = wr_series(high, low, close, 2)
    buys, sells = [], []
    for t in range(1, n):
        if any(_isnan(x) for x in (wr1[t], wr2[t], wr1[t - 1], wr2[t - 1])):
            continue
        if wr1[t - 1] > 65 and wr2[t - 1] > 65 and min(wr1[t], wr2[t]) < 65:
            buys.append(t)
        if min(wr1[t - 1], wr2[t - 1]) < 20 and min(wr1[t], wr2[t]) > 20:
            sells.append(t)
    bull = _recent_confirmed(buys, n)
    c1, c2 = _last_valid(wr1), _last_valid(wr2)
    state = "WR1=%s WR2=%s" % ("%.0f" % c1 if not _isnan(c1) else "-", "%.0f" % c2 if not _isnan(c2) else "-")
    if bull:
        state += " · 高位回落买"
    plots["wr"] = {"lines": {"WR1": wr1, "WR2": wr2}, "refs": [65.0, 20.0], "buys": buys, "sells": sells}
    evals.append(_eval("wr", enabled, bull, state))

    # ── 3. RSI6 ──
    rsi = rsi_series(close, 6)
    buys, sells = [], []
    for t in range(1, n):
        if _isnan(rsi[t]) or _isnan(rsi[t - 1]):
            continue
        if rsi[t - 1] <= 50 and rsi[t] > 50:
            buys.append(t)
        if rsi[t - 1] >= 50 and rsi[t] < 50:
            sells.append(t)
    cur = _last_valid(rsi, 50.0)
    bull = cur > 50
    plots["rsi"] = {"lines": {"RSI6": rsi}, "refs": [50.0, 80.0, 20.0], "buys": buys, "sells": sells}
    evals.append(_eval("rsi", enabled, bull, "RSI6=%.1f %s" % (cur, "多头(>50)" if bull else "空头(<50)")))

    # ── 4. OBV + MAOBV(30) ──
    obv = [0.0] * n
    for t in range(1, n):
        if close[t] > close[t - 1]:
            obv[t] = obv[t - 1] + vol[t]
        elif close[t] < close[t - 1]:
            obv[t] = obv[t - 1] - vol[t]
        else:
            obv[t] = obv[t - 1]
    maobv = sma_series(obv, 30)
    buys, sells = [], []
    for t in range(1, n):
        if _isnan(maobv[t]) or _isnan(maobv[t - 1]):
            continue
        if obv[t - 1] <= maobv[t - 1] and obv[t] > maobv[t]:
            buys.append(t)
        if obv[t - 1] >= maobv[t - 1] and obv[t] < maobv[t]:
            sells.append(t)
    bull = (not _isnan(maobv[-1])) and obv[-1] > maobv[-1]
    add_hint = ""
    if bull and abs(maobv[-1]) > 0 and abs(obv[-1] - maobv[-1]) / abs(maobv[-1]) <= 0.03:
        add_hint = " · 回踩均线可加仓"
    plots["obv"] = {"lines": {"OBV": obv, "MAOBV30": maobv}, "buys": buys, "sells": sells}
    evals.append(_eval("obv", enabled, bull, ("OBV 在均线上方" + add_hint) if bull else "OBV 跌破均线"))

    # ── 5. SKDJ(9,3) ──
    rsv = [_NAN] * n
    for t in range(8, n):
        hh = _MIN_POS
        ll = _MAX_POS
        for j in range(t - 8, t + 1):
            if high[j] > hh:
                hh = high[j]
            if low[j] < ll:
                ll = low[j]
        rsv[t] = (close[t] - ll) / (hh - ll) * 100 if hh > ll else 50.0
    k = [_NAN] * n
    d = [_NAN] * n
    pk = pd = 50.0
    for t in range(n):
        if not _isnan(rsv[t]):
            pk = (2 * pk + rsv[t]) / 3
            pd = (2 * pd + pk) / 3
            k[t] = pk
            d[t] = pd
    buys, sells = [], []
    for t in range(1, n):
        if _isnan(k[t]) or _isnan(k[t - 1]):
            continue
        if k[t - 1] <= d[t - 1] and k[t] > d[t]:
            buys.append(t)
        if k[t - 1] >= d[t - 1] and k[t] < d[t]:
            sells.append(t)
    bull = (not _isnan(k[-1])) and k[-1] > d[-1] and _recent_confirmed(buys, n)
    plots["skdj"] = {"lines": {"K": k, "D": d}, "refs": [80.0, 20.0], "buys": buys, "sells": sells}
    evals.append(_eval("skdj", enabled, bull, "K上穿D 金叉" if bull else "无金叉"))

    # ── 6. BIAS-QL ──
    ma6 = sma_series(close, 6)
    bias = [((close[i] - ma6[i]) / ma6[i] * 100) if (not _isnan(ma6[i]) and ma6[i] != 0.0) else _NAN
            for i in range(n)]
    bias_ma = sma_series(bias, 6)
    buys, sells = [], []
    for t in range(1, n):
        if any(_isnan(x) for x in (bias[t], bias[t - 1], bias_ma[t], bias_ma[t - 1])):
            continue
        if bias[t - 1] <= bias_ma[t - 1] and bias[t] > bias_ma[t]:
            buys.append(t)
        if t >= 2 and not _isnan(bias[t - 2]) and bias[t] > bias_ma[t] \
                and bias[t - 1] >= bias[t - 2] and bias[t] < bias[t - 1]:
            sells.append(t)
    bull = (not _isnan(bias[-1])) and (not _isnan(bias_ma[-1])) and bias[-1] > bias_ma[-1] \
        and _recent_confirmed(buys, n)
    plots["bias"] = {"lines": {"BIAS": bias, "BIASMA": bias_ma}, "refs": [0.0], "buys": buys, "sells": sells}
    evals.append(_eval("bias", enabled, bull, "BIAS 金叉多头" if bull else "无金叉"))

    # ── 7. TREND 经典多头排列（2026-11-20，与 APK Sig.TREND / _resonance_signals 同口径）──
    try:
        from _trend_gate import classic_uptrend as _cu
        tbuys, tsells, prev_up = [], [], False
        for t in range(59, n):
            up = _cu([{"close": c} for c in close[:t + 1]])
            if up and not prev_up:
                tbuys.append(t)
            if prev_up and not up:
                tsells.append(t)
            prev_up = up
        tbull = bool(prev_up) and bool(tbuys or tsells)
        plots["trend"] = {"lines": {}, "refs": [0.0], "buys": tbuys, "sells": tsells}
        evals.append(_eval("trend", enabled, tbull,
                           "经典多头排列(MA5>10>20>60)" if tbull else "非多头排列"))
    except Exception:  # noqa: BLE001
        plots["trend"] = {"lines": {}, "refs": [], "buys": [], "sells": []}
        evals.append(_eval("trend", enabled, False, "趋势数据不足"))

    # ── 8. KDJ(9,3,3)（2026-11-20，与 APK Sig.KDJ 同口径：J上穿0买/下穿100卖）──
    rsv = [_NAN] * n
    for t in range(8, n):
        hh, ll = max(high[t-8:t+1]), min(low[t-8:t+1])
        rsv[t] = ((close[t] - ll) / (hh - ll) * 100) if hh > ll else 50.0
    kk = [_NAN] * n; dd = [_NAN] * n; jj = [_NAN] * n
    pk = pd = 50.0
    for t in range(n):
        if not _isnan(rsv[t]):
            pk = (2 * pk + rsv[t]) / 3
            pd = (2 * pd + pk) / 3
            kk[t], dd[t], jj[t] = pk, pd, 3 * pk - 2 * pd
    kbuys, ksells = [], []
    for t in range(1, n):
        if _isnan(jj[t]) or _isnan(jj[t-1]):
            continue
        if jj[t-1] <= 0 and jj[t] > 0:
            kbuys.append(t)
        if jj[t-1] >= 100 and jj[t] < 100:
            ksells.append(t)
    kbull = (not _isnan(jj[-1])) and jj[-1] > jj[-2] and _recent_confirmed(kbuys, n)
    plots["kdj"] = {"lines": {"K": kk, "D": dd, "J": jj}, "refs": [100.0, 0.0],
                    "buys": kbuys, "sells": ksells}
    evals.append(_eval("kdj", enabled, kbull, "J值上拐(灵敏)" if kbull else "J值未拐头"))

    enabled_evals = [e for e in evals if e["enabled"]]
    # 2026-11-06：weights 来自 backtest_params.json 的 tech_signal_weights，
    # 与 APK TechSignalEngine 同口径；未提供时保持历史等权 20 分（旧调用零影响）。
    if weights:
        total = sum(weights.get(e["sig"], SCORE_PER_SIGNAL)
                    for e in enabled_evals if e["bullish"])
    else:
        total = sum(e["score"] for e in enabled_evals)
    return {
        "total": total,
        "hit_count": sum(1 for e in enabled_evals if e["bullish"]),
        "enabled_count": len(enabled_evals),
        "evals": evals,
        "plots": plots,
    }


def _eval(sig, enabled, bullish, state):
    on = sig in enabled
    return {
        "sig": sig,
        "label": SIG_LABELS[sig],
        "enabled": on,
        "bullish": bool(bullish),
        "score": SCORE_PER_SIGNAL if (bullish and on) else 0,
        "state": state,
    }


def score_of(bars, enabled=None):
    """便捷入口：只返回 (total, hit_count, enabled_count)；bars 为 dict 或元组列表"""
    std = to_bars(bars) if bars and isinstance(bars[0], dict) else bars
    res = evaluate(std, enabled)
    if res is None:
        return None
    return res["total"], res["hit_count"], res["enabled_count"]


if __name__ == "__main__":
    # 自检：造一段趋势数据，确认无异常且分数合法
    import random
    random.seed(7)
    px = 10.0
    rows = []
    for i in range(120):
        px *= 1 + random.uniform(-0.03, 0.035)
        o = px * (1 + random.uniform(-0.01, 0.01))
        h = max(o, px) * 1.012
        l = min(o, px) * 0.988
        rows.append({"date": "d%03d" % i, "open": o, "high": h, "low": l, "close": px,
                     "volume": random.uniform(1e5, 5e5)})
    r = evaluate(to_bars(rows))
    print("total=%d hit=%d/%d" % (r["total"], r["hit_count"], r["enabled_count"]))
    for e in r["evals"]:
        print("  %-14s bull=%-5s score=%2d  %s" % (e["label"], e["bullish"], e["score"], e["state"]))
