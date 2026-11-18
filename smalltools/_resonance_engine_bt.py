# -*- coding: utf-8 -*-
"""共振信号（忠实移植 APK TechSignalEngine）全市场回测（2026-11-15）。

回答用户两问：
 1) 「买点共振」作为 **选股买点** 的前向收益（3/5/10 日 胜率/均值/盈亏比），并与单信号对照；
 2) 「买点共振 → 卖点共振」作为 **做T买卖点** 的往返收益（≤10 日配对）。

口径：完全按 APK `app/.../techsignal/TechSignalEngine.kt` 的 7 信号买卖点（阈值/判据逐条复刻），
共振 = 两个不同信号在 ±TOL 日内同向（与 APK 详情页「信号共振」卡同源）。

用法：
  python smalltools/_resonance_engine_bt.py            # 全样本
  python smalltools/_resonance_engine_bt.py --top 100  # 前 100 只快速预览
输出：data/_stats/resonance_engine_bt.json
"""
import json
import os
import sys
import math

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _kline_store import load_store  # noqa: E402

TOL = 2


# ───────────────────── 基础指标（与 TechSignalEngine.kt 同式） ─────────────────────
def ema(vals, period):
    out = [None] * len(vals)
    if not vals:
        return out
    k = 2.0 / (period + 1)
    e = None
    for i, v in enumerate(vals):
        if v is None:
            continue
        e = v if e is None else v * k + e * (1 - k)
        if i >= period - 1:
            out[i] = e
    return out


def sma(vals, period):
    out = [None] * len(vals)
    s = 0.0
    for i, v in enumerate(vals):
        if v is None:
            continue
        s += v
        if i >= period:
            old = vals[i - period]
            if old is not None:
                s -= old
        if i >= period - 1 and all(vals[j] is not None for j in range(i - period + 1, i + 1)):
            out[i] = s / period
    return out


def rsi_wilder(close, period=6):
    out = [None] * len(close)
    if len(close) <= period:
        return out
    ag = al = 0.0
    for i in range(1, period + 1):
        d = close[i] - close[i - 1]
        if d >= 0:
            ag += d
        else:
            al -= d
    ag /= period
    al /= period
    out[period] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(period + 1, len(close)):
        d = close[i] - close[i - 1]
        g = d if d > 0 else 0.0
        l = -d if d < 0 else 0.0
        ag = (ag * (period - 1) + g) / period
        al = (al * (period - 1) + l) / period
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def wr_series(high, low, close, period):
    out = [None] * len(close)
    for t in range(period - 1, len(close)):
        hh = max(high[t - period + 1:t + 1])
        ll = min(low[t - period + 1:t + 1])
        out[t] = (hh - close[t]) / (hh - ll) * 100 if hh > ll else 50.0
    return out


def skdj(high, low, close, n=9):
    N = len(close)
    rsv = [None] * N
    for t in range(n - 1, N):
        hh = max(high[t - n + 1:t + 1])
        ll = min(low[t - n + 1:t + 1])
        rsv[t] = (close[t] - ll) / (hh - ll) * 100 if hh > ll else 50.0
    K = [None] * N
    D = [None] * N
    pk = pd = 50.0
    for t in range(N):
        if rsv[t] is None:
            continue
        pk = (2 * pk + rsv[t]) / 3
        pd = (2 * pd + pk) / 3
        K[t] = pk
        D[t] = pd
    return K, D


def macd_hist(close, fast=6, slow=13, sig=9):
    ef = ema(close, fast)
    es = ema(close, slow)
    dif = [None if (ef[i] is None or es[i] is None) else ef[i] - es[i] for i in range(len(close))]
    dea = ema(dif, sig)
    hist = [None if (dif[i] is None or dea[i] is None) else (dif[i] - dea[i]) * 2.0 for i in range(len(close))]
    return dif, dea, hist


def boll(close, n=20, dev=2.0):
    N = len(close)
    mid = [None] * N
    up = [None] * N
    lo = [None] * N
    for t in range(n - 1, N):
        w = close[t - n + 1:t + 1]
        m = sum(w) / n
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / n)
        mid[t] = m
        up[t] = m + dev * sd
        lo[t] = m - dev * sd
    return mid, up, lo


def signal_points(high, low, close, vol):
    """逐条复刻 TechSignalEngine 的 7 信号买卖点。返回 (buys, sells) dict[str, list[int]]。"""
    N = len(close)
    # 1. MACD(6,13,9) 柱收缩/见顶缩短
    _, _, hist = macd_hist(close, 6, 13, 9)
    m_b, m_s = [], []
    for t in range(2, N):
        if hist[t] is None or hist[t - 1] is None or hist[t - 2] is None:
            continue
        if hist[t - 1] < 0 and hist[t] > hist[t - 1] and hist[t - 1] <= hist[t - 2]:
            m_b.append(t)
        if hist[t - 1] > 0 and hist[t] < hist[t - 1] and hist[t - 1] >= hist[t - 2]:
            m_s.append(t)
    # 2. WR1/WR2 65/20
    wr1 = wr_series(high, low, close, 1)
    wr2 = wr_series(high, low, close, 2)
    w_b, w_s = [], []
    for t in range(1, N):
        a1, b1, a2, b2 = wr1[t], wr2[t], wr1[t - 1], wr2[t - 1]
        if None in (a1, b1, a2, b2):
            continue
        if b1 > 65 and b2 > 65 and min(a1, a2) < 65:
            w_b.append(t)
        if min(b1, b2) < 20 and min(a1, a2) > 20:
            w_s.append(t)
    # 3. RSI6 50 上下穿
    rsi = rsi_wilder(close, 6)
    r_b, r_s = [], []
    for t in range(1, N):
        if rsi[t] is None or rsi[t - 1] is None:
            continue
        if rsi[t - 1] <= 50 and rsi[t] > 50:
            r_b.append(t)
        if rsi[t - 1] >= 50 and rsi[t] < 50:
            r_s.append(t)
    # 4. OBV/MAOBV30
    obv = [0.0] * N
    for t in range(1, N):
        if close[t] > close[t - 1]:
            obv[t] = obv[t - 1] + vol[t]
        elif close[t] < close[t - 1]:
            obv[t] = obv[t - 1] - vol[t]
        else:
            obv[t] = obv[t - 1]
    maobv = sma(obv, 30)
    o_b, o_s = [], []
    for t in range(1, N):
        if maobv[t] is None or maobv[t - 1] is None:
            continue
        if obv[t - 1] <= maobv[t - 1] and obv[t] > maobv[t]:
            o_b.append(t)
        if obv[t - 1] >= maobv[t - 1] and obv[t] < maobv[t]:
            o_s.append(t)
    # 5. SKDJ(9,3) K/D 金叉死叉
    K, D = skdj(high, low, close, 9)
    k_b, k_s = [], []
    for t in range(1, N):
        if K[t] is None or K[t - 1] is None or D[t] is None or D[t - 1] is None:
            continue
        if K[t - 1] <= D[t - 1] and K[t] > D[t]:
            k_b.append(t)
        if K[t - 1] >= D[t - 1] and K[t] < D[t]:
            k_s.append(t)
    # 6. BIAS-QL：BIAS(6) 与 BIASMA(6)
    ma6 = sma(close, 6)
    bias = [None] * N
    for i in range(N):
        if ma6[i] is not None and ma6[i] != 0:
            bias[i] = (close[i] - ma6[i]) / ma6[i] * 100
    biasma = sma(bias, 6)
    b_b, b_s = [], []
    for t in range(1, N):
        if bias[t] is None or bias[t - 1] is None or biasma[t] is None or biasma[t - 1] is None:
            continue
        if bias[t - 1] <= biasma[t - 1] and bias[t] > biasma[t]:
            b_b.append(t)
        if t >= 2 and bias[t - 2] is not None and bias[t] > biasma[t] and bias[t - 1] >= bias[t - 2] and bias[t] < bias[t - 1]:
            b_s.append(t)
    # 7. BOLL(20,2)
    mid, up, lo = boll(close, 20, 2.0)
    boll_b, boll_s = [], []
    for t in range(1, N):
        if None in (lo[t], lo[t - 1], up[t], up[t - 1], mid[t], mid[t - 1]):
            continue
        if close[t - 1] < lo[t - 1] and close[t] >= lo[t]:
            boll_b.append(t)
        if close[t - 1] <= mid[t - 1] and close[t] > mid[t]:
            boll_b.append(t)
        if close[t - 1] > up[t - 1] and close[t] <= up[t]:
            boll_s.append(t)
        if close[t - 1] >= mid[t - 1] and close[t] < mid[t]:
            boll_s.append(t)
    buys = {"MACD": m_b, "WR": w_b, "RSI": r_b, "OBV": o_b, "SKDJ": k_b, "BIAS": b_b, "BOLL": boll_b}
    sells = {"MACD": m_s, "WR": w_s, "RSI": r_s, "OBV": o_s, "SKDJ": k_s, "BIAS": b_s, "BOLL": boll_s}
    return buys, sells


def resonance(point_map, n, tol=TOL):
    """两个不同信号 ±tol 日内同向 → 共振日集合（取较大日），去重升序。"""
    m = {k: v for k, v in point_map.items() if v}
    ks = list(m.keys())
    res = set()
    for i in range(len(ks)):
        for j in range(i + 1, len(ks)):
            for x in m[ks[i]]:
                y = min(m[ks[j]], key=lambda v: abs(v - x))
                if abs(y - x) <= tol:
                    res.add(max(x, y))
    return sorted(res)


def stat_of(rets):
    if not rets:
        return None
    wins = sum(1 for r in rets if r > 0)
    pos = [r for r in rets if r > 0]
    neg = [r for r in rets if r <= 0]
    aw = sum(pos) / len(pos) if pos else 0.0
    al = sum(neg) / len(neg) if neg else 0.0
    pf = round(aw / abs(al), 2) if al < 0 else None
    return {
        "n": len(rets),
        "win": round(100.0 * wins / len(rets), 1),
        "mean": round(sum(rets) / len(rets) * 100, 2),
        "avgWin": round(aw * 100, 2),
        "avgLoss": round(al * 100, 2),
        "pf": pf,
    }


def pool_fwd(ev_list, nd):
    rets = []
    for close, idxs in ev_list:
        for idx in idxs:
            j = idx + nd
            if j >= len(close):
                continue
            rets.append((close[j] - close[idx]) / close[idx])
    return rets


def main():
    top = None
    if "--top" in sys.argv:
        top = int(sys.argv[sys.argv.index("--top") + 1])
    store = load_store()
    codes = list(store.keys())
    if top:
        codes = codes[:top]
    buy_ev = []
    sell_ev = []
    single_buy_ev = {k: [] for k in ["MACD", "WR", "RSI", "OBV", "SKDJ", "BIAS", "BOLL"]}
    tt_pairs = []
    used = 0
    for code in codes:
        item = store[code]
        snaps = item.get("snaps") if isinstance(item, dict) else item
        if not snaps or len(snaps) < 60:
            continue
        try:
            high = [float(s["high"]) for s in snaps]
            low = [float(s["low"]) for s in snaps]
            close = [float(s["close"]) for s in snaps]
            vol = [float(s.get("volume", 0) or 0) for s in snaps]
        except Exception:
            continue
        if any(c <= 0 for c in close):
            continue
        used += 1
        try:
            buys, sells = signal_points(high, low, close, vol)
        except Exception:
            continue
        bev = resonance(buys, len(close))
        sev = resonance(sells, len(close))
        buy_ev.append((close, bev))
        sell_ev.append((close, sev))
        tt_pairs.append((close, bev, sev))
        for k in single_buy_ev:
            single_buy_ev[k].append((close, buys.get(k, [])))

    buy_res = {str(nd): stat_of(pool_fwd(buy_ev, nd)) for nd in (3, 5, 10)}
    sell_res = {str(nd): stat_of(pool_fwd(sell_ev, nd)) for nd in (3, 5)}
    single5 = {k: stat_of(pool_fwd(ev, 5)) for k, ev in single_buy_ev.items()}

    # 做T往返：买点共振 → 之后 ≤10 日内的卖点共振
    tt_rets, tt_holds = [], []
    for close, bev, sev in tt_pairs:
        for b in bev:
            s = None
            for cand in sev:
                if b < cand <= b + 10:
                    s = cand
                    break
            if s is not None:
                tt_rets.append((close[s] - close[b]) / close[b])
                tt_holds.append(s - b)
    tt = stat_of(tt_rets)
    if tt:
        tt["avgHold"] = round(sum(tt_holds) / len(tt_holds), 1) if tt_holds else None
        # 对照：买点共振后固定持有 avgHold 日的收益（不做T）——用近似 avgHold 的整数日
        approx = max(1, int(round(tt["avgHold"] or 5)))
        hold_rets = pool_fwd(buy_ev, approx)
        tt["holdSameDays_%dd" % approx] = stat_of(hold_rets)

    result = {
        "desc": "共振信号（忠实移植 APK TechSignalEngine 7 信号）全市场回测",
        "tol_days": TOL,
        "stocks": used,
        "buy_resonance_fwd": buy_res,
        "sell_resonance_fwd": sell_res,
        "single_signal_fwd5": single5,
        "tt_roundtrip_buyRes_to_sellRes_10d": tt,
    }
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "_stats", "resonance_engine_bt.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
