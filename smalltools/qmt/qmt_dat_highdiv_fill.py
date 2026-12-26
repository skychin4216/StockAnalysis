# -*- coding: utf-8 -*-
"""从 QMT 本地 DAT 日线补齐高息池缺席票，并按东财送转记录还原前复权口径（2026-12-24）。

背景：高息池 `dividend_watch.POOL_GROUPS` 94 只里 34 只不在 `data/kline_store.json`；
其中 28 只在 `D:/QMT/datadir/{SH,SZ}/86400/*.DAT` 有本地日线，6 只 QMT 客户端未下载。
DAT 是不复权原始价，直接写进 store 会与全池 `*_raw_qcf` 前复权口径冲突，
故用 `kline.kline_rebuild.rebuild_qcf` + `data/cache/_div_xdg_cache.json` 还原连续前复权，
再原子写回 store 并重建分片。

用法：
  python smalltools/qmt/qmt_dat_highdiv_fill.py            # dry-run
  python smalltools/qmt/qmt_dat_highdiv_fill.py --apply    # 写回 + 重建分片
"""
import argparse
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for path in (TOOLS, ROOT):
    if path not in sys.path:
        sys.path.insert(0, path)

from kline import kline_rebuild as KR
from kline import kline_store as KS
from qmt import qmt_dat_import as QD

COVERAGE_JSON = os.path.join(ROOT, "data", "stats_archive", "high_dividend_store_coverage.json")
STORE_PATH = os.path.join(ROOT, "data", "kline_store.json")
REPORT_JSON = os.path.join(ROOT, "data", "stats_archive", "qmt_highdiv_backfill.json")


def load_missing_codes():
    doc = json.load(open(COVERAGE_JSON, encoding="utf-8"))
    return list(doc.get("missing_codes") or [])


def dat_to_qcf_snaps(code):
    """QMT DAT 原始日线 → 与 store 同口径的前复权 snaps。"""
    raw_rows = QD.parse_dat(code)
    if not raw_rows:
        return [], 0
    bare = code[2:]
    xdg = KR.xdg_records().get(bare) or []
    raw_map = {r["date"]: [r["open"], r["close"], r["high"], r["low"], r["volume"]]
               for r in raw_rows}
    qcf_close = KR.rebuild_qcf(raw_map, xdg)
    snaps = []
    bad = 0
    prev = 0.0
    for row in raw_rows:
        day = row["date"]
        close = float(qcf_close.get(day) or row["close"])
        src_close = float(row["close"])
        if close <= 0 or src_close <= 0:
            bad += 1
            continue
        ratio = close / src_close
        high = max(close, float(row["high"]) * ratio)
        low = min(close, float(row["low"]) * ratio)
        if prev > 0 and (close / prev > 1.21 or close / prev < 0.79):
            bad += 1
            continue
        snaps.append({"date": day, "open": round(float(row["open"]) * ratio, 4),
                      "close": round(close, 4), "high": round(high, 4),
                      "low": round(low, 4), "volume": float(row["volume"]),
                      "changePct": round((close / prev - 1) * 100, 2) if prev > 0 else 0.0,
                      "turnover": 0.0})
        prev = close
    return snaps, bad


def main():
    ap = argparse.ArgumentParser(description="QMT DAT 补齐高息池缺席票（前复权口径）")
    ap.add_argument("--apply", action="store_true", help="写回 kline_store 并重建分片")
    args = ap.parse_args()

    missing = load_missing_codes()
    patched = {}
    no_dat = []
    skipped = []
    for code in missing:
        snaps, bad = dat_to_qcf_snaps(code)
        if not snaps:
            no_dat.append(code)
            continue
        patched[code] = {"name": "", "src": "qmt_raw_qcf", "snaps": snaps}
        skipped.append({"code": code, "bars": len(snaps), "filtered": bad,
                        "first": snaps[0]["date"], "last": snaps[-1]["date"]})

    print("缺席 %d 只 → QMT DAT 可补 %d 只、QMT 无 DAT %d 只" % (len(missing), len(patched), len(no_dat)))
    print("QMT 无 DAT:", ",".join(no_dat))
    for row in skipped:
        print("  %-10s %4d 根 %s ~ %s（剔异常 %d）" %
              (row["code"], row["bars"], row["first"], row["last"], row["filtered"]))

    if not args.apply or not patched:
        print("dry-run（加 --apply 写回）")
        return

    store = json.load(open(STORE_PATH, encoding="utf-8"))
    before = len(store)
    for code, entry in patched.items():
        store[code] = entry
    tmp = STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False)
    os.replace(tmp, STORE_PATH)
    print("store %d → %d 只，已写回 %s" % (before, len(store), STORE_PATH))
    KS.build_shards(store)
    report = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "QMT DAT 补齐高息池缺席票",
        "cmd": "python smalltools/qmt/qmt_dat_highdiv_fill.py --apply",
        "source": "D:/QMT/datadir/{SH,SZ}/86400/*.DAT + 东财送转记录前复权(qmt_raw_qcf)",
        "n": len(missing),
        "patched": len(patched),
        "no_qmt_dat": no_dat,
        "rows": skipped,
        "conclusion": ("QMT 本地 DAT 补齐 %d/%d 只，其余 %d 只 QMT 未下载日线，"
                       "需用户在 QMT 客户端「数据管理→历史数据下载」补拉后再跑本脚本。") % (
                           len(patched), len(missing), len(no_dat)),
    }
    json.dump(report, open(REPORT_JSON, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("->", REPORT_JSON)


if __name__ == "__main__":
    main()
