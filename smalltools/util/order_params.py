# -*- coding: utf-8 -*-
"""选股下单纪律「系统参数 / 用户参数」单一事实源（2026-12-31）。

  · system_params：由回测给出的默认最优值（只读展示，随统计升级）；
  · user_params  ：用户覆盖值（UI 编辑后立即生效，「恢复系统默认」即清空）；
  · 优先级：user_params > 旧平铺键(兼容) > system_params > 内置 DEFAULTS。

存于 data/qmt_bridge/auto_orders_config.json，与 exe「⚙ 下单参数」同一份文件。
"""
from __future__ import annotations

import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PATH = os.path.join(ROOT, "data", "qmt_bridge", "auto_orders_config.json")

DEFAULTS = {
    "daily_max_orders": 3,       # 四周期全天最多下单 3 只
    "lot_by_price": True,        # 按单价分档股数
    "lot_price_threshold": 20.0, # 20 元价格线
    "lot_below": 200,            # 低于价格线买 200 股（2 手）
    "lot_above": 100,            # 高于价格线最多 100 股（1 手）
    "short_max_hold_days": 5,    # 超短线持有上限 5 交易日
    "short_no_t": True,          # 超短线不做 T、不格局，5 日内寻高点卖出
    "multi_source_mode": "union",# union(并集保基线) / input(替换) / off(关闭)
}


def load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def system():
    cfg = load()
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (cfg.get("system_params") or {}).items() if k in DEFAULTS})
    return out


def user():
    cfg = load()
    return {k: v for k, v in (cfg.get("user_params") or {}).items() if k in DEFAULTS and v is not None}


def effective():
    cfg = load()
    out = system()
    # 兼容旧平铺字段（仅当 user_params 未显式设置该项时）
    for k in DEFAULTS:
        if k not in (cfg.get("user_params") or {}) and cfg.get(k) is not None:
            out[k] = cfg[k]
    out.update(user())
    return out


def save_user(updates=None, reset=False):
    """写 user_params（reset=True 清空覆盖 = 恢复系统默认），并同步平铺键供旧脚本读取。"""
    cfg = load()
    if reset:
        cfg["user_params"] = {}
    else:
        u = dict(cfg.get("user_params") or {})
        u.update({k: v for k, v in (updates or {}).items() if k in DEFAULTS})
        cfg["user_params"] = u
    eff = effective()
    for k in ("daily_max_orders", "lot_by_price", "lot_price_threshold",
              "lot_below", "lot_above", "short_max_hold_days", "short_no_t",
              "multi_source_mode"):
        cfg[k] = eff[k]
    cfg["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)
    return eff


if __name__ == "__main__":
    print(json.dumps({"system": system(), "user": user(), "effective": effective()},
                     ensure_ascii=False, indent=1))
