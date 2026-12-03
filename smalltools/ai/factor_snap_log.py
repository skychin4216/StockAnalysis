# -*- coding: utf-8 -*-
"""商品链 / 港股板块 快照落库（2026-10-07 新增）。

目的：期货与港股**只有实时行情、没有历史时序**，导致这两个新因子暂时无法离线回测。
本脚本每个交易日把当时快照追加进 JSONL 时序，攒够样本后即可：
  1) 校准商品链 / 港股因子的权重（正负 3 / 6 / 8 是否合理）；
  2) 与做T/选股的实际结果对齐，算正确率与盈亏比。

用法：
  python factor_snap_log.py            # 落一次快照
  python factor_snap_log.py --show 10  # 查看最近 10 条

落库：data/_factor_snap.jsonl（每行 {date, ts, futures:{...}, hk:{...}}）
"""
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
OUT = os.path.join(ROOT, "data", "_factor_snap.jsonl")


def _pct_map(d):
    out = {}
    for k, v in (d or {}).items():
        try:
            out[k] = {"name": v.get("name"), "pct": round(float(v.get("pct")), 3)}
        except Exception:
            continue
    return out


def collect():
    rec = {"date": datetime.date.today().strftime("%Y-%m-%d"),
           "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "futures": {}, "hk": {}}
    try:
        sys.path.insert(0, HERE)
        from macro import macro_futures as mf 
        rec["futures"] = _pct_map(mf.futures_snapshot())
    except Exception as e:
        rec["futures_err"] = type(e).__name__
    try:
        sys.path.insert(0, HERE)
        from screen import hk_sectors as hk 
        snap = hk.hk_sector_snapshot()
        rec["hk"] = {k: round(float(v["pct"]), 3) for k, v in (snap or {}).items()}
    except Exception as e:
        rec["hk_err"] = type(e).__name__
    return rec


def append(rec=None):
    rec = rec or collect()
    try:
        with open(OUT, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def load():
    if not os.path.isfile(OUT):
        return []
    out = []
    for ln in open(OUT, encoding="utf-8"):
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except Exception:
            continue
    return out


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", type=int, default=0)
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()
    if args.show:
        rows = load()[-args.show:]
        for r in rows:
            print(r.get("ts"), "期货", len(r.get("futures") or {}),
                  "港股", len(r.get("hk") or {}))
        print("总样本", len(load()))
        return
    rec = collect()
    print("期货", len(rec.get("futures") or {}), "港股", len(rec.get("hk") or {}))
    if not args.no_write:
        print("落库", "成功" if append(rec) else "失败")


if __name__ == "__main__":
    main()
