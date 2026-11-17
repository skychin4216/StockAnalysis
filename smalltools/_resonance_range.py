# -*- coding: utf-8 -*-
"""共振买点·次日低吸区间预测（2026-11-18 用户需求）——把「做T区间预测」思路复用到共振建仓。

用户原话：「根据信号以及趋势预测 low/high 区间，尽量买到低吸价而非追高价，至少在当天均线以下」。
背景实证：兖矿 10-23 买共振，当日 low=17.85 买入 +1.74%、MA20(19.42) 买入 -6.47%
——即「按收盘/中轨买=追高接刀，按当日 low 附近低吸才有肉」，但实盘难精准买最低点。
本模块给出**可挂单的低吸区间**（保证 ≤ 均线），而非事后最低价。

方法（无未来函数，只用截至信号日 T 的数据）：
  1) 复用 _t_range.predict_range()：近20日振幅中位数 + up_share 非对称 → 次日 [pred_low, pred_high]
  2) 均线锚（用户硬要求"至少当天均线以下"）：
       ma_anchor = min(MA10, MA20)  （取更低的那条，更保守，绝不在均线之上买）
  3) 低吸区间 = [pred_low, min(pred_high, ma_anchor)]
     - 上界锁死在均线下方：即使预测高点很高，也不追过均线
     - 若 pred_low 已高于 ma_anchor（强势票），则上界=ma_anchor、下界=ma_anchor×(1-振幅下沿)
  4) 挂单档位 tiers：区间内切 3 档，第1档靠近上界（容易成交）、第3档靠近下界（更低价）
     - 共振强度高(≥4) → 档位偏上（愿意接近均线买，怕踏空）
     - 共振强度=3 → 档位偏下（要求更深折价）
  5) 趋势修正：MA10 下行（下跌趋势）→ 整条带下移，宁可空仓也不追

输出：{base, pred_low, pred_high, ma_anchor, buy_low, buy_high, tiers, enough, note}
与 APK `ResonanceTradeAlgo.bestBuyPrice()` 呼应：PC 侧给"区间"，APK 侧给"挂单价"。

用法：
  python smalltools/_resonance_range.py sh600188          # 用最新日预测
  python smalltools/_resonance_range.py sh600188 --idx 62  # 指定信号日下标
"""
from __future__ import print_function
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0 if n else 0.0


def _ma(vals, end_exclusive, period):
    if end_exclusive - period < 0:
        return None
    seg = vals[end_exclusive - period:end_exclusive]
    return sum(seg) / period if len(seg) == period else None


def predict_resonance_range(snaps, idx=None, min_strong=3, buy_strength=3, lookback=20):
    """给共振买点的次日低吸区间（保证 ≤ 均线）。idx=None 用最后一根作信号日。"""
    snaps = [s for s in snaps if s.get("close") and s.get("high") and s.get("low")]
    if len(snaps) < lookback + 21:
        return {"enough": False, "note": "数据不足(需%d根)" % (lookback + 21)}
    idx = len(snaps) - 1 if idx is None else max(0, min(idx, len(snaps) - 1))
    sub = snaps[:idx + 1]              # 绝不用信号日之后的数据（无未来函数）
    closes = [float(s["close"]) for s in sub]

    # ① 近20日振幅中位数 + 上行占比（复用 _t_range 方法论）
    amps, ups = [], []
    for i in range(len(sub) - lookback, len(sub)):
        b, p = sub[i], sub[i - 1]
        hi, lo, op = float(b["high"]), float(b["low"]), float(b.get("open") or b["close"])
        pc = float(p["close"])
        if pc > 0 and hi > lo:
            amps.append((hi - lo) / pc * 100)
            ups.append((hi - op) / (hi - lo))
    if not amps:
        return {"enough": False, "note": "振幅数据不足"}
    amp = _median(amps)
    up = min(max(_median(ups), 0.15), 0.85)
    base = closes[-1]
    pred_low = base * (1 - amp * (1 - up) / 100)
    pred_high = base * (1 + amp * up / 100)

    # ② 均线锚（用户硬要求：至少当天均线以下）——取 MA10/MA20 更低者
    ma10 = _ma(closes, len(closes), 10)
    ma20 = _ma(closes, len(closes), 20)
    anchors = [x for x in (ma10, ma20) if x]
    ma_anchor = min(anchors) if anchors else base
    # MA10 下行 = 下跌趋势 → 整条带下移（宁可空仓不追）
    ma10_prev = _ma(closes, len(closes) - 3, 10)
    falling = bool(ma10 and ma10_prev and ma10 < ma10_prev * 0.999)
    if falling:
        ma_anchor *= 0.99

    # ③ 低吸区间 = [pred_low, min(pred_high, ma_anchor)]，上界锁死均线下方
    buy_high = min(pred_high, ma_anchor * 0.998)
    buy_low = min(pred_low, buy_high * 0.995)
    if buy_low >= buy_high:            # 极端：pred_low 已高于锚 → 强制 dug 一档
        buy_high = ma_anchor * 0.998
        buy_low = buy_high * (1 - amp / 100 * 0.6)

    # ④ 挂单档位：强信号偏上(怕踏空)、弱信号偏下(要折价)
    span = buy_high - buy_low
    skew = 0.35 if buy_strength >= 4 else 0.65   # 靠近上界的比例
    tiers = [round(buy_low + span * (skew + (1 - skew) * k / 2), 3) for k in (0, 1, 2)]

    return {
        "enough": amp >= 2.5,
        "base": round(base, 3),
        "pred_low": round(pred_low, 3), "pred_high": round(pred_high, 3),
        "ma10": round(ma10, 3) if ma10 else None,
        "ma20": round(ma20, 3) if ma20 else None,
        "ma_anchor": round(ma_anchor, 3),
        "buy_low": round(buy_low, 3), "buy_high": round(buy_high, 3),
        "tiers": tiers,
        "amp_pct": round(amp, 2), "up_share": round(up, 3),
        "falling_ma10": falling,
        "note": ("MA10下行·区间下移; " if falling else "") +
                "低吸上界锁MA%d下方; 档位%s" % (10 if ma10 <= (ma20 or ma10) else 20,
                                            "偏上(强共振)" if buy_strength >= 4 else "偏下(需折价)"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("code", nargs="?", default="sh600188")
    ap.add_argument("--idx", type=int, default=None)
    ap.add_argument("--strength", type=int, default=3)
    a = ap.parse_args()
    from _kline_store import load_store
    st = load_store()
    item = st.get(a.code) or {}
    snaps = item.get("snaps") or []
    # 只取最近 80 根（与详情页/埋伏共振同窗口，避开早期复权毛刺）；--idx 相对该窗口
    win = snaps[-80:]
    idx = (len(win) + a.idx) if (a.idx is not None and a.idx < 0) else a.idx
    r = predict_resonance_range(win, idx, buy_strength=a.strength)
    print(json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
