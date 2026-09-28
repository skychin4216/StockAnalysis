# -*- coding: utf-8 -*-
"""导出固化参数 → app/src/main/assets/backtest_params.json
========================================================================
迁移自 smalltools/_export_params.py，与 AutoQuant/smalltools/build_app_params.py
合并升级。AutoQuant 侧不再有 smalltools 的 selected_*.json / factor_ic.json，
改为从 AutoQuant 自身拟合产物导出：

- sell_rules：以 App 现有 backtest_params.json 为基准（APK 本机拟合为准），
  叠加 AutoQuant params_history.json 最新决策的 HOLD_DAYS/STEP_DAYS
  （按默认比例缩放 by_state 的 maxHold，保留相对结构）
- rank_factors：保留基准文件已有内容（PC 三年 walk-forward + IC 排序已固化）
- select_params：保留基准文件已有内容
- t_trade：若 backtest_logs/ttrade_params.json 存在（ttrade_walk_forward.py
  的做T参数拟合产物），用其覆盖 t_trade 区块

产出：app/src/main/assets/backtest_params.json（APK BacktestParamsLoader 读取）。
APK 启动时覆盖默认配置 —— 新用户无需导入历史 K 线即可选股/评估。

用法：
  python export_params.py                        # 默认导出到 app assets
  python export_params.py --out data/params/test.json
  python export_params.py --hold "{...}" --step "{...}"   # 覆盖推荐参数
"""
import argparse
import copy
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "app", "src", "main", "assets", "backtest_params.json")
PARAMS_HISTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "params_history.json")
TT_PARAMS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "backtest_logs", "ttrade_params.json")

# AutoQuant 周期 → App 中文周期
PERIOD_MAP = {"ultra_short": "超短", "short": "短线", "mid": "中线", "long": "长线"}
# App 各周期默认卖出规则兜底（APK 拟合前先用；与 backtest_params.json default 一致）
APP_DEFAULT_RULES = {
    "超短": {"style": "nextday", "maxHold": 2, "tp": 0.0, "sl": 0.0,
             "avg": 0.0, "wr": 0.0, "n": 0},
    "短线": {"style": "streak", "streakDays": 3, "maBreak": 5, "maxHold": 10,
             "tp": 0.0, "sl": 0.0, "avg": 0.0, "wr": 0.0, "n": 0},
    "中线": {"style": "hold", "maxHold": 15, "tp": 20.0, "sl": -10.0,
             "tRatio": 0.4, "avg": 0.0, "wr": 0.0, "n": 0},
    "长线": {"style": "hold", "maxHold": 30, "tp": 40.0, "sl": -12.0,
             "tRatio": 0.4, "avg": 0.0, "wr": 0.0, "n": 0},
}
STATES = ["BULLISH", "OSCILLATION", "BEARISH"]


def load_params_history():
    """读 AutoQuant params_history.json 最新 applied 决策（hold/step）。"""
    if not os.path.exists(PARAMS_HISTORY):
        return {}, {}
    hist = json.load(open(PARAMS_HISTORY, encoding="utf-8"))
    versions = hist.get("versions") or []
    cur = hist.get("current_version")
    rec = next((v for v in versions if v.get("version") == cur),
               versions[-1] if versions else None)
    if not rec:
        return {}, {}
    return rec.get("hold_days") or {}, rec.get("step_days") or {}


def load_base(base_path):
    """基准 backtest_params.json（App 现有固化内容优先保留）。"""
    if os.path.exists(base_path):
        with open(base_path, encoding="utf-8-sig") as f:
            return json.load(f)
    return {}


def build_updated_params(base, hold, step, source_note="export_params"):
    """基于基准 + AutoQuant 推荐 hold/step 更新 sell_rules.maxHold（保留 by_state 相对结构）。"""
    new = copy.deepcopy(base) if base else {}
    changed = False
    sell_rules = new.setdefault("sell_rules", {})
    for en, cn in PERIOD_MAP.items():
        h = hold.get(en)
        sr = sell_rules.get(cn)
        if sr is None:
            sr = sell_rules[cn] = {"default": copy.deepcopy(APP_DEFAULT_RULES[cn]),
                                   "by_state": {}}
        default = sr.get("default")
        if not isinstance(default, dict):
            default = sr["default"] = {}
        old_default = default.get("maxHold")
        if h is None:
            continue
        new_default = int(round(h))
        if old_default is None or int(old_default) != new_default:
            changed = True
        default["maxHold"] = new_default
        # 按旧 default 比例缩放各市场状态 maxHold（保留熊市更短等相对结构）
        by_state = sr.get("by_state")
        if isinstance(by_state, dict) and old_default:
            for st, rule in by_state.items():
                if isinstance(rule, dict) and isinstance(rule.get("maxHold"), (int, float)):
                    scaled = max(1, int(round(rule["maxHold"] * new_default / float(old_default))))
                    if rule["maxHold"] != scaled:
                        changed = True
                    rule["maxHold"] = scaled
        elif isinstance(by_state, dict) and old_default is None:
            # 基准无 default.maxHold：按新 default 原样铺开
            for st in STATES:
                rule = by_state.setdefault(st, copy.deepcopy(APP_DEFAULT_RULES[cn]))
                rule["maxHold"] = new_default
                changed = True
    return new, changed


def merge_ttrade(new):
    """若 AutoQuant 做T拟合产物存在，覆盖 t_trade 区块（APK TTradeEngine 字段口径）。"""
    if not os.path.exists(TT_PARAMS):
        return False
    data = json.load(open(TT_PARAMS, encoding="utf-8"))
    params = data.get("params") or {}
    t_trade = {k: params[k] for k in (
        "supportMa5Factor", "supportMa10Factor",
        "resistanceMa5Factor", "resistanceMa10Factor",
        "nearSupportThreshold", "nearResistanceThreshold",
        "minExpectedProfitPct", "pairProfitPct") if k in params}
    if not t_trade:
        return False
    new["t_trade"] = t_trade
    meta = new.setdefault("meta", {})
    meta["ttrade_source"] = TT_PARAMS
    meta["ttrade_fit_window"] = data.get("valid")
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--base", default=DEFAULT_OUT,
                    help="基准 backtest_params.json（默认=当前 app assets）")
    ap.add_argument("--hold", default=None, help='覆盖推荐 hold，如 \'{"mid": 12}\'')
    ap.add_argument("--step", default=None, help='覆盖推荐 step')
    ap.add_argument("--source", default="export_params.py (params_history + App 基准)",
                    help="source 追溯备注")
    args = ap.parse_args()

    hold, step = load_params_history()
    if args.hold:
        hold = json.loads(args.hold)
    if args.step:
        step = json.loads(args.step)
    if not hold:
        print("警告：params_history.json 无决策记录，sell_rules.maxHold 维持基准不变。")

    base = load_base(args.base)
    new, changed = build_updated_params(base, hold, step, source_note=args.source)

    t_updated = merge_ttrade(new)

    meta = new.setdefault("meta", {})
    meta["pc_hold"] = hold
    meta["pc_step"] = step
    meta["pc_build_time"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not isinstance(meta.get("note"), str):
        meta["note"] = "sell_rules 以 APK 本机拟合为基准，AutoQuant 最新决策叠加 maxHold；" \
                       "select_params/rank_factors 保留 PC 拟合；t_trade 来自 AutoQuant 做T拟合"
    new["generated"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    new["source"] = "AutoQuant %s" % args.source
    if isinstance(new.get("version"), int):
        new["version"] += 1

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(new, f, ensure_ascii=False, indent=1)
    print("已导出 → %s（参数变化: %s，t_trade 更新: %s）"
          % (args.out, "是" if changed else "否", "是" if t_updated else "否"))
    for cn in PERIOD_MAP.values():
        sr = new.get("sell_rules", {}).get(cn, {})
        d = sr.get("default", {})
        print("  %s: default.maxHold=%s（%s）" % (cn, d.get("maxHold"), d.get("style")))
    print("  t_trade = %s" % json.dumps(new.get("t_trade", {}), ensure_ascii=False))
    sys.exit(0 if changed or t_updated else 2)


if __name__ == "__main__":
    main()
