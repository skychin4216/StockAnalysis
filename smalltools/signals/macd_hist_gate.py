# -*- coding: utf-8 -*-
"""MACD 绿区过滤闸（2026-12-17 用户口径）。

**只对中线 / 长线 / 波段选股链生效**，短线三态链与做T**不加**
（回测 §194：绿区(HIST<0) 20日 PF 0.97 负期望，红区 1.37；但 5日几乎无差 1.22→1.24，
故短线不该过滤，避免误杀超跌反抽）。

节点契约：
  module      macd_hist_gate
  sourceNode  上游候选节点 id（默认 n_screen）
  fast/slow/sig  12/26/9（vnpy 口径，HIST=(DIF−DEA)×2）
  minHist     0（HIST >= minHist 才保留）
  periods     可选白名单 "mid,long,swing"（为空=不过滤周期；XML 只挂目标链，
              这里是第二道自守卫，防 phase_c_score 共享文件误伤短线）

输入：[(code, score)] / {"rows":[...]} / {"codes":[...]}
输出：过滤后的 [(code, score)]，写 ctx.stage(node.id) + ctx.stage("macd_hist_gate")
无未来函数：MACD 只用 asof 当日及之前的 close。

双端镜像：APK `MacdHistGateNode.kt` + NodeRegistry("macd_hist_gate")。
"""
from __future__ import print_function
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TOOLS)

from signals.indicators import macd as _macd  # noqa: E402


def _pairs(x):
    out = []
    if isinstance(x, dict):
        if isinstance(x.get("rows"), list):
            x = x["rows"]
        elif isinstance(x.get("codes"), list):
            x = x["codes"]
        else:
            return out
    if not isinstance(x, (list, tuple)):
        return out
    for it in x:
        if isinstance(it, (list, tuple)) and len(it) >= 2 and isinstance(it[0], str):
            try:
                out.append((it[0], float(it[1])))
            except (TypeError, ValueError):
                continue
        elif isinstance(it, dict):
            c = str(it.get("code") or it.get("secid") or "")
            if c:
                try:
                    out.append((c, float(it.get("score") or 0.0)))
                except (TypeError, ValueError):
                    out.append((c, 0.0))
        elif isinstance(it, str):
            out.append((it, 0.0))
    return out


def _closes_at(ctx, code, asof, need=60):
    """从 ctx.cache 取 asof 前的最近 need 根收盘（前复权连续序列，符号判定不受复权影响）。"""
    cache = getattr(ctx, "cache", None) or {}
    bare = str(code or "")[-6:]
    ent = (cache.get(code) or cache.get("sh" + bare) or cache.get("sz" + bare)
           or cache.get("bj" + bare))
    snaps = (ent or {}).get("snaps") or []
    if asof:
        snaps = [s for s in snaps if str(s.get("date") or "") <= str(asof)[:10]]
    out = []
    for s in snaps:
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if c > 0:
            out.append(c)
    return out[-need:] if len(out) >= 30 else []


def filter_pairs(ctx, pairs, periods, min_hist=0.0, fast=12, slow=26, sig=9):
    """通用 MACD 绿区过滤（供末端节点内嵌调用，零 XML 改动）。

    periods: 允许过滤的周期集合，如 {"mid","long","swing"}；
             当前 ctx period 不在集合内 → **原样透传**（短线/做T 完全不受影响）。
    返回过滤后的 [(code, score)]（保持原顺序，不重排）。
    """
    cur = str((getattr(ctx, "adaptive", None) or {}).get("period") or "").lower()
    if periods and cur and cur not in periods:
        return pairs
    if not pairs:
        return pairs
    asof = getattr(ctx, "asof", None)
    out, dropped = [], 0
    for code, score in pairs:
        closes = _closes_at(ctx, code, asof)
        if not closes:
            dropped += 1
            continue
        _, _, hist = _macd(closes, fast, slow, sig)
        if hist[-1] < min_hist:
            dropped += 1
            continue
        out.append((code, score))
    if dropped:
        ctx.notes.append("[macd_hist_gate] period=%s 剔绿区/无日线 %d 只，留 %d"
                         % (cur or "?", dropped, len(out)))
    return out


def macd_hist_gate(ctx, node, inputs):
    cfg = node.config or {}
    src = cfg.get("sourceNode") or "n_screen"
    fast = int(cfg.get("fast") or 12)
    slow = int(cfg.get("slow") or 26)
    sig = int(cfg.get("sig") or 9)
    try:
        min_hist = float(cfg.get("minHist") if cfg.get("minHist") is not None else 0.0)
    except (TypeError, ValueError):
        min_hist = 0.0
    periods = {x.strip().lower() for x in str(cfg.get("periods") or "").split(",") if x.strip()}

    # 第二道周期自守卫：phase_c_score 是 mid/short 共享文件，短线圈 period=short 时直接透传
    cur_period = str((getattr(ctx, "adaptive", None) or {}).get("period") or "").lower()
    if periods and cur_period and cur_period not in periods:
        cand0 = _pairs(ctx.get(src) if ctx.get(src) is not None else inputs)
        ctx.notes.append("[macd_hist_gate] period=%s 不在白名单 %s → 透传 %d 只"
                         % (cur_period, sorted(periods), len(cand0)))
        return cand0

    cand = _pairs(ctx.get(src) if ctx.get(src) is not None else inputs)
    if not cand:
        ctx.notes.append("[macd_hist_gate] 上游 %s 无候选" % src)
        return []

    asof = getattr(ctx, "asof", None)
    kept, drop = [], {"green": 0, "nodata": 0}
    for code, score in cand:
        closes = _closes_at(ctx, code, asof)
        if not closes:
            drop["nodata"] += 1
            continue     # 无日线 → 保守剔除（绿区过滤是硬闸，宁缺勿滥）
        _, _, hist = _macd(closes, fast, slow, sig)
        if hist[-1] < min_hist:
            drop["green"] += 1
            continue
        kept.append((code, score))
    kept.sort(key=lambda x: -x[1])
    ctx.notes.append("[macd_hist_gate] %s 入=%d 出=%d（绿区剔%d 无日线剔%d）minHist=%.1f"
                     % (src, len(cand), len(kept), drop["green"], drop["nodata"], min_hist))
    ctx.stage(node.id, kept)
    ctx.stage("macd_hist_gate", kept)
    # 2026-12-17：overwriteNode —— 把过滤结果**原地写回上游节点的 stage key**，
    # 使下游无需改 srcNode（D相/输出节点仍读原 key 即拿到过滤后候选）。
    # 这是"末端加闸零侵入"的关键：只加一个节点+一条 Link，下游一行不改。
    overwrite = str(cfg.get("overwriteNode") or "").strip()
    if overwrite:
        ctx.stage(overwrite, kept)
    return kept
