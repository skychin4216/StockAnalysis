# -*- coding: utf-8 -*-
"""板块轮动 + 预备队 → 并入短线竞争（2026-11-18 用户Q1）。

用户口径：「板块轮动和预备队如果有用，直接全部输入到短线选股，让他们去竞争是否可以买入，
不再单独推送板块轮动和预备队；相当于让他们作为已半精选的，再加上强共振+趋势向上，
就可以进入生成订单一起竞争」。

做法（单一事实源）：
1. 取 data["prepared"]（三周期并集按 ratio 前15）+ data["rotation"] 的 leaders（板块动量已确认）。
2. 统一做「买共振≥3 + 趋势向上 + 无强卖」过滤（复用 _candidate_resonance_filter，与 APK/埋伏同口径）。
3. 通过的并入 data["groups"]["短线"]，打 `prefiltered_from` 标记（rotation/prepared），
   与其它短线候选一起竞争、一起生成订单；不再单独出组/单独推送。
4. 环境变量 PREFILTERED_MERGE=0 可关闭（A/B 对照）。
"""
from __future__ import print_function
import os


def enabled():
    return os.environ.get("PREFILTERED_MERGE", "1").strip().lower() not in ("0", "false", "no", "off")


def _code_of(item):
    sid = str(item.get("secid") or item.get("code") or "")
    return sid[-6:] if len(sid) >= 6 else sid


def merge(data, log=None):
    """把 prepared + rotation leaders 经共振+趋势过滤后并入短线组。返回统计 dict。"""
    if not enabled():
        return {"disabled": True}
    groups = data.get("groups") or {}
    short = groups.setdefault("短线", [])
    have = {_code_of(it) for it in short}
    have.update(_code_of(it) for its in groups.values() for it in its)

    cands = []
    for it in (data.get("prepared") or []):
        if isinstance(it, dict) and _code_of(it) not in have:
            cands.append(dict(it, prefiltered_from="prepared"))
    for r in (data.get("rotation") or []):
        for l in (r.get("leaders") or []):
            if not isinstance(l, dict):
                continue
            c = _code_of(l)
            if c and c not in have:
                cands.append(dict(l, prefiltered_from="rotation",
                                  sector_mom=r.get("sec_mom"),
                                  catalyst=r.get("catalyst_reason") or r.get("catalyst") or ""))
    if not cands:
        return {"input": 0, "merged": 0}
    # 2026-11-18：过滤模块读 it["code"]，但 prepared 只有 secid、rotation leader 也只有 secid
    # → 必须先补 code 字段（裸6位），否则全部 nodata 不过滤。
    for it in cands:
        if not it.get("code"):
            it["code"] = _code_of(it)
    # 共振+趋势过滤（与 APK 埋伏/_resonance_executor 同口径）
    try:
        import _candidate_resonance_filter as _CRF
        kept, stats = _CRF.filter_items(cands, log=log)
    except Exception as e:  # noqa: BLE001
        if log:
            log("prefiltered 共振过滤异常（不并入）：%s" % e)
        return {"input": len(cands), "merged": 0, "error": str(e)}
    for it in kept:
        short.append(it)
        have.add(_code_of(it))
    if log:
        log("板块轮动+预备队并入短线：input=%d merged=%d (%s)" % (
            len(cands), len(kept), stats.get("by_reason", {})))
    return {"input": len(cands), "merged": len(kept), "filter": stats}
