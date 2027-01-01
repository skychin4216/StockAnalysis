# -*- coding: utf-8 -*-
"""多源候选 + 通用指标 pipeline 接入四周期（2026-12-31 定稿）。

用户口径（2026-12-31 修正）：
  · **短线不能用雷达/抄底替换** → 短线只保留 WBO + 信号共振 + 通用 indicator_pipeline，
    本模块 SOURCES 不再含短线；
  · 高息 + indicator_pipeline.py → 中长线（中线用精选、长线用高息观察池，周期性分档）；
  · ETF + indicator_pipeline.py  → 基金（并集补充；2027-01-01 起并入低波红利/高股息 ETF 精选池，
    A/B 见 bt/dividend_etf_source_ab.py：红利10只 20日 +0.67%/PF1.59、动态离场 +0.52%/PF1.85
    明显优于原22只进攻型 ETF 的 −2.64%/PF0.55、+0.10%/PF1.04）。

两种工作模式（env `MULTI_SOURCE_MODE` 或「⚙ 下单参数」multi_source_mode）：
  · `input`（输入）：各源经指标 pipeline 硬剔/软加分后**替换**该周期基线候选；源为空则保留基线；
  · `union`（并集，默认）：各源经指标 pipeline 过滤后**并入**该周期基线候选（按代码去重）。
开关：`MULTI_SOURCE_USECASE=off` 或 config `multi_source_mode=off` 关闭。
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

# 2026-12-31 定稿：短线由 WBO+共振+indicator_pipeline 独占，不并入雷达/抄底；
# 高息按周期分档（中线=精选、长线=高息观察池），ETF 并入基金。
SOURCES = {
    "中线": ("data/picks/cyclical_low_position.json", "data/picks/dividend_selection.json"),
    "长线": ("data/picks/cyclical_low_position.json", "data/picks/dividend_watch.json",
             "data/picks/dividend_selection.json"),
    "基金": ("data/picks/etf_live_picks.json", "data/etf_t_signals.json",
             "data/picks/etf_stat_pool.json", "data/picks/etf_dividend_selection.json"),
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
    # S 级低位候选只取 s_rows（PB10年低分位 + 经营现金流覆盖分红 + 周期非顶部）
    if tag == "cyclical_low_position":
        raw_rows = d.get("s_rows") or []
    for key in ("items", "picks", "rows", "signal_today", "approach"):
        if raw_rows:
            break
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
            if tag == "cyclical_low_position":
                score = float(r.get("ocf_div_cover") or 0) * 5 + (100 - float(r.get("pb_pct_10y") or 50)) * 0.1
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
            from util import order_params as OP
            mode = OP.effective().get("multi_source_mode")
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


_ETF_CACHE = {}


def _local_etf_snaps():
    """离线 ETF 前复权日线兜底（只加载生产基金源实际用到的代码，避免全缓存入内存）。"""
    if _ETF_CACHE:
        return _ETF_CACHE
    wanted = {_secid(it["code"]) for it in collect("基金")}
    for rel in ("data/etf_dividend_kline_cache.json", "data/etf_quality_kline_cache.json"):
        d = _read(rel)
        if isinstance(d, dict):
            for k, v in d.items():
                if k in wanted and isinstance(v, list) and len(v) >= 35 and k not in _ETF_CACHE:
                    _ETF_CACHE[k] = v
    return _ETF_CACHE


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
    if sid.startswith(("sh5", "sz15")):
        return _local_etf_snaps().get(sid) or []
    return []


if __name__ == "__main__":
    for p in ("短线", "中线", "长线", "基金"):
        src = collect(p)
        kept, st = IP.run(src, lambda it: [])
        print(p, "src", len(src), "kept", len(kept), "veto", (st or {}).get("veto"),
              [(r["code"], r["name"]) for r in kept[:5]])
