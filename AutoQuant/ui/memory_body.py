# -*- coding: utf-8 -*-
"""🧠 记忆体（2026-11-05）—— 与 APK 对话页「🧠 记忆体」同口径

APK 侧落在 Room `key_memories`（类别 sector=板块 / stock_focus=个股 / direction=方向，权重 0.9），
由 `StockAIPromptBuilder` 拼进所有 system prompt；PC 侧对应文件 `data/memory_body.json`，
由本模块读写，`AIAssistant` 每次请求前把 `suffix()` 拼进 system prompt —— 即「前置上下文」。

文件格式（字段与 APK 端同名，方便以后经 COS 双向互通）::

    {"updated": "2026-11-05 10:00:00",
     "items": [{"category": "sector", "key": "固态电池", "value": "2027 量产，盯设备端"}]}
"""
from __future__ import annotations

import json
import os
import sys
import time

CAT_LABELS = {
    "sector": "板块",
    "stock_focus": "个股",
    "direction": "方向",
    "indicator": "指标",
    "trading_rule": "规则",
    "general": "偏好",
}
MANUAL_CATS = ("sector", "stock_focus", "direction")


def data_dir() -> str:
    """data/ 目录：开发态=仓库 data/；frozen 优先仓库 data/（与守护同一份），否则 exe 同级 data/。"""
    if getattr(sys, "frozen", False):
        try:
            from ui.paths import repo_data_dir
            d = repo_data_dir()
            if d and os.path.isdir(d):
                return d
        except Exception:  # noqa: BLE001
            pass
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data"))


def path() -> str:
    return os.path.join(data_dir(), "memory_body.json")


def load() -> list:
    p = path()
    if not os.path.isfile(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            j = json.load(f)
        items = j.get("items") if isinstance(j, dict) else j
        return [dict(x) for x in (items or []) if isinstance(x, dict)]
    except Exception:  # noqa: BLE001
        return []


def save(items) -> bool:
    p = path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "items": list(items)}, f, ensure_ascii=False, indent=1)
        return True
    except Exception:  # noqa: BLE001
        return False


def upsert(category: str, key: str, value: str) -> list:
    """同 key 覆盖（与 APK `saveMemoryBody` 一致），返回最新列表。"""
    key = (key or "").strip()
    value = (value or "").strip()
    if not key:
        return load()
    items = load()
    for it in items:
        if str(it.get("key", "")).strip() == key:
            it["category"] = category or it.get("category", "general")
            it["value"] = value or ("重点关注「%s」" % key)
            save(items)
            return items
    items.append({"category": category or "general", "key": key,
                  "value": value or ("重点关注「%s」" % key)})
    save(items)
    return items


def remove(key: str) -> list:
    items = [it for it in load() if str(it.get("key", "")).strip() != (key or "").strip()]
    save(items)
    return items


def render(items=None) -> str:
    """渲染成 prompt 片段；无内容返回空串（与 APK MemoryBodyStore.render 同格式）。"""
    items = load() if items is None else list(items)
    rows = [it for it in items if str(it.get("value", "")).strip()]
    if not rows:
        return ""
    manual = [it for it in rows if it.get("category") in MANUAL_CATS]
    auto = [it for it in rows if it.get("category") not in MANUAL_CATS]
    lines = ["", "【🧠 记忆体（用户长期关注，必须作为本次分析的前置约束；"
                 "与实时数据冲突时以实时数据为准）】"]
    for it in manual:
        lines.append("- [%s] %s：%s" % (CAT_LABELS.get(it.get("category"), "偏好"),
                                        it.get("key", ""), it.get("value", "")))
    for it in auto:
        lines.append("- [%s] %s" % (CAT_LABELS.get(it.get("category"), "偏好"), it.get("value", "")))
    lines.append("")
    return "\n".join(lines)


def suffix() -> str:
    return render()
