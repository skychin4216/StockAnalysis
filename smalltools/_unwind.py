# -*- coding: utf-8 -*-
"""持仓解套分析器（Position Unwind Analyzer）—— Python 端口，供 exe / 守护 / 回溯拟合共用。

与 APK Kotlin PositionUnwindAnalyzer 同口径：被套(现价<成本)如何解套。
核心原则（网上经典解套思路）：
  ① 下跌途中绝不补仓——越跌越补越套越深，必须等「跌不动了」(止跌)再设计解套方案；
  ② 止跌判定借鉴量价经典信号：地量见地价、缩量止跌、低位见底K线(锤子/十字星)、
     站上短期均线且拐头、RSI超卖、乖离率(BIAS)过大、RSI底背离；
  ③ 解套两算法：
     - 补仓解套：支撑位附近补仓拉低均价，反弹到新成本即解套；
       新成本=(原成本×原量+补仓价×补仓量)/(原量+补仓量)；解套需反弹=(新成本-现价)/现价；
     - 做T降成本解套(不增本金)：用底仓高抛低吸，单轮T降成本≈振幅×tQtyRatio×capture，
       解套所需T次数=套牢幅度/单轮T降成本%；
  ④ 弱势无基本面支撑长期阴跌→可能需换股(本模块仅提示)。

数据：snaps 来自 kline_store(日K)，price/vol 来自实时行情(腾讯/券商)。无未来函数。
"""
import os
import sys
import math

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _ma(closes, n):
    if len(closes) < n:
        return sum(closes) / len(closes) if closes else 0.0
    return sum(closes[-n:]) / n


def _rsi(closes, period=14):
    if len(closes) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    for i in range(period, len(closes) - 1):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
    if al == 0:
        return 100.0
    rs = ag / al
    return 100.0 - 100.0 / (1.0 + rs)


def _avg_amp(snaps, n=20):
    w = snaps[-n:] if len(snaps) >= n else snaps
    s, cnt = 0.0, 0
    for i, b in enumerate(w):
        pre = (w[i - 1].get("close") if i > 0 else b.get("open")) or b.get("close") or 0
        hi = b.get("high") or 0
        lo = b.get("low") or 0
        if pre > 0 and hi >= lo:
            s += (hi - lo) / pre * 100
            cnt += 1
    return s / cnt if cnt else 0.0


def _bullish_candle(snaps):
    """低位见底K线：锤子线/十字星(下影长、实体小)。返回形态名或 None。"""
    if not snaps:
        return None
    b = snaps[-1]
    o, h, l, c = b.get("open", 0), b.get("high", 0), b.get("low", 0), b.get("close", 0)
    if h <= l:
        return None
    body = abs(c - o)
    rng = h - l
    if rng <= 0:
        return None
    up = h - max(o, c)
    dn = min(o, c) - l
    if dn >= 2.0 * body and body <= 0.35 * rng and up <= 0.3 * rng:
        return "锤子线"
    if body <= 0.1 * rng:
        return "十字星"
    return None


def analyze_snaps(snaps, price, cost, qty, vol=None, t_qty_ratio=0.4):
    """核心分析（无网络）。snaps=日K列表(含 open/high/low/close/volume)。"""
    if not snaps or cost <= 0 or price <= 0:
        return None
    closes = [float(b.get("close") or 0) for b in snaps if b.get("close")]
    vols = [float(b.get("volume") or 0) for b in snaps]
    if len(closes) < 10:
        return None
    loss_pct = (cost - price) / cost * 100.0
    if loss_pct <= 0:
        return None
    depth = "浅套" if loss_pct < 10 else ("中套" if loss_pct < 30 else "深套")

    ma5 = _ma(closes, 5)
    ma10 = _ma(closes, 10)
    ma20 = _ma(closes, 20)
    rsi = _rsi(closes)
    v5 = _ma(vols, 5)
    cur_vol = float(vol) if vol is not None else v5
    vol_ratio = cur_vol / v5 if v5 > 0 else 1.0
    w20 = snaps[-20:] if len(snaps) >= 20 else snaps
    recent_low = min(float(b.get("low") or 0) for b in w20)
    ma5_prev = _ma(closes[:-1], 5) if len(closes) >= 6 else ma5
    ma5_up = ma5 > ma5_prev
    price_above_ma5 = price > ma5
    bias = (price - ma20) / ma20 * 100 if ma20 > 0 else 0.0

    ma_bear = ma5 < ma10 and ma10 < ma20
    price_below_ma = price < ma5 and ma5 < ma10
    last3 = snaps[-3:]
    chg3 = ((last3[-1].get("close", 0) - last3[0].get("close", 0)) / last3[0].get("close", 1) * 100
            if len(last3) >= 2 and last3[0].get("close") else 0.0)
    still_falling = (ma_bear or price_below_ma) and chg3 < 0
    drop5 = ((closes[-1] - closes[max(0, len(closes) - 6)]) / closes[max(0, len(closes) - 6)]
             if len(closes) >= 6 else 0.0)
    recent_low = min(float(b.get("low") or 1e9) for b in w20)
    near_bottom = price <= recent_low * 1.03  # 处于近20日低点附近(±3%)

    signals = []
    min_vol = min(float(b.get("volume") or 0) for b in w20)
    low_vol = vol_ratio < 0.7 or cur_vol <= min_vol
    if low_vol:
        signals.append("地量(量比%.2f)" % vol_ratio)
    bull = _bullish_candle(snaps)
    if bull:
        signals.append("低位%s见底形态" % bull)
    if price_above_ma5 and ma5_up:
        signals.append("站上MA5且MA5拐头")
    if rsi < 30:
        signals.append("RSI超卖%.0f" % rsi)
    if bias < -8:
        signals.append("乖离率%.1f%%(超跌)" % bias)
    rsi_div = False
    if len(closes) >= 12:
        rsi_prev = _rsi(closes[:-5])
        if closes[-1] < closes[-6] and rsi > rsi_prev:
            rsi_div = True
            signals.append("RSI底背离")
    # 止跌判定：近期低点附近 + 强见底信号(地量/见底K线/深超卖/背离) 即判止跌。
    # 允许在崩盘中触发(恐慌底往往就在崩盘里)，仅剔除单周跌>15%的极端崩盘骗线；
    # 不再要求「趋势已转好」(那会等反弹后才触发、补在高位)。
    strong_bottom = low_vol or bull or (rsi < 28) or (bias < -12) or rsi_div
    bottoming = near_bottom and strong_bottom and drop5 > -0.15

    support = max(recent_low, ma10 * 0.99, ma20 * 0.98)
    # 2026-11-11 修复（selfcheck --strict 抓到的真 bug）：深跌票里 MA10/MA20 还在现价上方，
    # 上面的 max(...) 会把「支撑」抬到市价之上 → 文案写「于 19.93 补仓」而现价只有 18.00，
    # 挂低价单永远不可能以更高价成交，属于不可执行建议（PC 与 APK 同病）。
    # 补仓参考/关键支撑必须落在现价下方；同时给 0.90 下限，避免挂到跌停外的无效价位。
    support = min(support, price * 0.995)
    support = max(support, price * 0.90)
    # 2026-10-23：低吸/高抛统一用最佳口径 _t_range.predict_range（与做T操作表一致），避免与做T页区间口径分裂
    try:
        from _t_range import predict_range
        _pr = predict_range(snaps)
        t_range_low = _pr.get("pred_low")
        t_range_high = _pr.get("pred_high")
    except Exception:
        t_range_low = t_range_high = None

    if not bottoming:
        watch = "、".join(signals) if signals else "地量/低位见底K线/站上MA5且拐头/RSI底背离"
        summary = ("套牢%.1f%%仍处下跌通道，禁止补仓摊薄(越跌越补越套越深)。"
                   "观察止跌信号:%s；关键支撑%.2f。跌不动了再设计解套。" % (loss_pct, watch, support))
        return {"loss_pct": round(loss_pct, 2), "depth": depth,
                "state": "%s·下跌中·等待止跌" % depth, "bottoming": False,
                "signals": signals, "support": round(support, 2), "summary": summary}

    add_price = max(support, price * 0.985)
    add_qty = max(100, int(qty * 0.5 / 100) * 100)
    new_cost = (cost * qty + add_price * add_qty) / (qty + add_qty)
    reb_pct = (new_cost - price) / price * 100
    amp = _avg_amp(snaps)
    t_profit = amp * t_qty_ratio * 0.6
    rounds = int(math.ceil(loss_pct / t_profit)) if t_profit > 0.05 else -1
    if rounds > 0:
        t_note = "②做T降成本:每轮约降%.2f%%，约需%d次T解套(不增本金)。" % (t_profit, rounds)
    else:
        t_note = "②做T降成本:当前振幅不足(%.2f%%)，先做T积累价差。" % amp
    summary = ("套牢%.1f%%已现止跌(%s)。两方案: "
               "①补仓解套:于%.2f补%d股→新成本%.2f，反弹%.1f%%即解套; "
               % (loss_pct, "、".join(signals), add_price, add_qty, new_cost, reb_pct)) + t_note
    if t_range_low and t_range_high:
        summary += "；日内低吸高抛(最佳口径):%.2f~%.2f" % (t_range_low, t_range_high)
    return {"loss_pct": round(loss_pct, 2), "depth": depth,
            "state": "%s·止跌·可解套" % depth, "bottoming": True,
            "signals": signals, "support": round(support, 2), "summary": summary,
            "t_range_low": t_range_low, "t_range_high": t_range_high}


def analyze(code, cost, qty, price=None, vol=None, t_qty_ratio=0.4):
    """便捷入口：从 kline_store 取 snaps + 实时价(可选) 做解套分析。"""
    try:
        import _kline_store as ks
        store = ks.load_store()
        prefix = "sh" if code.startswith(("6", "9", "5")) else "sz"
        full = prefix + code
        ent = store.get(full) or store.get(code) or {}
        snaps = (ent.get("snaps") or []) if isinstance(ent, dict) else (ent or [])
        if not snaps:
            return None
        if price is None:
            try:
                from _rt_quote import rt_quote
                r = rt_quote([full])
                rr = (r or {}).get(full) or (r or {}).get(code) or {}
                price = rr.get("price")
                vol = rr.get("volume")
            except Exception:
                price = None
        if not price:
            price = float(snaps[-1].get("close") or 0)
        return analyze_snaps(snaps[-120:], price, cost, qty, vol=vol, t_qty_ratio=t_qty_ratio)
    except Exception as e:
        print("解套分析失败 %s: %s: %s" % (code, type(e).__name__, e))
        return None


if __name__ == "__main__":
    import json
    if len(sys.argv) >= 4:
        code = sys.argv[1]
        cost = float(sys.argv[2])
        qty = int(sys.argv[3])
        print(json.dumps(analyze(code, cost, qty), ensure_ascii=False, indent=2))
