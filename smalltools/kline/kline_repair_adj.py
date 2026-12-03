# -*- coding: utf-8 -*-
"""kline_store 复权坏数据修复（2026-11-02）。

问题（归因实验暴露）：`data/kline_store.json` 里一批高分红票的"前复权"实际是
**加法复权**（raw − 累计分红），历史价格被减成负数，例如
  sh601398 工商银行 2010-09-30 收盘 = **-0.158**、2010-10-15 单日 **+164.88%**。
后果：任何从 2008 年起的回测只要含这些票，就会拿到 -300%/日 假收益
（归因报告里"三态震荡市 5 日 +9.75%"就是这么来的）。

为什么不能在线重建：本机 `web.ifzq.gtimg.cn` 的 qfq 接口 501、
`proxy.finance.qq.com/.../qfq` 报 param error、akshare 连不上；
唯一能用的 `kline/kline` 只给"不复权"的最近 2000 根（2018 起），
没法反推 2008-2018 的正确复权价。

因此采取**逐根剔除**（比整段截断温和得多，2026-11-02 首版试过截断，
会把网宿科技这种"末尾一根坏点"的票砍到只剩 380 根，不可接受）：
  · 坏 bar 判定：close<=0，或 |日涨跌|>60%（A 股单日上限 20%，超 60% 必是复权毛刺；
    21% 阈值不能用 —— 双创 20% 涨停 + 四舍五入经常到 21~22%）
  · 只删坏的那几根，其余全保留；删完不足 60 根的票整只标记为不可用（不删，只报告）
  · 先备份 data/kline_store.json.bak_YYYYmmdd_HHMMSS，再写回并刷新 pickle 缓存

用法：
    python smalltools/_kline_repair_adj.py --dry
    python smalltools/_kline_repair_adj.py
"""
import argparse
import json
import os
import shutil
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from datetime import datetime

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()

STORE = os.path.join(ROOT, "data", "kline_store.json")
MAX_CHG = 60.0    # 超过这个单日涨跌 = 复权毛刺
MIN_KEEP = 60


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def is_bad(s, prev_close=None):
    c = _f(s.get("close"))
    if c is None or c <= 0:
        return True
    # 2026-11-03 修 bug：changePct 字段在 2008~2014 早期数据大量为 0（不可靠），
    # 直接用相邻 close 算单日跳变（加法复权毛刺通常是除权日单日巨跳，而非平滑低价）。
    if prev_close is not None and prev_close > 0:
        if abs(c / prev_close - 1) > MAX_CHG / 100.0:
            return True
    cp = _f(s.get("changePct"))
    return cp is not None and abs(cp) > MAX_CHG


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--min-keep", type=int, default=MIN_KEEP)
    a = ap.parse_args()

    with open(STORE, encoding="utf-8") as f:
        store = json.load(f)
    print("载入 %d 只票" % len(store))

    rows, unusable = [], []
    for code, ent in store.items():
        snaps = ent.get("snaps") or []
        if not snaps:
            continue
        bad, prev = [], None
        for i, s in enumerate(snaps):
            if is_bad(s, prev):
                bad.append(i)
            prev = _f(s.get("close"))
        if not bad:
            continue
        keep = len(snaps) - len(bad)
        if keep < a.min_keep:
            unusable.append((code, ent.get("name") or "", len(snaps), len(bad)))
            continue
        rows.append((code, ent.get("name") or "", len(snaps), len(bad),
                     snaps[bad[0]]["date"], snaps[bad[-1]]["date"], keep))

    rows.sort(key=lambda x: -x[3])
    print("\n需剔除坏 bar 的票 %d 只；剔除后不足 %d 根的 %d 只"
          % (len(rows), a.min_keep, len(unusable)))
    print("%-10s %-10s %7s %7s %-11s %-11s %6s"
          % ("代码", "名称", "总bar", "坏bar", "首个坏点", "最后坏点", "保留"))
    for code, name, n, nb, d0, d1, keep in rows[:25]:
        print("%-10s %-10s %7d %7d %-11s %-11s %6d"
              % (code, name[:8], n, nb, d0, d1, keep))
    if len(rows) > 25:
        print("… 其余 %d 只" % (len(rows) - 25))
    if unusable:
        print("\n剔除后不足 %d 根（仅报告，不动它）：%s"
              % (a.min_keep, ", ".join(c for c, _n, _l, _b in unusable[:10])))

    if a.dry:
        print("\n[dry] 未改动文件。")
        return 0

    bak = STORE + ".bak_" + datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.copy2(STORE, bak)
    print("\n已备份 → %s" % bak)

    dropped = 0
    for code, _n, _t, _b, _d0, _d1, _k in rows:
        snaps = store[code]["snaps"]
        prev = None
        new = []
        for s in snaps:
            if not is_bad(s, prev):
                new.append(s)
            prev = _f(s.get("close"))
        dropped += len(snaps) - len(new)
        store[code]["snaps"] = new

    with open(STORE, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False)
    print("已写回 %s：%d 只票共剔除 %d 根坏 bar（%.1f MB）"
          % (STORE, len(rows), dropped, os.path.getsize(STORE) / 1024.0 / 1024.0))
    try:
        from kline import kline_store as KS 
        KS.save_store(store)
        print("已刷新 pickle 缓存：%s" % KS.cache_path())
    except Exception as e:  # noqa: BLE001
        print("⚠ pickle 缓存刷新失败（下次 load 自动重建）：%s" % e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
