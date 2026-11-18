# -*- coding: utf-8 -*-
"""三维背离（价格↔MACD / 价格↔OBV / 价格↔RSI）—— 顶/底背离检测 + 选股加分 + regime 闸（2026-11-15）。

- MACD 维：直接复用 smalltools/_technicals.macd_divergence（旧→新日线，就近/跨级 + 柱/DIF 口径）。
- OBV 维 / RSI 维：用同一 pivot 口径自实现（price 摆点 与 指标摆点 反向 = 背离）。
- 三个维度任一命中即给出方向：底背离=看涨（对选股是加分项），顶背离=看跌（减分项）。

用法：
    from _divergence import divergence_3d, divergence_score, divergence_regime_coef, divergence_text
    divs = divergence_3d(snaps)                 # {"macd":.., "obv":.., "rsi":..}
    pts, detail = divergence_score(divs)         # 选股加分（底背离+, 顶背离-）
    coef = divergence_regime_coef(divs, "跌透")   # regime 闸：跌透助力底背离，强势削弱
    print(divergence_text(divs))
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

GAP = 3            # pivot 邻域（交易日）
RECENT = 30        # 背离时效性闸：确认极点距今超过该根数视为过期，不计分
MAG = 0.02         # OBV/RSI 维价格摆点最小幅度（≥2% 才构成可交易摆点，剔除微抖动）
BOTTOM_PTS = 3.0   # 每维度的底背离加分
TOP_PTS = -4.0     # 每维度的顶背离减分（选股是做多，顶背离利空）


# ───────────────────── 通用 pivot 背离检测 ─────────────────────
def _pivots(vals, gap, kind):
    out = []
    n = len(vals)
    for i in range(gap, n - gap):
        seg = vals[i - gap:i + gap + 1]
        if kind == "low" and vals[i] <= min(seg) and vals[i] == min(seg):
            out.append(i)
        elif kind == "high" and vals[i] >= max(seg) and vals[i] == max(seg):
            out.append(i)
    return out


def _rsi_wilder(close, period=6):
    out = [None] * len(close)
    if len(close) <= period:
        return out
    ag = al = 0.0
    for i in range(1, period + 1):
        d = close[i] - close[i - 1]
        ag += d if d >= 0 else 0.0
        al += -d if d < 0 else 0.0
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


def _obv(snaps):
    obv = [0.0]
    for i in range(1, len(snaps)):
        c = snaps[i].get("close") or 0
        p = snaps[i - 1].get("close") or 0
        v = snaps[i].get("volume") or 0
        if c > p:
            obv.append(obv[-1] + v)
        elif c < p:
            obv.append(obv[-1] - v)
        else:
            obv.append(obv[-1])
    return obv


def _detect(price_lows, price_highs, ind, gap):
    """price 摆点创新极值但 ind 未同步 → 背离。返回 {'bottom':..} / {'top':..}（带 kind）。"""
    res = {}
    lows = _pivots(price_lows, gap, "low")
    highs = _pivots(price_highs, gap, "high")
    if len(lows) >= 2:
        a, b = lows[-2], lows[-1]
        if price_lows[b] < price_lows[a] * (1 - MAG) and ind[b] > ind[a]:
            res["bottom"] = {"kind": "bottom", "p1": a, "p2": b,
                             "price1": price_lows[a], "price2": price_lows[b],
                             "ind1": ind[a], "ind2": ind[b],
                             "ago": len(price_lows) - 1 - b}
    if len(highs) >= 2:
        a, b = highs[-2], highs[-1]
        if price_highs[b] > price_highs[a] * (1 + MAG) and ind[b] < ind[a]:
            res["top"] = {"kind": "top", "p1": a, "p2": b,
                          "price1": price_highs[a], "price2": price_highs[b],
                          "ind1": ind[a], "ind2": ind[b],
                          "ago": len(price_highs) - 1 - b}
    return res


def _ema(vals, n):
    if not vals or n <= 1:
        return list(vals)
    k = 2.0 / (n + 1)
    e = [vals[0]]
    for i in range(1, len(vals)):
        e.append(vals[i] * k + e[-1] * (1 - k))
    return e


def _macd(closes, fast=12, slow=26, signal=9):
    ema_f = _ema(closes, fast)
    ema_s = _ema(closes, slow)
    dif = [ema_f[i] - ema_s[i] for i in range(len(closes))]
    dea = _ema(dif, signal)
    hist = [dif[i] - dea[i] for i in range(len(dif))]
    return dif, dea, hist


def macd_divergence(snaps, gap=GAP, max_bars=260):
    """自算 MACD(DIF) 背离：价格摆点创新极值而 DIF 未同步（与 OBV/RSI 同口径：pivot + ≥2% 摆点 + 近期）。"""
    ss = [s for s in snaps if s.get("close") and s.get("low") and s.get("high")][-max_bars:]
    if len(ss) < 40:
        return {}
    closes = [s["close"] for s in ss]
    lows = [s["low"] for s in ss]
    highs = [s["high"] for s in ss]
    dif, _, _ = _macd(closes)
    d = _detect(lows, highs, dif, gap)
    if d.get("bottom") and d.get("top"):
        return d["bottom"] if d["bottom"]["ago"] <= d["top"]["ago"] else d["top"]
    return d.get("bottom") or d.get("top") or {}


def obv_divergence(snaps, gap=GAP, max_bars=260):
    ss = [s for s in snaps if s.get("close") and s.get("low") and s.get("high")][-max_bars:]
    if len(ss) < 40:
        return {}
    lows = [s["low"] for s in ss]
    highs = [s["high"] for s in ss]
    ind = _obv(ss)
    d = _detect(lows, highs, ind, gap)
    if d.get("bottom") and d.get("top"):
        return d["bottom"] if d["bottom"]["ago"] <= d["top"]["ago"] else d["top"]
    return d.get("bottom") or d.get("top") or {}


def rsi_divergence(snaps, period=6, gap=GAP, max_bars=260):
    ss = [s for s in snaps if s.get("close")][-max_bars:]
    if len(ss) < 40:
        return {}
    closes = [s["close"] for s in ss]
    lows = [s["low"] for s in ss]
    highs = [s["high"] for s in ss]
    raw = _rsi_wilder(closes, period)
    ind = []
    prev = 50.0
    for x in raw:
        if x is None:
            ind.append(prev)
        else:
            ind.append(x); prev = x
    d = _detect(lows, highs, ind, gap)
    if d.get("bottom") and d.get("top"):
        return d["bottom"] if d["bottom"]["ago"] <= d["top"]["ago"] else d["top"]
    return d.get("bottom") or d.get("top") or {}


def divergence_3d(snaps):
    """三维背离：MACD / OBV / RSI。返回 {dim: dict(带 kind) or {}}。"""
    return {
        "macd": macd_divergence(snaps),
        "obv": obv_divergence(snaps),
        "rsi": rsi_divergence(snaps),
    }


def divergence_score(divs):
    """选股加分：底背离 +BOTTOM_PTS，顶背离 +TOP_PTS。返回 (points, detail{dim:kind})。

    仅统计近期背离：确认极点距今 ago ≤ RECENT 根；过期历史背离不计分，
    避免 260 根窗口里凑出大量背离导致信号失效。
    """
    pts = 0.0
    detail = {}
    for dim, d in divs.items():
        if not d:
            continue
        if d.get("ago", 999) > RECENT:
            continue
        if d.get("kind") == "bottom":
            pts += BOTTOM_PTS
            detail[dim] = "bottom"
        elif d.get("kind") == "top":
            pts += TOP_PTS
            detail[dim] = "top"
    return pts, detail


def divergence_regime_coef(divs, regime_label):
    """regime 闸（与 _regime_gate 同思路）：调节背离方向可信度。

    - 跌透/超跌：底背离更可靠 → 助力（系数>1）；顶背离在恐慌中常假 → 削弱。
    - 强势/追高：底背离多为上涨中回调、不可靠 → 削弱；顶背离更可信（逃顶）→ 助力。
    - 其余：中性（1.0）。
    """
    has_bottom = any(d.get("kind") == "bottom" for d in divs.values() if d)
    has_top = any(d.get("kind") == "top" for d in divs.values() if d)
    if not (has_bottom or has_top):
        return 1.0
    lab = regime_label or ""
    if has_bottom:
        if "跌透" in lab or "超跌" in lab:
            return 1.5
        if "强势" in lab:
            return 0.5
    if has_top:
        if "强势" in lab or "追高" in lab:
            return 1.3
        if "跌透" in lab:
            return 0.6
    return 1.0


def divergence_text(divs):
    parts = []
    for dim in ("macd", "obv", "rsi"):
        d = divs.get(dim)
        if d:
            lv = "底" if d.get("kind") == "bottom" else "顶"
            parts.append("%s背离[%s](%s→%s 价%.2f%s%.2f 而指标未同步)"
                         % (dim.upper(), lv, d["p1"], d["p2"], d["price2"],
                            "<" if d.get("kind") == "bottom" else ">", d["price1"]))
    return "；".join(p for p in parts if p)


def demo(asof=None, top=20):
    """自检：扫全池统计三维背离命中率与选股加分分布。"""
    import json
    from _full_cycle_backtest import load_cache
    cache = load_cache()
    cnt = {"macd": 0, "obv": 0, "rsi": 0}
    bottom_n = top_n = 0
    for code, e in cache.items():
        snaps = e.get("snaps") or []
        if not snaps or len(snaps) < 60:
            continue
        divs = divergence_3d(snaps)
        for dim, d in divs.items():
            if d:
                cnt[dim] += 1
        pts, _ = divergence_score(divs)
        if pts > 0:
            bottom_n += 1
        elif pts < 0:
            top_n += 1
    print("三维背离命中(全池样本)：", cnt)
    print("底背离加分票=%d  顶背离减分票=%d" % (bottom_n, top_n))


if __name__ == "__main__":
    demo()
