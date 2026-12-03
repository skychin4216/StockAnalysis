# -*- coding: utf-8 -*-
"""九转（TD Buy Setup）+ **大盘闸** 抄底信号库（2026-10-25）。

## 为什么要有大盘闸（统计依据，见 docs/经验笔记.md 第 5 条）
`nine_turn.nine_turn_market_bt.py` 全池 719 只 / 2015-2026 实测（TD9 = 连续 9 根 close < close[i-4]）：

    基础 TD9                n=10387  T+5 胜率 53.1%  均 +1.14%  盈亏比 1.30
    上证 MA20 上方（做多）    n= 2089  T+5 胜率 44.6%  均 -0.41%  盈亏比 1.05   ← 负期望
    上证 MA20 下方            n= 8327  T+5 胜率 55.3%  均 +1.53%  盈亏比 1.33
    MA20下 + 指数TD>=7        n= 3088  T+5 胜率 59.1%  均 +1.41%
    MA20下 + 当日跌 1~2%      n= 1201  T+5 胜率 56.1%  均 +2.79%  盈亏比 1.78  ← 赔率最优
    MA20下 + 当日跌 >2%       n=  737  T+5 胜率 57.9%  均 +0.14%  盈亏比 0.75  ← 自由落体，禁

→ 结论：**九转必须挂大盘条件**，"指数在 MA20 下方 + 当日不是自由落体" 才可做；
   MA20 上方负期望直接不做；跌 >2% 虽然胜率高但赔率崩塌，只允许半仓/观望。

## 用法
    python smalltools/nine_turn.nine_turn.py --asof 2026-10-23          # 扫全池
    python smalltools/nine_turn.nine_turn.py --asof 2026-10-23 --gate    # 只看大盘闸
"""
from __future__ import annotations

import argparse
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _snaps_until(snaps, asof):
    """截取 <= asof 的序列（无未来函数）。"""
    out = []
    for s in snaps:
        d = str(s.get("date") or "")[:10]
        if not d or (asof and d > asof):
            break
        out.append(s)
    return out


def _td_count(close):
    """TD 买入结构连续计数（close[i] < close[i-4]）。"""
    n = len(close)
    c = 0
    for i in range(4, n):
        c = c + 1 if close[i] < close[i - 4] else 0
    return c


def _down_streak(close):
    c = 0
    for i in range(1, len(close)):
        c = c + 1 if close[i] < close[i - 1] else 0
    return c


def _ma(close, k):
    if len(close) < k:
        return None
    return sum(close[-k:]) / k


def market_gate(asof, index_secid="sh000001", ma=20, max_day_drop=-3.5,
                require_below_ma=True):
    """大盘闸（2026-10-25 统计口径）。

    返回 {ok, above_ma20, day_chg, ret5, index_td, down_days, detail}
    ok = (指数收盘 < MA20，可关) 且 (当日跌幅 > max_day_drop，默认 -3.5% 排除自由落体)
    """
    from kline.kline_store import load_store
    store = load_store()
    snaps = _snaps_until((store.get(index_secid) or {}).get("snaps") or [], asof)
    if len(snaps) < ma + 6:
        return {"ok": False, "detail": "%s 数据不足(%d根)" % (index_secid, len(snaps)),
                "above_ma20": None, "day_chg": 0.0, "ret5": 0.0,
                "index_td": 0, "down_days": 0}
    close = [_f(s.get("close")) for s in snaps]
    ma_v = _ma(close, ma)
    prev = close[-2] if len(close) >= 2 else 0
    day_chg = (close[-1] / prev - 1) * 100 if prev > 0 else 0.0
    ret5 = (close[-1] / close[-6] - 1) * 100 if len(close) >= 6 and close[-6] > 0 else 0.0
    above = (ma_v is not None and close[-1] >= ma_v)
    td = _td_count(close)
    dn = _down_streak(close)
    ok = (day_chg > max_day_drop) and ((not above) if require_below_ma else True)
    detail = ("指数%s 收%.2f vs MA%d %.2f → %s；当日%+.2f%%；指数TD=%d；连跌%d日"
              % (index_secid, close[-1], ma, ma_v or 0,
                 "MA%d上方(禁做)" % ma if above else "MA%d下方(可做)" % ma,
                 day_chg, td, dn))
    if day_chg <= max_day_drop:
        detail += "；⚠ 当日跌>%.1f%% 自由落体档(禁/仅半仓)" % abs(max_day_drop)
    return {"ok": ok, "above_ma20": above, "day_chg": round(day_chg, 2),
            "ret5": round(ret5, 2), "index_td": td, "down_days": dn,
            "index_close": round(close[-1], 2), "ma": round(ma_v, 2) if ma_v else None,
            "detail": detail, "as_of": str(snaps[-1].get("date"))[:10]}


def scan(asof, pool=None, min_td=9, top_n=6, index_secid="sh000001",
         require_below_ma=True, max_day_drop=-3.5, min_bars=120):
    """扫九转信号 → rows（已过大盘闸；闸不开则 rows 为空）。"""
    from kline.kline_store import load_store
    store = load_store()
    gate = market_gate(asof, index_secid, require_below_ma=require_below_ma,
                       max_day_drop=max_day_drop)
    out = {"as_of": asof, "gate": gate, "rows": [], "n": 0,
           "note": "", "signal_today": []}
    if require_below_ma and not gate.get("ok"):
        out["note"] = "大盘闸未通过 → 不出信号（%s）" % gate.get("detail")
        return out

    codes = pool if pool else [c for c in store
                               if not str(c).startswith(("sh000", "sz399", "sh880", "sh5", "sz15"))]
    rows = []
    for code in codes:
        ent = store.get(code) or {}
        snaps = _snaps_until(ent.get("snaps") or [], asof)
        if len(snaps) < min_bars:
            continue
        close = [_f(s.get("close")) for s in snaps]
        if close[-1] <= 0:
            continue
        td = _td_count(close)
        dn = _down_streak(close)
        if td < min_td and dn < 8:
            continue
        ma20 = _ma(close, 20)
        hi60 = max(close[-60:]) if len(close) >= 60 else max(close)
        rows.append({
            "code": code,
            "name": ent.get("name") or code,
            "td": td,
            "down_streak": dn,
            "close": round(close[-1], 2),
            "pos60": round((close[-1] / hi60 - 1) * 100, 1) if hi60 > 0 else 0.0,
            "above_ma20": (ma20 is not None and close[-1] >= ma20),
            "chg5": round((close[-1] / close[-6] - 1) * 100, 1) if len(close) >= 6 else 0.0,
            "score": min(95, 55 + (td - 9) * 4 + (8 if gate.get("index_td", 0) >= 7 else 0)),
        })
    rows.sort(key=lambda r: (-r["td"], r["pos60"]))
    rows = rows[:top_n]
    for r in rows:
        r["secid"] = r["code"]
        r["reason"] = "九转TD%d" % r.get("td", 0)
    out["rows"] = rows
    out["n"] = len(rows)
    # generate_orders 的直达机制（directField）要求：候选列表 = scored（元组/列表），
    # 直达名单 = signal_today（**dict 列表**，含 secid/code + reason）。缺一不可。
    out["scored"] = [(r["code"], r["score"]) for r in rows]
    out["signal_today"] = rows
    out["note"] = ("九转(TD>=%d)扫描：命中 %d 只；%s" % (min_td, len(rows), gate.get("detail") or ""))
    return out


def main():
    ap = argparse.ArgumentParser(description="九转 + 大盘闸 信号扫描")
    ap.add_argument("--asof", default=None)
    ap.add_argument("--gate", action="store_true", help="只看大盘闸")
    ap.add_argument("--min-td", type=int, default=9)
    ap.add_argument("--top", type=int, default=10)
    a = ap.parse_args()
    asof = a.asof
    if not asof:
        from kline.kline_store import load_store
        store = load_store()
        dates = {str(s.get("date"))[:10] for s in (store.get("sh000001") or {}).get("snaps") or []}
        asof = max(dates)
    if a.gate:
        g = market_gate(asof)
        print("[大盘闸] ok=%s %s" % (g.get("ok"), g.get("detail")))
        return
    res = scan(asof, min_td=a.min_td, top_n=a.top)
    print("[大盘闸] ok=%s %s" % (res["gate"].get("ok"), res["gate"].get("detail")))
    print("[结果] %s" % res["note"])
    for r in res["rows"]:
        print("  %-9s %-8s TD=%2d 连跌%2d 收%7.2f 距60高%+6.1f%%" %
              (r["code"], r["name"], r["td"], r["down_streak"], r["close"], r["pos60"]))


if __name__ == "__main__":
    main()
