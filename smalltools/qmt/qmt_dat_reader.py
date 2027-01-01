# -*- coding: utf-8 -*-
"""直接解析 QMT 本地 datadir 的 .DAT K线（无需 xtdata 服务，2026-12-31 实测解码）。

实测结构（SH/60 1m、SH/300 5m、SH/86400 日线一致）：
  · 文件头 8 字节：feffffff ffffffff7f
  · 之后每条 64 字节 = 16 个 little-endian int32：
      [0] Unix 时间戳（北京时间，秒）
      [1] open×1000  [2] high×1000  [3] low×1000  [4] close×1000
      [6] volume（与 data/minute_history 的 v 完全一致，单位：股）
  与现有 data/minute_history/20261224.json 的 588170.SH 逐字段核对通过。

周期目录：60=1m，300=5m，86400=日线。
注意：SH/60 实测覆盖约 2025-12-23~2026-12-30（约1年），不是 2022 起；
      SH/86400 日线覆盖 2021-08-25~2026-12-31；SZ/60 当前仍在下载中。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import struct
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATDIR = "D:/QMT/datadir"
LOCAL_DATDIR = os.path.join(ROOT, "data", "QMT")   # 仓库内 QMT 目录镜像（qmt_dat_copy.py 维护）
HIST = os.path.join(ROOT, "data", "minute_history")
REC = 64
HEAD = 8


def period_dir(period="1m"):
    return {"1m": "60", "5m": "300", "1d": "86400"}.get(str(period), str(period))


def dat_dirs():
    """优先外部文件桥 D:/QMT/datadir，缺失时回落仓库内 data/QMT/。"""
    return [DATDIR, LOCAL_DATDIR]


def find_dat(market, period, code):
    """按 QMT 原结构 {SH,SZ}/{60,300,86400}/{code}.DAT 查找，返回首个存在路径。"""
    rel = os.path.join(market, period_dir(period), code + ".DAT")
    for base in dat_dirs():
        p = os.path.join(base, rel)
        if os.path.isfile(p):
            return p
    return ""


def read_dat(path, start=None, end=None):
    """返回 [{t,o,h,l,c,v}]；start/end 为 'YYYYMMDD' 或 'YYYY-MM-DD'，含边界。"""
    s = str(start or "").replace("-", "")
    e = str(end or "").replace("-", "")
    out = []
    with open(path, "rb") as f:
        f.seek(HEAD)
        while True:
            buf = f.read(REC)
            if len(buf) < REC:
                break
            v = struct.unpack_from("<16i", buf, 0)
            ts = v[0]
            if not (1500000000 < ts < 1900000000):
                continue
            d = dt.datetime.fromtimestamp(ts)
            day = d.strftime("%Y%m%d")
            if s and day < s:
                continue
            if e and day > e:
                continue
            c = v[4] / 1000.0
            if c <= 0:
                continue
            out.append({"t": d.strftime("%Y%m%d%H%M%S"),
                        "o": v[1] / 1000.0, "h": v[2] / 1000.0,
                        "l": v[3] / 1000.0, "c": c,
                        "v": float(max(0, v[6]))})
    return out


def code_of(path):
    return os.path.splitext(os.path.basename(path))[0].upper()


def coverage(market="SH", period="1m", sample="000001"):
    p = find_dat(market, period, sample)
    if not p:
        return {"ok": False, "path": os.path.join(DATDIR, market, period_dir(period), sample + ".DAT")}
    bars = read_dat(p)
    return {"ok": True, "path": p, "n": len(bars),
            "first": bars[0]["t"] if bars else None, "last": bars[-1]["t"] if bars else None,
            "files": len(os.listdir(os.path.dirname(p)))}


def export(start="20251201", end="20261231", markets=("SH", "SZ"),
           period="1m", codes=None, limit=0):
    """按日合并写出 data/minute_history/YYYYMMDD.json（同码已存在则不覆盖）。"""
    os.makedirs(HIST, exist_ok=True)
    want = set(codes or []) or None
    by_day, n_codes, n_bars = {}, 0, 0
    seen_keys = set()
    for mkt in markets:
        for base in dat_dirs():
            d = os.path.join(base, mkt, period_dir(period))
            if not os.path.isdir(d):
                continue
            files = sorted(f for f in os.listdir(d) if f.upper().endswith(".DAT"))
            for fn in files:
                c6 = os.path.splitext(fn)[0]
                key = mkt + c6.upper()
                if key in seen_keys:
                    continue
                if want and c6 not in want and (mkt + c6.upper()) not in want \
                        and (c6 + "." + mkt) not in want:
                    continue
                seen_keys.add(key)
                try:
                    bars = read_dat(os.path.join(d, fn), start, end)
                except Exception:  # noqa: BLE001
                    continue
                if not bars:
                    continue
                n_codes += 1
                for b in bars:
                    day = b["t"][:8]
                    lst = by_day.setdefault(day, {})
                    if key not in lst:
                        lst[key] = b
                        n_bars += 1
                if limit and n_codes >= limit:
                    break
    for day, mp in by_day.items():
        p = os.path.join(HIST, day + ".json")
        doc = json.load(open(p, encoding="utf-8")) if os.path.isfile(p) else {"date": day, "ts": time.time(), "bars": {}}
        bars = doc.setdefault("bars", {})
        added = 0
        for key, b in mp.items():
            cur = bars.get(key)
            if not cur:
                bars[key] = [b]
                added += 1
            elif isinstance(cur, list) and not any(str(x.get("t")) == b["t"] for x in cur):
                cur.append(b)
                cur.sort(key=lambda x: str(x.get("t")))
                added += 1
        if added:
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False)
            os.replace(tmp, p)
    return {"ok": True, "codes": n_codes, "bars": n_bars,
            "days": len(by_day), "first_day": min(by_day) if by_day else None,
            "last_day": max(by_day) if by_day else None}


def main():
    ap = argparse.ArgumentParser(description="直接解析 QMT .DAT 并导出 1m 到 minute_history")
    ap.add_argument("--coverage", action="store_true")
    ap.add_argument("--start", default="20251201")
    ap.add_argument("--end", default="20261231")
    ap.add_argument("--period", default="1m")
    ap.add_argument("--markets", default="SH,SZ")
    ap.add_argument("--codes", default="")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    if a.coverage:
        for mkt in ("SH", "SZ"):
            for per in ("1m", "5m", "1d"):
                print(mkt, per, json.dumps(coverage(mkt, per), ensure_ascii=False))
        return
    codes = [c.strip().upper() for c in a.codes.replace("，", ",").split(",") if c.strip()]
    print(json.dumps(export(a.start, a.end, tuple(a.markets.split(",")),
                            a.period, codes or None, a.limit), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
