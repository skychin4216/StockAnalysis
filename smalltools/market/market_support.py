# -*- coding: utf-8 -*-
"""大盘支撑位计算 + 对个股做T区间的市场偏向（2026-10-14）。

用户需求：
  「预测日线均价也应该看大盘支撑位——大盘走向很大概率决定个股/板块走势。
    比如 3741 国家队下场，这就是一个强支撑位，还要计算每天的支撑位。」

支撑位来源（按强度）：
  ① 国家队护盘痕迹：长下影 + 放量 + 收阳/十字星 的当日最低价（护盘买入留下的价位）
  ② 筹码密集区：近250日成交量分布的峰值价（套牢/成本集中位）
  ③ 前期低点：近 20/60/120/250 日最低价
  ④ 均线支撑：MA5/10/20/60/120/250
  ⑤ 整数关口：向下取整到 50/100 点

产出偏向 bias ∈ [-1, 1]（供 _trade_params.t_range 调整个股预测日均价）：
  贴近强支撑(<1.5%)      → +0.4  大盘有托，个股低吸可积极（区间重心上移）
  距支撑 1.5%~4%          → +0.15
  已跌破最近支撑          → -0.5  大盘破位，个股低吸下移、谨慎
  其余                   → 0（叠加 MA20/MA60 趋势微调）

用法：
  python smalltools/market/market_support.py            # 打印当日支撑位与偏向
  python smalltools/market/market_support.py --json
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = os.path.normpath(os.path.join(HERE, ".."))
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    from util import bootstrap as _bootstrap
    ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass

OUT = os.path.join(ROOT, "data", "market_support.json")
INDEX = "sh000001"


def _f(d, *keys, default=0.0):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            try:
                return float(d[k])
            except Exception:
                pass
    return default


def _bars(store, code=INDEX, limit=260):
    for k in (code, code):
        v = store.get(k)
        if v:
            b = v.get("snaps") if isinstance(v, dict) else v
            return list(b)[-limit:]
    return []


def support_levels(store, code=INDEX):
    """返回 [(价位, 类型, 强度0~1)]，按强度降序。"""
    snaps = _bars(store, code)
    if not snaps or len(snaps) < 20:
        return []
    closes = [_f(s, "close") for s in snaps]
    highs = [_f(s, "high") for s in snaps]
    lows = [_f(s, "low") for s in snaps]
    vols = [_f(s, "volume") for s in snaps]
    n = len(snaps)
    cur = closes[-1]
    out = []

    # ① 国家队护盘痕迹：长下影(下影≥实体2倍) + 放量(≥1.5倍均量) + 收阳/十字
    if n >= 6:
        v5 = sum(vols[-6:-1]) / 5
        s = snaps[-1]
        o = _f(s, "open"); c = closes[-1]; h = highs[-1]; l = lows[-1]
        body = abs(c - o)
        lower = min(o, c) - l
        if v5 > 0 and vols[-1] >= 1.5 * v5 and lower >= 2 * max(body, 1e-9) and c >= o:
            out.append((l, "国家队护盘位", 1.0))

    # ② 筹码密集区：近250日成交量按价格分桶（20桶）取峰值
    if n >= 60:
        lo, hi = min(lows), max(highs)
        if hi > lo:
            buckets = [0.0] * 20
            for i in range(n):
                p = (highs[i] + lows[i] + closes[i]) / 3.0
                idx = min(19, max(0, int((p - lo) / (hi - lo) * 20)))
                buckets[idx] += vols[i]
            peak = max(range(20), key=lambda i: buckets[i])
            out.append((lo + (peak + 0.5) / 20 * (hi - lo), "筹码密集区", 0.85))

    # ③ 前期低点
    for k, w in ((20, 0.5), (60, 0.7), (120, 0.75), (250, 0.8)):
        if n >= k:
            out.append((min(lows[-k:]), "前%d日低" % k, w))

    # ④ 均线
    for k, w in ((5, 0.3), (10, 0.4), (20, 0.6), (60, 0.7), (120, 0.75), (250, 0.8)):
        if n >= k:
            out.append((sum(closes[-k:]) / k, "MA%d" % k, w))

    # ⑤ 整数关口（向下 50 点）
    step = 50 if cur >= 2000 else 5
    out.append((cur // step * step, "整数关口", 0.35))

    # 去重（同价位±0.3%合并，保留强度高者）
    out.sort(key=lambda x: -x[2])
    merged = []
    for lv, tp, w in out:
        if any(abs(lv - m[0]) / max(m[0], 1e-9) < 0.003 for m in merged):
            continue
        merged.append((round(lv, 2), tp, w))
    return merged


def market_bias(store, code=INDEX):
    """返回 dict(cur, nearest_support, support_type, dist_pct, bias, levels[:6], trend)。"""
    snaps = _bars(store, code)
    if not snaps:
        return {"bias": 0.0, "levels": [], "cur": 0.0, "dist_pct": None,
                "nearest_support": None, "support_type": "", "trend": ""}
    closes = [_f(s, "close") for s in snaps]
    cur = closes[-1]
    levels = support_levels(store, code)
    below = [lv for lv in levels if lv[0] <= cur]
    nearest = below[0] if below else None      # levels 已按强度降序，取最强且在下方者
    dist = None
    bias = 0.0
    trend = ""
    if nearest:
        dist = (cur - nearest[0]) / cur * 100
        if dist < 1.5:
            bias = 0.4
        elif dist < 4.0:
            bias = 0.15
    else:
        bias = -0.5                            # 下方无支撑 = 破位
    # 趋势微调：MA20 vs MA60
    if len(closes) >= 60:
        m20 = sum(closes[-20:]) / 20
        m60 = sum(closes[-60:]) / 60
        trend = "多头" if m20 > m60 else "空头"
        bias += 0.1 if m20 > m60 else -0.1
    return {
        "cur": round(cur, 2),
        "nearest_support": nearest[0] if nearest else None,
        "support_type": nearest[1] if nearest else "",
        "dist_pct": round(dist, 2) if dist is not None else None,
        "bias": round(max(-1.0, min(1.0, bias)), 3),
        "trend": trend,
        "levels": levels[:6],
    }


def apply_bias_to_center(center, bias, amp_pct):
    """把大盘偏向折算到个股预测日均价：贴近支撑→重心上移；破位→重心下移。"""
    if not center or center <= 0:
        return center
    return center * (1.0 + bias * (amp_pct / 100.0) * 0.4)


def current(store=None):
    if store is None:
        try:
            from kline.kline_store import load_store
            store = load_store()
        except Exception:
            return market_bias({})
    return market_bias(store)


def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = current()
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return
    print("上证现价 %.2f  趋势 %s  偏向 %+.2f" % (r["cur"], r["trend"], r["bias"]))
    if r["nearest_support"]:
        print("最近强支撑 %.2f（%s） 距 %.2f%%"
              % (r["nearest_support"], r["support_type"], r["dist_pct"]))
    else:
        print("下方无支撑（破位）")
    print("支撑位清单：")
    for lv, tp, w in r["levels"]:
        print("   %8.2f  %-12s 强度%.2f" % (lv, tp, w))


if __name__ == "__main__":
    _main()
