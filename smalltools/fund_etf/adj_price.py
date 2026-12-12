# -*- coding: utf-8 -*-
"""长线价值链的价格口径工具（2026-11-29 重写）。

## 上一版的错误（已废弃）

v1 假设 `kline_store` 里高分红股的历史段是「加法复权」（raw − 累计分红），
并据此写 `is_additive()` + `true_price()`。实测证明这个前提**是错的**：

  · store 的历史段与腾讯 **qfq** 序列的比值中位 1.02 → store 抄的是 qfq（比例前复权）；
  · 但腾讯 qfq 端点**自身损坏**：600188 的 qfq 在 2021-03-24 出现 **-0.16 元**，
    2012-2026 共 306 根单日跳变 >10.5%；
  · 同一接口的**不复权（raw）**序列同样区间只有 **3 根**跳变，全部落在真实除权日。

所以真正的根因是「**store 的价格事实源被坏 qfq 污染**」，而不是「加法复权」。
`_kline_rebuild.py` 已用 raw 全量重建受影响票的连续前复权序列。

## 本模块现在的职责

长线价值闸要用**两种价格**，口径必须分开：

| 用途 | 价格 | 理由 |
|---|---|---|
| 股息率分母（TTM 每股派息 ÷ 价格） | **真实价 raw** | 派息是每股面值金额，必须除以同口径的真实股价 |
| 收益率 / 位置 / MA 等相对指标 | **前复权价 qcf** | 跨除权日要连续，否则产生假跳空 |

`kline_store` 存的是**连续前复权价**（重建后），所以：
  · `qfq_price(code, asof)` —— 从 store 取（默认路径，无需网络）；
  * `true_price(code, asof)` —— 用 raw 缓存（`_kline_raw_cache.json`）换算真实价；
    raw 缺失时**回退到 qcf**（宁可口径不完美，也比直接返回 0 强）。

## raw → qcf 的换算

`kline_store` 的 qcf(t) = raw(t) × Π_{e>t} f(e)，f(e) 是各除权日的复权系数。
若某票 raw 与 qcf 的**比值**在两个时点相同，说明该区间没有除权事件，
可直接用比例换算；跨除权日则必须用该日的 f(e)。
本模块维护每票的「除权系数表」，用 `raw(t) = qcf(t) / Π_{e>t} f(e)` 反推。
"""
from __future__ import print_function
import json
import os
import sys

import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)      # smalltools/
_ROOT = _os.path.dirname(_TOOLS)      # 仓库根
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
ROOT = _ROOT  # 兼容正文原变量名（搬迁到子目录后 HERE 层级+1，产物仍落仓库根 data/）

RAW_CACHE = os.path.join(ROOT, "data", "cache", "_kline_raw_cache.json")
XDG_CACHE = os.path.join(ROOT, "data", "cache", "_div_xdg_cache.json")
STORE = os.path.join(ROOT, "data", "kline_store.json")

_C = {}


def _bare(code):
    return str(code or "")[-6:]


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}
    if isinstance(doc, dict):
        data = doc.get("data")
        if isinstance(data, dict):
            return data
    return doc if isinstance(doc, dict) else {}


def raw_cache():
    if "raw" not in _C:
        _C["raw"] = _load(RAW_CACHE)
    return _C["raw"]


def xdg_records():
    if "xdg" not in _C:
        _C["xdg"] = _load(XDG_CACHE)
    return _C["xdg"]


def _store():
    if "store" not in _C:
        _C["store"] = _load(STORE)
    return _C["store"]


def _raw_snaps(code):
    """raw 缓存的 {date: [open, close, high, low, volume]}。"""
    rec = raw_cache().get(code)
    if not rec:
        return {}
    out = {}
    for d, v in rec.items():
        try:
            out[str(d)] = [float(v[0]), float(v[1]), float(v[2]),
                            float(v[3]), float(v[4])]
        except (TypeError, ValueError, IndexError):
            continue
    return out


def qcf_snaps(code):
    """store 里该票的前复权序列 {date: close}。"""
    ent = _store().get(code) or {}
    out = {}
    for s in (ent.get("snaps") or []):
        try:
            out[str(s.get("date"))] = float(s.get("close") or 0)
        except (TypeError, ValueError):
            continue
    return out


def _factor_table(code):
    """{除权日: 复权系数 f(e)}，与 `_kline_rebuild.rebuild_qcf` 同口径。"""
    key = "fac:" + code
    if key in _C:
        return _C[key]
    raw = _raw_snaps(code)
    fac = {}
    if raw:
        dates = sorted(raw)
        for d, dps, ratio in (xdg_records().get(_bare(code)) or []):
            prev = None
            for x in dates:
                if x < d:
                    prev = x
                else:
                    break
            if prev is None:
                continue
            p = raw[prev][1]
            if p <= 0:
                continue
            r = float(ratio or 0.0) / 10.0
            f = (p - float(dps or 0.0)) / ((1.0 + r) * p)
            if f <= 0:
                f = (p - float(dps or 0.0)) / p
            if f > 0:
                fac[d] = f
    _C[key] = fac
    return fac


def true_price(code, qcf_close, asof):
    """把前复权价换算成**真实价（未复权）**。

    qcf(t) = raw(t) × Π_{e>t} f(e)  ⇒  raw(t) = qcf(t) / Π_{e>t} f(e)

    无 raw 缓存 / 无该日期 → 原样返回（回退口径）。
    """
    if not qcf_close or qcf_close <= 0:
        return qcf_close
    fac = _factor_table(code)
    if not fac:
        return qcf_close
    asof = str(asof or "")
    mult = 1.0
    for d in sorted(fac):
        if d > asof:
            mult *= fac[d]
    if mult <= 0:
        return qcf_close
    return qcf_close / mult


def raw_price(code, asof):
    """直接取 raw 缓存里 asof 当日的真实价（最准口径）。"""
    raw = _raw_snaps(code)
    if not raw:
        return 0.0
    if asof:
        v = raw.get(str(asof))
        if v:
            return v[1]
        # asof 之前最近一根
        prev = None
        for d in sorted(raw):
            if d <= str(asof):
                prev = d
            else:
                break
        return raw[prev][1] if prev else 0.0
    d = sorted(raw)[-1]
    return raw[d][1]


def ttm_dps(code, asof):
    """asof 前近 12 个月的每股税前派息和（送转记录口径，每股）。

    ⚠ 2026-11-30 修 bug：原实现 `asof[4:]`（"11-27"，**带连字符**）拼出
    `"2025--11-27"` 这种非法日期串 → 字符串比较下小于所有 "2025-xx-xx"，
    TTM 窗口下界失效、多算一整年派息（神华 2.01 → 5.25）。
    与 `_long_value_gate._year_ago` 同款修正：`asof[5:]` 才是 "MM-DD"。

    注：`_long_value_gate._ttm_dps` 是闸门/价值表的实际实现（带 asof=None 兜底），
    本函数目前**无调用点**，保留作送转记录口径的独立入口。
    """
    recs = xdg_records().get(_bare(code)) or []
    if not recs or not asof:
        return 0.0
    asof = str(asof)
    ya = "%04d-%s" % (int(asof[:4]) - 1, asof[5:])
    return sum(float(r[1]) for r in recs if ya <= str(r[0]) <= asof)


if __name__ == "__main__":
    import sys as _s
    for code in (_s.argv[1:] or ["sh600188", "sh601088", "sh601225"]):
        raw = _raw_snaps(code)
        q = qcf_snaps(code)
        last = sorted(q)[-1] if q else None
        print("%-10s raw=%d qcf=%d  last=%s qcf=%.3f raw=%.3f  true=%.3f"
              % (code, len(raw), len(q), last,
                 q.get(last, 0), raw.get(last, [0, 0])[1],
                 true_price(code, q.get(last, 0), last)))
