# -*- coding: utf-8 -*-
"""股池四页候选来源（2026-11-18 用户需求）——共振埋伏/交易优先从这些票里选。

用户口径：「用龙头/行业/概念 排名靠前的股票 再加上共振信号过滤，最后去筛选，
          那跟原来的 pipeline 怎么配合？」
本模块给出优先级清单（不是过滤掉全池，而是给 scan/候选 排优先级）：
  P1 龙头/概念：data/picks/candidate_universe.json 的 leaders[].codes + etf_top10
  P2 热门：data/picks/hot_stock_pool.json 的 stocks（sources 含行业/龙头/概念）
  P3 行业ETF成分：data/picks/hot_sector_pool.json 的 stocks（取其 etf_funds 映射不到个股，仅热门票）
  P4 备选池：data/picks/watchlist.json
返回按优先级排序的 code 列表（含 source 标签），供 _resonance_ambush.scan(pool=...) 与
_resonance_executor.candidates 优先消费。

与 pipeline 配合说明（关键）：
  - 原 pipeline（XML DAG）负责「全市场宽选 → 三周期 → 订单」，共振闸 n_resgate 在订单位只做 priority 重排；
  - 本模块是「股池窄选」入口：只吃四页排名靠前票做共振二次过滤，产出 data/picks/resonance_ambush.json；
  - 两者并行、互不替代：pipeline 出主线候选，股池共振出埋伏观察，共振交易控制台消费后者。
"""
from __future__ import print_function
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = os.path.dirname(HERE)


def _load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def _full_code(c):
    c = "".join(ch for ch in str(c or "") if ch.isdigit())[-6:]
    if len(c) < 6:
        return ""
    if c[0] in ("6", "9"):
        return "sh" + c
    # 2026-11-23 修：1 开头（159xxx 深市ETF、1xxxxx 深市债）应为 sz，原 fallback 误判成 sh
    if c[0] in ("0", "3", "1"):
        return "sz" + c
    if c[0] in ("4", "8"):
        return "bj" + c
    if c[0] == "5":       # 510/511/512/513/515/518/588 沪市ETF
        return "sh" + c
    return "sh" + c


# 2026-11-26 用户点名的龙头/强势票（弱市反复反包/板块带动），合并进股池数据中心
# 这些票多数不在 kline_store，需 _dynamic_kline.prepare 按需拉取后才进候选。
USER_LEADERS = {
    'sh600127': '金健米业', 'sz002821': '凯莱英', 'sz002900': '哈三联',
    'sz002242': '九阳股份', 'sh600103': '青山纸业', 'sz300024': '机器人',
}


def pool_codes(store=None):
    """返回 [(code, source)]，按优先级 P1→P4 去重。"""
    out = []
    seen = set()

    def add(c, src):
        c = _full_code(c)
        if c and c not in seen and (store is None or c in store):
            seen.add(c); out.append((c, src))

    # P0：用户点名龙头/强势票（仅在 store 含该票时纳入，避免无 K 线票污染）
    for c in USER_LEADERS:
        if store is None or c in store:
            add(c, '用户龙头')
    # P0：持仓永远纳入短线宇宙（2026-12-21 用户规则3：持仓/热门/自选自动补日线）
    try:
        hp = _load(os.path.join(ROOT, "data", "holdings.json")) or []
        for h in hp if isinstance(hp, list) else []:
            if isinstance(h, dict):
                add(h.get("code") or h.get("secid"), "持仓")
    except Exception:
        pass

    cu = _load(os.path.join(ROOT, "data", "picks", "candidate_universe.json")) or {}
    for g in cu.get("leaders") or []:
        for c in g.get("codes") or []:
            add(c, "龙头")
    for c in cu.get("etf_top10") or []:
        add(c if isinstance(c, str) else (c.get("code") or c.get("secid")), "概念/ETF")

    hp = _load(os.path.join(ROOT, "data", "picks", "hot_stock_pool.json")) or {}
    for c in (hp.get("stocks") or {}):
        add(c, "热门")

    hs = _load(os.path.join(ROOT, "data", "picks", "hot_sector_pool.json")) or {}
    for c in (hs.get("stocks") or {}):
        add(c, "行业热门")

    wl = _load(os.path.join(ROOT, "data", "picks", "watchlist.json")) or []
    if isinstance(wl, dict):
        wl = list(wl.values())
    for r in wl if isinstance(wl, list) else []:
        if isinstance(r, dict):
            add(r.get("code") or r.get("stock_code"), "备选池")
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=40)
    a = ap.parse_args()
    rows = pool_codes()
    from collections import Counter
    print("pool size", len(rows), "by source", dict(Counter(s for _, s in rows)))
    for c, s in rows[:a.limit]:
        print(" ", c, s)
