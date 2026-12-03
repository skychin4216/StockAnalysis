# -*- coding: utf-8 -*-
"""共振交易配置（2026-11-18）——PC exe GUI 可改的实盘参数单一事实源。

用户口径：
  - 账户虽然有钱，但总仓位只给 50000，且尽量最多半仓操作（2~30000）；
  - 股价 >50 元不买；
  - 只做一只票，必须从候选中选趋势 + 基本面最好的那只；
  - 这些参数 GUI 可改（不改代码）。

落盘 data/_resonance_config.json，缺省值安全（半仓、低股价、单票）。
"""
from __future__ import print_function
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import tempfile

ROOT = os.path.dirname(HERE)
PATH = os.path.join(ROOT, "data", "_resonance_config.json")

DEFAULTS = {
    "capital_limit": 50000.0,   # 账户分配给该策略的总仓位上限（其余冻结）
    "position_ratio": 0.5,      # 实际可用仓位比例（半仓=0.5 → 25000；用户要 2~30000）
    "max_price": 50.0,          # 股价上限，>此价不买
    "max_stocks": 3,            # 2026-11-20 user: 1->3
    "max_per_round": 1,       # 用户2026-11-20：每次选股只选1只(最优质/wave优先top1)
    "max_per_day": 3,         # 当日最多买入3只
    "max_holdings": 3,        # 最多同时持有3只
    "wave_bonus": 12.0,         # wave(下跌+折价>=1.5%+共振>=3)排序加权; 统计+0.64%
    "ladder_max": 6,            # 单票最多分几档挂单
    "min_resonance": 3,         # 买共振门槛
    "wave_allow": True,         # 下跌趋势票是否允许波段低吸例外
    "main_board_only": True,    # 主板开关（默认开：只买 sh60*/sz00*，排除科创/创业/北交）
    "note": "GUI 可改；capital_limit×position_ratio = 实际每轮可用资金",
    "wave_disc_pct": 4.5,
    # 2026-11-23 档位开关：sector=板块自适应(默认) / uniform=全市场统一
    "wave_disc_mode": "sector",
    "wave_disc_uniform": 5.0,
    # 2026-11-24 D型转折买点（左侧变右侧+次日确认）开关
    "wave_d_enabled": True,
    "wave_point6_enabled": True,  # 2026-11-24 六维波谷接入生产（与其他算法PK）
    "wave_take_profit_pct": 0.8,
    "wave_stop_pct": 10.0,
    "wave_hold_max": 25,
    "wave_first_atr": 3.0, "wave_trail_atr": 2.0, "wave_stop_atr": 2.0,
}


def load():
    """读配置；缺字段用默认值补齐（向前兼容）。"""
    cfg = dict(DEFAULTS)
    # 旧 JSON 先读（兜底兼容）
    try:
        with open(PATH, "r", encoding="utf-8") as f:
            user = json.load(f)
        if isinstance(user, dict):
            for k in DEFAULTS:
                if k in user and not k.startswith("_"):
                    cfg[k] = user[k]
    except Exception:  # noqa: BLE001
        pass
    # 2026-11-18 用户Q7：统一加密库**最后读覆盖**（exe/smalltools/QMT 同一份，为权威源）
    # 2026-11-19 审查修：vault 文件不存在时其 get() 返回默认值，会覆盖旧 JSON 的用户真实配置
    # （换机/删库即触发，实盘资金参数被静默重置）→ 仅当 vault 文件存在时才覆盖。
    try:
        from util import user_vault as _UV 
        if os.path.exists(_UV.VAULT):
            cfg.update({k: v for k, v in (_UV.get("prefs") or {}).items()
                        if k in DEFAULTS and not k.startswith("_")})
    except Exception:  # noqa: BLE001
        pass
    # 类型/范围纠偏（GUI 输入或手工改错时保护实盘）
    try:
        cfg["capital_limit"] = max(1000.0, float(cfg["capital_limit"]))
        cfg["position_ratio"] = min(1.0, max(0.1, float(cfg["position_ratio"])))
        cfg["max_price"] = max(1.0, float(cfg["max_price"]))
        cfg["max_stocks"] = int(min(5, max(1, int(cfg["max_stocks"]))))
        cfg["max_per_round"] = int(min(5, max(1, int(cfg.get("max_per_round", 1)))))
        cfg["max_per_day"] = int(min(10, max(1, int(cfg.get("max_per_day", 3)))))
        cfg["max_holdings"] = int(min(10, max(1, int(cfg.get("max_holdings", 3)))))
        cfg["wave_bonus"] = float(min(30, max(0, float(cfg.get("wave_bonus", 12.0)))))
        cfg["ladder_max"] = int(min(10, max(1, int(cfg["ladder_max"]))))
        cfg["min_resonance"] = int(min(7, max(2, int(cfg["min_resonance"]))))
        cfg["wave_allow"] = bool(cfg["wave_allow"])
        cfg["main_board_only"] = bool(cfg["main_board_only"])
    except Exception:  # noqa: BLE001
        return dict(DEFAULTS)
    return cfg


def save(patch):
    """合并更新并原子落盘。返回最终配置。"""
    cfg = load()
    if isinstance(patch, dict):
        for k in DEFAULTS:
            if k in patch and k != "note":
                cfg[k] = patch[k]
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="_resonance_config_", suffix=".json",
                               dir=os.path.dirname(PATH))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, PATH)
    except Exception:  # noqa: BLE001
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    # 2026-11-18 用户Q7：同步写统一加密库（GUI/执行器/QMT 三端同一份）
    try:
        from util import user_vault as _UV 
        _UV.update("prefs", {k: cfg[k] for k in DEFAULTS})
    except Exception:  # noqa: BLE001
        pass
    return cfg


def available_capital(cfg=None):
    """每轮实际可用资金 = 仓位上限 × 比例（半仓默认 25000）。"""
    cfg = cfg or load()
    return round(float(cfg["capital_limit"]) * float(cfg["position_ratio"]), 2)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", nargs="*", default=[], help="key=value 如 capital_limit=30000 position_ratio=0.5")
    a = ap.parse_args()
    if a.set:
        patch = {}
        for kv in a.set:
            if "=" in kv:
                k, v = kv.split("=", 1)
                if k in DEFAULTS and k != "note":
                    patch[k] = float(v) if k in ("capital_limit", "position_ratio", "max_price") else v
        print(json.dumps(save(patch), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(load(), ensure_ascii=False, indent=2))
        print("available:", available_capital())
