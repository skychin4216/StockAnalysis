# -*- coding: utf-8 -*-
"""把候选池对应的 QMT DAT 文件按原目录结构拷贝到仓库 `data/QMT/`（2027-01-01）。

用户口径：不依赖 xtdata 服务，直接复用文件桥 `D:/QMT/datadir/{SH,SZ}/{60,300,86400}/*.DAT`，
所有数据统一放在 `data/` 目录下。
本脚本从三份候选清单（10 低波红利 ETF + 10 进攻 ETF + 20 高股息周期股）取代码，
按 QMT 原目录结构镜像对应 `.DAT` 到 `data/QMT/`，供离线/跨机读取
（`smalltools/qmt/qmt_dat_reader.py` 已支持 `data/QMT` 兜底）。

用法：
  python smalltools/qmt/qmt_dat_copy.py          # 拷贝（按大小/mtime 增量）
  python smalltools/qmt/qmt_dat_copy.py --check  # 只统计不拷贝
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SOURCE = os.path.join("D:", os.sep, "QMT", "datadir")
DEST = os.path.join(ROOT, "data", "QMT")
PERIODS = ("60", "300", "86400")
SELECTIONS = (
    ("低波红利ETF", "data/picks/etf_dividend_selection.json", ("rows",)),
    ("进攻性ETF", "data/picks/etf_quality_pool.json", ("aggressive_top10",)),
    ("高股息周期股", "data/picks/cyclical_dividend_wave_top20.json", ("rows",)),
)


def _load(p, default=None):
    try:
        with open(os.path.join(ROOT, p), encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def codes():
    out = []
    for label, rel, keys in SELECTIONS:
        d = _load(rel, {}) or {}
        for k in keys:
            for r in (d.get(k) or []):
                c = str(r["code"])
                c6 = "".join(x for x in c if x.isdigit())[-6:]
                mkt = "SH" if (c[:2].upper() == "SH" or c6[0] in "569") else "SZ"
                out.append((mkt, c6, r.get("name") or c6, label))
    return out


def run(check=False):
    cs = codes()
    copied, skipped, missing = 0, 0, []
    total_bytes = 0
    for mkt, c6, name, label in cs:
        for period in PERIODS:
            rel = os.path.join(mkt, period, c6 + ".DAT")
            src = os.path.join(SOURCE, rel)
            dst = os.path.join(DEST, rel)
            if not os.path.isfile(src):
                missing.append((mkt, period, c6, name, label))
                continue
            sz = os.path.getsize(src)
            total_bytes += sz
            if check:
                copied += 1
                continue
            if os.path.isfile(dst) and os.path.getsize(dst) == sz and \
                    os.path.getmtime(dst) >= os.path.getmtime(src):
                skipped += 1
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            copied += 1
    print("%s：候选 %d 只 × %d 周期 → %d 个 DAT 存在（%.2f MB）、跳过未变 %d、缺失 %d" % (
        "核查" if check else "拷贝", len(cs), len(PERIODS), copied, total_bytes / 1e6, skipped,
        len(missing)))
    if missing:
        print("缺失（QMT datadir 尚未下载）：")
        for mkt, period, c6, name, label in missing:
            print("  %s/%s/%s.DAT  %s [%s]" % (mkt, period, c6, name, label))
    return {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "n_codes": len(cs),
            "present": copied, "skipped": skipped, "missing": missing,
            "bytes": total_bytes}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    run(check=ap.parse_args().check)
