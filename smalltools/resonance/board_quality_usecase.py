# -*- coding: utf-8 -*-
"""分板块基本面质量接入四周期选股（2026-12-31）。

五年 A/B（bt/four_period_ambush_input_bt.py）：
  · 全切埋伏输入时，叠加分板块质量（主板PE≤50/创业≤80/科创≤150、均不亏损）后
    收盘 PF 1.18→1.37~1.39、≥5% 达标率 38.7%→44.5%；
  · 不硬删（避免错过高弹性未覆盖财报票），采用「质量 ok 排前」软加权，并给每条候选
    打 board / quality_ok 标记供 UI 与日志展示。
开关：BOARD_QUALITY_USECASE=off 关闭。
"""
from __future__ import annotations

import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def apply(groups):
    if str(os.environ.get("BOARD_QUALITY_USECASE", "")).lower() in ("off", "0", "false"):
        return groups, None
    from resonance import board_quality_filter as BQ
    out, n_ok, n_tot = dict(groups), 0, 0
    for period in ("短线", "中线", "长线", "基金"):
        rows = list(groups.get(period) or [])
        if not rows:
            continue
        decorated = []
        for x in rows:
            c6 = str(x.get("secid") or x.get("code") or "")[-6:]
            q = BQ.judge(c6)
            decorated.append(dict(x, board=q["board"], quality_ok=q["ok"]))
            n_tot += 1
            n_ok += 1 if q["ok"] else 0
        decorated.sort(key=lambda r: (not r.get("quality_ok"),))
        out[period] = decorated
    return out, "分板块基本面质量软加权：ok %d/%d" % (n_ok, n_tot)
