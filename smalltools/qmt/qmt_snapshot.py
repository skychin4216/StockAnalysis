# -*- coding: utf-8 -*-
"""QMT 内置策略导出的实时快照读取器（2026-11-20）。

背景：外部 Python 的 xtquant 连不上 QMT 客户端（实测 NotReadyError），
但 QMT 内置策略能取数 → 由 stockanalysis_resonance_qmt.py 导出
data/qmt_bridge/market_snapshot.json，本模块读取给 PC/exe 用。

数据：{ts, time, source:'QMT', index_000001:{close,date}, index_399001:..., index_000300:..., ...}
接口：
  last_of(code)  -> float|None  取指数/个股最新价（QMT 快照）
  is_fresh(max_age_sec=120) -> bool  快照是否在有效期内
  snapshot() -> dict  原样返回
无数据/过期返回 None/False，绝不伪造。
"""
from __future__ import print_function
import json, os, sys, time

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
try:
    from util import bootstrap as _bootstrap
    ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass
SNAP = os.path.join(ROOT, "data", "qmt_bridge", "market_snapshot.json")


def snapshot():
    try:
        with open(SNAP, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def is_fresh(max_age_sec=120):
    d = snapshot()
    ts = d.get("ts")
    return bool(ts) and (time.time() - float(ts)) <= max_age_sec


def last_of(code):
    """code: 000001/399001/000300/600000 或带 .SH/.SZ 或 sh/sz 前缀。"""
    d = snapshot()
    c = str(code or "").strip().upper()
    for sep in (".", ):
        if sep in c:
            c = c.split(sep)[0]
    if c.startswith(("SH", "SZ", "BJ")):
        c = c[2:]
    # 指数键 index_000001 / 个股键 600000（QMT 导出时决定）
    for key in ("index_" + c, "stock_" + c, c):
        v = d.get(key)
        if isinstance(v, dict):
            # 新格式用 last（get_full_tick），旧格式用 close（get_market_data_ex）
            px = v.get("last") if v.get("last") is not None else v.get("close")
            if px is not None:
                return float(px)
    return None


def index_line():
    """返回一行指数摘要（供状态栏/推送）。"""
    d = snapshot()
    if not d:
        return ""
    parts = []
    for k in ("000001", "399001", "000300"):
        v = d.get("index_" + k)
        if isinstance(v, dict):
            px = v.get("last") if v.get("last") is not None else v.get("close")
            if px is not None:
                parts.append("%s %.1f" % (k, px))
    return " ".join(parts) + (" @%s" % d.get("time", "") if parts else "")


if __name__ == "__main__":
    print("snapshot:", snapshot())
    print("fresh:", is_fresh())
    print("line:", index_line())
