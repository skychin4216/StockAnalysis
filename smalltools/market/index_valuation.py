# -*- coding: utf-8 -*-
"""指数估值（PE）日更 + 高估告警（2026-12-19，用户要求接入 IOPV/指数PE 专属告警）。

数据源：
  · ETF IOPV/折溢价：腾讯实时行情字段 f78=IOPV / f77=折溢价率%（实测 588170/512880/159995 与净值一致）；
    QMT 亦提供 `etfiopv1d` / `etfiopv1m`（meta 4011，OHLC=IOPV）与 `hfiopv`（高频 IOPV），
    可通过 `smalltools/qmt/qmt_period_history.py --request --period etfiopv1d` 走桥接拉历史（QMT 在线时）。
  · 指数 PE：QMT 文档只提供个股 l2quote `pe`/财务数据，无指数 PE 接口；改用腾讯指数行情 f39（实测
    上证16.46 / 深证成指33.37 / 创业板42.06 / 科创50 44.30）。
本模块只做：每日记录 4 大指数 PE 到 data/index_valuation.json，按阈值/历史分位产出高估告警。
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

HIST = os.path.join(ROOT, "data", "index_valuation.json")
# code -> (名称, 高估PE阈值)
INDEXES = {
    "sh000001": ("上证", 18.0),
    "sz399001": ("深证成指", 40.0),
    "sz399006": ("创业板", 50.0),
    "sh000688": ("科创50", 60.0),
}
PCT_ALERT = 80.0      # 历史分位 ≥80% → 偏高告警


def _load():
    try:
        return json.load(open(HIST, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


def snapshot(save=True):
    """拉取 4 大指数实时 PE 并累计日度历史；返回 {code: {name, pe, pct, n}}. """
    from market.rt_quote import rt_quote
    q = rt_quote(list(INDEXES.keys())) or {}
    hist = _load()
    days = hist.setdefault("days", {})
    today = time.strftime("%Y-%m-%d")
    rec = days.setdefault(today, {})
    out = {}
    for code, (name, thr) in INDEXES.items():
        r = q.get(code) or {}
        pe = float(r.get("pe") or 0)
        if pe <= 0:
            continue
        rec[code] = round(pe, 2)
        vals = sorted(v[code] for v in days.values()
                      if isinstance(v, dict) and float(v.get(code) or 0) > 0)
        pct = None
        if len(vals) >= 2:
            below = sum(1 for x in vals if x <= pe)
            pct = round(below * 100.0 / len(vals), 1)
        out[code] = {"name": name, "pe": round(pe, 2), "thr": thr,
                     "pct": pct, "n": len(vals)}
    if save:
        hist["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        tmp = HIST + ".tmp"
        json.dump(hist, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, HIST)
    return out


def alerts(save=True):
    """指数 PE 高估告警（每日只返回一次，写 alerted 日期去重）。"""
    try:
        snap = snapshot(save=save)
    except Exception:  # noqa: BLE001
        return []
    hist = _load()
    today = time.strftime("%Y-%m-%d")
    if hist.get("alerted") == today:
        return []
    msgs = []
    for code, v in snap.items():
        hit_thr = v["pe"] >= v["thr"]
        hit_pct = v.get("pct") is not None and v["n"] >= 20 and v["pct"] >= PCT_ALERT
        if not (hit_thr or hit_pct):
            continue
        why = []
        if hit_thr:
            why.append("≥告警阈值%.1f" % v["thr"])
        if hit_pct:
            why.append("近%d日分位%.0f%%" % (v["n"], v["pct"]))
        msgs.append("⚠️ 指数高估：%s PE %.2f（%s）→ 加息/杀估值期注意仓位，ETF 高溢价不追"
                    % (v["name"], v["pe"], "、".join(why)))
    if msgs and save:
        hist["alerted"] = today
        tmp = HIST + ".tmp"
        json.dump(hist, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, HIST)
    return msgs


def etf_premium_alert(name, code, price, iopv, premium_pct, hi=2.0):
    """ETF 折溢价告警文案；未超阈值返回 (None, None)。返回 (级别, 文案)。"""
    try:
        p = float(premium_pct or 0)
        iv = float(iopv or 0)
    except (TypeError, ValueError):
        return None, None
    if iv <= 0:
        return None, None
    if p >= hi:
        return "high", ("⚠️ ETF高溢价：%s(%s) 现价%.3f vs IOPV%.3f 溢价%.2f%%（≥%.1f%%，追高回落风险）"
                        % (name, code, float(price or 0), iv, p, hi))
    if p <= -hi:
        return "low", ("💡 ETF折价：%s(%s) 现价%.3f vs IOPV%.3f 折价%.2f%%（≤-%.1f%%，相对净值便宜）"
                       % (name, code, float(price or 0), iv, p, hi))
    return None, None


if __name__ == "__main__":
    import pprint
    pprint.pprint(snapshot(save=False))
    for m in alerts(save=False):
        print(m)
