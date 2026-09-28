# -*- coding: utf-8 -*-
"""
把 PC 端拟合结果（HOLD_DAYS/STEP_DAYS 建议）转换为手机 App 的
backtest_params.json 格式，供上传回流。

对应关系（AutoQuant 周期名 → App 周期名）：
    ultra_short → 超短     short → 短线     mid → 中线     long → 长线

写入规则：
    1. default.maxHold = 拟合 HOLD_DAYS（优先），STEP_DAYS 无 App 对应字段，记入 meta
    2. by_state.*.maxHold 按旧 default 比例缩放，保留各市场状态的相对结构
    3. version +1，更新 generated/source/period/meta 追溯字段

用法：
    python smalltools/build_app_params.py --fit-json data/params/last_fit.json \\
        --base data/params/backtest_params.json --out data/params/backtest_params.new.json
"""
import argparse
import copy
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# AutoQuant 周期 → App 中文周期
PERIOD_MAP = {
    "ultra_short": "超短",
    "short": "短线",
    "mid": "中线",
    "long": "长线",
}


def build_updated_params(base, recommended, start=None, end=None, source_note="auto_cloud_pipeline"):
    """基于 App 参数基准 + PC 拟合结果，生成新参数 dict。

    Returns:
        (new_params: dict, changed: bool)
    """
    new = copy.deepcopy(base)
    hold = recommended.get("hold") or {}
    step = recommended.get("step") or {}
    changed = False

    sell_rules = new.setdefault("sell_rules", {})
    for en, cn in PERIOD_MAP.items():
        h = hold.get(en)
        if h is None:
            continue
        sr = sell_rules.get(cn)
        if not isinstance(sr, dict):
            continue
        default = sr.get("default")
        if not isinstance(default, dict):
            default = sr["default"] = {}
        old_default = default.get("maxHold")
        new_default = int(round(h))
        if old_default is None or int(old_default) != new_default:
            changed = True
        default["maxHold"] = new_default

        # 按旧 default 比例缩放各市场状态的 maxHold，保留相对结构（如熊市更短）
        by_state = sr.get("by_state")
        if isinstance(by_state, dict) and old_default:
            for state, rule in by_state.items():
                if isinstance(rule, dict) and isinstance(rule.get("maxHold"), (int, float)):
                    scaled = max(1, int(round(rule["maxHold"] * new_default / float(old_default))))
                    if rule["maxHold"] != scaled:
                        changed = True
                    rule["maxHold"] = scaled

    meta = new.setdefault("meta", {})
    meta["pc_hold"] = hold
    meta["pc_step"] = step
    if start and end:
        meta["pc_fit_window"] = "%s ~ %s" % (start, end)
    meta["pc_build_time"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    new["generated"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    new["source"] = "AutoQuant %s" % source_note
    if start and end:
        new["period"] = "%s ~ %s" % (start, end)
    if isinstance(new.get("version"), int):
        new["version"] += 1
    # 参数名（App 端 UI 展示「具体参数名」）：v<版本>（<时间> 拟合 [窗口]）
    meta["name"] = "backtest_params v%s（%s 拟合%s）" % (
        new.get("version", "?"),
        meta["pc_build_time"],
        ("，窗口 %s" % meta["pc_fit_window"]) if meta.get("pc_fit_window") else "",
    )
    return new, changed


def main():
    p = argparse.ArgumentParser(description="把 PC 拟合结果转为 App 参数格式")
    p.add_argument("--fit-json", required=True, help="拟合结果 JSON（含 recommended.hold/step）")
    p.add_argument("--base", required=True, help="App 参数基准 backtest_params.json")
    p.add_argument("--out", required=True, help="输出路径")
    p.add_argument("--source", default="auto_cloud_pipeline", help="source 追溯备注")
    args = p.parse_args()

    with open(args.fit_json, encoding="utf-8-sig") as f:
        fit = json.load(f)
    with open(args.base, encoding="utf-8-sig") as f:
        base = json.load(f)

    recommended = fit.get("recommended") or {}
    new, changed = build_updated_params(
        base, recommended,
        start=fit.get("start"), end=fit.get("end"),
        source_note=args.source)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(new, f, ensure_ascii=False, indent=2)
    print("生成 %s（参数变化: %s）" % (args.out, "是" if changed else "否"))
    sys.exit(0 if changed else 2)


if __name__ == "__main__":
    main()
