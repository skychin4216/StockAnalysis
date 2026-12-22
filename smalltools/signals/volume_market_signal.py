# -*- coding: utf-8 -*-
"""根据成交量预测大盘 + W双底/放量突破候选扫描（2026-12-20）。

落地参考文档 `E:/Android/refer_docs/根据成交量预测大盘以及查看近期符合w双底和放量突破的候选板块.md`
的三个算法，改成读**本机已有数据**（无 QMT parquet 桥依赖）：
  · 大盘量能：kline_shards/sh000001.pkl 日线（close/volume）→ 四态（放量上攻/缩量回调/放量下跌/地量磨底）
  · 10点量预判：minute_history/YYYYMMDD.json 的上证 09:30~10:00 成交量 vs 近5日全天量折算 → 当日量能偏置
  · 正T/反T 指导：大盘 bias × 10点量偏置 → 做T方向建议（与 t_decision gap 表互补，不覆盖缺口硬规则）
  · W双底/放量突破：sector_flow_hist.json 板块日线（close/chg/volume 由 main 资金流代理）→ 候选板块

输出 `data/stats/volume_market_signal.json`，供 exe「大盘量能」展示 + 选股/做T 消费。

用法：
  python smalltools/signals/volume_market_signal.py
  python smalltools/signals/volume_market_signal.py --json
"""
import argparse
import glob
import json
import os
import pickle
import statistics
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
OUT = os.path.join(ROOT, "data", "stats", "volume_market_signal.json")


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _ma(vals, n):
    return statistics.mean(vals[-n:]) if len(vals) >= n else (statistics.mean(vals) if vals else 0.0)


def _index_daily():
    p = os.path.join(ROOT, "data", "kline_shards", "sh000001.pkl")
    if not os.path.exists(p):
        return []
    d = pickle.load(open(p, "rb"))
    return d.get("snaps") or []


def market_signal(snaps):
    """算法一：大盘量能四态（日线 VMA5/VMA20 + 量价相关 + MA20/MA60）。"""
    if len(snaps) < 60:
        return {"state": "数据不足", "bias": "neutral", "confidence": 0.0, "suggested_position": 0.5}
    c = [_f(s.get("close")) for s in snaps]
    v = [_f(s.get("volume")) for s in snaps]
    vma5, vma20 = _ma(v, 5), _ma(v, 20)
    trend = vma5 / vma20 - 1 if vma20 > 0 else 0.0
    # 量价相关（20日）：Δclose 与 Δvolume
    dc = [c[i] - c[i - 1] for i in range(max(1, len(c) - 21), len(c))]
    dv = [v[i] - v[i - 1] for i in range(max(1, len(v) - 21), len(v))]
    corr = 0.0
    if len(dc) >= 5 and statistics.pstdev(dc) > 0 and statistics.pstdev(dv) > 0:
        mc, mv = statistics.mean(dc), statistics.mean(dv)
        num = sum((a - mc) * (b - mv) for a, b in zip(dc, dv))
        den = (sum((a - mc) ** 2 for a in dc) * sum((b - mv) ** 2 for b in dv)) ** 0.5
        corr = num / den if den else 0.0
    above20 = c[-1] > _ma(c, 20)
    above60 = c[-1] > _ma(c, 60)
    dclose = c[-1] - c[-2] if len(c) >= 2 else 0.0
    if above20 and trend > 0.15 and corr > 0.2:
        state, bias, pos = "放量上攻", "long", 0.8
    elif (not above20) and above60 and trend < -0.10:
        state, bias, pos = "缩量回调", "neutral", 0.5
    elif (not above20) and trend > 0.15 and dclose < 0:
        state, bias, pos = "放量下跌", "short", 0.2
    elif trend < -0.25:
        state, bias, pos = "地量磨底", "neutral", 0.3
    else:
        state, bias, pos = "震荡", "neutral", 0.5
    conf = min(0.95, 0.5 + abs(trend) * 0.8 + abs(corr) * 0.2)
    return {"state": state, "bias": bias, "confidence": round(conf, 3),
            "suggested_position": pos, "volume_ratio_5_20": round(1 + trend, 3),
            "price_volume_corr": round(corr, 3), "above_ma20": above20, "above_ma60": above60,
            "reasons": ["VMA5/VMA20=%.2f" % (1 + trend), "量价相关=%.2f" % corr,
                        "站上MA20=%s" % above20]}


def volume_10am(snaps):
    """10点量预判（2026-12-22 重写）：上证指数 30 分钟 K 首根(09:30~10:00)成交量 /
    前 20 个交易日同一时段(首根)均量 → 量比 + 偏置；同时给首 30 分钟涨跌方向。
    数据用 data/cache/volume_timing_30m.json（volume_timing_stats 产出），缺则实时抓。"""
    bars = None
    try:
        # 2026-12-23：PC 默认数据从 QMT 取（volume_timing_stats QMT 30m/1m 聚合）
        from market import volume_timing_stats as _VTS
        bm = _VTS._load_bars_map("qmt", no_fetch=False)
        bars = (bm or {}).get("sh000001") or None
    except Exception:  # noqa: BLE001
        bars = None
    if not bars:
        try:
            cp = os.path.join(ROOT, "data", "cache", "volume_timing_30m.json")
            if os.path.isfile(cp):
                c = json.load(open(cp, encoding="utf-8"))
                if c.get("src") == "qmt" and c.get("date") == time.strftime("%Y-%m-%d"):
                    bars = ((c.get("bars") or {}).get("sh000001")) or None
        except Exception:  # noqa: BLE001
            bars = None
    if not bars:
        return {"status": "unknown", "ratio": None, "bias": "neutral",
                "note": "QMT 本地分钟历史不足（需 QMT 客户端下载 30m/5m）"}
    if not bars:
        return {"status": "unknown", "ratio": None, "bias": "neutral"}
    by = {}
    for b in bars:
        day = str(b.get("day") or "")[:10]
        hhmm = str(b.get("day") or "")[11:16].replace(":", "")
        if len(day) != 10 or not hhmm:
            continue
        if hhmm > "1030":
            continue
        by.setdefault(day, []).append(b)
    days = sorted(by)
    if not days:
        return {"status": "unknown", "ratio": None, "bias": "neutral"}
    today = days[-1]
    t0 = sorted(by[today], key=lambda x: str(x.get("day")))[0]
    v0 = _f(t0.get("vol"))
    hist = [_f(sorted(by[d], key=lambda x: str(x.get("day")))[0].get("vol"))
            for d in days[-21:-1] if by.get(d)]
    avg = sum(hist) / len(hist) if hist else 0.0
    if v0 <= 0 or avg <= 0:
        return {"status": "no_volume", "ratio": None, "bias": "neutral", "date": today}
    ratio = round(v0 / avg, 3)
    bias = "heavy" if ratio >= 1.3 else ("light" if ratio <= 0.7 else "normal")
    o0, c0 = _f(t0.get("open")), _f(t0.get("close"))
    f30 = round((c0 / o0 - 1) * 100, 3) if o0 > 0 else None
    return {"status": "ok", "ratio": ratio, "bias": bias, "date": today,
            "f30_ret_pct": f30,
            "proxy": "上证指数30m首根(09:30~10:00)量 / 前20日同时段均量",
            "note": "量比>=1.3放量 <0.7缩量；配合首30分钟涨跌方向看（放量涨偏强/放量跌偏弱）"}


def _is_first_30min(t):
    if len(t) < 12:
        return False
    hhmm = t[8:12]
    return "0930" <= hhmm <= "1000"


def breadth_regime():
    """2026-12-23：统一走 market.breadth_regime（与做T偏置同一事实源）+ 附 bias 明细。"""
    try:
        from market import breadth_regime as BR
        cur = BR.load_current()
        if not cur.get("ok"):
            return {"status": "unknown", "regime": "", "up_ratio": None}
        b = BR.bias(cur.get("regime"))
        return {"status": "ok", "date": cur.get("date"), "regime": cur.get("regime"),
                "up_ratio": cur.get("up_ratio"), "up": cur.get("up"), "down": cur.get("down"),
                "limit_up": cur.get("limit_up"), "limit_down": cur.get("limit_down"),
                "amount_yi": cur.get("amount_yi"),
                "bias": {k: b.get(k) for k in ("prefer", "label", "sell_cap", "note", "ev")}}
    except Exception:  # noqa: BLE001
        return {"status": "unknown", "regime": "", "up_ratio": None}


def volume_timing_summary():
    """读成交量×时段统计（volume_timing_stats_latest.json）→ 指数正T/反T环境与上午量能偏置。"""
    p = os.path.join(ROOT, "data", "stats", "volume_timing_stats_latest.json")
    try:
        d = json.load(open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for code in ("sh000001", "sh588170"):
        s = (d.get("codes") or {}).get(code) or {}
        ov = s.get("overall") or {}
        if not ov:
            continue
        out[code] = {
            "name": s.get("name"), "n_days": s.get("n_days"),
            "正T环境%": ov.get("正T环境(先低后高)%"),
            "反T环境%": ov.get("反T环境(先高后低)%"),
            "日高在开盘30m%": (ov.get("日高时段分布%") or {}).get("09:30-10:00"),
            "日低在开盘30m%": (ov.get("日低时段分布%") or {}).get("09:30-10:00"),
            "morning_volume": s.get("morning_volume"),
        }
    return out


def t_direction(mkt, v10, breadth=None):
    """综合日线 bias + 10点量偏置 + 冰点/沸点宽度 → 正T/反T/观望（供做T决策参考，非硬规则）。

    2026-12-23：宽度偏置统一走 market.breadth_regime.bias（A/B 证：冰点/偏冷→正T优先）。"""
    bias, vb = mkt.get("bias"), v10.get("bias")
    reg = (breadth or {}).get("regime") or ""
    bb = (breadth or {}).get("bias") or {}
    if bias == "short":
        return "反T优先", "大盘放量下跌：先卖后买，不接低开"
    if bb.get("prefer") == "T_BUY":
        return "正T优先", bb.get("note") or ("宽度%s→正T优先" % reg)
    if bias == "long" and vb != "heavy":
        return "正T优先", "大盘偏多且10点未放量：回踩低吸，冲高兑现"
    if vb == "heavy" and bias != "long":
        return "反T谨慎", "10点放量但大盘不强：冲高先减，防放量滞涨"
    if vb == "light" and bias != "short":
        return "正T小仓", "10点缩量：振幅有限，低吸高抛空间小，小仓试"
    if reg == "沸点":
        return "反T谨慎", "宽度沸点(上涨占比>=80%)：过热不追高、冲高可先减；统计不足以强制反T"
    return "按缺口规则", "量能信号中性，沿用 t_decision 缺口表"


def _find_local_min(vals, k=3):
    out = []
    for i in range(k, len(vals) - k):
        if vals[i] == min(vals[i - k:i + k + 1]):
            out.append(i)
    return out


def detect_w_bottom(closes, highs, lows, vols, lookback=120, tol=0.05, break_mult=1.5):
    """算法二：W双底（局部双低点等高 + 颈线突破放量）。返回 (score, info) 或 None。"""
    n = len(closes)
    if n < 60:
        return None
    start = max(1, n - lookback)
    lows_idx = [i for i in _find_local_min(lows, 3) if i >= start]
    if len(lows_idx) < 2:
        return None
    i2 = lows_idx[-1]
    i1 = next((i for i in reversed(lows_idx[:-1]) if 5 <= i2 - i <= 60), None)
    if i1 is None:
        return None
    l1, l2 = lows[i1], lows[i2]
    if l1 <= 0 or abs(l1 - l2) / l1 > tol:
        return None
    neck = max(closes[i1:i2 + 1])
    if neck <= 0 or closes[-1] <= neck:
        return None
    vma20 = _ma(vols, 20)
    if vma20 <= 0 or vols[-1] < break_mult * vma20:
        return None
    height = neck - min(l1, l2)
    score = (0.25 * (1 - abs(l1 - l2) / l1 / tol) +
             0.25 * min((closes[-1] / neck - 1) / 0.03, 1) +
             0.20 * min((vols[-1] / vma20 - 1) / (break_mult - 1), 1) +
             0.15 * 1.0 + 0.15 * 0.5)
    return round(score, 3), {"l1": round(l1, 2), "l2": round(l2, 2),
                              "neck": round(neck, 2), "target": round(neck + height, 2),
                              "vol_mult": round(vols[-1] / vma20, 2)}


def detect_volume_breakout(closes, highs, lows, vols, window=20, vol_mult=2.0):
    """算法三：放量突破（平台前高 + 放量 + 多头排列）。"""
    n = len(closes)
    if n < 60:
        return None
    hh20 = max(highs[-window:])
    if closes[-1] <= hh20:
        return None
    vma20 = _ma(vols, 20)
    if vma20 <= 0 or vols[-1] < vol_mult * vma20 or vols[-1] < 1.5 * vols[-2]:
        return None
    ma20, ma60 = _ma(closes, 20), _ma(closes, 60)
    if not (closes[-1] > ma20 > ma60):
        return None
    score = (0.30 * min(vols[-1] / vma20 / vol_mult, 1.5) +
             0.25 * min((closes[-1] / hh20 - 1) / 0.03, 1) +
             0.20 + 0.15 + 0.10)
    return round(score / 1.0, 3), {"hh20": round(hh20, 2), "vol_mult": round(vols[-1] / vma20, 2)}


def scan_sectors():
    """算法四：从 sector_flow_hist 板块日线扫 W双底 + 放量突破候选。"""
    p = os.path.join(ROOT, "data", "sector_flow_hist.json")
    if not os.path.exists(p):
        return []
    d = json.load(open(p, encoding="utf-8"))
    out = []
    for name, obj in d.items():
        rows = obj.get("rows") or []
        if len(rows) < 60:
            continue
        closes = [_f(r.get("close")) for r in rows]
        # 板块无真实 volume 字段 → 用 |main| 资金额作量能代理（方向无关，只看放大倍数）
        vols = [abs(_f(r.get("main"))) for r in rows]
        highs = [c * 1.01 for c in closes]  # 板块日线无 high，用 close*1.01 近似
        lows = [c * 0.99 for c in closes]
        w = detect_w_bottom(closes, highs, lows, vols)
        b = detect_volume_breakout(closes, highs, lows, vols)
        if w or b:
            out.append({"sector": name, "code": obj.get("code"),
                        "close": round(closes[-1], 2),
                        "w_bottom": {"score": w[0], **w[1]} if w else None,
                        "breakout": {"score": b[0], **b[1]} if b else None,
                        "both": bool(w and b)})
    out.sort(key=lambda x: -max((x["w_bottom"] or {}).get("score", 0),
                                 (x["breakout"] or {}).get("score", 0)))
    return out[:20]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    snaps = _index_daily()
    mkt = market_signal(snaps)
    v10 = volume_10am(snaps)
    breadth = breadth_regime()
    vtiming = volume_timing_summary()
    tdir, treason = t_direction(mkt, v10, breadth)
    sectors = scan_sectors()
    res = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "volume_market_signal",
        "caliber": ("算法来自 refer_docs/根据成交量预测大盘以及W双底放量突破.md；"
                    "大盘量能用 sh000001 日线；10点量用 minute_history 上证分钟K；"
                    "板块用 sector_flow_hist 日线（成交量以 |main 资金| 代理）；"
                    "2026-12-22 增补：冰点/沸点宽度（ice_boil_stats_latest）+ 成交量×时段统计；无未来函数。"),
        "market": mkt, "volume_10am": v10,
        "breadth": breadth, "volume_timing": vtiming,
        "t_direction": {"action": tdir, "reason": treason,
                        "note": "供做T参考；缺口硬规则(t_decision)优先，本信号只做偏置"},
        "sector_candidates": sectors,
        "sector_n": len(sectors),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print("大盘量能:", mkt["state"], "bias=", mkt["bias"], "仓位建议=", mkt["suggested_position"])
        print("宽度:", breadth.get("regime") or "—", "上涨占比=", breadth.get("up_ratio"))
        print("10点量:", v10["status"], "ratio=", v10.get("ratio"), "bias=", v10["bias"])
        print("做T方向:", tdir, "—", treason)
        print("板块候选(W双底/放量突破):", len(sectors))
        for s in sectors[:8]:
            print("  %-12s W=%s 突破=%s both=%s" % (
                s["sector"], (s["w_bottom"] or {}).get("score"),
                (s["breakout"] or {}).get("score"), s["both"]))
        print("report ->", OUT)


if __name__ == "__main__":
    main()
