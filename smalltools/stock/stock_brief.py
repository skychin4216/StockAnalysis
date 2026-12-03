# -*- coding: utf-8 -*-
"""个股快照表（批量）：实时价 / 位置 / 趋势 / 量能 / 基本面 / 主力阶段

一次性需求的产物流转正（2026-10-26）：分析多只票时一眼看全「位置(pos60/dd250)、
均线、量比、换手、PE/PB/市值、净利增速/ROE、主力阶段(mf.stage)」。

用法:
    python smalltools/stock/stock_brief.py sz002050 sh603893 sz300378
    python smalltools/stock/stock_brief.py            # 缺省 7 只（三花/恒立/瑞芯微/鼎捷/税友/影石/移远）

输出: 控制台表格 + data/_stock_brief.json（逐票字段，供二次分析）
数据源: kline_store/新浪兜底(_review_tools._Bars) + 腾讯实时(_sector_quote) +
        东财业绩当日缓存(_board_peg_report.em_perf_map) + 主力阶段(_main_force.detect)
"""
import io
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

DEFAULT_CODES = ["sz002050", "sh601100", "sh603893", "sz300378",
                 "sh603171", "sh688775", "sh603236"]
CODES = [(c, "") for c in DEFAULT_CODES]
OUT = os.path.join(ROOT, "data", "_stock_brief.json")


def pct(a, b):
    return (a / b - 1) * 100 if b else None


def main():
    global CODES
    argv = [a for a in sys.argv[1:] if a and not a.startswith("-")]
    if argv:
        CODES = [(c, "") for c in argv]

    from review.review_tools import _Bars
    from sector.sector_quote import quotes
    from signals.main_force import detect

    bars = _Bars()
    fund = quotes([(c, n, "") for c, n in CODES]) or {}
    perf = {}
    try:
        from market.board_peg_report import em_perf_map
        perf = em_perf_map() or {}
    except Exception as e:  # noqa: BLE001
        print("em_perf 失败:", e)

    rows = []
    for code, name in CODES:
        snaps = bars.snaps(code) or []
        nm = name or (fund.get(code) or {}).get("name") or code
        d = dict(code=code, name=nm, bars=len(snaps))
        if snaps:
            c = snaps[-1]["close"]
            d["date"] = snaps[-1]["date"]
            d["close"] = c
            for n in (5, 20, 60, 120):
                d["r%d" % n] = round(pct(c, snaps[-1 - n]["close"]), 2) if len(snaps) > n else None
            hi60 = max(s["high"] for s in snaps[-60:])
            hi250 = max(s["high"] for s in snaps[-250:])
            d["pos60"] = round(pct(c, hi60), 2)
            d["dd250"] = round(pct(c, hi250), 2)
            ma20 = sum(s["close"] for s in snaps[-20:]) / 20
            ma60 = sum(s["close"] for s in snaps[-60:]) / 60
            d["ma20"] = round(ma20, 2)
            d["ma60"] = round(ma60, 2)
            d["above_ma20"] = c > ma20
            d["above_ma60"] = c > ma60
            try:
                from signals.chip_dist import compute
                ch = compute(snaps[-120:])
                d["avg_cost"] = round(ch.get("avg_cost") or 0, 2)
                d["profit_ratio"] = round(ch.get("profit_ratio") or 0, 1)
            except Exception:  # noqa: BLE001
                pass
            try:
                mf = detect(snaps) or {}
                d["mf"] = mf.get("stage")
                d["mf_conf"] = mf.get("conf")
                d["rsi"] = round(mf.get("rsi") or 0, 1)
                d["boll_pos"] = round(mf.get("boll_pos") or 0, 2)
                d["ma_bull"] = mf.get("ma_bull")
            except Exception:  # noqa: BLE001
                pass
        q = fund.get(code) or {}
        for a, b in (("price", "rt_price"), ("pct", "day_pct"), ("turn", "turnover"),
                     ("pe_ttm", "pe_ttm"), ("pe_static", "pe_static"), ("pb", "pb"),
                     ("mcap_yi", "mcap_yi"), ("vr", "vr")):
            if q.get(a) is not None:
                d[b] = q[a]
        p = perf.get(code) or perf.get(code[2:]) or {}
        for a, b in (("ystz", "rev_yoy"), ("sjltz", "profit_yoy"), ("roe", "roe")):
            if p.get(a) is not None:
                d[b] = p[a]
        rows.append(d)

    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)

    print("%-8s %8s %7s %7s %7s %7s %8s %8s %5s %5s %5s %5s %7s %6s %7s %9s %6s %6s"
          % ("名称", "现价", "日涨", "5日", "20日", "60日", "距60高", "距250高",
             "MA20", "MA60", "量比", "换手", "PE_TTM", "PB", "市值亿", "净利%", "ROE%", "主力"))
    for d in rows:
        print("%-8s %8.2f %6.2f%% %6.1f%% %6.1f%% %6.1f%% %7.1f%% %7.1f%% %5s %5s %5s %5s %7s %6s %7s %9s %6s %6s"
              % (d["name"], d.get("rt_price") or d["close"], d.get("day_pct") or 0,
                 d.get("r5") or 0, d.get("r20") or 0, d.get("r60") or 0,
                 d.get("pos60") or 0, d.get("dd250") or 0,
                 "Y" if d.get("above_ma20") else "N", "Y" if d.get("above_ma60") else "N",
                 d.get("vr"), d.get("turnover"),
                 d.get("pe_ttm"), d.get("pb"), d.get("mcap_yi"),
                 d.get("profit_yoy"), d.get("roe"), d.get("mf")))
    print("\n写", OUT)


if __name__ == "__main__":
    main()
