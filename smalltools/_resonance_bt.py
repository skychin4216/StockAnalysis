"""共振→收益 回测（全市场参考统计，2026-11-15）。

与 APK 详情页「信号共振」卡同口径：共振 = 两个不同买卖点信号在 ±2 日内同向重合。
本脚本在 PC 端用 kline_store 全样本重算，统计「买点共振后 N 日收益」的胜率/均值，
落盘 data/_stats/resonance_bt.json 供后续参考（APK 卡片本身也按同样口径做单票实时统计）。

用法：
    python smalltools/_resonance_bt.py            # 全样本回测并写 JSON
    python smalltools/_resonance_bt.py --top 50  # 仅前 50 只（快速预览）
"""
import json
import os
import sys
import math

sys.path.insert(0, os.path.dirname(__file__))
from _kline_store import load_store  # 统一数据源（与 APK daily_snapshot 同源）

TOL = 2  # 与 APK 卡片一致：买卖点相差 ≤ 2 日


# ───────────────────────── 指标（与 APK 同族，阈值对齐 APK 卡片说明） ─────────────────────────
def rsi_series(closes, n=6):
    out = [None] * len(closes)
    for i in range(n, len(closes)):
        gains = 0.0
        losses = 0.0
        for j in range(i - n + 1, i + 1):
            d = closes[j] - closes[j - 1]
            if d >= 0:
                gains += d
            else:
                losses -= d
        rs = (gains / n) / (losses / n) if losses > 0 else 999.0
        out[i] = 100 - 100 / (1 + rs)
    return out


def wr_series(high, low, close, n=10):
    out = [None] * len(close)
    for i in range(n - 1, len(close)):
        hh = max(high[i - n + 1:i + 1])
        ll = min(low[i - n + 1:i + 1])
        out[i] = 100 * (hh - close[i]) / (hh - ll) if hh != ll else 50.0
    return out


def skdj_kd(high, low, close, n=9):
    rsv = [None] * len(close)
    for i in range(n - 1, len(close)):
        hh = max(high[i - n + 1:i + 1])
        ll = min(low[i - n + 1:i + 1])
        rsv[i] = 100 * (close[i] - ll) / (hh - ll) if hh != ll else 50.0
    K = [None] * len(close)
    D = [None] * len(close)
    k = 50.0
    d = 50.0
    for i in range(len(close)):
        if rsv[i] is None:
            continue
        k = (2.0 / 3) * k + (1.0 / 3) * rsv[i]
        d = (2.0 / 3) * d + (1.0 / 3) * k
        K[i] = k
        D[i] = d
    return K, D


def bias_series(close, n=6):
    out = [None] * len(close)
    for i in range(n, len(close)):
        ma = sum(close[i - n + 1:i + 1]) / n
        out[i] = 100 * (close[i] - ma) / ma if ma else 0.0
    return out


def macd_dif_dea(close, fast=12, slow=26, sig=9):
    def ema(vals, nn):
        k = 2.0 / (nn + 1)
        e = vals[0]
        out = [e]
        for v in vals[1:]:
            e = v * k + e * (1 - k)
            out.append(e)
        return out

    ema_f = ema(close, fast)
    ema_s = ema(close, slow)
    dif = [ema_f[i] - ema_s[i] for i in range(len(close))]
    dea = ema(dif, sig)
    return dif, dea


def boll_bands(close, n=20, dev=2.0):
    mid = [None] * len(close)
    low = [None] * len(close)
    for i in range(n - 1, len(close)):
        w = close[i - n + 1:i + 1]
        m = sum(w) / n
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / n)
        mid[i] = m
        low[i] = m - dev * sd
    return mid, low


# ───────────────────────── 买卖点提取（与 APK「买点/卖点」语义对齐） ─────────────────────────
def buy_sell_points(high, low, close):
    """返回各信号的买点下标列表、卖点下标列表。键与 APK 信号名对应。"""
    n = len(close)
    rsi = rsi_series(close)
    wr = wr_series(high, low, close)
    sk, sd = skdj_kd(high, low, close)
    bias = bias_series(close)
    dif, dea = macd_dif_dea(close)
    _, boll_low = boll_bands(close)

    def enter_below(arr, thr):
        """指标下穿进入超卖的离散买点。"""
        pts = []
        for i in range(1, n):
            if arr[i] is None or arr[i - 1] is None:
                continue
            if arr[i - 1] >= thr and arr[i] < thr:
                pts.append(i)
        return pts

    def enter_above(arr, thr):
        pts = []
        for i in range(1, n):
            if arr[i] is None or arr[i - 1] is None:
                continue
            if arr[i - 1] <= thr and arr[i] > thr:
                pts.append(i)
        return pts

    buys = {}
    sells = {}
    buys["RSI"] = enter_below(rsi, 30)
    sells["RSI"] = enter_above(rsi, 70)
    buys["WR"] = enter_below(wr, 20)
    sells["WR"] = enter_above(wr, 80)
    buys["SKDJ"] = enter_below(sk, 20)
    sells["SKDJ"] = enter_above(sk, 80)
    buys["BIAS"] = enter_below(bias, -6)
    sells["BIAS"] = enter_above(bias, 6)
    # MACD 金叉/死叉
    macd_b, macd_s = [], []
    for i in range(1, n):
        if dif[i - 1] <= dea[i - 1] and dif[i] > dea[i]:
            macd_b.append(i)
        elif dif[i - 1] >= dea[i - 1] and dif[i] < dea[i]:
            macd_s.append(i)
    buys["MACD"] = macd_b
    sells["MACD"] = macd_s
    # BOLL 触下轨买 / 触上轨卖（上轨 = 中轨 + (中轨-下轨)，对称带宽）
    mid_arr, low_arr = boll_bands(close)
    bb = []
    up_pts = []
    for i in range(1, n):
        if low_arr[i] is not None and low_arr[i - 1] is not None and mid_arr[i] is not None:
            upb = 2 * mid_arr[i] - low_arr[i]
            if close[i - 1] > low_arr[i - 1] and close[i] <= low_arr[i]:
                bb.append(i)
            if close[i - 1] < upb and close[i] >= upb:
                up_pts.append(i)
    buys["BOLL"] = bb
    sells["BOLL"] = up_pts
    return buys, sells


def resonance_indices(point_map):
    """两个不同信号的买卖点 ±TOL 日内重合 → 共振事件下标集合。"""
    keys = list(point_map.keys())
    out = set()
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            a = point_map[keys[i]]
            b = point_map[keys[j]]
            for x in a:
                y = min(b, key=lambda v: abs(v - x)) if b else None
                if y is None:
                    continue
                if abs(y - x) <= TOL:
                    out.add(max(x, y))
    return sorted(out)


def forward_returns(close, idxs, n_days):
    wins = 0
    total = 0.0
    cnt = 0
    for idx in idxs:
        j = idx + n_days
        if j >= len(close):
            continue
        r = (close[j] - close[idx]) / close[idx]
        if r > 0:
            wins += 1
        total += r
        cnt += 1
    if cnt == 0:
        return None
    return (100 * wins // cnt, round(total / cnt * 100, 2))


def main():
    top = None
    if "--top" in sys.argv:
        top = int(sys.argv[sys.argv.index("--top") + 1])
    store = load_store()
    codes = list(store.keys())
    if top:
        codes = codes[:top]
    buy_ev_all = []
    sell_ev_all = []
    close_cache = {}
    for code in codes:
        item = store[code]
        snaps = item.get("snaps") if isinstance(item, dict) else item
        if not snaps or len(snaps) < 60:
            continue
        try:
            high = [float(s["high"]) for s in snaps]
            low = [float(s["low"]) for s in snaps]
            close = [float(s["close"]) for s in snaps]
        except Exception:
            continue
        if any(c <= 0 for c in close):
            continue
        buys, sells = buy_sell_points(high, low, close)
        bev = resonance_indices(buys)
        sev = resonance_indices(sells)
        buy_ev_all.append((close, bev))
        sell_ev_all.append((close, sev))

    def agg(pairs):
        s3 = [forward_returns(c, idxs, 3) for c, idxs in pairs]
        s5 = [forward_returns(c, idxs, 5) for c, idxs in pairs]
        s10 = [forward_returns(c, idxs, 10) for c, idxs in pairs]
        s3 = [x for x in s3 if x]
        s5 = [x for x in s5 if x]
        s10 = [x for x in s10 if x]
        n3 = sum(1 for _, idxs in pairs for _ in idxs)
        return {
            "events": n3,
            "win3": sum(x[0] for x in s3) // len(s3) if s3 else None,
            "mean3": round(sum(x[1] for x in s3) / len(s3), 2) if s3 else None,
            "win5": sum(x[0] for x in s5) // len(s5) if s5 else None,
            "mean5": round(sum(x[1] for x in s5) / len(s5), 2) if s5 else None,
            "win10": sum(x[0] for x in s10) // len(s10) if s10 else None,
            "mean10": round(sum(x[1] for x in s10) / len(s10), 2) if s10 else None,
            "stocks": len(pairs),
        }

    result = {
        "desc": "全市场买点共振→前向收益（与 APK 共振卡同口径：两信号买卖点 ±2 日重合；指标 RSI6/WR/SKDJ/BIAS/MACD/BOLL，阈值对齐 APK）",
        "tol_days": TOL,
        "buy_resonance": agg(buy_ev_all),
        "sell_resonance": agg(sell_ev_all),
    }
    out_dir = os.path.join(os.path.dirname(__file__), "..", "data", "_stats")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "resonance_bt.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
