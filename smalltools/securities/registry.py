# -*- coding: utf-8 -*-
"""证券接口 · 注册表与工厂（框架层）。

## 解决什么问题

项目里已有 `_trade_gateway.GATEWAYS = {"paper":..., "qmt":...}` 这种硬编码字典，
每加一个源就要改工厂函数 + `choices=[...]`。本模块把注册做成**声明式**：

    @register_quote("tencent", caps={CAP_SNAPSHOT}, ready=True,
                    note="腾讯实时，项目主力行情源")
    class TencentQuoteSource(QuoteSource): ...

- `ready=False` 的条目是**骨架/占位**：`make()` 时明确报
  「未实现（真实实现在 alpha）」而不是抛一个看不懂的 ImportError。
- `describe_all()` 输出能力总表，CLI/推送可直接展示"现在能用哪些源"。
"""
from __future__ import annotations

from typing import Callable, Dict, List

QUOTE_SOURCES: Dict[str, dict] = {}
TRADE_CHANNELS: Dict[str, dict] = {}


def _register(store: Dict[str, dict], name: str, cls, caps, ready: bool, note: str, tier: str):
    if not name:
        raise ValueError("注册名不能为空")
    store[name] = {
        "name": name,
        "cls": cls,
        "caps": set(caps or ()),
        "ready": bool(ready),
        "note": note,
        "tier": tier,          # core = 本仓库实现；alpha = 占位，实现在 alpha
    }


def register_quote(name: str, caps=(), ready: bool = True, note: str = "", tier: str = "core"):
    """行情源注册装饰器。"""
    def deco(cls):
        _register(QUOTE_SOURCES, name, cls, caps, ready, note, tier)
        return cls
    return deco


def register_channel(name: str, caps=(), ready: bool = True, note: str = "", tier: str = "core"):
    """交易通道注册装饰器。"""
    def deco(cls):
        _register(TRADE_CHANNELS, name, cls, caps, ready, note, tier)
        return cls
    return deco


def _make(store: Dict[str, dict], name: str, **kw):
    ent = store.get(name)
    if ent is None:
        raise ValueError("未知接口 %r；可选：%s" % (name, ", ".join(sorted(store))))
    if not ent["ready"]:
        raise NotImplementedError(
            "%s 为**框架占位**，真实实现放在 alpha（%s）" % (name, ent["note"] or "无说明"))
    return ent["cls"](**kw)


def make_quote(name: str, **kw):
    """按名字创建行情源。"""
    return _make(QUOTE_SOURCES, name, **kw)


def make_channel(name: str, **kw):
    """按名字创建交易通道。"""
    return _make(TRADE_CHANNELS, name, **kw)


def describe_all() -> List[dict]:
    """能力总表（CLI `--list` / 推送展示用）。"""
    out = []
    for kind, store in (("quote", QUOTE_SOURCES), ("channel", TRADE_CHANNELS)):
        for name, ent in sorted(store.items()):
            out.append({
                "kind": kind,
                "name": name,
                "caps": sorted(ent["caps"]),
                "ready": ent["ready"],
                "tier": ent["tier"],
                "note": ent["note"],
            })
    return out


def render_table() -> str:
    """人类可读的能力总表。"""
    rows = describe_all()
    if not rows:
        return "（无已注册接口）"
    w = max(len(r["name"]) for r in rows) + 2
    lines = ["%-6s %-*s %-8s %-6s %s" % ("类型", w, "名称", "状态", "来源", "说明")]
    lines.append("-" * 78)
    for r in rows:
        lines.append("%-6s %-*s %-8s %-6s %s" % (
            r["kind"], w, r["name"],
            "✅ 可用" if r["ready"] else "⏳ 待实现",
            r["tier"], r["note"]))
    return "\n".join(lines)
