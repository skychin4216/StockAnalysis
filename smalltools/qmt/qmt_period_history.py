# -*- coding: utf-8 -*-
"""QMT 高周期历史（60分钟 / 120分钟 / 30分钟 / 日K）请求与 120m 合成（2026-12-19）。

背景：TrendScore 手册需要 120 分钟 K，系统原来只有 1m 分时 + 日 K。
QMT `ContextInfo.get_market_data2(period=...)` 原生支持 1m/5m/15m/30m/1h/1d/1w/1mon，
**没有原生 120m** → 用 QMT 导出的 1h（60分钟）2 根合成 1 根 120m（上午 10:30+11:30，下午 14:00+15:00）。

链路：
  PC 本脚本 --request → data/qmt_bridge/period_history_request.json (status=pending)
  → QMT 内置策略 WBO `_fetch_period_history` 用 get_market_data2 拉取
  → data/qmt_bridge/period_history_export.json {periods: {period: {code: [bars]}}}
  → PC 本脚本 --build → data/period_history/{period}.json + 120m.json

用法：
  python smalltools/qmt/qmt_period_history.py --request --from-holdings --period 1h
  python smalltools/qmt/qmt_period_history.py --build            # 导出生效后转存 + 合成 120m
  python smalltools/qmt/qmt_period_history.py --status
  python smalltools/qmt/qmt_period_history.py --selftest         # 120m 合成自检
  python smalltools/qmt/qmt_period_history.py --request --from-etf --period etfiopv1d
      # ETF IOPV（meta 4011，OHLC=IOPV 净值估值）：QMT 官方支持 etfiopv1d/etfiopv1m（另有 hfiopv 高频）；
      # 实时折溢价 PC 侧已用腾讯 f78/f77（见 market/index_valuation.py），QMT 历史 IOPV 仅作回测/对照。
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
BR = os.path.join(ROOT, "data", "qmt_bridge")
REQ = os.path.join(BR, "period_history_request.json")
EXP = os.path.join(BR, "period_history_export.json")
OUT_DIR = os.path.join(ROOT, "data", "period_history")
PERIODS = ("1h", "60m", "30m", "15m", "5m", "1d", "etfiopv1d", "etfiopv1m")


def to_qmt(code):
    c = str(code or "").strip()
    if "." in c:
        return c.upper()
    digits = "".join(ch for ch in c if ch.isdigit())[-6:]
    if len(digits) < 6:
        return ""
    low = c.lower()
    if low.startswith("sh") or low.startswith("sz") or low.startswith("bj"):
        mkt = low[:2].upper()
    else:
        mkt = "SH" if digits[0] in "569" else ("BJ" if digits[0] in "48" else "SZ")
    return digits + "." + mkt


def _etf_codes_from_holdings():
    out = []
    try:
        if TOOLS not in sys.path:
            sys.path.insert(0, TOOLS)
        from util.stock_filter import is_etf as _is_etf
        for h in json.load(open(os.path.join(ROOT, "data", "holdings.json"),
                                encoding="utf-8")) or []:
            c = str(h.get("code") or "")
            if not _is_etf(c):
                continue
            q = to_qmt(c)
            if q and q not in out:
                out.append(q)
    except Exception:  # noqa: BLE001
        pass
    return out


def _codes_from_patrol():
    """做T巡诊记录里出现过的股票（data/apk_picks/t_recs.jsonl）→ QMT 码。"""
    out = []
    try:
        for ln in open(os.path.join(ROOT, "data", "apk_picks", "t_recs.jsonl"),
                       encoding="utf-8"):
            ln = ln.strip()
            if not ln:
                continue
            try:
                o = json.loads(ln)
            except ValueError:
                continue
            q = to_qmt(o.get("stock_code"))
            if q and q not in out and q[:6].isdigit():
                out.append(q)
    except Exception:  # noqa: BLE001
        pass
    return out


def _codes_from_holdings():
    out = []
    try:
        for h in json.load(open(os.path.join(ROOT, "data", "holdings.json"),
                                encoding="utf-8")) or []:
            q = to_qmt(h.get("code"))
            if q and q not in out:
                out.append(q)
    except Exception:  # noqa: BLE001
        pass
    return out


def _read_export():
    try:
        return json.load(open(EXP, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


def request(codes, period="1h", start="20240101", end="", limit=200):
    """写周期历史请求（多任务队列，QMT 运行时由 WBO 逐 job 拉取）。

    period 支持 QMT 周期：1m/5m/15m/30m/1h/1d/1w/1mon + ETF IOPV 专用 etfiopv1d/etfiopv1m
    （meta 4011，OHLC=IOPV）。jobs 队列可同时排队：etfiopv1d / 1h / 5m 等，互不覆盖。
    """
    period = str(period or "1h")
    if period == "60m":
        period = "1h"   # QMT 文档周期名为 1h（60m 为旧别名）
    qs = []
    for c in codes or []:
        q = to_qmt(c)
        if q and q not in qs:
            qs.append(q)
    if not qs:
        print("没有有效代码（--codes / --from-holdings / --from-etf）")
        return None
    try:
        old = json.load(open(REQ, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        old = {}
    jobs = []
    if isinstance(old.get("jobs"), list):
        jobs = [dict(j) for j in old["jobs"] if isinstance(j, dict) and not j.get("done")]
    elif old.get("status") == "pending" and old.get("period"):
        jobs = [{"period": str(old.get("period")), "codes": list(old.get("codes") or []),
                 "start": str(old.get("start") or "20240101"),
                 "end": str(old.get("end") or ""), "limit": int(old.get("limit") or 200)}]
    # 同周期合并代码（追加不丢），不同周期各自一个 job
    found = None
    for j in jobs:
        if str(j.get("period") or "") == period:
            found = j
            break
    if found is not None:
        for q in qs:
            if q not in (found.get("codes") or []):
                found.setdefault("codes", []).append(q)
    else:
        jobs.append({"period": period, "codes": qs, "start": str(start or "20240101"),
                     "end": str(end or ""), "limit": int(limit)})
    doc = {"status": "pending", "period": period, "codes": qs,
           "start": str(start or "20240101"), "end": str(end or ""),
           "limit": int(limit), "jobs": jobs, "ts": time.time()}
    os.makedirs(BR, exist_ok=True)
    tmp = REQ + ".tmp"
    json.dump(doc, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, REQ)
    print("已排队 QMT %s 历史：本批 %d 只（队列共 %d 个 job：%s）→ %s"
          % (period, len(qs), len(jobs),
             ", ".join("%s(%d)" % (j.get("period"), len(j.get("codes") or [])) for j in jobs), REQ))
    return doc


def bars_to_120m(bars):
    """1h(60m) bars → 120m bars：按日分上午(<=11:30)/下午(>11:30)两段合成。"""
    by_day = {}
    for b in bars or []:
        t = str(b.get("t") or "")
        dg = "".join(ch for ch in t if ch.isdigit())
        if len(dg) < 12:
            continue
        day, hhmm = dg[:8], dg[8:12]
        half = 0 if hhmm <= "1130" else 1
        by_day.setdefault((day, half), []).append((hhmm, b))
    out = []
    for (day, half) in sorted(by_day):
        seq = sorted(by_day[(day, half)], key=lambda x: x[0])
        bs = [b for _, b in seq]
        try:
            o = float(bs[0].get("o") if bs[0].get("o") is not None else bs[0].get("c") or 0)
            c = float(bs[-1].get("c") or 0)
            h = max(float(b.get("h") or b.get("c") or 0) for b in bs)
            l = min(float(b.get("l") or b.get("c") or 0) for b in bs)
            v = sum(float(b.get("v") or 0) for b in bs)
        except (TypeError, ValueError):
            continue
        if c <= 0:
            continue
        end_hhmm = "1130" if half == 0 else "1500"
        out.append({"t": day + end_hhmm, "o": o, "h": h, "l": l, "c": c, "v": v})
    return out


def build(periods=None, write_120m=True):
    """读 period_history_export.json → data/period_history/{period}.json + 120m.json。

    periods=None 时转换导出中全部周期（1h/5m/etfiopv1d…）。
    """
    doc = _read_export()
    pdoc = doc.get("periods") or {}
    os.makedirs(OUT_DIR, exist_ok=True)
    written = {}
    src_1h = None
    plist = list(pdoc.keys()) if periods is None else list(periods)
    for period in plist + (["1h"] if "1h" not in plist else []):
        bars_map = pdoc.get(period) or {}
        if not bars_map:
            continue
        asof = ""
        for arr in bars_map.values():
            if arr:
                d = str((arr[-1] or {}).get("t") or "")[:8]
                if d > asof:
                    asof = d
        path = os.path.join(OUT_DIR, period + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"asof": asof, "period": period, "n": len(bars_map),
                       "bars": bars_map}, f, ensure_ascii=False)
        written[period] = {"n": len(bars_map), "asof": asof, "path": path}
        if period == "1h":
            src_1h = bars_map
    if write_120m and src_1h:
        m120 = {}
        asof = ""
        for code, arr in src_1h.items():
            out = bars_to_120m(arr)
            if out:
                m120[code] = out
                d = str(out[-1]["t"])[:8]
                if d > asof:
                    asof = d
        path = os.path.join(OUT_DIR, "120m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"asof": asof, "period": "120m", "source": "1h*2",
                       "n": len(m120), "bars": m120}, f, ensure_ascii=False)
        written["120m"] = {"n": len(m120), "asof": asof, "path": path}
    return written


def status():
    doc = _read_export()
    pdoc = doc.get("periods") or {}
    print("导出文件 %s 更新 %s" % (
        EXP, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(doc.get("ts") or 0))
        if doc else "（不存在）"))
    for period, mp in pdoc.items():
        lens = [len(v) for v in mp.values() if v]
        last = max((str((v[-1] or {}).get("t") or "") for v in mp.values() if v), default="")
        print("  %-4s %d 只 | 中位根数 %s | 末根 %s" % (
            period, len(mp), sorted(lens)[len(lens) // 2] if lens else 0, last))
    if os.path.isfile(REQ):
        r = json.load(open(REQ, encoding="utf-8"))
        print("请求队列：status=%s period=%s codes=%d start=%s" % (
            r.get("status"), r.get("period"), len(r.get("codes") or []), r.get("start")))
    for period in ("1h", "120m"):
        fp = os.path.join(OUT_DIR, period + ".json")
        if os.path.isfile(fp):
            d = json.load(open(fp, encoding="utf-8"))
            print(" 本地 %s: %d 只 asof=%s" % (fp, d.get("n", 0), d.get("asof")))


def selftest():
    bars = [
        {"t": "20261218093000", "o": 10, "h": 10.2, "l": 9.9, "c": 10.1, "v": 100},
        {"t": "20261218103000", "o": 10.1, "h": 10.5, "l": 10.0, "c": 10.4, "v": 200},
        {"t": "20261218113000", "o": 10.4, "h": 10.6, "l": 10.2, "c": 10.3, "v": 150},
        {"t": "20261218140000", "o": 10.3, "h": 10.4, "l": 10.1, "c": 10.2, "v": 80},
        {"t": "20261218150000", "o": 10.2, "h": 10.7, "l": 10.15, "c": 10.6, "v": 120},
    ]
    out = bars_to_120m(bars)
    assert len(out) == 2, out
    m, a = out
    assert m["t"] == "202612181130" and abs(m["o"] - 10) < 1e-9 and abs(m["h"] - 10.6) < 1e-9 \
        and abs(m["l"] - 9.9) < 1e-9 and abs(m["c"] - 10.3) < 1e-9 and abs(m["v"] - 450) < 1e-9, m
    assert a["t"] == "202612181500" and abs(a["c"] - 10.6) < 1e-9 and abs(a["v"] - 200) < 1e-9, a
    print("120m 合成自检 OK：", json.dumps(out, ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser(description="QMT 60m/120m/30m/日K 历史请求 + 120m 合成")
    ap.add_argument("--request", action="store_true")
    ap.add_argument("--codes", default="")
    ap.add_argument("--from-holdings", action="store_true")
    ap.add_argument("--from-etf", action="store_true", help="只请求持仓中的 ETF（配合 --period etfiopv1d/1m）")
    ap.add_argument("--from-patrol", action="store_true", help="并入做T巡诊记录里的股票（t_recs.jsonl）")
    ap.add_argument("--period", default="1h", choices=list(PERIODS))
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default="")
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.status:
        status()
        return 0
    if a.build:
        written = build()
        if not written:
            print("无 QMT 周期历史导出（period_history_export.json 为空或尚未拉取）")
            return 1
        for k, v in written.items():
            print("写出 %s: %d 只 asof=%s → %s" % (k, v["n"], v["asof"], v["path"]))
        return 0
    if a.request:
        codes = [c.strip() for c in a.codes.split(",") if c.strip()]
        if a.from_holdings and not a.from_etf:
            codes += _codes_from_holdings()
        if a.from_etf:
            codes += _etf_codes_from_holdings()
        if a.from_patrol:
            codes += _codes_from_patrol()
        if not request(codes, a.period, a.start, a.end, a.limit):
            return 1
        print("QMT 运行时自动回补（WBO 每轮取数）；随后 --build 转存并合成 120m")
        return 0
    status()
    return 0


if __name__ == "__main__":
    sys.exit(main())
