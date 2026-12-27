# -*- coding: utf-8 -*-
"""名称级排除（2026-09-19 用户需求：所有 ST / *ST / 退市整理票一律剔除）。

用户口径：「所有 ST 都有剔除」——选股、订单、复盘巡诊、工具台扫描全部生效。
判定只看名称（不依赖财报/接口），离线可用、零成本：
  · 名称含 ST / *ST / S*ST / SST / PT（老三板）
  · 名称含「退」（退市整理期，如「XX退」）
注意：A股 ST 票名称必定带 ST 标记（*ST 或 ST 前缀），故名称判定可靠。
"""


def is_excluded(name):
    """名称命中 ST / 退市 → True（应剔除）。"""
    n = str(name or "").strip().upper().replace(" ", "").replace("＊", "*")
    if not n:
        return False
    if "ST" in n:            # ST / *ST / S*ST / SST
        return True
    if "PT" in n:            # 老三板（特别转让）
        return True
    if "退" in n:            # 退市整理期（名称以「退」结尾）
        return True
    return False


_NAMES_CACHE = None
_NAMES_MTIME = 0.0


def load_names():
    """轻量名称表（data/code_names.json + candidate_universe.names），不加载 400MB 行情库。"""
    global _NAMES_CACHE, _NAMES_MTIME
    import json
    import os
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    p = os.path.join(root, "data", "code_names.json")
    try:
        mt = os.path.getmtime(p)
    except OSError:
        mt = 0.0
    if _NAMES_CACHE is not None and mt == _NAMES_MTIME:
        return _NAMES_CACHE
    out = {}
    try:
        with open(p, encoding="utf-8") as f:
            out.update({str(k)[-6:]: v for k, v in (json.load(f) or {}).items()})
    except Exception:  # noqa: BLE001
        pass
    try:
        cu = os.path.join(root, "data", "picks", "candidate_universe.json")
        with open(cu, encoding="utf-8") as f:
            d = json.load(f) or {}
        for k, v in (d.get("names") or {}).items():
            out.setdefault(str(k)[-6:], v)
    except Exception:  # noqa: BLE001
        pass
    _NAMES_CACHE, _NAMES_MTIME = out, mt
    return out


def name_of(code, names=None):
    """按 6 位裸码查名称；names 可为调用方额外提供的映射。"""
    bare = "".join(ch for ch in str(code or "") if ch.isdigit())[-6:]
    if not bare:
        return ""
    if names:
        for k, v in names.items():
            if str(k)[-6:] == bare and v:
                return str(v)
    return str(load_names().get(bare) or "")


def is_excluded_code(code, name="", names=None):
    """单一事实源：名称或代码命中 ST / *ST / PT / 退 → True。"""
    if is_excluded(name):
        return True
    return is_excluded(name_of(code, names))


def excluded_reason(name):
    """命中时返回原因文案，未命中返回空串。"""
    n = str(name or "").strip().upper().replace(" ", "")
    if "ST" in n:
        return "ST/*ST 股剔除"
    if "PT" in n:
        return "PT 老三板剔除"
    if "退" in n:
        return "退市整理期剔除"
    return ""
