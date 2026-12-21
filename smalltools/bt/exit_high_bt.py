# -*- coding: utf-8 -*-
"""三模式出场规则 + 当日冲高清仓模型 A/B 回测（2026-12-19）。

数据：data/kline_shards（按票分片，全池 400 根，已做 close<=0 / |日涨跌|>21% 消毒）。
样本：每只票每 5 个交易日取一个入场点（次日开盘价买入，成本 0.3% 双边），
      分别跑以下出场规则（最长持有 HOLD=20 交易日）：
  · hold       死拿 20 日（基准）
  · tt_fixed   做T 固定档：+3% 止盈 / -8% 止损 / 20 日到期
  · swing      波段：MA20 走平前兆/高位滞涨 先减半，跌破 MA20 且 MA20 下行 清仓（次日开盘）
  · chandelier 吊灯止损（公开常用）：收盘跌破「持仓最高 - max(8%, 3×ATR20%)」清仓
  · un_be      解套：收盘 ≥ 成本回本即清（把本收回来），否则最多拿 20 日
  · score_out  分批冲高（本脚本 §2）：用昨日模型估日高，挂 4:3:3 三档（-0.5%/0/+0.5%）+
               冲高回落兜底 + 收盘清余仓 —— 衡量「当天最高点卖出」能做到什么程度。

另统计 §2 当日冲高模型在「全部交易日」上的命中率：
  预估日高 = 昨收 × (1 + 近20日振幅中位 × 上影占比/100)（与 t_range.predict_range 同源），
  实测当日最高是否触及各档 / 三档加权成交价 vs 收盘价 vs 理论最高价（oracle）。

产物：data/stats_archive/exit_high_bt_20261219.json
用法：python -m smalltools.bt.exit_high_bt [--step 5] [--hold 20]
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

COST = 0.3
OUT = os.path.join(ROOT, "data", "stats_archive", "exit_high_bt_20261219.json")


def _load():
    """按票分片读 400 根（与 first_limit_archive._load_store 同法，秒级）。"""
    from kline.kline_store import load_store_for
    meta_p = os.path.join(ROOT, "data", "kline_shards", "meta.json")
    if not os.path.isfile(meta_p):
        return {}
    meta = json.load(open(meta_p, encoding="utf-8")) or {}
    codes = [c for c in (meta.get("codes") or {})
             if not c.startswith("sh000") and not c.startswith("sz399")]
    out = {}
    for i in range(0, len(codes), 200):
        try:
            out.update(load_store_for(codes[i:i + 200], bars=400))
        except Exception:  # noqa: BLE001
            continue
    return out


def _clean(snaps):
    out = []
    prev = 0.0
    for b in snaps or []:
        try:
            c = float(b.get("close") or 0)
            hi = float(b.get("high") or 0)
            lo = float(b.get("low") or 0)
        except (TypeError, ValueError):
            continue
        if c <= 0 or hi <= 0 or lo <= 0:
            continue
        if prev > 0 and abs(c / prev - 1) * 100 > 21.0:
            continue
        if hi < max(c, lo) * 0.999 or lo > min(c, hi) * 1.001:
            continue
        out.append({"date": str(b.get("date") or "")[:10], "open": float(b.get("open") or c),
                    "high": hi, "low": lo, "close": c,
                    "volume": float(b.get("volume") or 0)})
        prev = c
    return out


def _atr_pct(bars, n=20):
    vals = []
    for i in range(1, len(bars)):
        hi, lo, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        if pc <= 0:
            continue
        tr = max(hi - lo, abs(hi - pc), abs(lo - pc))
        vals.append(tr / pc * 100.0)
    xs = vals[-n:]
    return sum(xs) / len(xs) if xs else 0.0


def _ma(bars, i, n):
    if i + 1 < n:
        return 0.0
    return sum(b["close"] for b in bars[i + 1 - n:i + 1]) / n


def _pred_high(bars, i):
    """用 i 日之前的历史（不偷看 i 日）估 i 日最高：昨收 × (1 + 振幅中位×上影占比/100)。"""
    if i < 22:
        return 0.0
    amps, ups = [], []
    for j in range(max(1, i - 20), i):
        b, p = bars[j], bars[j - 1]
        pc = p["close"]
        if pc <= 0 or b["high"] <= b["low"]:
            continue
        amps.append((b["high"] - b["low"]) / pc * 100.0)
        ops = b["open"]
        if b["high"] > ops > 0:
            ups.append((b["high"] - ops) / (b["high"] - b["low"]))
        else:
            ups.append(0.5)
    if not amps:
        return 0.0
    amps.sort()
    amp = amps[len(amps) // 2]
    up = min(max(sum(ups) / len(ups), 0.15), 0.85)
    base = bars[i - 1]["close"]
    return base * (1.0 + amp * up / 100.0)


def _sim(bars, i, hold, mode, atr):
    """i 日收盘入场（次日开盘价近似= i 日收盘，统一成本 0.3%），返回收益率% 或 None。"""
    entry = bars[i]["close"]
    if entry <= 0 or i + 1 >= len(bars):
        return None
    end = min(len(bars) - 1, i + hold)
    peak = entry
    half_done = False
    realized = 0.0
    w = 1.0
    for k in range(1, hold + 1):
        j = i + k
        if j > end:
            break
        b = bars[j]
        cl = b["close"]
        if b["high"] > peak:
            peak = b["high"]
        if mode == "hold":
            if k == hold or j == len(bars) - 1:
                return (cl / entry - 1) * 100.0 - COST
            continue
        if mode == "tt_fixed":
            sl = entry * (1 - 0.08)
            tp = entry * (1 + 0.03)
            if b["low"] <= sl:
                fill = b["open"] if b["open"] <= sl else sl
                return (fill / entry - 1) * 100.0 - COST
            if b["high"] >= tp:
                fill = max(b["open"], tp)
                return (fill / entry - 1) * 100.0 - COST
            if k == hold or j == len(bars) - 1:
                return (cl / entry - 1) * 100.0 - COST
            continue
        if mode == "swing":
            ma20 = _ma(bars, j, 20)
            ma20p = _ma(bars, j - 5, 20)
            if ma20 <= 0 or ma20p <= 0:
                if k == hold:
                    return (cl / entry - 1) * 100.0 - COST
                continue
            sl = (ma20 / ma20p - 1) * 100.0
            # 跌破 MA20 且 MA20 下行 → 清仓（次日开盘近似用当根收盘价）
            if cl < ma20 and sl < -0.3:
                return (cl / entry - 1) * 100.0 - COST
            # 走平前兆（斜率衰减）/高位滞涨 → 先减半
            prev_ma20 = _ma(bars, j - 5, 20)
            prev_ma20p = _ma(bars, j - 10, 20)
            prev_sl = (prev_ma20 / prev_ma20p - 1) * 100.0 if prev_ma20p > 0 else 0.0
            win = [x["close"] for x in bars[max(0, j - 59):j + 1]]
            hi60, lo60 = max(win), min(win)
            pos = (cl - lo60) / (hi60 - lo60) if hi60 > lo60 else 0.5
            decay = sl > 0.3 and prev_sl > 0 and sl < prev_sl * 0.5 and pos >= 0.5
            if not half_done and (decay or (pos >= 0.8 and (cl / bars[j - 5]["close"] - 1) * 100 <= 0)):
                realized += 0.5 * cl
                w = 0.5
                half_done = True
            if k == hold or j == len(bars) - 1:
                return ((realized + w * cl) / entry - 1) * 100.0 - COST
            continue
        if mode == "chandelier":
            trail = max(8.0, 3.0 * atr)
            if (peak - cl) / peak * 100.0 >= trail:
                return (cl / entry - 1) * 100.0 - COST
            if k == hold or j == len(bars) - 1:
                return (cl / entry - 1) * 100.0 - COST
            continue
        if mode == "un_be":
            if cl >= entry:
                return (cl / entry - 1) * 100.0 - COST
            if k == hold or j == len(bars) - 1:
                return (cl / entry - 1) * 100.0 - COST
            continue
        if mode == "score_out":
            # 冲高模型（§2）入场次日：用模型预估日高挂 4:3:3 三档 + 跌破 VWAP/回撤兜底
            continue
    return None


def _stat(xs):
    if not xs:
        return {"n": 0}
    ups = [v for v in xs if v > 0]
    dns = [abs(v) for v in xs if v < 0]
    return {"n": len(xs), "mean": round(statistics.mean(xs), 2),
            "median": round(statistics.median(xs), 2),
            "win": round(len(ups) * 100.0 / len(xs), 1),
            "pf": round(statistics.mean(ups) / statistics.mean(dns), 2) if ups and dns else 0.0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--hold", type=int, default=20)
    ap.add_argument("--start", default="")
    a = ap.parse_args()
    store = _load()
    modes = ("hold", "tt_fixed", "swing", "chandelier", "un_be")
    acc = {m: [] for m in modes}
    # §2 当日冲高模型统计（全部交易日）
    n_days = 0
    hit1 = hit2 = hit3 = 0
    sum_model = sum_close = sum_oracle = 0.0
    sum_pred_err = 0.0
    stocks = 0
    for code, ent in store.items():
        bars = _clean((ent or {}).get("snaps") or [])
        if len(bars) < 80:
            continue
        stocks += 1
        atr = _atr_pct(bars[-60:], 20)
        # 入场样本
        for i in range(40, len(bars) - 2, max(1, a.step)):
            if a.start and str(bars[i].get("date") or "") < a.start:
                continue
            for m in modes:
                r = _sim(bars, i, a.hold, m, atr)
                if r is not None:
                    acc[m].append(r)
        # §2 日高模型逐日
        for i in range(22, len(bars)):
            if a.start and str(bars[i].get("date") or "") < a.start:
                continue
            ph = _pred_high(bars, i)
            if ph <= 0:
                continue
            base = bars[i - 1]["close"]
            if base <= 0:
                continue
            b = bars[i]
            nd = 2 if ph >= 1 else 3
            t1 = round(ph * 0.995, nd)
            t2 = round(ph, nd)
            t3 = round(ph * 1.005, nd)
            n_days += 1
            h = b["high"]
            fill1 = h >= t1
            fill2 = h >= t2
            fill3 = h >= t3
            hit1 += fill1
            hit2 += fill2
            hit3 += fill3
            # 4:3:3 分批：未成交部分按收盘价了结（时间兜底）
            got = 0.0
            if fill1:
                got += 0.4 * t1
            else:
                got += 0.4 * b["close"]
            if fill2:
                got += 0.3 * t2
            else:
                got += 0.3 * b["close"]
            if fill3:
                got += 0.3 * t3
            else:
                got += 0.3 * b["close"]
            sum_model += (got / base - 1) * 100.0
            sum_close += (b["close"] / base - 1) * 100.0
            sum_oracle += (h / base - 1) * 100.0
            sum_pred_err += (ph / h - 1) * 100.0 if h > 0 else 0.0
    res = {
        "meta": {"stocks": stocks, "step": a.step, "hold": a.hold, "cost_pct": COST,
                 "note": "入场=日收盘、出场=规则触发日收盘近似（未扣滑点）；§2 为逐日统计"},
        "modes": {m: _stat(acc[m]) for m in modes},
        "score_out": {
            "samples": n_days,
            "tier1_hit_pct": round(hit1 * 100.0 / n_days, 1) if n_days else 0,
            "tier2_hit_pct": round(hit2 * 100.0 / n_days, 1) if n_days else 0,
            "tier3_hit_pct": round(hit3 * 100.0 / n_days, 1) if n_days else 0,
            "model_433_mean_pct": round(sum_model / n_days, 3) if n_days else 0,
            "close_sell_mean_pct": round(sum_close / n_days, 3) if n_days else 0,
            "oracle_high_mean_pct": round(sum_oracle / n_days, 3) if n_days else 0,
            "pred_high_vs_actual_high_bias_pct": round(sum_pred_err / n_days, 2) if n_days else 0,
        },
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("样本 stocks=%d  modes(hold=%d 日):" % (stocks, a.hold))
    for m in modes:
        print("  %-11s %s" % (m, res["modes"][m]))
    print("§2 冲高模型 n=%d：t1命中%.1f%% t2命中%.1f%% t3命中%.1f%%｜4:3:3均价%+.3f%% vs 收盘卖%+.3f%% vs 最高价(oracle)%+.3f%%｜预估价-实际高%+.2f%%"
          % (n_days, res["score_out"]["tier1_hit_pct"], res["score_out"]["tier2_hit_pct"],
             res["score_out"]["tier3_hit_pct"], res["score_out"]["model_433_mean_pct"],
             res["score_out"]["close_sell_mean_pct"], res["score_out"]["oracle_high_mean_pct"],
             res["score_out"]["pred_high_vs_actual_high_bias_pct"]))
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
