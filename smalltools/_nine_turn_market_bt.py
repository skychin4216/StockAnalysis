# -*- coding: utf-8 -*-
"""九转 / 连跌 + **大盘条件** → 个股短线正确率（2026-10-25 用户需求）。

## 用户原话
「我们有一个算法是九转信号，9连跌或者8连跌+收红十字星 可能有反弹，但是这个需要参考大盘，
 所以这个 Pipeline 一定要加上大盘的行情 —— 重新实现再统计一下这样条件满足之后做短线的正确率」

## 本脚本回答什么
1. 个股出现「9 连跌（TD 九转）」或「8 连跌 + 红十字星」后，做短线（T+1/T+3/T+5）胜率/期望到底多少？
2. **叠加大盘状态后**胜率是否显著变化（= 大盘条件值不值得做成 Pipeline 硬闸）？
3. 哪一档大盘状态才是真正的「可以做」档位。

## 信号口径（无未来函数，只用 t 及之前的数据）
- TD9  : `close[i] < close[i-4]` 连续计数 `td>=9`（经典 TD Buy Setup，同 `_oversold_relax.td_count`）
- TD7  : 同上 `td>=7`（对照，用户口径「连跌7天以上」）
- D8X  : 连续 8 根收盘下跌（`close[j] < close[j-1]`, j=i-7..i）
         **且当日红十字星**：实体 `|close-open| <= 0.30*range`、`close >= open`、`range/prev_close <= 3.5%`
- D8   : 只要求 8 连跌（不带星，看「星」到底有没有额外价值）

## 大盘条件（信号日当日，分别用上证 sh000001 / 创业板 sz399006）
- 当日涨跌档：跌>1% / 跌0~1% / 涨0~1% / 涨>1%
- 指数 5 日累计：涨 / 跌
- 指数相对 MA20：上方 / 下方
- 指数连跌天数：>=2 / <2
- 指数自身 TD 计数：>=7（大盘也超卖）

## 前向收益
`fwd_k = close[i+k]/close[i]-1`，k∈{1,3,5}；`dd5 = min(low[i+1..i+5])/close[i]-1`（持有期最大浮亏）。
同一只票信号重叠时 5 个交易日内不重复计（冷却窗口）。

用法：
    python smalltools/_nine_turn_market_bt.py                 # 全量
    python smalltools/_nine_turn_market_bt.py --start 2015-01-01
    python smalltools/_nine_turn_market_bt.py --min-n 50      # 只打印样本>=50 的分档
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

OUT = os.path.join(ROOT, "data", "_nine_turn_market_bt.json")
FWD = (1, 3, 5)
COOL = 5


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _is_index(secid):
    s = str(secid)
    return s.startswith(("sh000", "sz399", "sh880"))


def td_arr(close):
    """TD 买入结构连续计数（close[i] < close[i-4]）。"""
    n = len(close)
    td = [0] * n
    for i in range(4, n):
        if close[i] < close[i - 4]:
            td[i] = td[i - 1] + 1 if td[i - 1] < 30 else 30
        else:
            td[i] = 0
    return td


def down_arr(close):
    n = len(close)
    d = [0] * n
    for i in range(1, n):
        d[i] = d[i - 1] + 1 if close[i] < close[i - 1] else 0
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


def index_ctx(snaps):
    """指数：日期 → 当日涨跌 / 5日 / MA20 上下 / 连跌天数 / TD计数。"""
    dates = [str(s.get("date") or "")[:10] for s in snaps]
    close = [_f(s.get("close")) for s in snaps]
    td = td_arr(close)
    dn = down_arr(close)
    ma20 = ma_arr(close, 20)
    ctx = {}
    for i in range(6, len(snaps)):
        d = dates[i]
        if not d or close[i - 1] <= 0:
            continue
        ctx[d] = {
            "chg": (close[i] / close[i - 1] - 1) * 100,
            "ret5": (close[i] / close[i - 5] - 1) * 100 if close[i - 5] > 0 else 0.0,
            "above_ma20": (ma20[i] is not None and close[i] >= ma20[i]),
            "down_days": dn[i],
            "td": td[i],
        }
    return ctx


def is_doji_red(s, prev_close):
    """红十字星：小实体偏阳 + 振幅不夸张。"""
    o, h, l, c = _f(s.get("open")), _f(s.get("high")), _f(s.get("low")), _f(s.get("close"))
    rng = h - l
    if rng <= 0 or prev_close <= 0:
        return False
    body = abs(c - o)
    return (body <= 0.30 * rng) and (c >= o) and (rng / prev_close <= 0.035)


def scan(store, start, min_bars=40):
    """返回 [(sig, code, name, date, ex, dd5, r1, r3, r5)]"""
    evs = []
    for code, ent in (store or {}).items():
        if _is_index(code):
            continue
        snaps = (ent or {}).get("snaps") or []
        if len(snaps) < min_bars + 6:
            continue
        name = (ent or {}).get("name") or code
        dates = [str(s.get("date") or "")[:10] for s in snaps]
        close = [_f(s.get("close")) for s in snaps]
        low = [_f(s.get("low")) for s in snaps]
        high = [_f(s.get("high")) for s in snaps]
        td = td_arr(close)
        dn = down_arr(close)
        last = -99
        for i in range(10, len(snaps) - COOL):
            d = dates[i]
            if not d or d < start or close[i] <= 0:
                continue
            sig = None
            if td[i] >= 9:
                sig = "TD9"
            elif td[i] >= 7:
                sig = "TD7"
            if dn[i] >= 8 and is_doji_red(snaps[i], close[i - 1]):
                sig = "D8X" if sig is None else sig + "+D8X"
            elif dn[i] >= 8 and sig is None:
                sig = "D8"
            if not sig:
                continue
            if i - last < COOL:
                continue
            last = i
            base = close[i]
            hi = max(high[i + 1:i + 6]) if i + 5 < len(snaps) else 0
            lo = min(low[i + 1:i + 6]) if i + 5 < len(snaps) else 0
            if hi <= 0 or lo <= 0:
                continue
            out = [(sig, code, name, d, (hi / base - 1) * 100, (lo / base - 1) * 100)]
            r = []
            for k in FWD:
                r.append((close[i + k] / base - 1) * 100 if i + k < len(snaps) else None)
            out.append(tuple(r))
            evs.append(out)
    return evs


def stat(rows):
    """rows = [(maxex, dd5, r1, r3, r5)]"""
    n = len(rows)
    if not n:
        return None
    def wk(idx):
        xs = [r[idx] for r in rows if r[idx] is not None]
        if not xs:
            return None
        pos = [x for x in xs if x > 0]
        neg = [x for x in xs if x <= 0]
        return {
            "n": len(xs),
            "win": round(len(pos) / len(xs) * 100, 1),
            "mean": round(sum(xs) / len(xs), 2),
            "med": round(sorted(xs)[len(xs) // 2], 2),
            "pl": round((sum(pos) / len(pos)) / abs(sum(neg) / len(neg)), 2)
            if pos and neg and sum(neg) != 0 else None,
        }
    return {
        "n": n,
        "fwd1": wk(2), "fwd3": wk(3), "fwd5": wk(4),
        "maxex": round(sum(r[0] for r in rows) / n, 2),
        "maxex_pos": round(sum(1 for r in rows if r[0] > 0) / n * 100, 1),
        "dd5_med": round(sorted(r[1] for r in rows)[n // 2], 2),
    }


def fmt(tag, s):
    if not s:
        return None
    f = s["fwd5"] or {}
    f1 = s["fwd1"] or {}
    f3 = s["fwd3"] or {}
    return ("%-24s n=%5d | T+1 胜%5.1f%% 均%+6.2f%% | T+3 胜%5.1f%% 均%+6.2f%% | "
            "T+5 胜%5.1f%% 均%+6.2f%% 盈亏比%s | 5日最高均%+6.2f%%(>0占%5.1f%%) 回撤中位%+6.2f%%"
            % (tag, s["n"], f1.get("win", 0), f1.get("mean", 0),
               f3.get("win", 0), f3.get("mean", 0),
               f.get("win", 0), f.get("mean", 0),
               ("%.2f" % f["pl"]) if f.get("pl") else "—",
               s["maxex"], s["maxex_pos"], s["dd5_med"]))


def combo(evs, idx, min_n=30):
    """TD9 与大条件的**联合档**（给 Pipeline 定硬闸参数用）。"""
    print("\n===== TD9 联合档（上证条件同时满足）=====")
    buckets = {
        "TD9|MA20下": lambda c: (not c["above_ma20"]),
        "TD9|MA20上": lambda c: c["above_ma20"],
        "TD9|MA20下+指数TD>=7": lambda c: (not c["above_ma20"]) and c["td"] >= 7,
        "TD9|MA20下+指数TD<7": lambda c: (not c["above_ma20"]) and c["td"] < 7,
        "TD9|MA20下+当日跌1~2": lambda c: (not c["above_ma20"]) and -2 <= c["chg"] < -1,
        "TD9|MA20下+当日跌>2": lambda c: (not c["above_ma20"]) and c["chg"] < -2,
        "TD9|MA20下+当日涨": lambda c: (not c["above_ma20"]) and c["chg"] >= 0,
        "TD9|MA20下+指数连跌>=2": lambda c: (not c["above_ma20"]) and c["down_days"] >= 2,
    }
    g = {k: [] for k in buckets}
    for (sig, code, name, d, mx, dd), rr in evs:
        if sig != "TD9":
            continue
        c = idx.get(d)
        if not c:
            continue
        rec = (mx, dd, rr[0], rr[1], rr[2])
        for k, fn in buckets.items():
            try:
                if fn(c):
                    g[k].append(rec)
            except Exception:                       # noqa: BLE001
                pass
    out = {}
    for k in buckets:
        s = stat(g[k])
        out[k] = s
        if s and s["n"] >= min_n:
            print("  " + fmt(k, s))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--combo", action="store_true", help="额外输出 TD9 联合档")
    a = ap.parse_args()

    from _kline_store import load_store
    store = load_store()
    print("行情库 %d 只 · start=%s · 冷却 %d 日" % (len(store), a.start, COOL))

    idx = {}
    for nm, sid in (("上证", "sh000001"), ("创业板", "sz399006")):
        snaps = (store.get(sid) or {}).get("snaps") or []
        idx[nm] = index_ctx(snaps)
        print("  指数 %s 覆盖 %d 个交易日" % (nm, len(idx[nm])))

    evs = scan(store, a.start)
    print("信号事件 %d 个（含重复信号类型组合）" % len(evs))

    groups = {}
    for (sig, code, name, d, mx, dd), rr in evs:
        rec = (mx, dd, rr[0], rr[1], rr[2])
        groups.setdefault(("信号", sig), []).append(rec)
        for nm in idx:
            c = idx[nm].get(d)
            if not c:
                continue
            chg = c["chg"]
            bands = ("跌>2" if chg < -2 else "跌1~2" if chg < -1 else
                     "跌0~1" if chg < 0 else "涨0~1" if chg <= 1 else "涨>1")
            groups.setdefault(("信号x%s当日" % nm, "%s|%s" % (sig, bands)), []).append(rec)
            groups.setdefault(("信号x%s5日" % nm,
                               "%s|%s" % (sig, "5日涨" if c["ret5"] > 0 else "5日跌")), []).append(rec)
            groups.setdefault(("信号x%sMA20" % nm,
                               "%s|%s" % (sig, "MA20上" if c["above_ma20"] else "MA20下")), []).append(rec)
            groups.setdefault(("信号x%s连跌" % nm,
                               "%s|%s" % (sig, "指数连跌>=2" if c["down_days"] >= 2 else "指数连跌<2")), []).append(rec)
            groups.setdefault(("信号x%sTD" % nm,
                               "%s|%s" % (sig, "指数TD>=7" if c["td"] >= 7 else "指数TD<7")), []).append(rec)

    out = {}
    dims = ["信号"]
    for nm in idx:
        dims += ["信号x%s当日" % nm, "信号x%s5日" % nm,
                 "信号x%sMA20" % nm, "信号x%s连跌" % nm, "信号x%sTD" % nm]
    for dim in dims:
        subs = [k for k in groups if k[0] == dim]
        if not subs:
            continue
        print("\n== %s ==" % dim)
        for key in sorted(subs):
            s = stat(groups[key])
            out["%s|%s" % key] = s
            if s and s["n"] >= a.min_n:
                print("  " + fmt(key[1], s))

    print("\n===== 关键对照（T+5 胜率）=====")
    for dim in dims[1:]:
        subs = sorted({k[1].split("|")[-1] for k in groups if k[0] == dim})
        line = []
        for band in subs:
            for k in groups:
                if k[0] == dim and k[1].split("|")[-1] == band:
                    s = stat(groups[k])
                    if s and s["n"] >= a.min_n and s["fwd5"]:
                        line.append("%s=%s%%(n%d)" % (band, s["fwd5"]["win"], s["n"]))
        if line:
            print("  %-12s %s" % (dim, "  ".join(sorted(set(line)))))

    if a.combo and "上证" in idx:
        out["_combo"] = combo(evs, idx["上证"], a.min_n)

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"start": a.start, "cool": COOL, "events": len(evs), "groups": out},
                  f, ensure_ascii=False, indent=1)
    print("\n落盘：%s" % OUT)


if __name__ == "__main__":
    main()
