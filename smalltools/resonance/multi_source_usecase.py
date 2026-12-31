# -*- coding: utf-8 -*-
"""多源候选 + 通用指标 pipeline 接入四周期（2026-12-31）。

用户口径：
  · 高息 + indicator_pipeline.py       → 中长线
  · ETF + indicator_pipeline.py        → ETF（基金）
  · 雷达 TOP10 + 抄底 + indicator_pipeline.py → 短线

两种工作模式（env `MULTI_SOURCE_MODE`）：
  · `input`（输入）：各源经指标 pipeline 硬剔/软加分后**替换**该周期基线候选；源为空则保留基线；
  · `union`（并集，默认）：各源经指标 pipeline 过滤后**并入**该周期基线候选（按代码去重，
    保留原候选主序，附加候选按 `indicator_priority` 软加分排后）。
开关：`MULTI_SOURCE_USECASE=off` 关闭。数据源全部本地 JSON，纯读取不联网。
"""
from __future__ import annotations

import json
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from signals import indicator_pipeline as IP  # noqa: E402

SOURCES = {
    "短线": ("data/picks/ambush_top5.json", "data/picks/dip_rebound_pick.json",
             "data/picks/dip_universe_cache.json"),
    "中线": ("data/picks/dividend_selection.json",),
    "长线": ("data/picks/dividend_watch.json", "data/picks/dividend_selection.json"),
    "基金": ("data/picks/etf_live_picks.json", "data/etf_t_signals.json",
             "data/picks/etf_stat_pool.json"),
}


def _c6(code):
    return "".join(ch for ch in str(code or "") if ch.isdigit())[-6:]


def _secid(raw):
    s = str(raw or "").strip()
    c6 = _c6(s)
    if len(c6) != 6:
        return ""
    if s[:2].lower() in ("sh", "sz", "bj"):
        return s[:2].lower() + c6
    return ("sh" if c6[0] in "569" else ("bj" if c6[0] in "48" else "sz")) + c6


def _read(rel):
    p = os.path.join(ROOT, rel)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or None
    except Exception:  # noqa: BLE001
        return None


def _extract(rel):
    """从各类本地候选文件抽出 {secid, code, name, score, source}。"""
    d = _read(rel)
    if not isinstance(d, dict):
        return []
    tag = os.path.basename(rel).replace(".json", "")
    # etf_stat_pool.json 形态：{sh512480: {name, snaps}, ...}
    if tag == "etf_stat_pool":
        return [{"secid": _secid(k), "code": _c6(k),
                 "name": str((v or {}).get("name") or ""), "score": 0.0, "source": tag}
                for k, v in d.items() if _secid(k)]
    raw_rows = []
    for key in ("items", "picks", "rows", "signal_today", "approach"):
        v = d.get(key)
        if isinstance(v, list) and v:
            raw_rows = v
            break
    out = []
    for r in raw_rows:
        if isinstance(r, str):
            raw = r
            name, score = "", 0.0
        elif isinstance(r, dict):
            raw = r.get("secid") or r.get("code") or r.get("symbol") or ""
            name = str(r.get("name") or "")
            score = float(r.get("score") or r.get("grade_score") or r.get("div_yield") or 0)
        else:
            continue
        sid = _secid(raw)
        if not sid:
            continue
        out.append({"secid": sid, "code": sid[2:], "name": name,
                    "score": score, "source": tag})
    return out


def collect(period):
    seen, out = set(), []
    for rel in SOURCES.get(period, ()):
        for it in _extract(rel):
            c6 = _c6(it["code"])
            if c6 and c6 not in seen:
                seen.add(c6)
                out.append(it)
    return out


def apply(groups, cache=None):
    if str(os.environ.get("MULTI_SOURCE_USECASE", "on")).lower() in ("off", "0", "false"):
        return groups, None
    mode = os.environ.get("MULTI_SOURCE_MODE")
    if not mode:
        try:
            with open(os.path.join(ROOT, "data", "qmt_bridge", "auto_orders_config.json"),
                      encoding="utf-8") as f:
                mode = (json.load(f) or {}).get("multi_source_mode")
        except Exception:  # noqa: BLE001
            mode = None
    mode = str(mode or "union").lower()
    if mode in ("off", "0", "false"):
        return groups, None
    if mode not in ("union", "input"):
        mode = "union"
    out, notes = dict(groups), []
    for period in ("短线", "中线", "长线", "基金"):
        base = list(groups.get(period) or [])
        src = collect(period)
        if not src:
            continue
        kept, st = IP.run(src, lambda it: _snaps_of(it, cache), score_of=lambda it: it.get("score") or 0)
        if not kept:
            notes.append("%s 源 %d 全被指标闸剔除" % (period, len(src)))
            continue
        if mode == "input":
            out[period] = kept
        else:
            have = {_c6(r.get("secid") or r.get("code")) for r in base}
            extra = [r for r in kept if _c6(r.get("code")) not in have]
            out[period] = base + extra
        notes.append("%s %s 源%d→过闸%d" % (period, mode, len(src), len(kept)))
    return out, "多源+指标闸：" + "；".join(notes) if notes else None


def _snaps_of(item, cache):
    sid = item.get("secid") or ""
    c6 = sid[-6:]
    if cache:
        ent = cache.get(sid) or cache.get(c6)
        if isinstance(ent, dict) and ent.get("snaps"):
            return ent["snaps"]
        for k, v in cache.items():
            if str(k)[-6:] == c6 and isinstance(v, dict) and v.get("snaps"):
                return v["snaps"]
    return []


if __name__ == "__main__":
    for p in ("短线", "中线", "长线", "基金"):
        src = collect(p)
        kept, st = IP.run(src, lambda it: [])
        print(p, "src", len(src), "kept", len(kept), "veto", (st or {}).get("veto"),
              [(r["code"], r["name"]) for r in kept[:5]])
