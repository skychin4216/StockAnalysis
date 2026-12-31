# -*- coding: utf-8 -*-
"""当日 N 分钟分时只读参考（2026-12-30 用户口径：选股/持仓管理共用，不参与打分决策）。

分层口径：
  · 总的持仓管理 = 大盘 + 板块 + 个股趋势为主；
  · 个股持仓管理引用 3m 分时 = 加仓/减仓与做T的参考；
  · 选股引用 3m 分时 = 当日脉冲/振幅参考，不改选股 DAG 打分；
  · 做T系统自算参数（t_auto_params）才把 3m 统计写进买卖价。

数据源：t_auto_params.intraday_stats（当日 QMT 1m export → minute_history 当日归档），
只用已过 bar，无未来函数。
"""
from __future__ import annotations

import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def holding_ref(c6, bar_min=3):
    """单票持仓管理头部只读分时行。"""
    from t import t_auto_params as AP
    s = AP.intraday_stats(c6, bar_min=bar_min)
    if not s:
        return {"ok": False, "text": "当日%dm分时：无当日1m数据（仅以日线趋势/板块为准）" % bar_min}
    b = s.get("best_bucket") or {}
    text = ("当日%dm分时参考 %s（最优桶命中%.0f%%，均+%.1ftick）｜现价 %.3f / 均价 %.3f / 日高 %.3f"
            "｜仅供加减仓与做T参考，主决策看大盘·板块·个股趋势"
            % (bar_min, s.get("window_hm") or "—", float(b.get("hit_rate") or 0),
               float(b.get("avg_inc_tick") or 0), float(s.get("cur_px") or 0),
               float(s.get("vwap") or 0), float(s.get("day_high") or 0)))
    return {"ok": True, "text": text, "bar_min": bar_min, "stat": s}


def selection_ref(codes=None, bar_min=3, max_codes=30):
    """选股结果（候选集合）的当日 3m 分时参考行，只读不改打分。"""
    from t import t_auto_params as AP
    codes = list(dict.fromkeys(str(c or "")[-6:] for c in (codes or []) if len(str(c or "")) >= 6))
    if not codes:
        amb = os.path.join(ROOT, "data", "picks", "resonance_ambush.json")
        try:
            import json
            doc = json.load(open(amb, encoding="utf-8")) or {}
            today = __import__("time").strftime("%Y-%m-%d")
            for g in (doc.get("groups") or []):
                if str(g.get("date") or "")[:10] == today:
                    codes += [str(h.get("code") or "")[-6:] for h in (g.get("hits") or [])]
        except Exception:  # noqa: BLE001
            pass
        codes = list(dict.fromkeys(codes))
    amps, hits, wins, windows = [], [], [], []
    covered = 0
    for c in codes[:max_codes]:
        s = AP.intraday_stats(c, bar_min=bar_min)
        if not s:
            continue
        covered += 1
        windows.append(s.get("window_hm") or "")
        for b in (s.get("buckets") or []):
            if b.get("n", 0) < bar_min:
                continue
            op = float(b.get("open") or 0)
            if op <= 0:
                continue
            amp = (float(b.get("high") or 0) - op) / op * 100
            amps.append(amp)
            hits.append(1 if float(b.get("hit_rate") or 0) > 0 else 0)
        st = s.get("best_bucket") or {}
        wins.append(float(st.get("avg_inc_tick") or 0))
    if covered == 0:
        return {"ok": False, "text": "当日%dm分时参考：候选票无当日1m数据（以趋势/共振为主）" % bar_min,
                "covered": 0}
    top_win = statistics.median(wins) if wins else 0
    text = ("当日%dm分时参考：覆盖%d/%d只｜3m振幅中位 %.2f%%｜命中+4tick桶 %.1f%%"
            "｜最优桶均+%.1ftick｜仅供脉冲参考，主决策看大盘·板块·个股趋势"
            % (bar_min, covered, min(len(codes), max_codes),
               statistics.median(amps) if amps else 0,
               100.0 * sum(hits) / len(hits) if hits else 0, top_win))
    return {"ok": True, "text": text, "covered": covered, "bar_min": bar_min}


if __name__ == "__main__":
    print(holding_ref("588170")["text"])
    print(selection_ref()["text"])
