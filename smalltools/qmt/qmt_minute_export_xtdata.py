# -*- coding: utf-8 -*-
"""从 QMT 本地已下载的 1m 历史（xtquant.xtdata）导出到 data/minute_history/YYYYMMDD.json。

用户已在 QMT 下载 2021 年至今 1m 数据；本脚本在 QMT/xtdata 服务在线时，
把本地历史读到与现有 qmt_minute_reader 兼容的按日 JSON，供训练/回测扩样。
不联网下载，只读 QMT 本地 datadir。

用法：
  python smalltools/qmt/qmt_minute_export_xtdata.py --start 20250101 --end 20251231 --codes 588170.SH,300750.SZ
  python smalltools/qmt/qmt_minute_export_xtdata.py --start 20210101 --end 20261230 --from-pool --limit 200
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HIST = os.path.join(ROOT, "data", "minute_history")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _codes_from_pool(limit=200):
    try:
        from qmt import qmt_minute_backfill as MB
        cs = MB.all_codes()
        return [c for c in cs if c][:limit]
    except Exception:  # noqa: BLE001
        return []


def export(start, end, codes, overwrite=False):
    from xtquant import xtdata
    xtdata.enable_hello = False
    os.makedirs(HIST, exist_ok=True)
    written = {}
    fields = ["close", "open", "high", "low", "volume"]
    for i, code in enumerate(codes):
        try:
            d = xtdata.get_market_data_ex(fields, [code], period="1m",
                                          start_time=start, end_time=end, count=-1)
            df = (d or {}).get(code)
            if df is None or len(df) == 0:
                continue
            df = df.reset_index() if hasattr(df, "reset_index") else df
            for _, row in df.iterrows():
                stime = str(row.get("stime") or row.get("time") or "")
                digits = "".join(ch for ch in stime if ch.isdigit())
                if len(digits) < 12:
                    continue
                day, hhmm = digits[:8], int(digits[8:12])
                if hhmm < 930 or hhmm > 1500:
                    continue
                c = float(row.get("close") or 0)
                if c <= 0:
                    continue
                p = os.path.join(HIST, day + ".json")
                if not overwrite and os.path.isfile(p) and code in ((json.load(open(p, encoding="utf-8")).get("bars") or {})):
                    continue
                doc = json.load(open(p, encoding="utf-8")) if os.path.isfile(p) else {"date": day, "ts": time.time(), "bars": {}}
                doc.setdefault("bars", {})[code] = {
                    "t": digits, "c": c, "o": float(row.get("open") or c),
                    "h": float(row.get("high") or c), "l": float(row.get("low") or c),
                    "v": float(row.get("volume") or 0)}
                written[day] = written.get(day, 0) + 1
                # 按日分批落盘，避免常驻全量
                tmp = p + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False)
                os.replace(tmp, p)
        except Exception as e:  # noqa: BLE001
            if i == 0:
                print("xtdata 读取失败（需 QMT 客户端/xtdata 服务在线）: %s %s" % (type(e).__name__, str(e)[:120]))
                return {"ok": False, "error": str(e)[:160], "days": 0}
    return {"ok": True, "codes": len(codes), "days": len(written), "bars": sum(written.values())}


def main():
    ap = argparse.ArgumentParser(description="从 QMT 本地 xtdata 导出历史 1m 到 minute_history")
    ap.add_argument("--start", default="20210101")
    ap.add_argument("--end", default=time.strftime("%Y%m%d"))
    ap.add_argument("--codes", default="")
    ap.add_argument("--from-pool", action="store_true")
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--overwrite", action="store_true")
    a = ap.parse_args()
    codes = [c.strip() for c in a.codes.replace("，", ",").split(",") if c.strip()]
    if a.from_pool and not codes:
        codes = _codes_from_pool(a.limit)
    if not codes:
        print("无代码：--codes 或 --from-pool")
        return
    print(json.dumps(export(a.start, a.end, codes, a.overwrite), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
