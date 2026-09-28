# -*- coding: utf-8 -*-
"""持仓/候选股 做T机会与区间扫描（PC 侧，数据源 data/market_data.db）。

目的：对「实仓 + 三大周期选出并持仓的股票」逐只给出当日做T（T+0 高抛低吸）的
机会与价位区间，替代"拍脑袋按几个交易日均值"的不稳定做法：
  - 用技术指标客观定位：SAR(趋势/跟踪轨)、RSI(超买超卖)、MACD、量比/换手、
    ATR(波动弹性，决定做T空间是否足够)
  - 区间算法与 APK TTradeEngine.generateSignals 同构：
      lowZone  = 近 5~7 日低点带（低吸参考）
      highZone = 近 5~7 日高点带（高抛参考）
      支撑 = max(近20低点, MA5·0.985, MA10·0.99) 的钳制
      压力 = min(近20高点, MA5·1.015, MA10·1.01) 的钳制
  - ATR 弹性门槛：做T目标收益需 ≥ 0.5×ATR%，空间不足建议只持不T

输入（三选一）：
  --holdings <csv>   实仓/持仓表：symbol,name,quantity,avg_cost,buy_date,sector
  --codes sh600519,000001  直接逗号分隔代码（exe 或 6位均可）
  --json <file>       {holdings:[{code,name,quantity,cost}]} 结构
输出：控制台表格（或 --json 输出结构）。
用法: python -m autoquant.t_trade_scan --holdings holdings.csv
"""
import argparse
import json
import os
import sqlite3
import sys
from collections import deque

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from technicals import analyze, compute_series, make_tag, annotate_quote, volume_ratio_of

DB_PATH = os.path.join(ROOT, "data", "market_data.db")


# ── 代码标准化 ──────────────────────────────────────────
def to_secid(sym):
    """600519.SH / 600519_SH / 600519 / sh600519 → sh600519"""
    sym = (sym or "").strip().lower().replace(".", "_")
    for pre in ("sh", "sz", "bj"):
        if sym.startswith(pre):
            return sym.replace("_", "")
    sym = sym.split("_")[0]
    if sym.startswith(("60", "68", "90", "51", "58", "56", "50")):
        return "sh" + sym
    if sym.startswith(("00", "30", "12", "15", "16", "18")):
        return "sz" + sym
    return "bj" + sym


# ── 数据读取 ────────────────────────────────────────────
def load_snaps(secid, db_path=DB_PATH, limit=320):
    """market_data.db → 旧→新 日线 dict 列表；无库/无数据返回 []。"""
    if not os.path.exists(db_path):
        return []
    con = sqlite3.connect(db_path)
    try:
        rows = con.execute(
            "select date,open,high,low,close,volume,turnover from kline "
            "where secid=? order by date desc limit ?", (secid, limit)).fetchall()
    finally:
        con.close()
    snaps = []
    for r in reversed(rows):
        snaps.append({"date": r[0], "open": r[1], "high": r[2], "low": r[3],
                      "close": r[4], "volume": r[5] or 0, "turnover": r[6]})
    return snaps


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _median(xs):
    ys = sorted(xs)
    n = len(ys)
    if not n:
        return 0.0
    return ys[n // 2] if n % 2 else (ys[n // 2 - 1] + ys[n // 2]) / 2


def zone(days, snaps):
    lo = [s["low"] for s in snaps[-days:]]
    hi = [s["high"] for s in snaps[-days:]]
    return min(lo), mean(lo), mean(hi), max(hi)


def _trim_stale(snaps):
    """末根成交量远低于常态(如盘中/收盘未完成抓取) → 视为不完整日并回退。
    返回 (snaps, stale_flag)。"""
    vols = [float(s.get("volume") or 0) for s in snaps]
    if len(vols) >= 21 and vols[-1] > 0:
        med = _median([v for v in vols[-21:-1] if v > 0])
        if med > 0 and vols[-1] < med * 0.5:
            return snaps[:-1], True
    return snaps, False


def t_plan(snaps):
    """对一只股票的日线做做T区间测算，返回结构化计划（无数据返回 None）。
    自动剔除末端数据不完整日（量能断崖），保证以完整交易日为基准。"""
    snaps, stale = _trim_stale(snaps)
    if not snaps:
        return None
    last = snaps[-1]
    price = last["close"]
    tech = analyze(snaps)
    if not tech:
        return None
    cur = snaps[-26:]
    closes = [s["close"] for s in cur]
    highs = [s["high"] for s in cur]
    lows = [s["low"] for s in cur]
    vols = [s.get("volume") or 0 for s in cur]
    ma5, ma10, ma20 = mean(closes[-5:]), mean(closes[-10:]), mean(closes[-20:])
    recent_low, recent_high = min(lows), max(highs)
    zone_days = max(5, min(7, int(round(20 * 0.3))))  # v5: 5~7 日区间带
    ll, lh, hh_l, hh = zone(zone_days, cur)           # 低带low/低带mean/高带mean/高带high
    # 支撑 = 近20低点 与 均线下方钳制取稳健位（不放太低）
    support = max(recent_low, ma5 * 0.985, ma10 * 0.99)
    support = min(support, price * 0.985)             # 距现价不超 -1.5%
    if support < recent_low:
        support = recent_low
    resistance = min(recent_high, ma5 * 1.015, ma10 * 1.01)
    resistance = max(resistance, price * 1.005)
    # ATR 弹性（20 日）
    trs = []
    for i in range(1, len(cur)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]),
                 abs(lows[i] - closes[i - 1]))
        trs.append(tr)
    atr_pct = (mean(trs[-20:]) / price * 100) if trs else 0.0
    # SAR 轨（红=下方动态支撑；绿=上方动态压力）
    sr = tech.get("sar") or {}
    sar_arr = compute_series(snaps).get("sar") or []
    sar_now = sar_arr[-1] if sar_arr and sar_arr[-1] else None
    # 现价相对区间
    in_low = price <= lh * 1.003 and price >= ll * 0.995
    in_high = price >= hh_l * 0.997 and price <= hh * 1.005
    vr = volume_ratio_of(snaps)
    tn = last.get("turnover")
    quote_tags = annotate_quote(turnover=tn, volume_ratio=vr)
    # 结论
    dir_up = sr.get("dir") == "UP"
    rsi = tech.get("rsi")
    obs = []
    if dir_up and sar_now:
        obs.append("SAR红↑ 支撑轨 %.2f" % sar_now)
    if not dir_up and sar_now:
        obs.append("SAR绿↓ 压力轨 %.2f" % sar_now)
    if rsi is not None and rsi >= 70:
        obs.append("RSI超买(%.0f) 高位减T" % rsi)
    elif rsi is not None and rsi <= 30:
        obs.append("RSI超卖(%.0f) 低位加T" % rsi)
    mc = tech.get("macd") or {}
    if mc.get("cross") == "gold":
        obs.append("MACD刚金叉")
    elif mc.get("cross") == "dead":
        obs.append("MACD刚死叉")
    # 做T空间是否足够
    low_gap = (price - support) / price * 100
    high_gap = (resistance - price) / price * 100
    enough = atr_pct >= 1.2
    action = []
    if in_high or (dir_up and rsi is not None and rsi >= 68):
        action.append("高抛区：压力 %.2f~%.2f 可减T" % (hh_l, resistance))
    if in_low or (dir_up and rsi is not None and rsi <= 35):
        action.append("低吸区：支撑 %.2f~%.2f 可加T" % (support, ll if ll < support else lh))
    if not action:
        if price <= support * 1.01:
            action.append("回踩支撑 %.2f，可低吸试T" % support)
        elif price >= resistance * 0.99:
            action.append("逼近压力 %.2f，可高抛试T" % resistance)
        else:
            if enough:
                action.append("区间中部，等待回踩支撑/冲压力")
            else:
                action.append("ATR仅%.1f%%，空间不足，不建议做T（持有为主）" % atr_pct)
    plan = {
        "date": last["date"], "stale_trimmed": bool(stale),
        "price": price, "chg_pct": tech.get("chg_pct"),
        "ma": {"ma5": ma5, "ma10": ma10, "ma20": ma20},
        "sar_dir": sr.get("dir"), "sar": sar_now,
        "rsi": rsi, "macd_cross": mc.get("cross"), "obv_up": tech.get("obv_up"),
        "atr_pct": round(atr_pct, 2),
        "support": round(support, 3), "resistance": round(resistance, 3),
        "low_zone": [round(ll, 3), round(lh, 3)],
        "high_zone": [round(hh_l, 3), round(hh, 3)],
        "in_low_zone": bool(in_low), "in_high_zone": bool(in_high),
        "low_gap_pct": round(low_gap, 2), "high_gap_pct": round(high_gap, 2),
        "volume_ratio": round(vr, 2) if vr else None,
        "turnover": tn,
        "tag": make_tag(tech),
        "quote_tags": quote_tags,
        "observations": obs,
        "actions": action,
    }
    return plan


def print_plan(sym, name, pos, p):
    print("=" * 88)
    extra = "  [%s]" % pos if pos else ""
    stale_mark = "  ⚠末根量能不全，基准回退到 %s" % p["date"] if p.get("stale_trimmed") else \
        "  数据截至 %s" % p["date"]
    print("◆ %s %s%s  现价 %.2f  %+.2f%%%s" % (sym, name or "", extra, p["price"],
                                             p["chg_pct"] or 0, stale_mark))
    if p["tag"]:
        print("  技术: %s" % p["tag"])
    if p["quote_tags"]:
        print("  人气: %s" % " | ".join(p["quote_tags"]))
    print("  区间: 低吸带 %.2f~%.2f | 高抛带 %.2f~%.2f" %
          (p["low_zone"][0], p["low_zone"][1], p["high_zone"][0], p["high_zone"][1]))
    print("  支撑 %.2f (距现价 %+.2f%%) | 压力 %.2f (距现价 %+.2f%%) | ATR %.2f%%" %
          (p["support"], -p["low_gap_pct"], p["resistance"], p["high_gap_pct"], p["atr_pct"]))
    for o in p["observations"]:
        print("  · %s" % o)
    for a in p["actions"]:
        print("  ▶ %s" % a)


def main():
    ap = argparse.ArgumentParser(description="持仓做T机会扫描")
    ap.add_argument("--holdings", default=None, help="持仓 csv 路径")
    ap.add_argument("--codes", default=None, help="逗号分隔代码，如 sh600519,000001")
    ap.add_argument("--json", default=None, dest="jsfile", help="持仓 json {holdings:[{code,name,...}]}")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--out-json", default=None, dest="out", help="另存结构化结果")
    args = ap.parse_args()

    items = []  # (secid, display, position_text)
    if args.holdings:
        with open(args.holdings, encoding="utf-8-sig") as f:
            for line in f.read().splitlines()[1:]:
                if not line.strip():
                    continue
                parts = line.split(",")
                if len(parts) < 2:
                    continue
                sym, name = parts[0].strip(), parts[1].strip()
                qty = parts[2] if len(parts) > 2 else ""
                cost = parts[3] if len(parts) > 3 else ""
                pos = ("%s股 成本%s" % (qty, cost)).replace(" 成本 ", " 成本") if qty else ""
                items.append((to_secid(sym), sym, name, pos))
    elif args.codes:
        for c in args.codes.split(","):
            c = c.strip()
            if c:
                items.append((to_secid(c), c, None, ""))
    elif args.jsfile:
        with open(args.jsfile, encoding="utf-8") as f:
            data = json.load(f)
        for h in data.get("holdings", []):
            c = h.get("code") or h.get("symbol")
            if not c:
                continue
            pos = "%s股 成本%s" % (h.get("quantity", ""), h.get("cost", h.get("avg_cost", "")))
            items.append((to_secid(c), c, h.get("name"), pos))
    else:
        ap.error("请提供 --holdings / --codes / --json 之一")

    print("数据源: %s" % args.db)
    plans = []
    for secid, disp, name, pos in items:
        snaps = load_snaps(secid, args.db)
        if not snaps:
            print("-" * 88)
            print("◆ %s %s  无日线数据（DB 无 %s）" % (disp, name or "", secid))
            continue
        p = t_plan(snaps)
        if not p:
            print("-" * 88)
            print("◆ %s %s  数据不足（<30 日）" % (disp, name or ""))
            continue
        print_plan(secid, name, pos, p)
        p["secid"] = secid
        p["name"] = name
        plans.append(p)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(plans, f, ensure_ascii=False, indent=1)
        print("\n已保存: %s" % args.out)


if __name__ == "__main__":
    main()
