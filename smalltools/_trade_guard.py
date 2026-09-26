# -*- coding: utf-8 -*-
"""## 交易风控闸门（Trade Guard）—— PC 侧单一事实源（2026-09-26）

用户需求：手机上要能随时改「要不要自动买卖」「单笔最多买多少股 / 单价不超过多少」。

### 设计原则
**唯一事实源放 PC**（`data/trade_guard.json`），APK 只是遥控器：
- PC 侧脚本（选股/推送/未来 QMT 下单）与 APK 侧执行器都读这一份；
- 手机上点了开关 → 走 `guard.set` 写 PC → 两端下次读取即生效（无需重装 APK）。

### 字段
| 键 | 含义 | 默认 |
|---|---|---|
| `enabled` | 自动买卖总开关（关 = 任何自动下单都只记录） | false |
| `dryRun` | 影子模式：仍走全流程但不真下单（先看几天信号质量） | true |
| `maxOrderQty` | 单笔最大股数 | 500 |
| `maxOrderPrice` | 单笔最高单价（防追高/防误填） | 50.0 |
| `maxOrderAmount` | 单笔**总价**上限（股数×单价，0=不限制） | 0.0 |
| `maxPositions` | 最多同时持仓只数 | 8 |
| `maxSingleRatio` | 单票占总仓位上限 % | 20.0 |
| `dailyMaxOrders` | 每日最多下单笔数 | 5 |
| `allowBuy` / `allowSell` | 买/卖分开的总闸 | true |

### CLI
    python smalltools/_trade_guard.py --get
    python smalltools/_trade_guard.py --set enabled=true dryRun=false maxOrderQty=300
    python smalltools/_trade_guard.py --reset
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD_FILE = os.path.join(ROOT, "data", "trade_guard.json")

DEFAULTS = {
    "enabled": False,          # 自动买卖总开关
    "dryRun": True,            # 影子模式（不真下单）
    "allowBuy": True,
    "allowSell": True,
    "maxOrderQty": 500,        # 单笔最大股数
    "maxOrderPrice": 50.0,     # 单笔最高单价
    "maxOrderAmount": 0.0,     # 单笔总价上限（0=不限制）
    "maxPositions": 8,         # 最多持仓只数
    "maxSingleRatio": 20.0,    # 单票占总仓位上限 %
    "dailyMaxOrders": 5,       # 每日最多下单笔数
}

_BOOL_KEYS = {"enabled", "dryRun", "allowBuy", "allowSell"}
_INT_KEYS = {"maxOrderQty", "maxPositions", "dailyMaxOrders"}
_FLOAT_KEYS = {"maxOrderPrice", "maxOrderAmount", "maxSingleRatio"}


def _coerce(key: str, raw):
    """把 CLI/HTTP 传来的字符串转成正确类型（未知键原样返回字符串）。"""
    if key in _BOOL_KEYS:
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes", "on", "开", "是")
    if key in _INT_KEYS:
        return int(float(raw))
    if key in _FLOAT_KEYS:
        return float(raw)
    return raw


def load() -> dict:
    """读配置（缺字段用默认值补齐，文件不存在即返回默认）。"""
    cfg = dict(DEFAULTS)
    try:
        with open(GUARD_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k, v in data.items():
                cfg[k] = _coerce(k, v) if k in DEFAULTS else v
    except (OSError, ValueError):
        pass
    return cfg


def save(cfg: dict, by: str = "") -> dict:
    cfg = dict(cfg)
    cfg["updatedAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if by:
        cfg["updatedBy"] = by
    os.makedirs(os.path.dirname(GUARD_FILE), exist_ok=True)
    tmp = GUARD_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, GUARD_FILE)
    return cfg


def update(pairs: dict, by: str = "") -> dict:
    """局部更新（只改传入的键），返回更新后的完整配置。"""
    cfg = load()
    for k, v in (pairs or {}).items():
        if k in ("updatedAt", "updatedBy"):
            continue
        cfg[k] = _coerce(k, v) if k in DEFAULTS else v
    # 2026-09-26 保护：面板上把「单笔最高单价 / 最大股数」清空或填 0 时，
    # `price > 0` 恒真 → **真实下单会被全部拒掉**（实测踩到 maxOrderPrice=0.0）。
    # 0 / 负数一律视为"未设置"，回落到默认值。
    if float(cfg.get("maxOrderPrice") or 0) <= 0:
        cfg["maxOrderPrice"] = DEFAULTS["maxOrderPrice"]
    if int(cfg.get("maxOrderQty") or 0) <= 0:
        cfg["maxOrderQty"] = DEFAULTS["maxOrderQty"]
    return save(cfg, by=by)


def reset() -> dict:
    return save(dict(DEFAULTS), by="reset")


def check_order(qty: int, price: float, kind: str = "buy") -> dict:
    """下单前校验（供 PC/APK 执行层统一调用）。

    @return {'ok': bool, 'reason': str, 'dryRun': bool}
    """
    cfg = load()
    if not cfg.get("enabled"):
        return {"ok": False, "reason": "自动买卖总开关关闭（enabled=false）", "dryRun": True}
    if kind == "buy" and not cfg.get("allowBuy", True):
        return {"ok": False, "reason": "买入闸门关闭（allowBuy=false）", "dryRun": True}
    if kind == "sell" and not cfg.get("allowSell", True):
        return {"ok": False, "reason": "卖出闸门关闭（allowSell=false）", "dryRun": True}
    if qty <= 0:
        return {"ok": False, "reason": "股数非法：%s" % qty, "dryRun": False}
    if qty > cfg.get("maxOrderQty", 0):
        return {"ok": False, "reason": "超过单笔最大股数 %s（本次 %s）"
                % (cfg.get("maxOrderQty"), qty), "dryRun": False}
    if price > cfg.get("maxOrderPrice", 0):
        return {"ok": False, "reason": "超过单笔最高单价 %s（本次 %.3f）"
                % (cfg.get("maxOrderPrice"), price), "dryRun": False}
    max_amount = float(cfg.get("maxOrderAmount") or 0)
    if max_amount > 0 and qty * price > max_amount:
        return {"ok": False, "reason": "超过单笔总价上限 %s（本次 %.2f = %s×%.3f）"
                % (max_amount, qty * price, qty, price), "dryRun": False}
    return {"ok": True, "reason": "", "dryRun": bool(cfg.get("dryRun", True))}


def main() -> int:
    ap = argparse.ArgumentParser(description="交易风控闸门（PC 侧单一事实源）")
    ap.add_argument("--get", action="store_true", help="打印当前配置")
    ap.add_argument("--set", nargs="*", default=None, metavar="k=v",
                    help="局部更新，如 --set enabled=true maxOrderQty=300")
    ap.add_argument("--reset", action="store_true", help="恢复默认")
    a = ap.parse_args()

    if a.reset:
        print(json.dumps(reset(), ensure_ascii=False, indent=2))
        return 0
    if a.set is not None:
        pairs = {}
        for item in a.set:
            if "=" not in item:
                print("跳过非法项（需 k=v）: %s" % item)
                continue
            k, v = item.split("=", 1)
            pairs[k.strip()] = v.strip()
        print(json.dumps(update(pairs, by="cli"), ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(load(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
