# -*- coding: utf-8 -*-
"""统一做T回测小样本验证：10 只个股 + 10 只 ETF（重点 588170）（2026-12-24）。

与被测生产口径对齐（smalltools/t/rolling_t.py::plan_t + stock_t_profile）：
  · 档位：稳健档 spread=0.01（ETF 0.01 元；个股按 px/0.75 比例换算并取 tick 整数倍，与 plan_t 同式）；
  · 口径：每日以开盘价为基准，高抛=开盘+step/2，回落低吸=高抛-step；
          high≥高抛且 low≤低吸 = 完整一轮；否则若可近价买回（step/2 折价且净利≥50元）记近价买回；
  · 费用：ETF 双边万3×2=0.06%；个股 双边佣金+印花税=0.11%（含最低 6 元）；
  · 前向窗口：最近 120 个交易日；全部本地 kline_store 消毒数据，无未来函数。
输出：data/stats_archive/t_10x10_val_20261224.json
用法：python smalltools/bt/t_10x10_val.py
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, "data", "stats_archive", "t_10x10_val_20261224.json")
ASOF = "2026-12-23"
WINDOW = 120
STOCKS = ["sh600127", "sh601001", "sz002086", "sz000593", "sz002048",
          "sz002123", "sz000333", "sh600519", "sh601225", "sz000568"]
ETFS = ["sh588170", "sh512480", "sz159995", "sh512800", "sh512880",
        "sh515790", "sh512660", "sh512400", "sh515220", "sh512170"]
LOT_ETF = 20000
NOTIONAL_STOCK = 30000.0


def _tick(px):
    return 0.001 if px < 1 else 0.01


def _step(px):
    tick = _tick(px)
    if px < 1:
        return 0.01
    # rolling_t.plan_t：base_step=0.01，高价股按 px/0.75 比例换算并取 tick 整数倍
    return max(2 * tick, round(px * 0.01 / 0.75 / tick) * tick)


def _sim(bars, is_etf):
    n = len(bars)
    first = bars[0]
    px0 = float(first["open"] or first["close"])
    step = _step(px0)
    tick = _tick(px0)
    nd = 3 if tick < 0.01 else 2
    if is_etf:
        lot = LOT_ETF
    else:
        lot = max(100, int(NOTIONAL_STOCK / max(px0, 0.01) / 100) * 100)
    sold = hit = near_hit = skip = 0
    profit = 0.0
    no_high = 0
    for b in bars:
        o, h, l = float(b["open"] or 0), float(b["high"] or 0), float(b["low"] or 0)
        if o <= 0 or h <= 0 or l <= 0:
            continue
        # step 逐日按当时价换算（与 rolling_t.plan_t 同式：ETF 0.01 元；个股 px/0.75 比例取 tick 整数倍）
        tick_d0 = _tick(o)
        day_step = (0.01 if o < 1 else
                    max(2 * tick_d0, round(o * 0.01 / 0.75 / tick_d0) * tick_d0))
        tick_d = _tick(o)
        sell = round(round((o + day_step / 2.0) / tick_d) * tick_d, 3 if tick_d < 0.01 else 2)
        buy = round(round((sell - day_step) / tick_d) * tick_d, 3 if tick_d < 0.01 else 2)
        if h < sell:
            no_high += 1
            continue
        sold += 1
        fee = max(6.0, round(lot * sell * (0.0006 if is_etf else 0.0011), 2))
        if l <= buy:
            hit += 1
            profit += day_step * lot - fee
        else:
            # 近价买回（step/2 折价，净利≥50）
            gap = round(round((day_step / 2.0) / tick_d) * tick_d, 3 if tick_d < 0.01 else 2)
            if gap > 0 and l <= round(sell - gap, 3 if tick_d < 0.01 else 2) \
                    and gap * lot - fee >= 50.0:
                near_hit += 1
                profit += gap * lot - fee
            else:
                skip += 1
    days = sum(1 for b in bars if float(b["open"] or 0) > 0)
    last_px = float(bars[-1].get("close") or px0)
    return {"days": days, "no_high": no_high, "sold": sold, "hit": hit,
            "near_hit": near_hit, "skip": skip,
            "hit_rate_pct": round(100.0 * hit / max(1, days), 1),
            "done_rate_pct": round(100.0 * (hit + near_hit) / max(1, sold), 1),
            "profit": round(profit, 1), "step0": round(_step(last_px), 3), "lot": lot}


def main():
    from kline import kline_store as K
    store = K.load_store_sanitized()[0]
    try:
        etf_doc = json.load(open(os.path.join(ROOT, "data", "etf_kline.json"), encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        etf_doc = {}
    rows = []
    for kind, codes in (("个股", STOCKS), ("ETF", ETFS)):
        for code in codes:
            src = store if kind == "个股" else etf_doc
            raw = (src.get(code) or {}).get("snaps") or []
            if not raw and code in store:
                raw = (store.get(code) or {}).get("snaps") or []
            snaps = [s for s in raw if float(s.get("close") or 0) > 0]
            snaps = [s for s in snaps if str(s.get("date"))[:10] <= ASOF]
            bars = snaps[-WINDOW:]
            if len(bars) < 20:
                rows.append({"code": code, "kind": kind, "error": "日线不足(%d)" % len(bars)})
                continue
            r = _sim(bars, kind == "ETF")
            r.update({"code": code, "kind": kind, "bars": len(bars),
                      "first": str(bars[0].get("date"))[:10], "last": str(bars[-1].get("date"))[:10],
                      "focus": code == "sh588170"})
            rows.append(r)
    focus = next((r for r in rows if r.get("focus")), None)
    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "asof": ASOF, "window": WINDOW,
           "name": "统一做T回测 10个股+10ETF（重点588170）",
           "cmd": "python smalltools/bt/t_10x10_val.py",
           "rows": rows, "focus_588170": focus,
           "summary": {
               "stocks_avg_hit": round(sum(r.get("hit_rate_pct") or 0 for r in rows
                                           if r.get("kind") == "个股") / max(1, len(STOCKS)), 1),
               "etfs_avg_hit": round(sum(r.get("hit_rate_pct") or 0 for r in rows
                                         if r.get("kind") == "ETF") / max(1, len(ETFS)), 1),
               "stocks_total_profit": round(sum(r.get("profit") or 0 for r in rows
                                                if r.get("kind") == "个股"), 1),
               "etfs_total_profit": round(sum(r.get("profit") or 0 for r in rows
                                              if r.get("kind") == "ETF"), 1),
           }}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("=== 做T验证 10个股 + 10ETF（%s 前 %d 日）===" % (ASOF, WINDOW))
    print("%-10s %-4s %5s %5s %6s %6s %6s %8s %6s" % ("代码", "类型", "天数", "卖出", "完整", "近价", "完成率", "净利", "卖飞"))
    for r in rows:
        if r.get("error"):
            print(r); continue
        print("%-10s %-4s %5d %5d %6d %6d %5.1f%% %8.0f %6d" % (
            r["code"], r["kind"], r["days"], r["sold"], r["hit"], r["near_hit"],
            r["done_rate_pct"], r["profit"], r["skip"]))
    print("汇总:", doc["summary"])
    if focus:
        print("588170 重点: hit=%d near=%d skip=%d 完成率=%.1f%% 净利=%.0f 元 (step0=%.3f lot=%d)" % (
            focus["hit"], focus["near_hit"], focus["skip"], focus["done_rate_pct"],
            focus["profit"], focus["step0"], focus["lot"]))
    print("->", OUT)


if __name__ == "__main__":
    main()
