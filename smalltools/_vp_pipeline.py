# -*- coding: utf-8 -*-
"""统一量价/资金评估 Pipeline（2026-09-22 新增）—— **供所有 usecase 调用**。

## 为什么要有这一层

之前 `_vp.py` 里的能力是**分散的函数**，各选股链路想用得自己拼一遍，
容易拼法不一致（同一只票在不同 usecase 里结论相反）。本模块把它们
**收口成一个入口**，任何链路（usecase pipeline / `_publish_candidates` /
`_pick_attribution` / APK 侧同口径实现）都调同一个 `evaluate()`。

## 四个维度怎么组合

| 维度 | 函数 | 回答什么 |
|---|---|---|
| **主力在场** | `main_force_presence` | 主力还在不在？ |
| **机构扫货** | `institutional_accumulation` | 机构正在收还是在倒？ |
| **量价结构** | `position_of` / `distribution_warning` / `price_efficiency` | 位置在哪、有没有派发？ |
| **基本面质量** | `fundamental_gate` | PE 陷阱 / 利润下滑 / 债务？ |

## ★ 权重按周期分档（不是拍脑袋，是回测结论）

`_backtest5d.py` 实测（n=126，近 5 交易日）：

| 维度 | 结论 |
|---|---|
| 主力在场 | **有效**：T+1 在场 +1.72% / 已走 +0.61%（差 2.8 倍）→ 权重最高 |
| 机构扫货 | 与主力在场互补（一个看"在不在"，一个看"在收还是在倒"）|
| 量价位置 | **反了**：high +2.40% > low +0.54%（趋势市动量效应）→ 不能简单加分 |
| 基本面 | **反了**：veto 组 +1.48% 优于 pass 组 +0.57% → 短线不看基本面 |

⇒ 所以：
- **超短/短线**：基本面权重压到 0.05（几乎不生效），位置按**趋势跟随**给分
- **中/长线**：基本面权重 0.30，位置按**左侧低吸**给分

一个 Pipeline 通过 `period` 参数同时服务超短/短/中/长四类 usecase。

用法：
    from _vp_pipeline import evaluate
    r = evaluate(snaps, pf=pf, chip=chip, period="short")
    print(r["score"], r["verdict"])

CLI：
    python _vp_pipeline.py --code 603799 --period short
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _vp  # noqa: E402

# ── 周期 → 权重 ────────────────────────────────────────────────────────────
# 权重随周期变化的原因见模块文档（回测结论，不是拍脑袋）
WEIGHTS = {
    "ultra_short": {"main": 0.40, "acc": 0.35, "vp": 0.20, "fund": 0.05},
    "short":       {"main": 0.40, "acc": 0.30, "vp": 0.25, "fund": 0.05},
    "mid":         {"main": 0.30, "acc": 0.25, "vp": 0.20, "fund": 0.25},
    "long":        {"main": 0.25, "acc": 0.20, "vp": 0.20, "fund": 0.35},
}
DEFAULT_PERIOD = "short"

# 位置得分：趋势市（短线）右侧跟随更好；中长线左侧低吸更稳
POS_SCORE_TREND = {"high": 100.0, "mid": 65.0, "low": 45.0}
POS_SCORE_LEFT = {"low": 100.0, "mid": 70.0, "high": 30.0}


def _norm_period(p: str) -> str:
    p = (p or "").strip().lower()
    alias = {"超短": "ultra_short", "超短线": "ultra_short", "短线": "short",
             "中线": "mid", "中长线": "mid", "长线": "long"}
    return alias.get(p, p if p in WEIGHTS else DEFAULT_PERIOD)


def evaluate(snaps: List[dict], pf: Optional[Dict] = None,
             fund: Optional[Dict] = None, chip: Optional[Dict] = None,
             rsi: float = 0.0, period: str = DEFAULT_PERIOD,
             market_bearish: bool = False,
             include_quality: bool = True) -> Dict:
    """统一评估一只票。

    @param snaps  日线（含 open/high/low/close/volume/date）
    @param pf     基本面：pe / pb / ystz(营收%) / sjltz(净利%) / roe / peg
    @param fund   债务：borrow_to_cap / debt_to_asset
    @param chip   `_chip_dist.summary()` 结果（提供 main_cost）
    @param period 周期，决定权重（见模块文档）
    @return {"score","verdict","blockers","reasons","dims":{...}}
    """
    pf = pf or {}
    fund = fund or {}
    per = _norm_period(period)
    w = WEIGHTS[per]

    if len(snaps or []) < 60:
        return {"score": 0.0, "verdict": "数据不足", "blockers": ["日线不足60根"],
                "reasons": [], "dims": {}}

    # ① 主力在场
    main = _vp.main_force_presence(snaps, chip=chip)
    # ② 机构扫货
    acc = _vp.institutional_accumulation(snaps)
    # ③ 量价结构
    pos = _vp.position_of(snaps, 60)
    warn = _vp.distribution_warning(snaps, rsi=rsi)
    eff = _vp.price_efficiency(snaps, 20)
    # 短线按趋势跟随给分，中长线按左侧低吸给分
    pos_tbl = POS_SCORE_LEFT if per in ("mid", "long") else POS_SCORE_TREND
    pos_score = pos_tbl.get(pos, 50.0)
    # 派发预警扣分（每触发一条 -15），效率极低也扣
    vp_pen = min(45.0, len(warn) * 15.0 + (10.0 if 0 < eff < 0.3 else 0.0))
    vp_score = max(0.0, pos_score - vp_pen)

    # ④ 基本面
    gate = _vp.fundamental_gate(pf, fund) if include_quality else {
        "verdict": "pass", "reasons": []}
    fund_score = {"pass": 100.0, "warn": 55.0, "veto": 0.0}.get(gate["verdict"], 60.0)

    score = (main["score"] * w["main"] + acc["score"] * w["acc"]
             + vp_score * w["vp"] + fund_score * w["fund"])

    # 硬性否决：基本面 veto 时，中长线直接否决（短线仅降级）
    blockers: List[str] = []
    if gate["verdict"] == "veto":
        if per in ("mid", "long"):
            blockers.extend(["基本面否决"] + gate["reasons"][:3])
        else:
            score *= 0.85         # 短线不否决（回测显示短线不看基本面），仅打折
    if market_bearish:
        score *= 0.9
        blockers.append("大盘 BEARISH/顶背离：降权，仅小仓位试仓")

    score = round(max(0.0, min(100.0, score)), 1)
    if blockers and per in ("mid", "long"):
        verdict = "veto"
    elif score >= 70:
        verdict = "strong"
    elif score >= 50:
        verdict = "watch"
    else:
        verdict = "weak"

    reasons: List[str] = []
    reasons.append("主力：%s（%d分）" % (main["verdict"], main["score"]))
    reasons.append("机构：%s（%d分）" % (acc["phase"], acc["score"]))
    reasons.append("量价：位置%s，派发预警%d条，效率%.2f → %.0f分"
                   % (pos, len(warn), eff, vp_score))
    if include_quality:
        reasons.append("基本面：%s → %.0f分" % (gate["verdict"], fund_score))

    return {
        "score": score, "verdict": verdict, "period": per,
        "blockers": blockers, "reasons": reasons,
        "dims": {
            "main_force": main, "accumulation": acc,
            "vp": {"pos": pos, "warn": warn, "efficiency": round(eff, 2),
                   "score": round(vp_score, 1)},
            "quality": gate,
        },
    }


# ══════════════════════════ usecase 节点接口 ══════════════════════════

def run(ctx, node, inputs):
    """usecase pipeline 标准节点接口（`fn(ctx, node, inputs)`）。

    在 `usecase_pipeline.py` 里注册后，任何 usecase XML 都可引用本模块作门控：

        import _vp_pipeline
        NODE_IMPLS["vp_quality_gate"] = _vp_pipeline.run

    @param inputs 候选列表：`[{"code","name","snaps",...}]` 或 `{"items":[...]}`
    @return 通过评估的候选（按 score 降序），并给每项附加 `_vp` 字段
    """
    cfg = getattr(node, "config", {}) or {}
    per = cfg.get("period", DEFAULT_PERIOD)
    min_score = float(cfg.get("min_score", 50))
    keep_blocked = str(cfg.get("keep_blocked", "0")).lower() in ("1", "true", "yes")

    items = inputs.get("items") if isinstance(inputs, dict) else inputs
    if not isinstance(items, list):
        return inputs

    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        snaps = it.get("snaps") or it.get("kline") or []
        r = evaluate(snaps, pf=it.get("fundamentals") or it.get("pf"),
                     fund=it.get("debt") or {}, chip=it.get("chip"),
                     rsi=float(it.get("rsi") or 0),
                     period=per,
                     market_bearish=bool(it.get("market_bearish")))
        it["_vp"] = r
        if r["verdict"] == "veto" and not keep_blocked:
            continue
        if r["score"] >= min_score or keep_blocked:
            out.append(it)
    out.sort(key=lambda x: -(x.get("_vp", {}).get("score") or 0))
    return {"items": out}


def main():
    ap = argparse.ArgumentParser(description="统一量价/资金评估 Pipeline")
    ap.add_argument("--code", required=True, help="6位代码")
    ap.add_argument("--period", default=DEFAULT_PERIOD,
                    choices=list(WEIGHTS) + ["超短", "短线", "中线", "长线"])
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    import re
    import _kline_store
    import _chip_dist

    code6 = re.sub(r"\D", "", args.code)[-6:]
    store = _kline_store.load_store()
    secid = None
    for k in store:
        if re.sub(r"\D", "", k)[-6:] == code6:
            secid = k
            break
    if not secid:
        print("找不到代码:", args.code)
        return 1
    ent = store[secid] or {}
    snaps = ent.get("snaps") or []
    try:
        chip = _chip_dist.summary(secid, store) or {}
    except Exception:                                            # noqa: BLE001
        chip = {}

    r = evaluate(snaps, chip=chip, period=args.period)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    print("=== %s %s · 周期=%s ===" % (secid, ent.get("name", ""), r["period"]))
    print("综合分: %.1f   结论: %s" % (r["score"], r["verdict"]))
    for b in r["blockers"]:
        print("  ⛔", b)
    for x in r["reasons"]:
        print("  ·", x)
    print("\n-- 明细 --")
    for x in r["dims"]["main_force"]["reasons"]:
        print("  [主力]", x)
    for x in r["dims"]["accumulation"]["reasons"]:
        print("  [机构]", x)
    return 0


if __name__ == "__main__":
    sys.exit(main())
