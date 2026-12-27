# -*- coding: utf-8 -*-
"""下载/整理「低波红利 ETF + 高息周期股」1m 分时，供后续做T模拟（2026-12-27）。

名单来源（与 2026-12-26 统计完全同口径）：
  · 12 只红利 ETF：smalltools/dividend/dividend_entry_bt.py::ETF_MAIN
  · 94 只高息池股：smalltools/dividend/dividend_watch.py::POOL_GROUPS

数据源（本机实测可用，均无需外部 xtquant）：
  1) 腾讯 minute/query（web.ifzq.gtimg.cn）：仅当日 242 根 09:30~15:00，
     date= 参数被忽略 → 只抓最新交易日并做返回日期校验，防止污染历史文件。
  2) QMT 本地 60s DAT（D:/QMT/datadir/{SH|SZ}/60/<6位>.DAT）：补足 DAT 覆盖的交易日。

产物：data/minute_history/dividend_t/YYYYMMDD.json（bars 格式与 minute_history 一致）
      data/stats_archive/dividend_minute_fetch.json（清单/覆盖/缺失）
用法：python smalltools/dividend/dividend_minute_fetch.py
"""
from __future__ import print_function

import concurrent.futures
import datetime
import json
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from dividend import dividend_entry_bt as ENTRY   # noqa: E402
from dividend import dividend_watch as WATCH      # noqa: E402
from kline import minute_history_fetch as TX      # noqa: E402

OUT_DIR = os.path.join(ROOT, "data", "minute_history", "dividend_t")
SUMMARY = os.path.join(ROOT, "data", "stats_archive", "dividend_minute_fetch.json")
QMT_DAT = "D:/QMT/datadir/%s/60/%s.DAT"
WORKERS = 8


def universe():
    """返回 {code: (name, group)}，code 为 sh512890 / sh601088 形式。"""
    out = {}
    for c, name, grp in ENTRY.ETF_MAIN:
        out[c] = (name, "ETF-" + grp)
    for grp, txt in WATCH.POOL_GROUPS.items():
        for bare in str(txt).split():
            if len(bare) == 6 and bare.isdigit():
                c = ("sh" if bare[0] in "569" else "sz") + bare
                out.setdefault(c, ("", "高息-" + grp))
    return out


def latest_trading_day():
    st = json.load(open(os.path.join(ROOT, "data", "kline_store.json"), encoding="utf-8"))
    sn = (st.get("sh000001") or {}).get("snaps") or []
    return sn[-1]["date"] if sn else datetime.date.today().strftime("%Y-%m-%d")


def fetch_tencent_day(codes, iso_date, univ):
    day = iso_date.replace("-", "")
    fp = os.path.join(OUT_DIR, day + ".json")
    bars = {}
    if os.path.exists(fp):
        try:
            bars = (json.load(open(fp, encoding="utf-8")).get("bars") or {})
        except Exception:
            bars = {}
    todo = [c for c in codes if len(bars.get(c) or []) < 200]
    print("[tencent] %s 待抓 %d / 总 %d" % (iso_date, len(todo), len(codes)), flush=True)

    def one(c):
        try:
            return c, TX.fetch_one(c, iso_date)
        except Exception:
            return c, []

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for c, seq in ex.map(one, todo):
            if len(seq) >= 100:
                bars[c] = seq
    doc = {"date": iso_date, "ts": time.time(),
           "source": "tencent_minute_query", "bars": bars}
    os.makedirs(OUT_DIR, exist_ok=True)
    tmp = fp + ".tmp"
    json.dump(doc, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, fp)
    return fp, bars


def qmt_dat_days(code):
    """解析 QMT 60s DAT → {YYYYMMDD: [bar,...]}。"""
    bare = code[2:]
    mkt = code[:2].upper()
    p = QMT_DAT % (mkt, bare)
    if not os.path.exists(p) or os.path.getsize(p) < 72:
        return {}
    b = open(p, "rb").read()
    n = (len(b) - 8) // 64
    byday = {}
    for i in range(n):
        off = 8 + i * 64
        t, o, h, l, c = struct.unpack_from("<5i", b, off)
        v = struct.unpack_from("<i", b, off + 24)[0]
        if c <= 0 or v <= 0:
            continue
        dt = datetime.datetime.fromtimestamp(t)
        hhmm = dt.hour * 100 + dt.minute
        if not (930 <= hhmm <= 1500):
            continue
        day = dt.strftime("%Y%m%d")
        byday.setdefault(day, []).append({
            "t": day + ("%02d%02d" % (dt.hour, dt.minute)) + "00",
            "c": c * 0.001, "o": o * 0.001, "h": h * 0.001, "l": l * 0.001,
            "v": float(v),
        })
    return {d: sorted(seq, key=lambda x: x["t"]) for d, seq in byday.items() if len(seq) >= 100}


def merge_qmt_dat(codes):
    """把 QMT 60s DAT 的日期并入 dividend_t/，返回 {day: {code: bars}}。"""
    merged = {}
    for c in codes:
        for day, seq in qmt_dat_days(c).items():
            merged.setdefault(day, {})[c] = seq
    for day, bars in sorted(merged.items()):
        fp = os.path.join(OUT_DIR, day + ".json")
        doc = {"date": "%s-%s-%s" % (day[:4], day[4:6], day[6:]),
               "ts": time.time(), "source": "qmt_dat_60s", "bars": {}}
        if os.path.exists(fp):
            try:
                doc = json.load(open(fp, encoding="utf-8"))
            except Exception:
                pass
        doc.setdefault("bars", {}).update(bars)
        tmp = fp + ".tmp"
        json.dump(doc, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, fp)
    return {d: len(v) for d, v in merged.items()}


def main():
    t0 = time.time()
    univ = universe()
    codes = sorted(univ)
    etf_n = sum(1 for c in codes if c.startswith(("sh5", "sz1")))
    iso = latest_trading_day()
    print("名单 %d 只（ETF %d / 高息股 %d）| 最新交易日 %s" % (
        len(codes), etf_n, len(codes) - etf_n, iso), flush=True)
    fp, bars = fetch_tencent_day(codes, iso, univ)
    qmt = merge_qmt_dat(codes)
    files = sorted(f for f in os.listdir(OUT_DIR) if f.endswith(".json"))
    per_day = {}
    for f in files:
        d = json.load(open(os.path.join(OUT_DIR, f), encoding="utf-8"))
        bb = d.get("bars") or {}
        per_day[f[:8]] = {"codes": len(bb), "bars": sum(len(v) for v in bb.values()),
                          "source": d.get("source")}
    miss = [c for c in codes if len(bars.get(c) or []) < 100]
    summary = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "cmd": "python smalltools/dividend/dividend_minute_fetch.py",
        "universe_n": len(codes), "etf_n": etf_n, "stock_n": len(codes) - etf_n,
        "latest_day": iso, "out_dir": os.path.relpath(OUT_DIR, ROOT),
        "files": per_day, "qmt_dat_added": qmt,
        "tencent_missing": miss,
        "conclusion": ("红利 ETF+高息池 %d 只已落 1m 分时：腾讯最新交易日 %s %d 只×242 根，"
                       "QMT DAT 补足 %s；腾讯 date= 参数被忽略故历史日不可回溯。"
                       % (len(codes), iso, len(codes) - len(miss),
                          "/".join("%s(%d只)" % (k, v) for k, v in qmt.items()) or "无")),
        "duration_s": round(time.time() - t0, 1),
    }
    os.makedirs(os.path.dirname(SUMMARY), exist_ok=True)
    json.dump(summary, open(SUMMARY, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("完成 %.1fs | 落盘 %s" % (summary["duration_s"], OUT_DIR))
    print("逐日:", json.dumps(per_day, ensure_ascii=False))
    print("腾讯缺失 %d 只: %s" % (len(miss), miss[:12]))
    print("summary ->", SUMMARY)


if __name__ == "__main__":
    main()
