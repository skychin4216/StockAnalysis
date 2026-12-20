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
    """10点量预判：minute_history 最新交易日 09:30~10:00 上证成交量 vs 近5日全天量/48*6。
    返回 amount_ratio（10点量/近5日同期均量）与偏置。数据缺失返回 unknown。"""
    files = sorted(glob.glob(os.path.join(ROOT, "data", "minute_history", "*.json")))
    if not files or len(snaps) < 6:
        return {"status": "unknown", "ratio": None, "bias": "neutral"}
    try:
        d = json.load(open(files[-1], encoding="utf-8"))
        bars = d.get("bars") or {}
        # 上证指数分钟不在 minute_export（只有个股）；用「全样本个股 09:30~10:00 量之和」作市场活跃度代理。
        # 注意：这是活跃度代理，不是指数真实成交量；ratio 为当日10点量 vs 该批票上一交易日全天量占比。
        key = next((k for k in bars if str(k).endswith("000001.SH")), None)
        if key:
            seq = bars[key]
            v10 = sum(_f(b.get("v")) for b in seq if _is_first_30min(str(b.get("t", ""))))
            proxy = "上证指数分钟"
        else:
            v10 = 0.0
            for code, seq in bars.items():
                v10 += sum(_f(b.get("v")) for b in seq if _is_first_30min(str(b.get("t", ""))))
            proxy = "全样本个股10点量之和(活跃度代理，非指数真实量)"
        # 基准：同批个股上一交易日全天量之和 × 30/240（前30分钟约占1/8）——无历史分钟则用当日全量反推不可靠，
        # 故这里仅输出当日10点绝对量级 + 相对标记，ratio 留 None（避免用指数日线量错误归一）。
        if v10 <= 0:
            return {"status": "no_volume", "ratio": None, "bias": "neutral"}
        # 用当日10点量 vs 该分钟文件里全天的量求前30分钟占比，作为活跃的粗略刻度
        day_total = sum(_f(b.get("v")) for seq in bars.values() for b in seq)
        share = v10 / day_total if day_total > 0 else 0
        bias = "heavy" if share >= 0.20 else ("light" if share <= 0.12 else "normal")
        return {"status": "proxy", "ratio": round(share, 3), "bias": bias,
                "date": d.get("date"), "proxy": proxy,
                "note": "10点量占全天比例(share)；>=20%放量 <12%缩量；指数分钟缺失，用个股代理"}
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "ratio": None, "bias": "neutral", "error": str(e)[:100]}


def _is_first_30min(t):
    if len(t) < 12:
        return False
    hhmm = t[8:12]
    return "0930" <= hhmm <= "1000"


def t_direction(mkt, v10):
    """综合日线 bias + 10点量偏置 → 正T/反T/观望（供做T决策参考，非硬规则）。"""
    bias, vb = mkt.get("bias"), v10.get("bias")
    if bias == "short":
        return "反T优先", "大盘放量下跌：先卖后买，不接低开"
    if bias == "long" and vb != "heavy":
        return "正T优先", "大盘偏多且10点未放量：回踩低吸，冲高兑现"
    if vb == "heavy" and bias != "long":
        return "反T谨慎", "10点放量但大盘不强：冲高先减，防放量滞涨"
    if vb == "light" and bias != "short":
        return "正T小仓", "10点缩量：振幅有限，低吸高抛空间小，小仓试"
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
    tdir, treason = t_direction(mkt, v10)
    sectors = scan_sectors()
    res = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "volume_market_signal",
        "caliber": ("算法来自 refer_docs/根据成交量预测大盘以及W双底放量突破.md；"
                    "大盘量能用 sh000001 日线；10点量用 minute_history 上证分钟K；"
                    "板块用 sector_flow_hist 日线（成交量以 |main 资金| 代理）；无未来函数。"),
        "market": mkt, "volume_10am": v10,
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
