import os, sys, json

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

import _kline_store as ks
import _t_range as tr


def direction(snaps):
    """轻量方向引擎：镜像 APK TTradeEngine 思路（支撑/阻力 + RSI + 趋势），
    输出 (action, conf)。T_BUY=看多可正T低吸；T_SELL/RT_SELL=看空可反T高抛。"""
    if len(snaps) < 20:
        return ("HOLD", 0.0)
    rec = snaps[-20:]
    closes = [s.get("close") or s.get("c") for s in rec]
    if None in closes:
        return ("HOLD", 0.0)
    latest = snaps[-1]
    price = latest.get("close") or latest.get("c")
    recentLow = min(s.get("low") or s.get("l") for s in rec)
    recentHigh = max(s.get("high") or s.get("h") for s in rec)
    ma5 = sum(closes[-5:]) / 5.0
    ma10 = sum(closes[-10:]) / 10.0
    support = max(recentLow, ma5, ma10)
    resistance = min(recentHigh, ma5, ma10)
    g = []
    l = []
    for i in range(1, len(rec)):
        d = closes[i] - closes[i - 1]
        (g if d > 0 else l).append(abs(d))
    ag = sum(g) / max(1, len(g))
    al = sum(l) / max(1, len(l))
    rs = ag / (al + 1e-9)
    rsi = 100 - 100 / (1 + rs)
    trend = (closes[-1] - closes[-6]) / closes[-6] if len(closes) >= 6 else 0
    if price <= support * 1.01:
        return ("T_BUY", 0.6 + (0.15 if rsi < 40 else 0) + (0.1 if trend < -0.02 else 0))
    if price >= resistance * 0.99:
        return ("T_SELL", 0.6 + (0.15 if rsi > 60 else 0) + (0.1 if trend > 0.02 else 0))
    if trend < -0.03 and rsi < 35:
        return ("T_BUY", 0.5)
    if trend > 0.03 and rsi > 65:
        return ("RT_SELL", 0.5)
    return ("HOLD", 0.0)


def bt(code, store):
    entry = store.get(code)
    snaps = entry.get("snaps") if isinstance(entry, dict) else None
    if not snaps or len(snaps) < 60:
        return None
    wa = ta = wc = tc = 0
    for t in range(20, len(snaps) - 1):
        hist = snaps[:t]
        nxt = snaps[t]
        r = tr.predict_range(hist, lookback=20)
        if not r:
            continue
        ti = tr.tiers(r)
        btiers = ti.get("buy_tiers") or []
        stiers = ti.get("sell_tiers") or []
        if btiers and stiers:
            buy_hi = btiers[-1]      # 低吸档上沿（最高档）
            sell_lo = stiers[0]       # 高抛档下沿（最低档）
        else:
            lo, hi = r["pred_low"], r["pred_high"]
            mid = (lo + hi) / 2
            g = (hi - lo) * 0.18
            buy_hi, sell_lo = mid - g, mid + g
        if buy_hi is None or sell_lo is None:
            continue
        nl = float(nxt.get("low") or nxt.get("l"))
        nh = float(nxt.get("high") or nxt.get("h"))
        nc = float(nxt.get("close") or nxt.get("c"))
        if nl <= 0 or nh <= 0 or nc <= 0:
            continue
        # 策略A：纯区间、无方向，正T低吸（只要低吸档可成交就记一次，盈利=收盘>低吸价）
        if nl <= buy_hi:
            ta += 1
            if nc > buy_hi * 0.999:
                wa += 1
        # 策略C：区间 + 方向过滤（只在方向与区间同向时出手）
        act, conf = direction(hist)
        if act == "T_BUY" and conf >= 0.6 and nl <= buy_hi:
            tc += 1
            if nc > buy_hi * 0.999:
                wc += 1
        elif act in ("T_SELL", "RT_SELL") and conf >= 0.6 and nh >= sell_lo:
            tc += 1
            if nc < sell_lo * 1.001:
                wc += 1
    return (wa, ta, wc, tc)


if __name__ == "__main__":
    store = ks.load_store()
    codes = sys.argv[1:] or ["sh600141", "sh600188", "sh601001", "sh601118", "sz000998"]
    wa = ta = wc = tc = 0
    for c in codes:
        r = bt(c, store)
        print(c, r)
        if r:
            wa += r[0]
            ta += r[1]
            wc += r[2]
            tc += r[3]
    print("A(纯区间,无方向 正T低吸): 盈利 %d/%d = %.1f%%" % (wa, ta, 100 * wa / max(1, ta)))
    print("C(区间+方向过滤融合):      盈利 %d/%d = %.1f%%" % (wc, tc, 100 * wc / max(1, tc)))
