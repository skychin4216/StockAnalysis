# -*- coding: utf-8 -*-
"""补齐 10 只低波红利 ETF 的最近交易日 1m 到 `data/minute_history/YYYYMMDD.json`（2027-01-01）。

历史 1m 已统一由 QMT 文件桥镜像在 `data/QMT/{SH,SZ}/60/*.DAT`（`qmt_dat_copy.py`），
本脚本只负责腾讯 `minute/query` 拉最新交易日全天 242 根（覆盖 3 只 QMT datadir
尚未下载的 SZ 红利 ETF），按主表键格式 `510880.SH` 合并进当日分时文件；
腾讯忽略 date= 参数，仅取返回日期与请求日期一致的数据，避免污染历史。
用法：`python smalltools/kline/dividend_etf_minute_fetch.py [YYYY-MM-DD]`
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SEL = os.path.join(ROOT, "data", "picks", "etf_dividend_selection.json")
HIST = os.path.join(ROOT, "data", "minute_history")
URL = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=%s&date=%s"


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _save(p, doc):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)


def run(date_iso="2026-12-31"):
    rows = (_load(SEL, {}) or {}).get("rows") or []
    codes = [str(r["code"]) for r in rows]
    want_day = date_iso.replace("-", "")
    latest_bars, ret_day = {}, ""
    for c in codes:
        c6 = c[-6:]; tx = c.lower()
        try:
            r = urllib.request.urlopen(URL % (tx, date_iso), timeout=10).read().decode("utf-8", "ignore")
            sub = ((json.loads(r).get("data") or {}).get(tx) or {}).get("data") or {}
            items = sub.get("data") or []
            rd = str(sub.get("date") or "").strip()
            if rd and rd != want_day:
                continue
            out, prev = [], 0.0
            for x in items:
                parts = x.split() if isinstance(x, str) else (list(x) if isinstance(x, (list, tuple)) else [])
                if len(parts) < 3:
                    continue
                t = str(parts[0]).zfill(4)
                try:
                    hh = int(t[:2]) * 100 + int(t[2:])
                    px = float(parts[1]); cv = float(parts[2])
                except Exception:  # noqa: BLE001
                    continue
                if not (930 <= hh <= 1500) or px <= 0 or px > 100000:
                    continue
                out.append({"t": rd + t + "00", "c": px, "o": px, "h": px, "l": px,
                            "v": max(0.0, cv - prev)})
                prev = cv
            if len(out) >= 100:
                mkt = c[:2].upper()
                latest_bars[c6 + "." + mkt] = out
                ret_day = rd
        except Exception:  # noqa: BLE001
            continue
    if latest_bars and ret_day:
        p = os.path.join(HIST, ret_day + ".json")
        doc = _load(p, {"date": ret_day, "ts": time.time(), "bars": {}}) or {}
        doc.setdefault("bars", {}).update(latest_bars)
        _save(p, doc)
    print("腾讯 1m：%s，%d/%d 只红利 ETF 合并到 %s" % (
        ret_day, len(latest_bars), len(codes), os.path.join(HIST, ret_day + ".json")))
    return {"date": ret_day, "codes": len(latest_bars)}


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "2026-12-31")
