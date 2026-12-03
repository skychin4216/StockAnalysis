# -*- coding: utf-8 -*-
"""扩展 kline_store 覆盖到**高息池**（2026-11-30 新增）。

## 为什么要做

`kline_store.json` 现在 839 只（263 万 bar），但**高息池**（分红明细∩融资明细）有 **5421 只**，
store 只覆盖 **14.9%**；周期行业票 519 只里只覆盖 26.8%。
→ 长线价值闸的候选池被 store 的覆盖度**人为限死**：
   真实的高息周期股（北方铜业 000737、海亮股份 002203、潞化科技 600691…）根本没数据，
   闸门永远看不到它们。

**这不是价格质量问题，是覆盖度问题**：
`data/kline_store.json` 已用腾讯 **raw（不复权）** 全量重建（839 只 / 负收盘 0 /
超 21% 假跳变 0），现有 834 只的价格质量是好的 → **不需要重建已有的票**，
只需要把**缺失的票**按同一套 raw 流程补进来。

## 做法

复用 `_kline_rebuild.py` 的已验证流程（同一套代码，不另起炉灶）：
1. 腾讯 `newfqkline` 拉 **raw（不复权）** 全历史（每段 640 根向前翻页）；
2. 用东财送转/派息记录重建**连续前复权因子**：
   `f(e) = (close_prev − dps) / ((1 + r/10) · close_prev)`、`qcf(t) = raw(t) · Π_{e>t} f(e)`；
3. `verify_raw` 自检（只拦「非除权日的向下跳空」）；
4. 写回 store，标 `src=tencent_raw_qcf`。

## 用法

    python smalltools/_kline_expand_highdiv.py --list          # 看缺口清单
    python smalltools/_kline_expand_highdiv.py --fetch --limit 300   # 抓 raw（只写 raw 缓存）
    python smalltools/_kline_expand_highdiv.py --build --limit 300   # 重建 + 写回 store

⚠ **必须串行**：两个任务同时写 store 的 tmp 会 `os.replace` 报 PermissionError。
⚠ **先 --fetch 再 --build**：抓取是网络密集（每只 ~2 秒），分批跑更稳。
"""
from __future__ import print_function
import argparse
import datetime as dt
import json
import os
import shutil
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()

from kline import kline_rebuild as RB # noqa: E402
from term import long_value_gate as G # noqa: E402

STORE = RB.STORE
RAW_CACHE = RB.RAW_CACHE


def _prefixed(code):
    """裸码 → sh/sz/bj 前缀（按号段判断）。"""
    c = str(code)[-6:]
    if c.startswith(("60", "68", "51", "58", "11", "5")):
        return "sh" + c
    if c.startswith(("00", "30", "15", "16", "12", "18")):
        return "sz" + c
    if c.startswith(("43", "83", "87", "88", "92")):
        return "bj" + c
    return "sh" + c


def missing_codes(store=None):
    """store 里缺失的、**真实上市**的高息池票（分红∩融资，且市场快照有记录）。

    市场快照（`data/_market_snapshot.json`，4600 只东财行业+名称）能区分
    「真上市票只是 store 没抓」与「分红明细里的僵尸/退市记录」。
    """
    if store is None:
        with open(STORE, encoding="utf-8") as f:
            store = json.load(f)
    have = set(str(k)[-6:] for k in store.keys())
    div = G._data(G.DIV_MKT) or {}
    fin = G._data(G.FIN_MKT) or {}
    snap = G._snapshot() or {}
    pool = set(div) & set(fin)
    out = []
    for c in sorted(pool):
        if c in have:
            continue
        meta = snap.get(c) or {}
        if not (meta.get("name") or ""):
            continue                      # 快照无记录 → 不认为是真上市票
        if "退" in (meta.get("name") or ""):
            continue
        out.append(c)
    return out


def cmd_list(a):
    with open(STORE, encoding="utf-8") as f:
        store = json.load(f)
    miss = missing_codes(store)
    snap = G._snapshot() or {}
    cyc = [c for c in miss if G._is_cyclical((snap.get(c) or {}).get("industry") or "")]
    div = G._data(G.DIV_MKT) or {}
    fin = G._data(G.FIN_MKT) or {}
    pool = set(div) & set(fin)
    print("store %d 只；高息池 %d 只；缺失且真上市 %d 只（其中周期 %d 只）"
          % (len(store), len(pool), len(miss), len(cyc)))
    print("覆盖缺口占比：%.1f%%" % ((len(miss) * 100.0) / max(len(pool), 1)))
    if a.limit:
        miss = miss[:a.limit]
    for c in miss[:30]:
        m = snap.get(c) or {}
        print("  %s %-10s %s" % (c, m.get("name"), m.get("industry")))
    if len(miss) > 30:
        print("  ... 共 %d 只" % len(miss))
    return miss


def cmd_fetch(a):
    with open(STORE, encoding="utf-8") as f:
        store = json.load(f)
    miss = missing_codes(store)
    if a.limit:
        miss = miss[:a.limit]
    print("待抓 raw：%d 只" % len(miss))
    t0 = time.time()
    got = RB.fetch_raw_many([_prefixed(c) for c in miss], workers=a.workers)
    print("抓完 %d 只，用时 %.0fs" % (len(got), time.time() - t0))
    data = RB.raw_cache_get()
    data.update(got)
    tmp = RAW_CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "data": data}, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, RAW_CACHE)
    print("已写 %s（%d 只）" % (RAW_CACHE, len(data)))
    return 0


def cmd_build(a):
    with open(STORE, encoding="utf-8") as f:
        store = json.load(f)
    miss = missing_codes(store)
    if a.limit:
        miss = miss[:a.limit]
    snap = G._snapshot() or {}
    print("待建 %d 只" % len(miss))
    ok = 0
    skipped = 0
    for i, c in enumerate(miss, 1):
        code = _prefixed(c)
        if code in store:
            continue
        meta = snap.get(c) or {}
        entry = {"name": meta.get("name") or c,
                 "industry": meta.get("industry") or "",
                 "snaps": []}
        r = RB.rebuild_code(code, entry, apply_changes=True)
        if not r:
            skipped += 1
            continue
        snaps, stats = r
        if len(snaps) < 60:
            skipped += 1
            continue
        store[code] = entry
        ok += 1
        if i % 20 == 0 or i == len(miss):
            print("  [%d/%d] 建成 %d，跳过 %d" % (i, len(miss), ok, skipped))
    if ok:
        bak = STORE + ".bak_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.copy2(STORE, bak)
        print("已备份 → %s" % bak)
        tmp = STORE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, STORE)
        print("已写回 %s：新增 %d 只，总 %d 只" % (STORE, ok, len(store)))
    else:
        print("无新增，未写盘")
    return 0


def main():
    ap = argparse.ArgumentParser(description="扩展 kline_store 覆盖到高息池")
    ap.add_argument("--list", action="store_true", help="看缺口清单")
    ap.add_argument("--fetch", action="store_true", help="抓 raw（只写 raw 缓存）")
    ap.add_argument("--build", action="store_true", help="重建并写回 store")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    if a.list:
        cmd_list(a)
    elif a.fetch:
        cmd_fetch(a)
    elif a.build:
        cmd_build(a)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
