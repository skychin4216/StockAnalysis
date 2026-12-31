# -*- coding: utf-8 -*-
"""paper 模拟盘统一行情源：QMT 实时/分时优先，连不上才回落腾讯（2026-12-29）。

用户口径：paper 也应该优先使用 QMT 分时数据与实时数据去选股和模拟做T，
除非连不上 QMT（此时回落 market.rt_quote 腾讯实时，且标注来源）。

数据源优先级：
  · 实时：data/qmt_bridge/market_snapshot.json（QMT 进程内导出，fresh<=300s）
          → data/qmt_bridge/quotes_export.json（若存在且新鲜）
          → market.rt_quote.rt_quote（腾讯兜底）
  · 分时：qmt.qmt_minute_reader.load_day_bars（minute_history → minute_export）
"""
from __future__ import annotations
import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
SNAP = os.path.join(ROOT, "data", "qmt_bridge", "market_snapshot.json")
QUOTES = os.path.join(ROOT, "data", "qmt_bridge", "quotes_export.json")


def _load(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def _f(v, default=0.0):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return default


def qmt_quotes(codes, max_age_sec=300.0):
    """从 QMT 桥接快照取实时价；过期/缺失返回 {}（让上层回落）。"""
    doc = _load(SNAP)
    ts = float(doc.get("ts") or 0)
    if ts > 1e12:   # 毫秒时间戳
        ts /= 1000.0
    if not ts or time.time() - ts > max_age_sec:
        return {}
    out = {}
    want = {str(c or "")[-6:] for c in (codes or [])}
    for k, v in (doc.items()):
        if not isinstance(v, dict):
            continue
        c6 = str(k).split("_")[-1][-6:]
        if want and c6 not in want:
            continue
        last = _f(v.get("last") or v.get("price"))
        if last <= 0:
            continue
        pre = _f(v.get("pre_close"))
        kn = str(k)
        out[kn if kn.startswith(("sh", "sz", "bj")) else c6] = {
            "price": last, "pre_close": pre,
            "open": _f(v.get("open")), "high": _f(v.get("high")), "low": _f(v.get("low")),
            "volume": _f(v.get("volume")),
            "chg_pct": round((last / pre - 1) * 100, 2) if pre > 0 else 0.0,
            "src": "QMT", "ts": ts,
        }
    # QMT snapshot 键形如 stock_600000 / index_000001 → 同时以纯6位码建索引
    for k in list(out):
        v = out[k]
        c6 = str(k).split("_")[-1][-6:]
        out.setdefault(c6, v)
    return out


def preferred_quotes(codes):
    """QMT 实时优先，失败回落腾讯；返回 (quotes, src)。"""
    q = qmt_quotes(codes)
    if q:
        q["_src"] = "QMT"
        return q, "QMT"
    try:
        from market.rt_quote import rt_quote
        q = rt_quote(codes) or {}
    except Exception as e:  # noqa: BLE001
        return {"_err": str(e), "_src": "none"}, "none"
    q["_src"] = "tencent"
    return q, "tencent"


def preferred_minute_bars(code, min_bars=20):
    """QMT 1m 分时优先；返回 {'bars': [...], 'src': ...}。"""
    try:
        from qmt import qmt_minute_reader as MR
        r = MR.load_day_bars(code, min_bars=min_bars) or {}
        if len(r.get("bars") or []) >= min_bars:
            return {"bars": r["bars"], "src": r.get("src") or "QMT"}
    except Exception:  # noqa: BLE001
        pass
    return {"bars": [], "src": ""}


if __name__ == "__main__":
    q, src = preferred_quotes(["sh588170", "sh000001"])
    print("quotes src:", src, "n:", len([k for k in q if not str(k).startswith("_")]))
    b = preferred_minute_bars("sh588170")
    print("minute bars:", len(b["bars"]), "src:", b["src"])
