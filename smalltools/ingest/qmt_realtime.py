# -*- coding: utf-8 -*-
"""QMT 实时行情读出层（2026-12-08 用户口径：「我们现在用 QMT，请用实时数据」）。

## 数据来源（全部由 QMT 策略侧导出到 data/qmt_bridge/，本模块只读）
| 文件 | 内容 | 覆盖 |
|---|---|---|
| `market_snapshot.json` | 指数 + 策略关注票的实时快照（last/open/high/low/pre_close/volume） | 指数全 + 少量个股 |
| `minute_export.json` | 分时（`t`=YYYYMMDDHHMMSS） | 仅**被请求**的票 |
| `kline_export.json` | 日K（date=YYYYMMDD） | 852 只，但日期常滞后（策略只在收到请求时刷新） |

## 结论（别误判）
QMT 桥是「请求-响应」式：**没被请求的票就没有数据**。所以本模块只负责把 QMT 已有的
实时数据标准化成 `{secid: bar}`，缺口由调用方回落腾讯批量（`update_cache_inc.batch_quote_day`）。
真正要「全池 QMT 实时」，需要 QMT 策略侧一次性导出全池快照（`--export-small` 全量），
属数据层改造，另行推进。

## 用法
```python
from ingest.qmt_realtime import today_bars
nows, meta = today_bars(codes, "2026-12-08", max_age=180)
# nows: {secid: {date, open, close, high, low, volume, prev_close, changePct, src}}
```
"""
from __future__ import print_function

import json
import os
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
BRIDGE = os.path.join(_ROOT, "data", "qmt_bridge")
SNAP = os.path.join(BRIDGE, "market_snapshot.json")
MINUTE = os.path.join(BRIDGE, "minute_export.json")
KLINE = os.path.join(BRIDGE, "kline_export.json")


def _f(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def _secid_of_key(key):
    """market_snapshot 的 key → secid。index_000001→sh000001, stock_600000→sh600000。"""
    k = str(key or "")
    if "_" not in k:
        return ""
    kind, code = k.split("_", 1)
    code = "".join(ch for ch in code if ch.isdigit())[-6:]
    if len(code) != 6:
        return ""
    if kind == "index" and code.startswith("000") and code != "000300":
        return "sh" + code            # 上证系指数（000001/000688…）
    if kind == "index" and code == "000300":
        return "sh000300"
    if kind == "index":
        return "sz" + code            # 399001/399006
    return ("sh" if code[0] in "569" else "sz") + code


def _secid_of_sym(sym):
    """'000034.SZ' → 'sz000034'。"""
    s = str(sym or "").upper()
    if "." in s:
        code, ex = s.split(".", 1)
        return ("sh" if ex in ("SH", "SS") else "sz") + code[-6:]
    return ""


def _snapshot_bars(end_iso, max_age):
    """market_snapshot.json → {secid: bar}（指数 + 策略关注票）。"""
    try:
        st = os.stat(SNAP)
        if time.time() - st.st_mtime > max_age * 10:
            return {}, "stale"
        d = json.load(open(SNAP, encoding="utf-8"))
    except (OSError, ValueError):
        return {}, "missing"
    out = {}
    for k, v in d.items():
        if not isinstance(v, dict) or "_" not in str(k):
            continue
        sid = _secid_of_key(k)
        if not sid:
            continue
        close = _f(v.get("last") or v.get("close"))
        if close <= 0:
            continue
        pre = _f(v.get("pre_close"))
        out[sid] = {
            "date": end_iso,
            "open": _f(v.get("open"), close), "close": close,
            "high": _f(v.get("high"), close), "low": _f(v.get("low"), close),
            "volume": _f(v.get("volume")),
            "changePct": ((close / pre - 1) * 100) if pre > 0 else 0.0,
            "turnover": 0.0,
            "prev_close": pre,
            "src": "qmt_snap",
        }
    return out, "ok"


def _minute_bars(end_ymd, end_iso, max_age):
    """minute_export.json → 当日分时聚合成本日 OHLC。"""
    try:
        st = os.stat(MINUTE)
        if time.time() - st.st_mtime > max_age * 10:
            return {}
        d = json.load(open(MINUTE, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for sym, bars in (d.get("bars") or {}).items():
        sid = _secid_of_sym(sym)
        if not sid:
            continue
        rows = [b for b in (bars or []) if str(b.get("t") or "")[:8] == end_ymd]
        if not rows:
            continue
        try:
            o = _f(rows[0].get("o"))
            c = _f(rows[-1].get("c"))
            hi = max(_f(b.get("h")) for b in rows)
            lo = min(_f(b.get("l")) for b in rows)
            vol = sum(_f(b.get("v")) for b in rows)
            if c <= 0:
                continue
            out[sid] = {"date": end_iso, "open": o or c, "close": c, "high": hi or c,
                        "low": lo or c, "volume": vol, "changePct": 0.0, "turnover": 0.0,
                        "src": "qmt_min"}
        except (TypeError, ValueError):
            continue
    return out


def _kline_today(end_ymd, end_iso):
    """kline_export.json 里**正好是今天**的最后一根（策略若导出了当日K）。"""
    try:
        d = json.load(open(KLINE, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for sym, bars in (d.get("bars") or {}).items():
        if not bars:
            continue
        last = bars[-1]
        if str(last.get("date") or "") != end_ymd:
            continue
        sid = _secid_of_sym(sym)
        c = _f(last.get("close"))
        if not sid or c <= 0:
            continue
        out[sid] = {"date": end_iso, "open": _f(last.get("open"), c), "close": c,
                    "high": _f(last.get("high"), c), "low": _f(last.get("low"), c),
                    "volume": _f(last.get("volume")), "changePct": 0.0, "turnover": 0.0,
                    "src": "qmt_kline"}
    return out


def today_bars(secids, end_iso, max_age=180):
    """返回 ({secid: bar}, meta)。优先级：分时聚合 > 快照 > 当日日K（同票后者不覆盖前者）。"""
    end_ymd = str(end_iso).replace("-", "")
    want = set(secids or [])
    meta = {"src": [], "n": 0}
    out = {}
    for name, got in (("snap", _snapshot_bars(end_iso, max_age)),
                      ("minute", _minute_bars(end_ymd, end_iso, max_age))):
        bars, st = got if isinstance(got, tuple) else (got, "ok")
        if st != "ok":
            continue
        picked = {k: v for k, v in bars.items() if k in want}
        for k, v in picked.items():
            if k in out and out[k].get("src") == "qmt_min":
                continue
            out[k] = v
        if picked:
            meta["src"].append(name)
    for k, v in _kline_today(end_ymd, end_iso).items():
        if k in want and k not in out:
            out[k] = v
            if "kline" not in meta["src"]:
                meta["src"].append("kline")
    meta["n"] = len(out)
    return out, meta


if __name__ == "__main__":
    import datetime
    iso = datetime.date.today().isoformat()
    b, m = today_bars([], iso)
    print("QMT 实时可读：%s 只（源 %s）" % (m["n"], ",".join(m["src"]) or "无"))
    for k in list(b)[:5]:
        print(" ", k, b[k])
