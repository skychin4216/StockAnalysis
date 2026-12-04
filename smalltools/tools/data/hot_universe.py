# -*- coding: utf-8 -*-
"""近 N 天热门股票宇宙（2026-11-11 新建，替代静态 midcap 2617 池）。

为什么要有这个模块
────────────────────
`data/picks/candidate_universe.json` 的 `midcap` 2617 只，来自 `data/picks/_small_pool.json`
（2026-09-02 生成，筛选=20~120 亿市值 + ≤40 元 + 剔除核心池），是**纯静态市值池**：
  · 不是行业 / 概念，也不含任何热度或日期维度；
  · `candidate_universe.json` 自身 updated=2026-10-09，一个月没变；
  · 拿它当短线宇宙 = 把 2617 只长期不动的中盘票全拉进独立库，既没意义又贵。

短线真正该覆盖的是「今天 / 近几天被资金拉起来的票」。本项目已有带日期的热门源：
  ① data/_auction_leaders/YYYY-MM-DD.jsonl   当日竞价龙头 50 只/天（含 asof/code/name）
  ② data/_auction_leaders/leaders_history.jsonl  2019 起 1893 个交易日的真龙头（含 asof/code）
  ③ data/_daily_intel.json                  当日盘前情报 picks（含 ts + secid）
  ④ data/selection_records/engine_live/_pick_ledger.jsonl  当日/近日选股台账（含 asof + picks）
  ⑤ data/picks/_hot_sector_pool.json              近一年热门板块成分（保底，394 只，带 ts）
  ⑥ data/_sector_flow_strength.json        板块资金流 top/ambush（仅板块名，用于统计不计入个股）

`hot_codes(days)` 按「相对最新数据日」取近 N 个自然日的 ①②③④，并可用 ⑤ 兜底，
返回去重后的 A 股 secid 列表。默认 days=5（约一周），days=1 即「只取当天」。

单一事实源：`expand_kstore.py --universe hot --days N` 与 `dynamic_kline.py`
都调用本模块，避免各写一份口径。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import datetime
import glob
import json
import os
import re
DATA = os.path.join(_ROOT, "data")

A_RE = re.compile(r"^(sh|sz)\d{6}$")
AUCTION_DIR = os.path.join(DATA, "_auction_leaders")
LEADER_HIST = os.path.join(AUCTION_DIR, "leaders_history.jsonl")
DAILY_INTEL = os.path.join(DATA, "_daily_intel.json")
PICK_LEDGER = os.path.join(DATA, "selection_records", "engine_live", "_pick_ledger.jsonl")
HOT_POOL = os.path.join(DATA, "picks", "_hot_sector_pool.json")
SECTOR_STRENGTH = os.path.join(DATA, "_sector_flow_strength.json")


def _norm(code):
    """按裸码规则统一 sh/sz + 6 位，剔除 ETF / 北交 / 港美股。

    注意：源数据里存在前缀写错的情况（如创业板写成 sh300548、ETF 写成
    sh510050/sz159928），不能盲信原前缀，否则拉 K 线必失败。
    """
    c = str(code or "").strip().lower()
    bare = c[-6:] if re.fullmatch(r"(sh|sz|bj)?\d{6}", c) else ""
    if not bare or not bare.isdigit():
        return None
    # ETF / 基金：15/16/51/56/58 等开头；北交：4/8/92 开头 —— 都不是 A 股个股
    if bare[:2] in ("15", "16", "51", "52", "56", "58", "50") or bare[0] in ("4", "8", "9"):
        return None
    # 个股：6 开头=沪(含科创688)，0/3 开头=深(含创业板300)
    if bare[0] == "6":
        return "sh" + bare
    if bare[0] in ("0", "3"):
        return "sz" + bare
    return None


def _date_of(s):
    """从 'YYYY-MM-DD HH:MM:SS' / 'YYYY-MM-DD' 取日期串。"""
    return str(s or "")[:10]


def _anchor_date():
    """以「最新一份带日期的热门数据」为基准日（不是系统今天）。

    这样回测 / 隔夜 / 非交易日也能正确取到最近 N 天，而不是取到空集。
    """
    dates = []
    for f in glob.glob(os.path.join(AUCTION_DIR, "20*.jsonl")):
        dates.append(os.path.splitext(os.path.basename(f))[0])
    try:
        dates.append(_date_of(json.load(open(DAILY_INTEL, encoding="utf-8")).get("ts")))
    except Exception:
        pass
    dates = [d for d in dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)]
    return max(dates) if dates else datetime.date.today().isoformat()


def _source_stat():
    return {"auction_daily": 0, "leader_history": 0, "daily_intel": 0,
            "pick_ledger": 0, "hot_pool_fallback": 0}


def hot_codes(days=5, include_pool=False, anchor=None, with_stat=False):
    """近 N 天热门 A 股代码（去重保序）。

    Args:
        days: 近 N 个自然日（1=只取当天；默认 5≈一周）
        include_pool: 是否并入「近一年热门板块池」394 只兜底（默认否，保持轻量）
        anchor: 基准日 YYYY-MM-DD，None=自动取最新数据日
        with_stat: 返回 (codes, stat) 便于日志

    Returns:
        list[str] 或 (list[str], dict)
    """
    a = anchor or _anchor_date()
    try:
        lo = (datetime.date.fromisoformat(a) - datetime.timedelta(days=max(1, days) - 1)).isoformat()
    except Exception:
        lo = a
    stat = _source_stat()
    out = []

    def _add(code, key):
        c = _norm(code)
        if c and c not in seen:
            seen.add(c)
            out.append(c)
            stat[key] += 1

    seen = set()

    # ① 当日竞价龙头文件（每个文件 50 只，按文件名日期过滤）
    for f in sorted(glob.glob(os.path.join(AUCTION_DIR, "20*.jsonl"))):
        day = os.path.splitext(os.path.basename(f))[0]
        if not (lo <= day <= a):
            continue
        try:
            for line in open(f, encoding="utf-8"):
                if line.strip():
                    _add(json.loads(line).get("code"), "auction_daily")
        except Exception:
            pass

    # ② 龙头历史台账（2019 起，按 asof 过滤近 N 天）
    try:
        for line in open(LEADER_HIST, encoding="utf-8"):
            if not line.strip():
                continue
            r = json.loads(line)
            d = _date_of(r.get("asof"))
            if lo <= d <= a:
                _add(r.get("code"), "leader_history")
    except Exception:
        pass

    # ③ 当日盘前情报 picks
    try:
        j = json.load(open(DAILY_INTEL, encoding="utf-8"))
        if lo <= _date_of(j.get("ts")) <= a:
            for p in j.get("picks") or []:
                _add(p.get("secid") or p.get("code"), "daily_intel")
    except Exception:
        pass

    # ④ 选股台账（近 N 天的 picks）
    try:
        for line in open(PICK_LEDGER, encoding="utf-8"):
            if not line.strip():
                continue
            r = json.loads(line)
            d = _date_of(r.get("asof"))
            if lo <= d <= a:
                for p in r.get("picks") or []:
                    _add(p.get("secid") or p.get("code"), "pick_ledger")
    except Exception:
        pass

    # ⑤ 近一年热门板块池兜底（仅在显式开启时）
    if include_pool:
        try:
            j = json.load(open(HOT_POOL, encoding="utf-8"))
            for bare in (j.get("stocks") or {}):
                _add(bare, "hot_pool_fallback")
        except Exception:
            pass

    return (out, stat) if with_stat else out


def main():
    import argparse
    ap = argparse.ArgumentParser(description="近 N 天热门股票宇宙")
    ap.add_argument("--days", type=int, default=5, help="近 N 天（1=只取当天）")
    ap.add_argument("--include-pool", action="store_true", help="并入近一年热门板块池兜底")
    ap.add_argument("--anchor", default=None, help="基准日 YYYY-MM-DD（默认最新数据日）")
    args = ap.parse_args()
    codes, stat = hot_codes(args.days, args.include_pool, args.anchor, with_stat=True)
    anchor = args.anchor or _anchor_date()
    print("anchor=%s days=%d -> %d 只" % (anchor, args.days, len(codes)))
    print("来源:", stat)
    print("样例:", codes[:12])


if __name__ == "__main__":
    main()
