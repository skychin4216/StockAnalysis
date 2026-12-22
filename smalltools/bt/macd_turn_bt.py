# -*- coding: utf-8 -*-
"""MACD「绿翻红」入池回测（2026-12-14 用户需求）。

用户口径：「增加 MACD 从股池筛选从绿翻红的票，放到埋伏里，增加一列」。

绿翻红 = MACD 柱（HIST = (DIF−DEA)×2，vnpy 同口径）由 ≤0 转 >0，即 DIF 上穿 DEA（金叉）。
本脚本用 kline_store 全池统计：金叉日买入，持有 5/10/20 日收盘（另给 −5% 止损口径），
并分桶找「哪一层过滤才正期望」，供入池条件定档。

用法：
    python smalltools/bt/macd_turn_bt.py                 # 全池、最近 250 根
    python smalltools/bt/macd_turn_bt.py --bars 400
    python smalltools/bt/macd_turn_bt.py --since 2024-01-01
输出：控制台表格 + data/stats/macd_turn_bt.json
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

from signals.indicators import macd as _macd   # noqa: E402

STORE = os.path.join(ROOT, "data", "kline_store.json")
OUT = os.path.join(ROOT, "data", "stats", "macd_turn_bt.json")


def _is_etf(code):
    """ETF/LOF/可转债/指数：代码纯数字首位 1/5/9（与 short_t_exit 口径一致）。"""
    d = "".join(ch for ch in code if ch.isdigit())
    return bool(d) and d[0] in "159"


def _is_bad_name(name):
    n = (name or "").upper()
    return ("ST" in n) or ("退" in n)


def _clean(snaps):
    """消毒：close>0；相对上一有效收盘 |涨跌|>21% 的脏点断开（不参与信号与收益）。"""
    out = []
    prev = None
    for s in snaps:
        c = float(s.get("close") or 0)
        if c <= 0:
            prev = None
            continue
        if prev and prev > 0 and abs(c / prev - 1.0) > 0.21:
            prev = None
            continue
        out.append(s)
        prev = c
    return out


def _ma(vals, n):
    out, s = [], 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        out.append(s / min(i + 1, n))
    return out


def _fwd(closes, i, hold, stop):
    """i 日收盘买入，持有 hold 日。

    返回 (收盘收益pct, 期间最高涨幅pct)。
    途中触及 −stop 止损则按止损价计收益（最高价仍按实际路径记，用于兑现率口径）。
    """
    if i + 1 >= len(closes):
        return None, None
    entry = closes[i]
    if entry <= 0:
        return None, None
    end = min(i + hold, len(closes) - 1)
    seg = closes[i + 1:end + 1] if end > i else []
    hh = (max(seg) / entry - 1.0) * 100.0 if seg else 0.0
    low = min(seg) if seg else entry
    if low <= entry * (1 - stop):
        return -stop * 100.0, hh
    return (closes[end] / entry - 1.0) * 100.0, hh


def _stat(vals):
    n = len(vals)
    if not n:
        return {"n": 0, "mean": 0.0, "win": 0.0, "pf": 0.0}
    win = sum(1 for v in vals if v > 0)
    gain = sum(v for v in vals if v > 0)
    loss = -sum(v for v in vals if v < 0)
    return {"n": n, "mean": round(sum(vals) / n, 3),
            "win": round(100.0 * win / n, 1),
            "pf": round(gain / loss, 2) if loss > 0 else 0.0}


def _cash(vals, thr):
    """兑现率：期间最高涨幅 ≥ thr% 的比例（埋伏 D+n 列的口径）。"""
    n = len(vals)
    if not n:
        return 0.0
    return round(100.0 * sum(1 for v in vals if v is not None and v >= thr) / n, 1)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", type=int, default=250, help="每只票回看根数（默认 250）")
    ap.add_argument("--since", default="", help="只统计该日期之后的信号（YYYY-MM-DD）")
    ap.add_argument("--store", default=STORE)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    with open(a.store, encoding="utf-8") as f:
        store = json.load(f)
    since = a.since[:10] if a.since else ""

    buckets = {k: [] for k in ("all", "ma20", "ma5gt10", "hist_up", "vol_up", "ma20_hist_up",
                               # 2026-12-14 用户「69 只太多、正确率低」→ 收敛条件候选
                               "first_turn", "no_runup", "low60", "ma5", "hist2up",
                               "first+no_runup", "first+ma5", "first+no_runup+ma20",
                               "first+low60", "first+no_runup+ma5")}
    day_of = {}          # 金叉后第 d 天（1..5）→ fwd5 样本
    by_year = {}
    codes_n = 0
    sig_n = 0

    for code, ent in store.items():
        if _is_etf(code):
            continue
        name = (ent or {}).get("name")
        if _is_bad_name(name):
            continue
        snaps = _clean((ent or {}).get("snaps") or [])
        if len(snaps) < 60:
            continue
        snaps = snaps[-a.bars:] if a.bars else snaps
        if len(snaps) < 60:
            continue
        codes_n += 1
        closes = [float(s["close"]) for s in snaps]
        vols = [float(s.get("volume") or 0) for s in snaps]
        dates = [str(s.get("date")) for s in snaps]
        dif, dea, hist = _macd(closes)
        ma5, ma10, ma20 = _ma(closes, 5), _ma(closes, 10), _ma(closes, 20)
        for i in range(35, len(closes) - 1):
            if not (hist[i - 1] <= 0 < hist[i]):
                continue
            if since and dates[i] < since:
                continue
            sig_n += 1
            r5, hh5 = _fwd(closes, i, 5, 0.05)
            r10, _hh10 = _fwd(closes, i, 10, 0.05)
            r20, _hh20 = _fwd(closes, i, 20, 0.05)
            if r5 is None:
                continue
            # 首次翻红：前 20 根内没有金叉（避免反复穿插的噪音）
            first = not any(hist[k - 1] <= 0 < hist[k] for k in range(max(1, i - 20), i))
            # 金叉后没怎么涨（埋伏语义）：当日涨幅<3% 且近3日累计<5%
            gain1 = (closes[i] / closes[i - 1] - 1) * 100 if i >= 1 and closes[i - 1] > 0 else 99
            gain3 = (closes[i] / closes[i - 3] - 1) * 100 if i >= 3 and closes[i - 3] > 0 else 99
            no_runup = gain1 < 3.0 and gain3 < 5.0
            # 低位：距 60 日高 ≤ −20%
            hi60 = max(closes[max(0, i - 59):i + 1])
            low60 = hi60 > 0 and (closes[i] / hi60 - 1) * 100 <= -20.0
            prev_vol = sum(vols[max(0, i - 5):i]) / max(1, len(vols[max(0, i - 5):i]))
            rec = {"code": code, "date": dates[i], "f5": r5, "f10": r10, "f20": r20, "hh5": hh5,
                   "above_ma20": closes[i] > ma20[i], "ma5gt10": ma5[i] > ma10[i],
                   "hist_up": hist[i] > hist[i - 1],
                   "vol_up": vols[i] > prev_vol,
                   "above_ma20_hist_up": closes[i] > ma20[i] and hist[i] > hist[i - 1],
                   "first_turn": first, "no_runup": no_runup, "low60": low60,
                   "ma5": closes[i] > ma5[i], "hist2up": hist[i] > hist[i - 1] > hist[i - 2]}
            buckets["all"].append(rec)
            for k, field in (("ma20", "above_ma20"), ("ma5gt10", "ma5gt10"),
                             ("hist_up", "hist_up"), ("vol_up", "vol_up"),
                             ("ma20_hist_up", "above_ma20_hist_up"),
                             ("first_turn", "first_turn"), ("no_runup", "no_runup"),
                             ("low60", "low60"), ("ma5", "ma5"), ("hist2up", "hist2up")):
                if rec[field]:
                    buckets[k].append(rec)
            if first and no_runup:
                buckets["first+no_runup"].append(rec)
            if first and rec["ma5"]:
                buckets["first+ma5"].append(rec)
            if first and no_runup and rec["above_ma20"]:
                buckets["first+no_runup+ma20"].append(rec)
            if first and low60:
                buckets["first+low60"].append(rec)
            if first and no_runup and rec["ma5"]:
                buckets["first+no_runup+ma5"].append(rec)
            by_year.setdefault(dates[i][:4], []).append(r5)
            # 金叉后第 d 天（同一金叉只在 d=1..5 记一次样本）
            for d in range(1, 6):
                if i + d < len(closes):
                    day_of.setdefault(d, []).append(
                        (closes[i + d] / closes[i] - 1.0) * 100.0)

    def rows(key):
        recs = buckets[key]
        out = {"count": len(recs)}
        for h in ("f5", "f10", "f20"):
            out[h] = _stat([r[h] for r in recs if r[h] is not None])
        out["hh5"] = {"ge3": _cash([r["hh5"] for r in recs], 3.0),
                      "ge5": _cash([r["hh5"] for r in recs], 5.0)}
        return out

    print("=== MACD 绿翻红（DIF 上穿 DEA）回测 ===")
    print("全池 %d 只，信号 %d 个，持有 5/10/20 日，−5%% 止损" % (codes_n, sig_n))
    print("兑现率 = 持有期内**最高价**≥3%%/≥5%% 的比例（埋伏 D+n 列口径，不同于收盘胜率）")
    print("%-18s %6s | %-26s | %-8s | %-8s" % ("分桶", "n", "fwd5(收盘)", "≥3%", "≥5%"))
    for key, label in (("all", "全部金叉"), ("ma20", "+站上MA20"), ("ma5gt10", "+MA5>MA10"),
                       ("hist_up", "+红柱放大"), ("vol_up", "+量能放大"),
                       ("first_turn", "+首次翻红(20日无金叉)"), ("no_runup", "+金叉后没怎么涨"),
                       ("low60", "+距60日高≤-20%"), ("ma5", "+站上MA5"), ("hist2up", "+红柱连2日放大"),
                       ("first+no_runup", "首次翻红+没涨"), ("first+ma5", "首次翻红+站上MA5"),
                       ("first+no_runup+ma20", "首次+没涨+MA20"),
                       ("first+no_runup+ma5", "首次+没涨+MA5"), ("first+low60", "首次翻红+低位")):
        r = rows(key)
        s5 = r["f5"]
        print("%-18s %6d | n=%d %+.2f%% 胜%.1f%% PF%.2f | %5.1f%% | %5.1f%%" % (
            label, r["count"], s5["n"], s5["mean"], s5["win"], s5["pf"],
            r["hh5"]["ge3"], r["hh5"]["ge5"]))

    print("\n金叉后第 d 天（相对金叉日收盘，不重叠样本）")
    for d in range(1, 6):
        s = _stat(day_of.get(d) or [])
        print("  D+%d  n=%d  均%+.2f%%  胜%.1f%%" % (d, s["n"], s["mean"], s["win"]))

    if by_year:
        print("\n按年份（fwd5 均值 / 样本）")
        for y in sorted(by_year):
            s = _stat(by_year[y])
            print("  %s  n=%4d  %+5.2f%%  胜%4.1f%%" % (y, s["n"], s["mean"], s["win"]))

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    payload = {
        "built_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "bars": a.bars, "since": since, "codes": codes_n, "signals": sig_n,
        "buckets": {k: rows(k) for k in buckets},
        "after_day": {("D+%d" % d): _stat(day_of.get(d) or []) for d in range(1, 6)},
        "by_year": {y: _stat(v) for y, v in sorted(by_year.items())},
    }
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print("\n产物 → %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
