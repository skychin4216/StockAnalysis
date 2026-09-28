# -*- coding: utf-8 -*-
"""个股主流技术指标综合分析库（AutoQuant/exe 侧正式模块，零第三方依赖）。

由 smalltools/_technicals.py 移植并扩展（同源算法，口径与 PC/推送一致）：
  - 末值判定: analyze(snaps)  /  make_tag(s)  /  sar_alert(snaps)
  - 曲线序列: compute_series(snaps)  → 供 K 线全景图叠加 MACD/RSI/SAR/OBV/量能
  - 人气估值: annotate_quote(turnover, pe, volume_ratio)  → 换手/PE/量比档位标注
输入 snaps: 旧→新的日线序列，元素 dict {date, open, high, low, close, volume}。
颜色语义按 A 股习惯：红=多/涨（SAR 在价下方=上升趋势），绿=空/跌。
"""
import math


# ── 基础 ────────────────────────────────────────────────
def _sma(vals, n):
    return sum(vals[-n:]) / n if len(vals) >= n else None


def _ema_series(vals, n):
    if not vals:
        return []
    k = 2.0 / (n + 1)
    out = [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def _sma_series(vals, n):
    out = [None] * len(vals)
    s = 0.0
    from collections import deque
    q = deque()
    for i, v in enumerate(vals):
        q.append(v)
        s += v
        if len(q) > n:
            s -= q.popleft()
        if len(q) == n:
            out[i] = s / n
    return out


# ── 抛物线 SAR（Wilder，step=0.02 max=0.2）──────────────
def parabolic_sar(highs, lows, closes, step=0.02, max_step=0.2):
    n = len(closes)
    sar = [None] * n
    if n < 3:
        return sar
    if closes[1] >= closes[0]:
        trend_up, ep, af = True, highs[1], step
        sar[0] = lows[0]
    else:
        trend_up, ep, af = False, lows[1], step
        sar[0] = highs[0]
    for i in range(1, n):
        base = sar[i - 1]
        if base is None:
            base = (lows[i - 1] if trend_up else highs[i - 1])
        s = base + af * (ep - base)
        if trend_up:
            if lows[i - 1] < s:
                s = lows[i - 1]
            if i >= 2 and lows[i - 2] < s:
                s = lows[i - 2]
        else:
            if highs[i - 1] > s:
                s = highs[i - 1]
            if i >= 2 and highs[i - 2] > s:
                s = highs[i - 2]
        if trend_up and lows[i] < s:
            sar[i], trend_up, ep, af = ep, False, lows[i], step
        elif (not trend_up) and highs[i] > s:
            sar[i], trend_up, ep, af = ep, True, highs[i], step
        else:
            sar[i] = s
            if trend_up:
                if highs[i] > ep:
                    ep, af = highs[i], min(af + step, max_step)
            elif lows[i] < ep:
                ep, af = lows[i], min(af + step, max_step)
    return sar


def _dir_series(closes, sar_arr):
    return ["UP" if (s is not None and c >= s) else ("DOWN" if s is not None else None)
            for c, s in zip(closes, sar_arr)]


def _run_bars(seq):
    """末段同向持续交易日数 + 最近一次翻转方向/距今。"""
    n = len(seq)
    i = n - 1
    while i >= 0 and seq[i] is None:
        i -= 1
    if i < 0:
        return None, 0, None, 0
    last = seq[i]
    bars = 0
    while i >= 0 and seq[i] == last:
        bars += 1
        i -= 1
    flip_dir = seq[i] if i >= 0 and seq[i] is not None else None
    return last, bars, flip_dir, bars if flip_dir else 0


# ── 单票综合判定（末值，兼容 smalltools 口径）────────────
def analyze(snaps, max_bars=260):
    if not snaps or len(snaps) < 30:
        return {}
    ss = snaps[-max_bars:]
    closes = [float(c) for s in ss if (c := s.get("close")) is not None]
    if len(closes) < 30:
        return {}
    highs = [float(s.get("high") or closes[i]) for i, s in enumerate(ss)]
    lows = [float(s.get("low") or closes[i]) for i, s in enumerate(ss)]
    vols = [float(s.get("volume") or 0) for s in ss]
    out = {}
    # SAR
    try:
        sar_arr = parabolic_sar(highs, lows, closes)
        last, bars, flip_dir, flip_ago = _run_bars(_dir_series(closes, sar_arr))
        out["sar"] = {"dir": last, "bars": bars,
                      "flip_dir": flip_dir, "flip_ago": flip_ago}
    except Exception:
        out["sar"] = {}
    # MA
    try:
        ma5, ma10 = _sma(closes, 5), _sma(closes, 10)
        ma20, ma60 = _sma(closes, 20), _sma(closes, 60)
        out["ma"] = {"ma20": ma20, "ma60": ma60,
                     "bull": (ma20 and ma60 and ma20 > ma60),
                     "above20": (ma20 and closes[-1] >= ma20)}
    except Exception:
        out["ma"] = {}
    # MACD
    try:
        dif = _ema_series(closes, 12)
        dea = _ema_series(dif, 9)
        hist = dif[-1] - dea[-1]
        prev_hist = (dif[-2] - dea[-2]) if len(dif) > 1 else hist
        cross = None
        if prev_hist <= 0 < hist:
            cross = "gold"
        elif prev_hist >= 0 > hist:
            cross = "dead"
        out["macd"] = {"dif": dif[-1], "dea": dea[-1], "hist": hist,
                       "cross": cross, "bull": hist > 0}
    except Exception:
        out["macd"] = {}
    # RSI(14, Wilder)
    try:
        n = 14
        gains, losses = [], []
        for i in range(1, len(closes)):
            chg = closes[i] - closes[i - 1]
            gains.append(max(chg, 0))
            losses.append(max(-chg, 0))
        g = sum(gains[:n]) / n
        l = sum(losses[:n]) / n
        for i in range(n, len(gains)):
            g = (g * (n - 1) + gains[i]) / n
            l = (l * (n - 1) + losses[i]) / n
        rsi = 100.0 if l == 0 else (100 - 100 / (1 + g / l) if l > 0 else 50.0)
        out["rsi"] = round(rsi, 1)
    except Exception:
        out["rsi"] = None
    # KDJ(9,3,3)
    try:
        nn, kvals, dvals = 9, 50.0, 50.0
        for i in range(len(closes)):
            lo = min(lows[max(0, i - nn + 1):i + 1])
            hi = max(highs[max(0, i - nn + 1):i + 1])
            rsv = 50.0 if hi == lo else (closes[i] - lo) / (hi - lo) * 100
            kvals = rsv * 2 / 3 + kvals / 3
            dvals = kvals * 2 / 3 + dvals / 3
        jv = 3 * kvals - 2 * dvals
        out["kdj"] = {"k": round(kvals, 1), "d": round(dvals, 1),
                      "j": round(jv, 1), "gold": dvals < kvals}
    except Exception:
        out["kdj"] = {}
    # CCI(20)
    try:
        nn = 20
        seg_c, seg_h, seg_l = closes[-nn:], highs[-nn:], lows[-nn:]
        tps = [(c + h + l) / 3 for c, h, l in zip(seg_c, seg_h, seg_l)]
        mtp = sum(tps) / nn
        md = sum(abs(t - mtp) for t in tps) / nn
        out["cci"] = (tps[-1] - mtp) / (0.015 * md) if md > 0 else 0.0
    except Exception:
        out["cci"] = None
    # OBV
    try:
        obv = [0.0]
        for i in range(1, len(closes)):
            if closes[i] > closes[i - 1]:
                obv.append(obv[-1] + vols[i])
            elif closes[i] < closes[i - 1]:
                obv.append(obv[-1] - vols[i])
            else:
                obv.append(obv[-1])
        obv20 = sum(obv[-20:]) / min(len(obv), 20)
        out["obv_up"] = obv[-1] >= obv20 if obv20 else None
    except Exception:
        out["obv_up"] = None
    # ATR(14)%
    try:
        nn, trs = 14, []
        for i in range(max(1, len(closes) - 60), len(closes)):
            tr = max(highs[i] - lows[i],
                     abs(highs[i] - closes[i - 1]),
                     abs(lows[i] - closes[i - 1]))
            trs.append(tr)
        if len(trs) >= nn:
            out["atr_pct"] = round(sum(trs[-nn:]) / nn / closes[-1] * 100, 1)
    except Exception:
        out["atr_pct"] = None
    out["close"] = closes[-1]
    out["chg_pct"] = (closes[-1] / closes[-2] - 1) * 100 if len(closes) > 1 else None
    return out


# ── 曲线序列（供画图叠加：K 线 + MA + 量能 + MACD/RSI/SAR/OBV）────
def compute_series(snaps, max_bars=260):
    """snaps(旧→新) → {date[], close[], high[], low[], open[], volume[],
    ma5[], ma10[], ma20[], ma60[], macd{dif[],dea[],hist[]}, rsi[],
    sar[], obv[], kdj{k[],d[],j[]}}。对齐到最大可视区间。"""
    if not snaps:
        return {}
    ss = snaps[-max_bars:]
    closes = [float(s["close"]) for s in ss]
    dates = [s["date"] for s in ss]
    out = {
        "date": dates, "close": closes,
        "open": [float(s.get("open") or closes[i]) for i, s in enumerate(ss)],
        "high": [float(s.get("high") or closes[i]) for i, s in enumerate(ss)],
        "low": [float(s.get("low") or closes[i]) for i, s in enumerate(ss)],
        "volume": [float(s.get("volume") or 0) for s in ss],
    }
    for n in (5, 10, 20, 60):
        out["ma%d" % n] = _sma_series(closes, n)
    dif = _ema_series(closes, 12)
    dea = _ema_series(dif, 9)
    out["macd"] = {"dif": dif, "dea": dea,
                   "hist": [d - e for d, e in zip(dif, dea)]}
    # RSI(14) 序列
    rsi = [None] * len(closes)
    g = l = None
    for i in range(1, len(closes)):
        chg = closes[i] - closes[i - 1]
        if g is None:
            g = max(chg, 0)
            l = max(-chg, 0)
        else:
            g = (g * 13 + max(chg, 0)) / 14
            l = (l * 13 + max(-chg, 0)) / 14
        rsi[i] = 100.0 if l == 0 else (100 - 100 / (1 + g / l) if l > 0 else 50.0)
    out["rsi"] = rsi
    out["sar"] = parabolic_sar(out["high"], out["low"], closes)
    obv = [0.0]
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            obv.append(obv[-1] + out["volume"][i])
        elif closes[i] < closes[i - 1]:
            obv.append(obv[-1] - out["volume"][i])
        else:
            obv.append(obv[-1])
    out["obv"] = obv
    return out


# ── 单行技术摘要（≤~4 项，随候选推送/表格展示）─────────
def make_tag(s):
    if not s:
        return ""
    p = []
    sar = s.get("sar") or {}
    d, bars = sar.get("dir"), sar.get("bars")
    fd, fa = sar.get("flip_dir"), sar.get("flip_ago")
    if d == "UP":
        if fd == "UP" and fa and fa <= 3:
            p.append("SAR刚翻红↑")
        else:
            p.append("SAR红↑%d" % (bars or 0))
    elif d == "DOWN":
        if fd == "DOWN" and fa and fa <= 3:
            p.append("SAR刚翻绿%d天!" % (fa or 0))
        else:
            p.append("SAR绿↓%d" % (bars or 0))
    mc = s.get("macd") or {}
    if mc.get("cross") == "gold":
        p.append("MACD金叉")
    elif mc.get("cross") == "dead":
        p.append("MACD死叉")
    rsi = s.get("rsi")
    if rsi is not None and rsi >= 70:
        p.append("RSI超买%d" % int(rsi))
    elif rsi is not None and rsi <= 30:
        p.append("RSI超卖%d" % int(rsi))
    kdj = s.get("kdj") or {}
    if kdj and kdj.get("gold") and kdj.get("k", 50) < 35:
        p.append("KDJ低位金叉")
    ma = s.get("ma") or {}
    if ma.get("bull") is True:
        p.append("MA多头")
    if s.get("obv_up") is True and len(p) < 4:
        p.append("OBV升")
    if s.get("atr_pct") is not None and len(p) < 4:
        p.append("ATR%s%%" % s["atr_pct"])
    return " ".join(p[:4])


def sar_alert(snaps):
    """SAR 刚翻绿(≤3日) → {days}，否则 None。"""
    try:
        s = analyze(snaps)
        sar = s.get("sar") or {}
        if sar.get("dir") == "DOWN" and sar.get("flip_dir") == "DOWN":
            ago = sar.get("flip_ago") or sar.get("bars") or 0
            if ago <= 3:
                return {"days": ago}
    except Exception:
        pass
    return None


# ── 人气/估值/量能档位标注（用户规则）───────────────────
def annotate_quote(turnover=None, pe=None, volume_ratio=None):
    """换手率 / 市盈率 / 量比 → 中文档位标注（不足字段自动跳过）。

    turnover: 换手率%（当日）
    pe: 动态市盈率（PE≤0 视为亏损）
    volume_ratio: 量比 = 当日量 / 前 5 日均量
    返回字符串列表，如 ['换手5.2%·人气票', 'PE12·低估', '量比1.8·温和放量']。
    """
    tags = []
    if turnover is not None and turnover > 0:
        if turnover > 25:
            tags.append("换手%.1f%%·疯狂高换手，准备离场" % turnover)
        elif turnover >= 15:
            tags.append("换手%.1f%%·人气票，短期青睐" % turnover)
        elif turnover >= 5:
            tags.append("换手%.1f%%·活跃人气票" % turnover)
        elif turnover >= 2:
            tags.append("换手%.1f%%·有一定人气" % turnover)
        else:
            tags.append("换手%.1f%%·低迷" % turnover)
    if pe is not None:
        if pe <= 0:
            tags.append("PE亏损(%.0f)" % pe)
        elif pe < 20:
            tags.append("PE%.1f·估值较低" % pe)
        elif pe <= 50:
            tags.append("PE%.1f·估值合理" % pe)
        else:
            tags.append("PE%.1f·估值过高(科技/成长需另算)" % pe)
    if volume_ratio is not None and volume_ratio > 0:
        if volume_ratio >= 2.5:
            tags.append("量比%.1f·显著放量，注意变盘" % volume_ratio)
        elif volume_ratio >= 1.2:
            tags.append("量比%.1f·温和放量" % volume_ratio)
        elif volume_ratio >= 0.8:
            tags.append("量比%.1f·正常水平" % volume_ratio)
        else:
            tags.append("量比%.1f·缩量" % volume_ratio)
    return tags


def volume_ratio_of(snaps, k=5):
    """量比：当日成交量 / 前 k 日均量（不足返回 None）。"""
    if not snaps:
        return None
    vols = [float(s.get("volume") or 0) for s in snaps]
    if len(vols) < k + 1:
        return None
    base = sum(vols[-(k + 1):-1]) / k
    return vols[-1] / base if base > 0 else None
