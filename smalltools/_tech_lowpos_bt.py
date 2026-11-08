# -*- coding: utf-8 -*-
"""
_tech_lowpos_bt.py —— 「低分 + 低位 pos60≤0.3 + 均线粘合」做T观察清单回测（2026-11-06）

背景：§41 证明「按指标总分取 Top30」全量/早期/近端三段都跑输全池等权
（打分无正向 alpha，等权最差 = 高分票是动量末端）。用户要求验证反向思路：
**低分 + 低位 + 均线粘合** 能不能当「做T观察清单」。

口径（无未来函数）：
- 宇宙 = data/kline_store.json 全池（与生产选股同一份）；交易日历 = sh000001
- 锚点每 --step 交易日；每锚点 t 只用 snaps[:t+1][-120:]
- 特征：
  · pos60 = (close - min(low,60)) / (max(high,60) - min(low,60))  ∈ [0,1]
  · glue  = (max(MA5,MA10,MA20) - min(...)) / mean(...) × 100%
            （与 _auction_leader.py:139 / _dragon_head.py 均线粘合完全同口径）
  · amp20 = 20 日平均振幅（做T空间）
  · score = 7 信号加权总分，权重读 backtest_params.json 的 tech_signal_weights
            （6 个来自 _tech_signal.evaluate，BOLL 为 TechSignalEngine.kt 镜像）
  · score_pct = **每锚点横截面分位**（0=最低分，1=最高分），避免权重变标尺后口径漂移
- 前向（方向口径）：f5 / f20 = t 收盘 → t+5 / t+20 收盘
- 前向（做T口径，本次核心）：
  · mfe5 = 未来 5 日最高价 / t 收盘 − 1（最大有利偏移 = 能否高抛）
  · mae5 = 未来 5 日最低价 / t 收盘 − 1（最大不利偏移 = 低吸后回撤）
  · hit1 = mfe5 ≥ +1% 的命中率（低吸后 5 日内能否挂 +1% 卖出）
- 数据卫生：close<=0、|f5|>60%、|f20|>120% 剔除（加法复权坏点）
- 三段：全量 / 早期 2019-2023 / 样本外 2024-2026，只有三段同号才采纳

输出：
  data/_stats/tech_lowpos_events.jsonl   逐事件特征（可复用做后续网格，不重跑）
  data/_stats/tech_lowpos_bt.json       规则网格 + 三段结论
  backtest_params.json 的 tech_extras   若找到稳健组合，写入 pos60_max / glue_max / score_pct_max

用法：
  python smalltools/_tech_lowpos_bt.py --start 2019-01-01 --step 30
  python smalltools/_tech_lowpos_bt.py --from-events           # 复用已落盘事件，秒级重算网格
  python smalltools/_tech_lowpos_bt.py --limit-codes 100 --step 60   # 冒烟
"""
from __future__ import annotations

import argparse
import bisect
import datetime
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import _kline_store as KS              # noqa: E402
import _tech_signal as TS              # noqa: E402
from _tech_signal_weight_fit import boll_flag  # noqa: E402

EVENTS = os.path.join(ROOT, "data", "_stats", "tech_lowpos_events.jsonl")
STATS = os.path.join(ROOT, "data", "_stats", "tech_lowpos_bt.json")
PARAMS = os.path.join(ROOT, "app", "src", "main", "assets", "backtest_params.json")
SIGS = ("macd", "wr", "rsi", "obv", "skdj", "bias", "boll")
WIN = 120
RECENT_FROM = "2024-01-01"


def load_weights():
    try:
        with open(PARAMS, encoding="utf-8") as f:
            w = json.load(f).get("tech_signal_weights") or {}
        return {s: int(w.get(s, 20)) for s in SIGS}
    except (OSError, ValueError):
        return {s: 20 for s in SIGS}


def load_universe(limit=0):
    store = KS.load_store()
    out = {}
    for code, v in store.items():
        snaps = v.get("snaps") if isinstance(v, dict) else None
        if not snaps or len(snaps) < WIN + 25:
            continue
        clean = [s for s in snaps
                 if s.get("date") and float(s.get("close") or 0) > 0
                 and float(s.get("high") or 0) >= float(s.get("low") or 0) > 0]
        if len(clean) < WIN + 25:
            continue
        out[code] = clean
    if limit and len(out) > limit:
        keys = sorted(out)[:limit]
        out = {k: out[k] for k in keys}
        if "sh000001" in store and "sh000001" not in out:
            out["sh000001"] = store["sh000001"]["snaps"]
    return out


def features(sl):
    close = [float(s["close"]) for s in sl]
    high = [float(s["high"]) for s in sl]
    low = [float(s["low"]) for s in sl]
    n = len(close)
    c = close[-1]
    # ── 60 日价格位置 ──
    w60 = min(60, n)
    lo60, hi60 = min(low[-w60:]), max(high[-w60:])
    pos60 = (c - lo60) / (hi60 - lo60) if hi60 > lo60 else 0.5
    # ── 均线粘合（与 _auction_leader.py 同口径）──
    if n >= 20:
        mas = [sum(close[-k:]) / k for k in (5, 10, 20)]
        m = sum(mas) / 3
        glue = (max(mas) - min(mas)) / m * 100 if m > 0 else 99.0
    else:
        glue = 99.0
    # ── 20 日平均振幅 ──
    w20 = min(20, n)
    amp20 = sum((high[i] - low[i]) / close[i] * 100
                for i in range(n - w20, n) if close[i] > 0) / w20
    return round(pos60, 4), round(glue, 2), round(amp20, 2)


def build_events(uni, args, w):
    base = uni.get("sh000001")
    cal = [s["date"] for s in base if s["date"] >= args.start] if base else []
    if not cal:
        cal = sorted({s["date"] for v in uni.values() for s in v if s["date"] >= args.start})
    cal = cal[::args.step]
    if not cal:
        return []
    print("  锚点 %d 个（%s ~ %s, step=%d）｜宇宙 %d 只"
          % (len(cal), cal[0], cal[-1], args.step, len(uni)), flush=True)

    cache = {}
    for code, snaps in uni.items():
        cache[code] = ([s["date"] for s in snaps],
                       [float(s["close"]) for s in snaps], snaps)

    enabled = set(TS.SIGS)
    out = []
    t0 = time.time()
    for ai, d in enumerate(cal):
        for code, (dates, closes, snaps) in cache.items():
            i = bisect.bisect_right(dates, d) - 1
            if i < WIN - 1 or i + 20 >= len(closes):
                continue
            c0 = closes[i]
            if c0 <= 0 or closes[i + 5] <= 0 or closes[i + 20] <= 0:
                continue
            f5 = (closes[i + 5] / c0 - 1) * 100
            f20 = (closes[i + 20] / c0 - 1) * 100
            if abs(f5) > 60 or abs(f20) > 120:
                continue
            fut = snaps[i + 1:i + 6]
            if len(fut) < 5:
                continue
            hh = max(float(x.get("high") or 0) for x in fut)
            ll = min([float(x.get("low") or 0) for x in fut
                      if float(x.get("low") or 0) > 0] or [c0])
            if hh <= 0 or ll <= 0:
                continue
            mfe5 = (hh / c0 - 1) * 100
            mae5 = (ll / c0 - 1) * 100
            if abs(mfe5) > 60 or abs(mae5) > 60:
                continue
            sl = snaps[i - WIN + 1:i + 1]
            pos60, glue, amp20 = features(sl)
            res = TS.evaluate(TS.to_bars(sl), enabled)
            if res is None:
                continue
            flags = {e["sig"]: (1 if e["bullish"] else 0) for e in res["evals"]}
            flags["boll"] = 1 if boll_flag(sl) else 0
            score = sum(w[s] * flags.get(s, 0) for s in SIGS)
            out.append({
                "d": d, "c": code,
                "pos60": pos60, "glue": glue, "amp20": amp20, "score": score,
                "f5": round(f5, 3), "f20": round(f20, 3),
                "mfe5": round(mfe5, 3), "mae5": round(mae5, 3),
                "hit1": 1 if mfe5 >= 1.0 else 0,
            })
        if ai % 10 == 0 or ai == len(cal) - 1:
            print("    ⏳ %d/%d 事件 %d 已用 %.0fs"
                  % (ai + 1, len(cal), len(out), time.time() - t0), flush=True)
    return out


def score_percentile(events):
    """每锚点横截面给 score 打分位（0=最低分，1=最高分）。"""
    by = {}
    for e in events:
        by.setdefault(e["d"], []).append(e)
    for arr in by.values():
        arr.sort(key=lambda x: x["score"])
        n = len(arr)
        for i, e in enumerate(arr):
            e["sp"] = round(i / (n - 1), 4) if n > 1 else 0.5
    return by


def evaluate(by_anchor, rule, subset=None):
    """一条规则在三段之一的表现；`rule` = (pos60_max, glue_max, sp_max, sp_min)。"""
    pm, gm, spmax, spmin = rule
    n = anchors = 0
    s5 = s20 = sw = mfe = mae = hit = amp = base20 = 0.0
    for d, arr in by_anchor.items():
        if subset and not subset(d):
            continue
        b20 = sum(x["f20"] for x in arr) / len(arr)
        bh = sum(x["hit1"] for x in arr) / len(arr)
        pick = [x for x in arr
                if x["pos60"] <= pm and x["glue"] <= gm
                and spmin <= x["sp"] <= spmax]
        if not pick:
            continue
        anchors += 1
        n += len(pick)
        s5 += sum(x["f5"] for x in pick) / len(pick)
        s20 += sum(x["f20"] for x in pick) / len(pick)
        sw += sum(1 for x in pick if x["f20"] > 0)
        mfe += sum(x["mfe5"] for x in pick) / len(pick)
        mae += sum(x["mae5"] for x in pick) / len(pick)
        hit += sum(x["hit1"] for x in pick) / len(pick)
        amp += sum(x["amp20"] for x in pick) / len(pick)
        base20 += b20
        # hit1 相对该锚点全池的提升，单独累计
    if not anchors or not n:
        return {"n": 0}
    return {
        "n": n, "anchors": anchors,
        "f5": round(s5 / anchors, 3), "f20": round(s20 / anchors, 3),
        "win20": round(sw / n * 100, 2),
        "excess20": round((s20 - base20) / anchors, 3),
        "mfe5": round(mfe / anchors, 3), "mae5": round(mae / anchors, 3),
        "hit1": round(hit / anchors * 100, 2),
        "amp20": round(amp / anchors, 2),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--step", type=int, default=30)
    ap.add_argument("--limit-codes", type=int, default=0)
    ap.add_argument("--from-events", action="store_true")
    ap.add_argument("--no-write-params", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    w = load_weights()
    if args.from_events and os.path.isfile(EVENTS):
        with open(EVENTS, encoding="utf-8") as f:
            events = [json.loads(ln) for ln in f if ln.strip()]
        print("  复用已落盘事件 %d 条（%s）" % (len(events), EVENTS), flush=True)
    else:
        events = build_events(load_universe(args.limit_codes), args, w)
        os.makedirs(os.path.dirname(EVENTS), exist_ok=True)
        with open(EVENTS, "w", encoding="utf-8") as f:
            for e in events:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        print("  事件已落盘 → %s（%d 条）" % (EVENTS, len(events)), flush=True)
    if len(events) < 500:
        print("⚠ 事件过少，不产出结论")
        return

    by_anchor = score_percentile(events)
    early = lambda d: d < RECENT_FROM     # noqa: E731
    recent = lambda d: d >= RECENT_FROM   # noqa: E731

    # 全池基线（做T口径）
    base_all = evaluate(by_anchor, (1.0, 99.0, 1.0, 0.0))
    base_early = evaluate(by_anchor, (1.0, 99.0, 1.0, 0.0), early)
    base_recent = evaluate(by_anchor, (1.0, 99.0, 1.0, 0.0), recent)
    print("  全池基线：hit1 %.2f%% / excess20 %+.2fpp ｜ 早期 %.2f%% ｜ 近端 %.2f%%"
          % (base_all["hit1"], base_all["excess20"],
             base_early["hit1"], base_recent["hit1"]), flush=True)

    rows = []
    for pm in (0.2, 0.3, 0.4, 1.0):
        for gm in (3.0, 4.0, 6.0, 99.0):
            for name, spmax, spmin in (("不限分数", 1.0, 0.0),
                                       ("低分≤50%", 0.5, 0.0),
                                       ("低分≤33%", 0.33, 0.0),
                                       ("高分≥67%(对照)", 1.0, 0.67)):
                rule = (pm, gm, spmax, spmin)
                a = evaluate(by_anchor, rule)
                e = evaluate(by_anchor, rule, early)
                r = evaluate(by_anchor, rule, recent)
                if a.get("n", 0) < 30:
                    continue
                rows.append({
                    "label": "pos60≤%.1f / 粘合≤%.0f%% / %s" % (pm, gm, name),
                    "rule": {"pos60_max": pm, "glue_max": gm,
                             "score_pct_max": spmax, "score_pct_min": spmin},
                    "all": a, "early": e, "recent": r,
                })

    # 对照「低分维度有没有增量」：同 pos/glue 下 低分≤33% vs 不限分数 的 hit1 差
    for x in rows:
        key = (x["rule"]["pos60_max"], x["rule"]["glue_max"],
               x["rule"]["score_pct_min"])
        if key[2] > 0:
            continue
        base = next((y for y in rows
                     if y["rule"]["pos60_max"] == key[0]
                     and y["rule"]["glue_max"] == key[1]
                     and "不限分数" in y["label"]), None)
        if base:
            x["hit1_vs_nolimit"] = round(x["all"]["hit1"] - base["all"]["hit1"], 2)

    rows.sort(key=lambda x: -x["all"]["hit1"])
    print("\n  Top 12 规则（按全量 hit1 降序，hit1=未来5日出现≥+1%%高点命中率）：", flush=True)
    for x in rows[:12]:
        a = x["all"]
        print("   %-46s n=%6d hit1=%5.2f%% (早%5.2f/近%5.2f) f20=%+6.2f%% mae5=%+6.2f%%"
              % (x["label"], a["n"], a["hit1"],
                 x["early"].get("hit1", 0), x["recent"].get("hit1", 0),
                 a["f20"], a["mae5"]), flush=True)

    # 只有三段 hit1 都不低于基线、且 excess20 不明显恶化，才算稳健
    ok = [x for x in rows
          if x["all"]["hit1"] > base_all["hit1"]
          and x["early"].get("hit1", 0) >= base_early["hit1"]
          and x["recent"].get("hit1", 0) >= base_recent["hit1"]
          and x["all"]["excess20"] > base_all["excess20"] - 1.0]
    ok.sort(key=lambda x: min(x["all"]["hit1"] - base_all["hit1"],
                              x["early"]["hit1"] - base_early["hit1"],
                              x["recent"]["hit1"] - base_recent["hit1"]),
            reverse=True)
    best = ok[0] if ok else None

    if best:
        r = best["rule"]
        conclusion = (
            "★ 找到三段稳健组合「%s」：全量 hit1 %.2f%%（基线 %.2f%%）、早期 %.2f%%、"
            "近端 %.2f%%；f20 %+.2f%%、mae5 %+.2f%%。已把阈值写入 tech_extras，"
            "供指标页做「做T观察清单」参数。" % (
                best["label"], best["all"]["hit1"], base_all["hit1"],
                best["early"]["hit1"], best["recent"]["hit1"],
                best["all"]["f20"], best["all"]["mae5"]))
    else:
        conclusion = (
            "★ 没有规则在三段（全量/早期/近端）同时把「未来5日出现≥+1%%高点」命中率抬到基线以上。"
            "说明「低分 + 低位 + 均线粘合」作为做T观察清单**没有稳定的方向性增益**；"
            "与 §41（打分无 alpha）、§16 左侧抄底（低点买入后 5 日胜率随天数下降）一致。"
            "不建议据此改生产选股口径，也不写 tech_extras。")

    payload = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "低分+低位+均线粘合 做T观察清单三段回测",
        "cmd": "python smalltools/_tech_lowpos_bt.py --start %s --step %d"
               % (args.start, args.step),
        "n": len(events), "anchors": len(by_anchor), "window": WIN,
        "weights": w,
        "metric": "hit1 = 未来5日内最高价≥t收盘×1.01 的命中率（做T高抛可行性）；"
                  "excess20 = fwd20 相对该锚点全池等权超额；score_pct 为锚点内横截面分位",
        "baseline": {"all": base_all, "early": base_early, "recent": base_recent},
        "rows": rows, "chosen": best,
        "conclusion": conclusion,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    os.makedirs(os.path.dirname(STATS), exist_ok=True)
    with open(STATS, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    if best and not args.no_write_params and os.path.isfile(PARAMS):
        with open(PARAMS, encoding="utf-8") as f:
            p = json.load(f)
        ex = p.setdefault("tech_extras", {})
        ex["pos60_max"] = best["rule"]["pos60_max"]
        ex["glue_max"] = best["rule"]["glue_max"]
        ex["score_pct_max"] = best["rule"]["score_pct_max"]
        ex["lowpos_calibrated_at"] = payload["ts"]
        ex["lowpos_source"] = "_tech_lowpos_bt.py"
        with open(PARAMS, "w", encoding="utf-8") as f:
            json.dump(p, f, ensure_ascii=False, indent=1)
        print("  已写入 %s 的 tech_extras" % PARAMS, flush=True)

    print("\n★ 结论：%s" % conclusion, flush=True)
    print("  机器可读 → %s（%.1fs）" % (STATS, time.time() - t0), flush=True)


if __name__ == "__main__":
    main()
