# -*- coding: utf-8 -*-
"""阶段1：合成板块指数（2024 起），用于回溯"板块启动段"。

## 为什么需要合成
`data/_sector_flow_hist.json` 的板块指数只有 2026-05 起的 120 日，覆盖不到 2024。
本脚本用 `_board_members.json`（496 个题材+行业板块）的成分股，从 `kline_store.json`
的日线**等权合成**板块净值曲线（每日对当日有数据的成分股收益取均值），
不含未来函数：第 i 日净值只用 <= i 的收益。

## 输出
`data/_midcore_board_index.json` = {板块名: {n_members, dates[], nav[], eff[]}}
  · eff[i] = 当日参与合成的成分股数量（判断是否有效）
  · 已过滤 close<=0 与 |日涨跌|>21% 的复权坏点（见 AGENTS.md 数据卫生）

用法：python smalltools/midcore_index.py
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import io
import json
import os
from collections import defaultdict

ROOT = _ROOT
STORE = os.path.join(ROOT, "data", "kline_store.json")
BOARD = os.path.join(ROOT, "data", "_board_members.json")
OUT = os.path.join(ROOT, "data", "_midcore_board_index.json")
START = "2024-01-01"


def load_json(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def clean_series(snaps):
    """{date: close}，过滤坏点；坏点之后的第一个有效点也跳过（防累计假收益）。"""
    out = {}
    prev = None
    for s in snaps or []:
        d = s.get("date")
        c = s.get("close")
        if not d or d < START or not c or c <= 0:
            continue
        if prev is not None and abs(c / prev - 1.0) > 0.21:
            prev = None
            continue
        out[d] = c
        prev = c
    return out


def build():
    store = load_json(STORE)
    board = load_json(BOARD)
    result = {}
    for bname, members in board.items():
        px = {}
        for secid in members:
            v = store.get(secid)
            if not isinstance(v, dict):
                continue
            s = clean_series(v.get("snaps", []))
            if len(s) >= 60:
                px[secid] = s
        if len(px) < 2:
            continue

        rets_by_date = defaultdict(list)
        for s in px.values():
            ds = sorted(s)
            for i in range(1, len(ds)):
                r = s[ds[i]] / s[ds[i - 1]] - 1.0
                if abs(r) <= 0.21:
                    rets_by_date[ds[i]].append(r)

        dates = sorted(rets_by_date.keys())
        if len(dates) < 60:
            continue
        nav = 1.0
        navs = []
        eff = []
        for dt in dates:
            rs = rets_by_date[dt]
            nav *= 1.0 + sum(rs) / len(rs)
            navs.append(round(nav, 6))
            eff.append(len(rs))
        result[bname] = {
            "n_members": len(px),
            "dates": dates,
            "nav": navs,
            "eff": eff,
        }
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(
            {"start": START, "universe": len(result), "boards": result},
            f,
            ensure_ascii=False,
        )
    print("板块数", len(result), "→", OUT)
    for b in ["贵金属", "黄金", "机器人", "印制电路板", "传媒", "视频媒体", "小金属"]:
        v = result.get(b)
        if v:
            print("  %-8s 成分=%2d 天数=%d 末值=%.3f" % (b, v["n_members"], len(v["dates"]), v["nav"][-1]))


if __name__ == "__main__":
    build()
