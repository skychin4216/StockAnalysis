# -*- coding: utf-8 -*-
"""A 股板块动量榜（2026-12-08，本地日K，离线可算）。

## 为什么加
用户反馈：「盘前情报是不是很固化？前段时间白酒开始涨，但盘前没提示」。
查 `smalltools/news/daily_intel.verdicts()`：它的利好/利空板块**完全由宏观信号规则表生成**
（油价/加息/美元/黄金/CPI/港股联动），**没有任何 A 股自身板块动量输入** → 板块从底部启动时
（白酒、消费这类没有宏大叙事的）永远进不了盘前结论。本模块补上这个缺口。

## 口径
- 成分：`sector_gate._industry_reverse()`（行业中权，来自 `_industry_map`，覆盖 K 线全池）
- 走势：`sector_gate.sector_series()` 的**等权日涨幅序列**（本地 fq 日K，无未来函数）
- 输出：ret3 / ret5 / ret20（复合涨幅%）、连涨天数、成分数
- 排序：先看 ret3（近 3 日启动），并列看 ret5

用法：
  python smalltools/sector/sector_momentum.py            # 打印榜单
  from sector.sector_momentum import rank                # 供 daily_intel 调
"""
from __future__ import print_function

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _comp(series, n):
    """近 n 日复合涨幅（%）。"""
    seg = series[-n:] if len(series) >= n else series
    p = 1.0
    for r in seg:
        p *= (1 + float(r) / 100.0)
    return (p - 1) * 100


def rank(top=8, asof="", min_members=3, min_days=21):
    """板块动量榜 → [{sector, ret3, ret5, ret20, up_streak, n}]，按 ret3 降序。"""
    from sector.sector_gate import _industry_reverse, sector_series, up_streak
    rev = _industry_reverse() or {}
    rows = []
    for sec, codes in rev.items():
        if len(codes) < min_members:
            continue
        try:
            _dates, series = sector_series(sec, asof, days=max(30, min_days + 6))
        except Exception:  # noqa: BLE001
            continue
        if len(series) < min_days:
            continue
        rows.append({
            "sector": sec,
            "ret3": round(_comp(series, 3), 2),
            "ret5": round(_comp(series, 5), 2),
            "ret20": round(_comp(series, 20), 2),
            "up_streak": up_streak(series),
            "n": len(codes),
        })
    rows.sort(key=lambda r: (-r["ret3"], -r["ret5"]))
    return rows[:top]


def text_lines(top=6, asof=""):
    """盘前情报用的纯文本段（列表）。"""
    rows = rank(top=top, asof=asof)
    if not rows:
        return ["  （本地日K不足，未计算）"]
    out = []
    for r in rows:
        flag = "🔥" if (r["ret3"] > 1.5 and r["up_streak"] >= 2) else ""
        out.append("  %s%s  3日%+.2f%% · 5日%+.2f%% · 20日%+.2f%% · 连涨%d日（%d只）"
                   % (flag, r["sector"], r["ret3"], r["ret5"], r["ret20"],
                      r["up_streak"], r["n"]))
    return out


if __name__ == "__main__":
    print("A股板块动量榜（本地日K，3/5/20 日复合涨幅）")
    for ln in text_lines(top=15):
        print(ln)
