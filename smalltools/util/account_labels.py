"""PC 侧账户标签单一事实源（2026-11-06）。

用户口径：PC 的「持仓做T 定性建议 / 做T 计划 / 实仓建议」都要按 APK 创建的账户分类
（apk 精选=main / pc 精选=quant_auto / ID1、ID2…），PC 端新增账户也要同步。

数据来自 `cloud_download` 每轮拉到新镜像后由 `_holdings_mirror_apply.apply()` 重建的：
  - `data/holdings.json`           每条持仓带 `account`
  - `data/holdings_accounts.json`  `accounts[id].label`（APK 上行的账户清单）
  - APK 已删除的账户在该表里带 `deleted: true`（墓碑），PC 不再为它出建议

所有消费方不要各自硬编码 ACC_LABEL；统一走 `label()` / `of_code()`。
"""
from __future__ import annotations

import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = ROOT
HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
ACCOUNTS = os.path.join(ROOT, "data", "holdings_accounts.json")

FALLBACK = {
    "main": "apk 精选",
    "quant_auto": "pc 精选",
    "qmt_live": "QMT实盘·银泰证券",   # 2026-11-19：QMT 真实持仓（独立事实源，非 APK 镜像）
    "paper": "paper模拟盘",          # 2026-12-30：paper 模拟账户（代替 PC 账户）
    "FundQuant": "基金量化",
    "ShortTermQuant": "短线量化",
    "MidTermQuant": "中线量化",
    "LongTermQuant": "长线量化",
}

# 2026-11-27 用户口径：工作台→选股 下的四个分组叫「量化入选」（展示的是选出的票，
# 不是持仓）；只有「工作台→持仓」保留「持仓」二字。PC 侧同名单一事实源。
PICK_SECTION_SUFFIX = "量化入选"


def pick_section_label(acc):
    """账户 id → 选股分组显示名，如 ShortTermQuant → 短线量化入选。"""
    base = FALLBACK.get(str(acc or ""), "")
    if base in ("短线量化", "中线量化", "长线量化", "基金量化"):
        return base.replace("量化", PICK_SECTION_SUFFIX)
    return base


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def label(acc):
    """账户 id → 中文显示名。动态账户未登记时显示后 6 位短码（不再写死汉字标签）。"""
    a = str(acc or "main").strip() or "main"
    doc = _load(ACCOUNTS, {}) or {}
    info = (doc.get("accounts") or {}).get(a) or {}
    return (info.get("label") or FALLBACK.get(a) or ("账户" + a[-6:].upper()))


def is_deleted(acc):
    doc = _load(ACCOUNTS, {}) or {}
    return bool(((doc.get("accounts") or {}).get(str(acc)) or {}).get("deleted"))


def of_code(code6):
    """持仓裸码 → 账户 id（同票多账户时返回第一个；调用方可自行列出全部）。"""
    c6 = str(code6 or "")[-6:]
    for h in _load(HOLDINGS, []) or []:
        if not isinstance(h, dict):
            continue
        if str(h.get("code") or "")[-6:] == c6:
            return str(h.get("account") or "main")
    return "main"


def accounts_of_code(code6):
    """持仓裸码 → 全部账户 id（同票被多个账户持有时用）。"""
    c6 = str(code6 or "")[-6:]
    return [
        str(h.get("account") or "main")
        for h in (_load(HOLDINGS, []) or [])
        if isinstance(h, dict) and str(h.get("code") or "")[-6:] == c6
    ] or ["main"]
