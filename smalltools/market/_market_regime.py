# -*- coding: utf-8 -*-
"""大盘 regime 四档判定（2026-10-14，PC/exe 侧，与 APK 共用口径）。

四档：**强势 / 震荡 / 弱势 / 恐慌**
判定源（可替换/可叠加）：
  ① 均线结构：close vs MA20 vs MA60、MA20 斜率
  ② 恐慌：指数连跌≥3 且 5日跌≥4%，或 5日≤-6%，或当日大跌（与 dip_market_gate 同口径）
  ③ 年末因子：12月~次年1月 险资/机构兑现压力 → 标记 year_end，倾向"降加仓、提减仓"

用途（做T/解套按档）：
  强势/震荡 → 正T、反T 都可
  弱势      → 只做反T（先卖后买）、不过夜、仓位≤底仓30%
  恐慌      → 抄底窗口（等"跌不动"才进），解套不得盲目摊平
  弱势+下降趋势(MA20<MA60) → 解套以「反弹减仓」为主，禁止补仓摊平

用法：
  python smalltools/market/_market_regime.py            # 打印当前档位
  python smalltools/market/_market_regime.py --json
"""
import argparse
import json
import os
import sys

# 2026-12-02：搬到 market/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
ROOT = os.path.normpath(os.path.join(HERE, ".."))
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

INDEX = "sh000001"          # 上证（可加 sh000688 科创50 取更严者）


def _f(d, *keys, default=0.0):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            try:
                return float(d[k])
            except Exception:
                pass
    return default


def ma(closes, k):
    return sum(closes[-k:]) / k if len(closes) >= k else None


def regime_of(snaps, asof=None):
    """输入某指数日线（升序），返回 dict(phase, note, ma20, ma60, streak, p5, day, trend_down, year_end)。"""
    if not snaps or len(snaps) < 25:
        return {"phase": "震荡", "note": "数据不足，默认震荡", "ma20": None, "ma60": None,
                "streak": 0, "p5": None, "day": None, "trend_down": False, "year_end": False}
    closes = [_f(s, "close") for s in snaps]
    cur = closes[-1]
    m20 = ma(closes, 20)
    m60 = ma(closes, 60)
    m20_prev = ma(closes[:-1], 20) if len(closes) > 21 else None

    # 连跌天数
    streak = 0
    for s in reversed(snaps):
        if _f(s, "changePct") < 0 or (len(closes) > 1 and _f(s, "close") < _f(s, "open")):
            streak += 1
        else:
            break
    # 5日跌幅
    c5 = closes[-6] if len(closes) >= 6 else 0.0
    p5 = ((cur / c5 - 1.0) * 100) if c5 > 0 else 0.0
    day = _f(snaps[-1], "changePct")

    trend_down = bool(m20 and m60 and m20 < m60)
    year_end = False
    d = str(asof or snaps[-1].get("date") or "")
    if len(d) >= 7:
        try:
            month = int(d[5:7])
            year_end = month in (12, 1)
        except Exception:
            pass

    # ── 档位判定（恐慌优先，其次均线结构）──
    panic = (streak >= 3 and p5 <= -4.0) or p5 <= -6.0 or (day <= -1.5 and streak >= 2)
    if panic:
        phase = "恐慌"
        note = "连跌%d天/5日%.1f%%/当日%.1f%% → 恐慌，等止跌确认再动" % (streak, p5, day)
    elif m20 and m60 and cur > m20 > m60 and (m20_prev is None or m20 >= m20_prev):
        phase = "强势"
        note = "站上MA20>MA60且均线向上"
    elif m20 and m60 and cur < m20 and m20 < m60:
        phase = "弱势"
        note = "跌破MA20且MA20<MA60（下降趋势）"
    else:
        phase = "震荡"
        note = "均线缠绕/方向不明"

    if year_end:
        note += "；年末资金面偏紧（险资/机构兑现），降加仓、提减仓倾向"

    return {"phase": phase, "note": note, "ma20": m20, "ma60": m60,
            "streak": streak, "p5": p5, "day": day,
            "trend_down": trend_down, "year_end": year_end}


def t_action(reg):
    """做T方向建议：返回 (方向, 说明)。"""
    if reg["phase"] in ("弱势", "恐慌"):
        return ("反T为主", "先卖后买、不过夜、仓位≤底仓30%")
    if reg["phase"] == "强势":
        return ("正T为主", "先买后卖，趋势中回踩低吸")
    return ("正T/反T均可", "震荡市区间内高抛低吸")


def unwind_action(reg):
    """解套策略建议：返回 (策略, 说明)。"""
    if reg.get("trend_down") and reg["phase"] in ("弱势", "恐慌"):
        return ("反弹减仓", "下降趋势中禁止补仓摊平，反弹到MA20/MA60附近减仓")
    if reg["phase"] == "恐慌":
        return ("等止跌再动", "恐慌未止跌不接飞刀，跌不动后再做T摊薄")
    return ("做T摊薄成本", "弱势不止损、区间内高抛低吸摊薄至回本")


def current(store=None, code=INDEX):
    if store is None:
        try:
            from _kline_store import load_store
            store = load_store()
        except Exception:
            return regime_of([])
    v = store.get(code) or {}
    snaps = v.get("snaps") if isinstance(v, dict) else v
    return regime_of(list(snaps or []))


def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = current()
    ta = t_action(r)
    ua = unwind_action(r)
    if a.json:
        print(json.dumps({"regime": r, "t_action": ta, "unwind_action": ua},
                         ensure_ascii=False, indent=2))
        return
    print("大盘档位：%s" % r["phase"])
    print("  说明：%s" % r["note"])
    print("  MA20=%.2f MA60=%.2f 连跌%d天 5日%.2f%% 当日%.2f%% 下降趋势=%s 年末=%s"
          % (r["ma20"] or 0, r["ma60"] or 0, r["streak"], r["p5"], r["day"],
             r["trend_down"], r["year_end"]))
    print("  做T：%s（%s）" % ta)
    print("  解套：%s（%s）" % ua)


if __name__ == "__main__":
    _main()
