# -*- coding: utf-8 -*-
"""近 N 个交易日回测：**把「主力在场」这个维度拿去验证**。

## 做什么

读取实盘推送账本（`push_record` 里的「盘中/盘外选股」正文），解析出
每只票的**代码 + 当时的基本面字段**（PE静/PB/营收%/净利%/ROE%/PEG），
然后对它做三重评估，再和**实际后续收益**对照：

| 维度 | 来源 | 判什么 |
|---|---|---|
| **主力在场** | `_vp.main_force_presence` | 主力还在不在（第 1 问的答案）|
| **基本面质量** | `_vp.fundamental_gate` | PE陷阱 / 利润下滑 / 债务（文档1）|
| **量价位置** | `_vp.position_of` / `distribution_warning` | 高位派发还是低位建仓（手册）|
| **实际收益** | `kline` | T+1 / T+3 真实涨跌 |

## 关键：验证「主力在场」有没有用

把票按 `verdict` 分组（主力在场 / 疑似撤退 / 主力已走），
比较各组的**实际收益与胜率** —— 若"在场"组显著更好，说明这个维度有效；
若没差别，说明它只是好看，不能用于决策。

> 这是本项目一贯的纪律：**新因子必须样本外验证，不降才上线**。
> 凭感觉加因子是亏钱最快的方式。

用法：
    python _backtest5d.py --days 5
    python _backtest5d.py --days 5 --json data/_backtest5d.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

DB = os.path.join(ROOT, "data", "market_data.db")
OUT_JSON = os.path.join(ROOT, "data", "_backtest5d.json")

# 「1) 🆕华友钴业(603799)  ｜ 主力成本 55.2↑+53% ｜ PE静 11.4 ｜ ...」
_ROW_RE = re.compile(r"\d+\)\s*([^(（]+?)\((\d{6})\)")
# 「PE静 11.4」「营收% +49%」「净利% +29%」「ROE% 7.0」「PEG 0.23」「PB 1.36」
_FIELD_RE = {
    "pe": re.compile(r"PE静\s*(-?\d+\.?\d*)"),
    "pb": re.compile(r"PB\s*(-?\d+\.?\d*)"),
    "rev": re.compile(r"营收%\s*([+-]?\d+\.?\d*)"),
    "net": re.compile(r"净利%\s*([+-]?\d+\.?\d*)"),
    "roe": re.compile(r"ROE%\s*(-?\d+\.?\d*)"),
    "peg": re.compile(r"PEG\s*(-?\d+\.?\d*)"),
}


def _num(m):
    if not m:
        return None
    try:
        return float(m.group(1))
    except (ValueError, IndexError):
        return None


def parse_pushes(days: int):
    """从 push_record 取最近 days 个 asof 日的选股 + 当时的基本面字段。"""
    if not os.path.exists(DB):
        print("找不到数据库:", DB)
        return []
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("SELECT trade_date, title, content FROM push_record "
                "WHERE title LIKE '%选股%' AND content LIKE '%当日选股%' "
                "ORDER BY id DESC")
    rows = cur.fetchall()
    by_day = {}
    for _td, title, content in rows:
        m = re.search(r"\|\s*(\d{4}-\d{2}-\d{2})", title or "")
        asof = m.group(1) if m else None
        if not asof or not content:
            continue
        for line in (content or "").split("\n"):
            rm = _ROW_RE.search(line)
            if not rm:
                continue
            name, code = rm.group(1).strip().lstrip("·🔒🆕🟡√"), rm.group(2)
            sub = line[rm.end():]
            pf = {"pe": _num(_FIELD_RE["pe"].search(sub)),
                  "pb": _num(_FIELD_RE["pb"].search(sub)),
                  "ystz": _num(_FIELD_RE["rev"].search(sub)),
                  "sjltz": _num(_FIELD_RE["net"].search(sub)),
                  "roe": _num(_FIELD_RE["roe"].search(sub)),
                  "peg": _num(_FIELD_RE["peg"].search(sub))}
            by_day.setdefault(asof, {})[code] = {"name": name, "pf": pf}
    days_sorted = sorted(by_day.keys(), reverse=True)[:days]
    out = []
    for d in sorted(days_sorted):
        for code, meta in by_day[d].items():
            out.append({"asof": d, "code": code, "name": meta["name"], "pf": meta["pf"]})
    return out


def fwd_return(store, secid, dates, asof, horizon):
    ent = (store or {}).get(secid) or {}
    snaps = ent.get("snaps") or []
    if not snaps or asof not in dates:
        return None
    i = dates.index(asof)
    if i + horizon >= len(dates):
        return None
    m = {str(s.get("date", ""))[:10]: float(s.get("close") or 0) for s in snaps}
    c0 = m.get(dates[i])
    c1 = m.get(dates[i + horizon])
    if not c0 or not c1:
        return None
    return (c1 / c0 - 1.0) * 100.0


def main():
    ap = argparse.ArgumentParser(description="近N日回测（主力在场 × 基本面 × 量价 → 实际收益）")
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--json", default=OUT_JSON)
    args = ap.parse_args()

    import _kline_store
    import _vp
    import _chip_dist

    picks = parse_pushes(args.days)
    if not picks:
        print("没有解析到选股记录")
        return 1
    store = _kline_store.load_store()
    # 统一交易日历（用一只长历史的票做基准不够稳 → 取最长那条）
    best = max(store.values(), key=lambda e: len((e or {}).get("snaps") or [])) or {}
    dates = sorted({str(s.get("date", ""))[:10]
                    for s in (best.get("snaps") or []) if s.get("date")})

    # secid 反查（代码6位 → sh/sz 前缀）
    idx = {}
    for secid, ent in store.items():
        c = re.sub(r"\D", "", secid)[-6:]
        idx.setdefault(c, secid)

    rows = []
    for p in picks:
        secid = idx.get(p["code"])
        if not secid:
            continue
        snaps = (store.get(secid) or {}).get("snaps") or []
        if len(snaps) < 60:
            continue
        try:
            chip = _chip_dist.summary(secid, store) or {}
        except Exception:                                        # noqa: BLE001
            chip = {}
        if chip.get("error"):
            chip = {}

        mf = _vp.main_force_presence(snaps, chip=chip)
        fg = _vp.fundamental_gate(p["pf"], {})
        pos = _vp.position_of(snaps)
        warn = _vp.distribution_warning(snaps)
        r1 = fwd_return(store, secid, dates, p["asof"], 1)
        r3 = fwd_return(store, secid, dates, p["asof"], 3)
        rows.append({"asof": p["asof"], "code": p["code"], "name": p["name"],
                     "main": mf["score"], "verdict": mf["verdict"],
                     "gate": fg["verdict"], "pos": pos,
                     "warn": len(warn), "r1": r1, "r3": r3})

    def group(key):
        g = {}
        for r in rows:
            g.setdefault(r[key], []).append(r)
        return g

    def stat(items, rk):
        v = [r[rk] for r in items if r.get(rk) is not None]
        if not v:
            return None
        return {"n": len(v), "avg": round(sum(v) / len(v), 2),
                "win": round(sum(1 for x in v if x > 0) / len(v) * 100, 1)}

    print("=== 近 %d 个交易日选股回测（样本 %d 只）===" % (args.days, len(rows)))
    print()
    print("--- ① 按【主力在场】分组（验证这个维度有没有用）---")
    print("%-14s %6s %9s %8s %9s %8s" % ("主力判定", "样本", "T+1均值%", "T+1胜率", "T+3均值%", "T+3胜率"))
    for k, items in sorted(group("verdict").items(), key=lambda x: -len(x[1])):
        s1, s3 = stat(items, "r1"), stat(items, "r3")
        if not s1:
            continue
        print("%-14s %6d %9.2f %8.1f %9s %8s"
              % (k, s1["n"], s1["avg"], s1["win"],
                 ("%.2f" % s3["avg"]) if s3 else "-",
                 ("%.1f" % s3["win"]) if s3 else "-"))

    print()
    print("--- ② 按【基本面闸门】分组 ---")
    print("%-14s %6s %9s %8s" % ("闸门判定", "样本", "T+1均值%", "T+1胜率"))
    for k, items in sorted(group("gate").items(), key=lambda x: -len(x[1])):
        s1 = stat(items, "r1")
        if not s1:
            continue
        print("%-14s %6d %9.2f %8.1f" % (k, s1["n"], s1["avg"], s1["win"]))

    print()
    print("--- ③ 按【量价位置】分组 ---")
    print("%-14s %6s %9s %8s" % ("位置", "样本", "T+1均值%", "T+1胜率"))
    for k, items in sorted(group("pos").items(), key=lambda x: -len(x[1])):
        s1 = stat(items, "r1")
        if not s1:
            continue
        print("%-14s %6d %9.2f %8.1f" % (k, s1["n"], s1["avg"], s1["win"]))

    all1 = stat(rows, "r1")
    print()
    print("--- 总体基线 ---")
    if all1:
        print("   n=%d  T+1 均值%+.2f%%  胜率%.1f%%" % (all1["n"], all1["avg"], all1["win"]))

    try:
        os.makedirs(os.path.dirname(args.json), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"days": args.days, "rows": rows}, f, ensure_ascii=False, indent=1)
        print("\n已落盘:", args.json)
    except Exception as e:                                       # noqa: BLE001
        print("落盘失败:", e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
