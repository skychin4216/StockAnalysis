# -*- coding: utf-8 -*-
"""补齐 10 只低波红利 ETF 的 1m 分时到 `data/minute_history/dividend_t/`（2027-01-01）。

数据源：
  · SH 红利 ETF：QMT 本地 `D:/QMT/datadir/SH/60/<code>.DAT`（2025-12-26 起，
    按日拆进 dividend_t/<YYYYMMDD>.json，与既有 `source=tencent_minute_query`
    结构一致，键 `sh<code>`）；
  · 全部 10 只（含 3 只 SZ 红利 ETF）：腾讯 `minute/query` 返回最近交易日全天 242 根，
    写入 dividend_t/20261231.json；腾讯忽略 date=，故只取最新日，历史需 QMT xtdata
    在线后补下载（SZ/60 目录尚无这 3 只）。
用法：`python smalltools/kline/dividend_etf_minute_fetch.py`
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from qmt import qmt_dat_reader as QR  # noqa: E402

SEL = os.path.join(ROOT, "data", "picks", "etf_dividend_selection.json")
DEST = os.path.join(ROOT, "data", "minute_history", "dividend_t")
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


def run():
    rows = (_load(SEL, {}) or {}).get("rows") or []
    codes = [str(r["code"]) for r in rows]
    print("10 只低波红利 ETF：", "、".join(codes))

    # ① SH ETF：QMT DAT 1m 按日导出（2025-12-26~2026-12-30）
    day_map = {}
    qmt_n = 0
    for c in codes:
        mkt = c[:2].upper()
        dat = os.path.join(QR.DATDIR, mkt, "60", c[2:] + ".DAT")
        if not os.path.isfile(dat):
            continue
        bars = QR.read_dat(dat)
        for b in bars:
            day = b["t"][:8]
            day_map.setdefault(day, {}).setdefault(c, []).append(
                {"t": b["t"], "c": b["c"], "o": b["o"], "h": b["h"], "l": b["l"], "v": b["v"]})
            qmt_n += 1
    for day, bycode in day_map.items():
        p = os.path.join(DEST, day + ".json")
        doc = _load(p, {"date": day, "ts": time.time(), "source": "qmt_dat_1m", "bars": {}}) or {}
        doc.setdefault("bars", {}).update(bycode)
        _save(p, doc)
    print("QMT DAT 1m 导出：%d 条 bar → %d 个日期文件" % (qmt_n, len(day_map)))

    # ② 全部 10 只：腾讯最新交易日 242 根（覆盖 3 只 SZ 无 QMT DAT 的 ETF）
    latest_bars, ret_day = {}, ""
    for c in codes:
        c6 = c[-6:]; mkt = c[:2].upper()
        tx = ("sh" if mkt == "SH" else "sz") + c6
        try:
            r = urllib.request.urlopen(URL % (tx, "2026-12-31"), timeout=10).read().decode("utf-8", "ignore")
            sub = ((json.loads(r).get("data") or {}).get(tx) or {}).get("data") or {}
            rows = sub.get("data") or []
            rd = str(sub.get("date") or "").strip()
            if rd and rd != "20261231":
                continue
            out, prev = [], 0.0
            for x in rows:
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
                latest_bars[c] = out
                ret_day = rd
        except Exception:  # noqa: BLE001
            continue
    if latest_bars and ret_day:
        p = os.path.join(DEST, ret_day + ".json")
        doc = _load(p, {"date": ret_day, "ts": time.time(), "source": "tencent_minute_query", "bars": {}}) or {}
        doc.setdefault("bars", {}).update(latest_bars)
        _save(p, doc)
    print("腾讯最新日 1m：%s，%d/%d 只" % (ret_day, len(latest_bars), len(codes)))
    return {"qmt_bars": qmt_n, "qmt_days": len(day_map),
            "tencent_latest": ret_day, "tencent_codes": len(latest_bars)}


if __name__ == "__main__":
    run()
