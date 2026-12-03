#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选股质量闸门（2026-11-07 样本外正向规则落地，软降权不删票）。

依据 `docs/量化统计与算法手册.md §51.2` / `data/_stats/pick_quality_gate.json`：
  · `low_pe`（0 < PE静 ≤ 50）是唯一 train/valid 双正规则：
    train alpha +2.60% / 合格率 37.8% / 盈亏比 2.03；
    valid alpha +2.87% / 合格率 65.5% / 盈亏比 1.62。
  · 分桶：PE 0~20 +4.83%、20~50 +1.59%、>50 -2.92%、亏损/NA -2.35%
    （与 §51.1「高 PE 杀估值」独立吻合）。
  · `drop_bad_src` valid alpha +1.04%（关停恐慌日抄底 / ETF top5 段，
    在 `_publish_candidates._build_candidate_sections` 落地）。

⚠ 设计原则（照 `_regime_gate.apply_regime_coef` 范式）：
  **只乘系数改排序，绝不硬拦截、绝不删票** —— D5 硬否决的历史教训是「丢好票」。
  PE 取不到（数据未拉到）时系数 1.0，不误伤。
  `mode` = off / report（只记录）/ coef（默认，实际改分）；
  由 `data/_pick_quality_gate.json` 的 `applied_to_production` + `mode` 控制，
  env `QUALITY_GATE` 可覆盖。本模块目前只挂 PC 主算钩子（§3.2：PC 主算优先）；
  APK 本地 DAG 兜底尚未镜像该系数闸门（历史遗留，并非「APK 不该独立算」）。
"""
from __future__ import annotations

import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CFG_PATH = os.path.join(ROOT, "data", "_pick_quality_gate.json")

COEF_PE_OK = 1.10        # 0 < PE <= 50：样本外正向，轻度加权
COEF_PE_BAD = 0.85       # PE > 50 或亏损：样本外负向，软降权
COEF_PE_NA = 1.00        # PE 缺失只是数据未拉到，不罚
PE_OK_MAX = 50.0


def load_config():
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _with_ratio(it, ratio, coef):
    """按 scored 元素形态写回（dict 补 quality_coef；元组保持 (cid, score)）。"""
    if isinstance(it, dict):
        d = dict(it)
        d["ratio"] = round(ratio, 4)
        d["quality_coef"] = round(coef, 3)
        return d
    return (it[0], round(ratio, 4))


def apply_quality_coef(scored, cache=None, mode=None):
    """对 scored 做 PE 软降权 → (new_scored, report_lines)。异常时原样返回。"""
    cfg = load_config()
    applied = bool(cfg.get("applied_to_production"))
    real_mode = (mode or os.environ.get("QUALITY_GATE")
                 or cfg.get("mode") or "coef").lower()
    if not applied or real_mode == "off" or not scored:
        return scored, []
    try:
        from screen import regime_gate as RG 
        pe_map = RG._load_pe_map()
        entry_fields = RG._entry_fields
    except Exception:  # noqa: BLE001
        return scored, []

    out, lines = [], []
    cnt = {"ok": 0, "bad": 0, "na": 0}
    for it in scored:
        secid, ratio = entry_fields(it)
        pe = pe_map.get(secid) or pe_map.get(str(secid)[-6:])
        try:
            pe = float(pe) if pe not in (None, "", "—", "-") else None
        except (TypeError, ValueError):
            pe = None
        if pe is None:
            coef, why, k = COEF_PE_NA, "", "na"
        elif 0 < pe <= PE_OK_MAX:
            coef, why, k = COEF_PE_OK, "PE%.0f×%.2f" % (pe, COEF_PE_OK), "ok"
        else:
            coef, why, k = COEF_PE_BAD, "PE高/亏损×%.2f" % COEF_PE_BAD, "bad"
        cnt[k] += 1
        out.append(it if real_mode == "report"
                   else _with_ratio(it, ratio * coef, coef))
        if why:
            lines.append("%s:%s" % (str(secid)[-6:], why))

    head = ("质量闸门(%s) PE≤%.0f×%.2f / 高PE亏损×%.2f | 命中 ok=%d bad=%d na=%d"
            % (real_mode, PE_OK_MAX, COEF_PE_OK, COEF_PE_BAD,
               cnt["ok"], cnt["bad"], cnt["na"]))
    return out, [head] + lines[:20]


if __name__ == "__main__":
    print(json.dumps({
        "config": load_config().get("status"),
        "applied": load_config().get("applied_to_production"),
        "mode": load_config().get("mode"),
        "demo": apply_quality_coef([("sh600141", 80.0), ("sz300502", 70.0),
                                    {"secid": "sh601398", "ratio": 60.0}], mode="report"),
    }, ensure_ascii=False, indent=2, default=str))
