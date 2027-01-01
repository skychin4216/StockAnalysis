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


def extra_features(snaps):
    """2026 全池 139629 事件实证（bt/public_pipeline_factors_bt.py）新增软特征：
      · pos60≤30%：低位最稳健（fwd20 −0.14/PF0.97 vs 中位 −1.88/PF0.72）→ +1；
      · amp20≥4%：做T/冲高适配（5日最高 +7.49% vs 低振幅 +3.58%）→ +1；
      · 近10日有涨停且 amp20<4%：fwd5 +0.30/PF1.09（n=675 小样本标注）→ +1；
      · 近10日有涨停**不作必要条件**（fwd20 −2.89%/PF0.72 反而是中线负向），仅输出标签。
    """
    if not snaps or len(snaps) < 25:
        return {"pos60": None, "amp20": None, "limit_up_10d": False, "extra_priority": 0, "extra_tag": ""}
    cl = [float(s.get("close") or 0) for s in snaps]
    hi = [float(s.get("high") or c) for s, c in zip(snaps, cl)]
    lo = [float(s.get("low") or c) for s, c in zip(snaps, cl)]
    if min(cl) <= 0:
        return {"pos60": None, "amp20": None, "limit_up_10d": False, "extra_priority": 0, "extra_tag": ""}
    w60 = cl[-60:]
    pos60 = round(100.0 * sum(1 for x in w60 if x <= cl[-1]) / len(w60), 1)
    amps = [(hi[i] - lo[i]) / cl[i - 1] * 100 for i in range(len(cl) - 20, len(cl)) if cl[i - 1] > 0]
    amp20 = round(sum(amps) / len(amps), 2) if amps else 0.0
    code = str(snaps[-1].get("code") or snaps[-1].get("secid") or "")
    lim = 19.8 if any(k in code for k in ("300", "301", "688")) else 9.8
    limit10 = any((cl[i] / cl[i - 1] - 1) * 100 >= lim for i in range(len(cl) - 10, len(cl)))
    pri, tags = 0, []
    if pos60 <= 30:
        pri += 1; tags.append("低位pos60%.0f%%" % pos60)
    if amp20 >= 4.0:
        pri += 1; tags.append("高振幅%.1f%%" % amp20)
    elif limit10:
        pri += 1; tags.append("涨停后低振幅")
    if limit10:
        tags.append("近10日涨停(仅T标签)")
    return {"pos60": pos60, "amp20": amp20, "limit_up_10d": limit10,
            "extra_priority": pri, "extra_tag": "·".join(tags)}


def run_one(snaps):
    """单票评估，返回 indicator_gate.evaluate + 公共软特征（数据不足时保守放行）。"""
    from signals import indicator_gate as IG
    empty = {"ok": False, "hard_veto": False, "veto_reasons": [], "priority": 0,
             "kdj_label": "", "macd_label": "", "obv_bb_label": "",
             "pos60": None, "amp20": None, "limit_up_10d": False,
             "extra_priority": 0, "extra_tag": ""}
    if not snaps or len(snaps) < 35:
        return empty
    try:
        r = dict(IG.evaluate(snaps))
        ex = extra_features(snaps)
        r.update(ex)
        r["priority"] = int(r.get("priority") or 0) + int(ex["extra_priority"])
        return r
    except Exception:  # noqa: BLE001
        return empty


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
                      indicator_priority=int(g.get("priority") or 0),
                      indicator_pos60=g.get("pos60"), indicator_amp20=g.get("amp20"),
                      indicator_limit10d=bool(g.get("limit_up_10d")),
                      indicator_extra_tag=g.get("extra_tag") or "")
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
