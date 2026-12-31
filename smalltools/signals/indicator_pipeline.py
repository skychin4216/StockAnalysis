# -*- coding: utf-8 -*-
"""通用「指标硬闸 + OBV/BB 软加分」Pipeline（2026-12-31）。

单一事实源：四周期选股、共振伏击（备选池埋伏）、推送展示主表全部调用本模块，
不再各自手写 KDJ/MACD 判据。上游只负责提供 (item, snaps, score) 与是否截断到 gi。

规则（bt/indicator_gate_bt.py 16 月 A/B 实证；手册 §322/§324）：
  · 硬剔：KDJ K 从上向下穿 D（≤3根死叉）、MACD 刚变绿（红→绿/死叉 ≤2根）；
  · 软加分：OBV>MAOBV(30) 且 close>BOLL中轨(MA20) +2、近3根从下向上穿均线各 +1、
    KDJ金叉 +1；`norm_score×10 + 1.5×priority` 进入原排序，不盖过动量/评分主序；
  · 逐条附 indicator_kdj / indicator_macd / indicator_obv_bb / indicator_priority。
开关：INDICATOR_GATE_USECASE=off 关闭（全局一致）。
"""
from __future__ import annotations

import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def enabled():
    return str(os.environ.get("INDICATOR_GATE_USECASE", "")).lower() not in ("off", "0", "false")


def run_one(snaps):
    """单票评估，返回 indicator_gate.evaluate 的结果（数据不足时保守放行）。"""
    from signals import indicator_gate as IG
    if not snaps or len(snaps) < 35:
        return {"ok": False, "hard_veto": False, "veto_reasons": [], "priority": 0,
                "kdj_label": "", "macd_label": "", "obv_bb_label": ""}
    try:
        return IG.evaluate(snaps)
    except Exception:  # noqa: BLE001
        return {"ok": False, "hard_veto": False, "veto_reasons": [], "priority": 0,
                "kdj_label": "", "macd_label": "", "obv_bb_label": ""}


def run(items, snaps_of, score_of=None, annotate=True):
    """通用 pipeline：过滤 + 软加分排序 + 指标标注。

    items: 候选列表；snaps_of(item) → 截至决策时点的日线 snaps（旧→新）；
    score_of(item) → 原选股分（None 时按原顺序稳定排序）。
    返回 (kept_decorated, stats)。
    """
    if not enabled() or not items:
        return list(items), None
    cache = {}
    kept, n_tot, n_veto, n_pri = [], 0, 0, 0
    for it in items:
        key = it.get("secid") or it.get("code") or it.get("name") or ""
        if key not in cache:
            cache[key] = run_one(snaps_of(it))
        g = cache[key]
        n_tot += 1
        if g.get("hard_veto"):
            n_veto += 1
            continue
        n_pri += 1 if int(g.get("priority") or 0) >= 3 else 0
        if annotate:
            it = dict(it, indicator_kdj=g.get("kdj_label") or "",
                      indicator_macd=g.get("macd_label") or "",
                      indicator_obv_bb=g.get("obv_bb_label") or "",
                      indicator_priority=int(g.get("priority") or 0))
        kept.append(it)
    if score_of is not None and kept:
        ss = [float(score_of(r) or 0) for r in kept]
        lo, hi = min(ss), max(ss)
        span = hi - lo
        kept.sort(key=lambda r: -(((float(score_of(r) or 0) - lo) / span if span > 0 else 0.5) * 10.0
                                  + 1.5 * int(r.get("indicator_priority") or cache.get(
                                      r.get("secid") or r.get("code") or r.get("name") or "", {}).get("priority") or 0)))
    return kept, {"total": n_tot, "veto": n_veto, "high_priority": n_pri}


def apply(groups, cache=None):
    """四周期分组版（publish_candidates.run_once 调用）。"""
    def _snaps_of(it):
        sid = str(it.get("secid") or it.get("code") or "")
        c6 = sid[-6:]
        if cache:
            ent = cache.get(sid) or cache.get(c6)
            if isinstance(ent, dict) and ent.get("snaps"):
                return ent["snaps"]
            for k, v in cache.items():
                if str(k)[-6:] == c6 and isinstance(v, dict) and v.get("snaps"):
                    return v["snaps"]
        return []

    def _score_of(it):
        return float(it.get("score") or 0) or float(it.get("ratio") or 0) * 100

    if not enabled():
        return groups, None
    out, tot, veto, pri = dict(groups), 0, 0, 0
    for period in ("短线", "中线", "长线", "基金"):
        rows = list(groups.get(period) or [])
        if not rows:
            continue
        kept, st = run(rows, _snaps_of, score_of=_score_of)
        out[period] = kept
        if st:
            tot += st["total"]; veto += st["veto"]; pri += st["high_priority"]
    return out, "指标硬闸+OBV/BB软加分：剔%d/%d，高优先%d" % (veto, tot, pri)


if __name__ == "__main__":
    import json
    print(json.dumps(run_one(sys.argv[1:] or []), ensure_ascii=False))
