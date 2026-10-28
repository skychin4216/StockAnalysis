# -*- coding: utf-8 -*-
"""指数「连续大跌」后的反弹概率统计（2026-10-25 用户经验验证）。

## 用户经验原话
「主力想在大跌之后控盘拉升，永远先拉证券板块，抄底口诀（指数，不是个股）：
 第一天大跌成功率 50%，最多 2-3 层仓位；第二天再大跌成功率可以飙升到 70%；
 连续三天大跌成功率有 90%」

## 本脚本验证什么
把「大跌」量化为指数单日跌幅 ≤ -drop（默认 -1.5%），统计
  · 连续第 1 / 2 / 3 / 4+ 天大跌后，**次日**收涨概率（= 用户说的「成功率」）
  · 次日盘中最高价 > 当日收盘的概率（"能不能摸到反弹"，实操更相关）
  · 次日 / T+3 / T+5 的均值收益与胜率
  · 叠加大盘位置（收盘相对 MA20 / MA60 上下）分层
指数：上证 sh000001 / 深证成指 sz399001 / 创业板指 sz399006 / 科创50 sh000688 / 沪深300 sh000300
（沪深300 自 2013-08 起有数据，2022 年前的事件不覆盖 —— 见输出覆盖区间）

无未来函数：所有信号只用当日及之前数据，次日开盘/收盘才建仓。

用法：
    python smalltools/_index_crash_streak_stats.py
    python smalltools/_index_crash_streak_stats.py --drop 1.0 --start 2010-01-01
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

OUT = os.path.join(ROOT, "data", "_index_crash_streak.json")
INDICES = [("上证", "sh000001"), ("深证成指", "sz399001"), ("创业板指", "sz399006"),
           ("科创50", "sh000688"), ("沪深300", "sh000300")]


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def ma_arr(close, k):
    n = len(close)
    out = [None] * n
    s = 0.0
    for i in range(n):
        s += close[i]
        if i >= k:
            s -= close[i - k]
        if i >= k - 1:
            out[i] = s / k
    return out


def collect(snaps, drop, start):
    """返回 [(k_streak, next_up, touch_up, r1, r3, r5, below_ma20, below_ma60)]"""
    dates = [str(s.get("date") or "")[:10] for s in snaps]
    close = [_f(s.get("close")) for s in snaps]
    high = [_f(s.get("high")) for s in snaps]
    ma20 = ma_arr(close, 20)
    ma60 = ma_arr(close, 60)
    rows = []
    streak = 0
    for i in range(1, len(snaps) - 5):
        d = dates[i]
        if not d or d < start or close[i - 1] <= 0:
            continue
        chg = (close[i] / close[i - 1] - 1) * 100
        streak = streak + 1 if chg <= -drop else 0
        if streak <= 0:
            continue
        if close[i] <= 0 or high[i + 1] <= 0:
            continue
        nxt_up = 1 if close[i + 1] > close[i] else 0
        touch = 1 if high[i + 1] > close[i] else 0
        r = []
        for k in (1, 3, 5):
            r.append((close[i + k] / close[i] - 1) * 100 if close[i + k] > 0 else None)
        rows.append((streak, nxt_up, touch, r[0], r[1], r[2],
                     (ma20[i] is not None and close[i] < ma20[i]),
                     (ma60[i] is not None and close[i] < ma60[i])))
    return rows, (dates[0] if dates else "", dates[-1] if dates else "")


def stat(rows):
    n = len(rows)
    if not n:
        return None
    def win(sel):
        xs = [r[sel] for r in rows if r[sel] is not None]
        if not xs:
            return None, None, None
        return (round(sum(1 for x in xs if x > 0) / len(xs) * 100, 1),
                round(sum(xs) / len(xs), 2), len(xs))
    w1, m1, _ = win(3)
    w3, m3, _ = win(4)
    w5, m5, _ = win(5)
    return {
        "n": n,
        "next_up": round(sum(r[1] for r in rows) / n * 100, 1),
        "touch_up": round(sum(r[2] for r in rows) / n * 100, 1),
        "r1_win": w1, "r1_mean": m1, "r3_win": w3, "r3_mean": m3,
        "r5_win": w5, "r5_mean": m5,
    }


HDR = "%-14s n=%5d | 次日收涨 %5.1f%% | 次日盘中触及 %5.1f%% | 次日均 %+6.2f%% | " \
      "T+3 胜 %5.1f%% 均 %+6.2f%% | T+5 胜 %5.1f%% 均 %+6.2f%%"


def show(tag, s):
    if not s:
        return
    print("  " + HDR % (tag, s["n"], s["next_up"], s["touch_up"], s["r1_mean"] or 0,
                        s["r3_win"] or 0, s["r3_mean"] or 0, s["r5_win"] or 0, s["r5_mean"] or 0))


def broker_check(store):
    """验证用户经验「大跌之后主力一定先拉证券板块」：券商ETF(sh512880) 次日是否跑赢上证。"""
    def cmap(secid):
        snaps = (store.get(secid) or {}).get("snaps") or []
        out = {}
        for p, s in zip(snaps, snaps[1:]):
            c0, c1 = _f(p.get("close")), _f(s.get("close"))
            if c0 > 0:
                out[str(s.get("date"))[:10]] = (c1 / c0 - 1) * 100
        return out, snaps

    i_chg, i_snaps = cmap("sh000001")
    b_chg, b_snaps = cmap("sh512880")
    if not b_chg:
        print("\n券商ETF(sh512880) 数据缺失 → 跳过「先拉证券」验证")
        return
    idates = [str(s.get("date"))[:10] for s in i_snaps]
    ivals = [_f(s.get("close")) for s in i_snaps]
    rows = {}
    streak = 0
    for i in range(1, len(i_snaps) - 1):
        if ivals[i - 1] <= 0:
            continue
        chg = (ivals[i] / ivals[i - 1] - 1) * 100
        streak = streak + 1 if chg <= -1.5 else 0
        if streak <= 0 or streak > 4:
            continue
        nd = idates[i + 1]
        if nd not in b_chg or nd not in i_chg:
            continue
        rows.setdefault(streak, []).append((b_chg[nd], i_chg[nd]))
    print("\n===== 「大跌后先拉证券」验证（次一交易日，券商ETF vs 上证）=====")
    for k in sorted(rows):
        rs = rows[k]
        n = len(rs)
        if n < 10:
            continue
        b_mean = sum(r[0] for r in rs) / n
        i_mean = sum(r[1] for r in rs) / n
        beat = sum(1 for r in rs if r[0] > r[1]) / n * 100
        print("  连跌%d天 n=%4d | 券商次日均 %+6.2f%% | 上证次日均 %+6.2f%% | 券商超额 %+6.2f%% | 券商跑赢 %5.1f%%"
              % (k, n, b_mean, i_mean, b_mean - i_mean, beat))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--drop", type=float, default=1.5, help="大跌阈值（单日跌幅%%），默认 1.5")
    ap.add_argument("--start", default="2008-01-01")
    ap.add_argument("--min-n", type=int, default=15)
    ap.add_argument("--broker", action="store_true", help="额外验证「大跌先拉证券」")
    a = ap.parse_args()

    from _kline_store import load_store
    store = load_store()
    out = {"drop": a.drop, "start": a.start, "indices": {}}

    print("大跌口径：单日跌幅 ≤ -%.1f%%（无未来函数，次日建仓）；start=%s" % (a.drop, a.start))
    for nm, sid in INDICES:
        snaps = (store.get(sid) or {}).get("snaps") or []
        if len(snaps) < 120:
            print("\n== %s == 数据不足（%d 根），跳过" % (nm, len(snaps)))
            continue
        rows, span = collect(snaps, a.drop, a.start)
        print("\n== %s == %s ~ %s · 大跌事件 %d 个" % (nm, span[0], span[1], len(rows)))
        g = {}
        for r in rows:
            k = r[0] if r[0] <= 4 else 4
            g.setdefault("连跌%d天" % k, []).append(r)
            g.setdefault("连跌%d天|MA20下" % k if r[6] else "连跌%d天|MA20上" % k, []).append(r)
            g.setdefault("连跌%d天|MA60下" % k if r[7] else "连跌%d天|MA60上" % k, []).append(r)
        for key in sorted(g):
            s = stat(g[key])
            out["indices"].setdefault(nm, {})[key] = s
            if s and s["n"] >= a.min_n:
                show(key, s)

    # 汇总：所有指数合并（按连续天数）
    print("\n===== 全指数合并（验证「第1天50% / 第2天70% / 第3天90%」）=====")
    merged = {}
    for nm, sid in INDICES:
        snaps = (store.get(sid) or {}).get("snaps") or []
        if len(snaps) < 120:
            continue
        rows, _ = collect(snaps, a.drop, a.start)
        for r in rows:
            k = r[0] if r[0] <= 4 else 4
            merged.setdefault("连跌%d天" % k, []).append(r)
    for key in sorted(merged):
        s = stat(merged[key])
        out.setdefault("merged", {})[key] = s
        show(key, s)

    if a.broker:
        broker_check(store)

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("\n落盘：%s" % OUT)


if __name__ == "__main__":
    main()
