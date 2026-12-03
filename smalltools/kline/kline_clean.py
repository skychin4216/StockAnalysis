# -*- coding: utf-8 -*-
"""K 线脏点检测与清洗（2026-11-29 首版 → 2026-11-30 判据重写）。

## 历史（首版判据已废弃，勿再沿用）

首版口径：**脏根 = close < 该票正常量级（后 25% 中位价）的 1/5 → 直接剔除**。
该口径在 2026-11-30 被证伪 —— 它把**正常的前复权形态**当成脏点：

    五粮液 sz000858  前复权后历史价 4.8 元、现价 131 元 → 后 25% 中位价 131.63
    → 阈值 131.63/5 = 26.33 → 6796 根里有 4217 根（62%）被判"脏"而剔除
    → 上证指数 8763 根剔 3963 根（45%）、山西汾酒剔 76%……

**前复权后历史价天然远低于现价**（累计分红送转的必然结果），不是脏数据。
首版清洗在全池误剔 **323879 根**，等于把高分红票的历史段全毁了。

## 现在的口径（真脏点 = 复权口径交错）

`data/kline_store.json` 的历史脏段来自 **两套复权口径交错**：同一票在相邻交易日于
「加法复权低价」与「前复权真实价」间来回跳（347/839 只票，如兴业银行 2013-12
收 0.157 ↔ 10.85 交替），产生 ±6800% 的**假涨跌**。

真脏点特征（与正常前复权/真实除权台阶区分得开）：
- 极端倍数跳变：close / prev_close > 5 或 < 0.2；
- 且**紧邻回归**（下一根就回到正常量级）——说明是一次口径错位，不是真实除权台阶；
- 真实除权台阶是**单向持续**的（跌下去就一直跌在新价位），不会跳回来。

## 根治状态（2026-11-30）

`_kline_rebuild.py` 已用 **腾讯不复权 raw + 东财送转记录**重建全池 834 只，
得到**全程连续**的前复权序列（src=tencent_raw_qcf）：

| 指标 | 重建前 | 重建后 |
|---|---|---|
| 极端跳变(>5x/<0.2x) | 19 处 | **1 处**（盈新发展 2011-07-08 重组复牌，真实事件） |
| 负收盘 | 有 | **0** |
| 历史根数 | — | **完全不变**（重建只修价格口径，不删根） |

→ **本模块的清洗已退化为"兜底体检"，不是主防线**。主防线是源数据已干净。

## 用法

    from kline.kline_clean import clean_snaps, load_clean_store, audit_store
    snaps = clean_snaps(raw_snaps)     # 只剔「真脏点」（口径交错），不剔正常前复权
    store = load_clean_store()         # 已 sanitize + clean 的整库
    rep = audit_store()                # 体检报告：列出仍存在的脏票（不修改数据）

## 开关

环境变量 `KLINE_CLEAN=0` 关闭清洗（返回原对象，零拷贝）。
"""
from __future__ import print_function
import io
import json
import os
import statistics
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
STORE = os.path.join(ROOT, "data", "kline_store.json")

EXTREME_UP = 5.0        # close/prev > 5 倍 → 口径错位
EXTREME_DOWN = 0.2      # close/prev < 0.2 倍 → 口径错位
REGRESSION_LOOKAHEAD = 2  # 往后看几根判断"是否回归正常量级"


def _enabled():
    return os.environ.get("KLINE_CLEAN", "1").strip().lower() not in (
        "0", "false", "off", "no")


def clean_snaps(snaps):
    """剔除**真脏点**（复权口径交错），保留正常前复权与真实除权台阶。

    判据：某根 close 相对前收是极端倍数（>5x 或 <0.2x），且**往后 2 根内就回到
    正常量级**（说明是口径错位插了一根，不是真实台阶）。这类根直接剔除。

    ⚠ 与首版口径的区别：首版用「close < 后 25% 中位价 / 5」判脏，会误剔
    正常前复权历史段（五粮液剔 62%、上证指数剔 45%），已废弃。

    不做缩放（缩放会保留脏段内部被放大的相对波动）。
    """
    if not snaps or not _enabled():
        return snaps
    n = len(snaps)
    closes = []
    for s in snaps:
        try:
            closes.append(float(s.get("close") or 0))
        except (TypeError, ValueError):
            closes.append(0.0)

    dirty = set()
    for i in range(1, n):
        prev = closes[i - 1]
        c = closes[i]
        if prev <= 0 or c <= 0:
            continue
        r = c / prev
        if not (r > EXTREME_UP or r < EXTREME_DOWN):
            continue
        # 往后看：若很快回到与 prev 同量级 → 口径错位插针
        back = False
        for k in range(i + 1, min(n, i + 1 + REGRESSION_LOOKAHEAD)):
            ck = closes[k]
            if ck <= 0:
                continue
            # 回到 prev 的 [1/2, 2] 倍区间 → 判为回归
            if prev * 0.5 <= ck <= prev * 2.0:
                back = True
                break
        if back:
            dirty.add(i)
    if not dirty:
        return snaps
    return [s for i, s in enumerate(snaps) if i not in dirty]


def load_clean_store(store_path=None, sanitize=True):
    """加载 kline_store：sanitize_snaps（压极端脏根）+ clean_snaps（剔口径错位根）。"""
    sys.path.insert(0, HERE)
    from kline import kline_store as K 
    path = store_path or K.store_path()
    raw = K.load_store() if hasattr(K, "load_store") else json.load(io.open(path, encoding="utf-8"))
    out = {}
    for k, v in raw.items():
        if not isinstance(v, dict):
            continue
        sn = v.get("snaps") or []
        if not sn:
            continue
        if sanitize:
            sn = K.sanitize_snaps(sn)
        sn = clean_snaps(sn)
        if len(sn) >= 60:
            out[k] = dict(v, snaps=sn)
    return out


def audit_store(store=None, verbose=True):
    """体检（**不修改任何数据**）：列出仍存在的脏票。

    返回 {"dirty": n, "codes": [{code, name, extreme, neg, steps, src}]}
    """
    if store is None:
        sys.path.insert(0, HERE)
        from kline import kline_store as K 
        store = K.load_store()
    bad = []
    for code, v in (store or {}).items():
        if not isinstance(v, dict):
            continue
        sn = v.get("snaps") or []
        if len(sn) < 60:
            continue
        prev = None
        extreme = 0
        neg = 0
        steps = 0
        for s in sn:
            try:
                c = float(s.get("close") or 0)
            except (TypeError, ValueError):
                c = 0.0
            if c <= 0:
                neg += 1
            if prev and prev > 0 and c > 0:
                r = c / prev
                if r > EXTREME_UP or r < EXTREME_DOWN:
                    extreme += 1
                elif abs(r - 1) > 0.21:
                    steps += 1
            if c > 0:
                prev = c
        if extreme or neg:
            bad.append({"code": code, "name": v.get("name") or "",
                        "extreme": extreme, "neg": neg, "steps": steps,
                        "src": v.get("src") or "", "n": len(sn)})
    bad.sort(key=lambda x: -x["extreme"])
    if verbose:
        print("脏票 %d / %d（极端跳变 %d，负收盘 %d）"
              % (len(bad), len(store or {}),
                 sum(b["extreme"] for b in bad), sum(b["neg"] for b in bad)))
        for b in bad[:40]:
            print("  %-10s %-8s src=%-18s n=%-5d 极端×%d 负×%d 台阶×%d"
                  % (b["code"], b["name"], b["src"], b["n"],
                     b["extreme"], b["neg"], b["steps"]))
    return {"dirty": len(bad), "codes": bad}


if __name__ == "__main__":
    st = load_clean_store()
    n8 = sum(1 for v in st.values() if v["snaps"][0]["date"] <= "2008-12-31")
    print("清洗后 %d 只（2008 起 %d 只）" % (len(st), n8))
    print("--- 体检（原始 store，不修改）---")
    audit_store()
