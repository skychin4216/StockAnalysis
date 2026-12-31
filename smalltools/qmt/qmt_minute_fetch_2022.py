# -*- coding: utf-8 -*-
"""从 2022-01-01 起补下载 QMT 1m 分时并导出到 data/minute_history（2026-12-31）。

用户口径：先下 5m，20 分钟后再下 1m（从 2022-01-01 起）。本脚本等 xtdata 服务
在线后按批执行 xtdata.download_history_data(code,'1m','20220101',end)，再调用
qmt_minute_export_xtdata.export() 导出为回测可用的按日 JSON。

用法：
  python smalltools/qmt/qmt_minute_fetch_2022.py --wait-min 20 --limit 200   # 等服务上线后下载
  python smalltools/qmt/qmt_minute_fetch_2022.py --codes 588170.SH           # 单票
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _online():
    try:
        from xtquant import xtdata
        xtdata.enable_hello = False
        xtdata.get_trading_dates("SH", "20220101", "20220110")
        return xtdata
    except Exception:  # noqa: BLE001
        return None


def fetch(codes, start="20220101", end=None, wait_min=0, batch=20):
    end = end or time.strftime("%Y%m%d")
    deadline = time.time() + wait_min * 60
    xtdata = _online()
    while xtdata is None and time.time() < deadline:
        time.sleep(20)
        xtdata = _online()
    if xtdata is None:
        return {"ok": False, "error": "xtdata 服务未在线（需开启 QMT 客户端）", "codes": len(codes)}
    done, failed = 0, []
    for i, c in enumerate(codes):
        try:
            xtdata.download_history_data(c, "1m", start, end)
            done += 1
        except Exception as e:  # noqa: BLE001
            failed.append([c, str(e)[:80]])
        if (i + 1) % batch == 0:
            print("1m 下载进度 %d/%d" % (i + 1, len(codes)), flush=True)
    from qmt import qmt_minute_export_xtdata as EX
    exp = EX.export(start, end, codes)
    return {"ok": True, "requested": len(codes), "downloaded": done,
            "failed": failed[:10], "export": exp}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", default="")
    ap.add_argument("--from-pool", action="store_true")
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--start", default="20220101")
    ap.add_argument("--end", default="")
    ap.add_argument("--wait-min", type=float, default=0)
    a = ap.parse_args()
    codes = [c.strip() for c in a.codes.replace("，", ",").split(",") if c.strip()]
    if a.from_pool and not codes:
        from qmt import qmt_minute_backfill as MB
        codes = [c for c in MB.all_codes() if c][:a.limit]
    if not codes:
        print("无代码：--codes 或 --from-pool")
        return
    print(json.dumps(fetch(codes, a.start, a.end or None, a.wait_min), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
