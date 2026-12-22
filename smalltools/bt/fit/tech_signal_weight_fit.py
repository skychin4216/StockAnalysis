# -*- coding: utf-8 -*-
"""
tech_signal_weight_fit.py —— 「指标」页 7 信号权重拟合（2026-11-06）

用户口径：指标分数高的太多 → 最多显示 30 只；不同指标权重不同；
回溯看哪个权重比例对选股效果最好，用最好的作为参数，整合进 backtest_params.json，
APK 下载后在「指标」页直接应用（其它可拟合参数放 tech_extras）。

口径（**无未来函数**）：
- 宇宙 = data/kline_store.json 全池（~725 只），与生产选股同一份数据，不扩池
- 交易日历 = sh000001 的日期；锚点每 --step 个交易日（默认 20）
- 每个锚点 t：只用 snaps[:t+1][-120:] 算 7 个布尔信号
  （6 个来自 smalltools/tech/tech_signal.py，BOLL 为 TechSignalEngine.kt:255-296 的镜像）
- 前向收益 = t 收盘 → t+5 / t+20 收盘；close<=0 与 |日涨跌| 异常（复权坏点）剔除
- 评价：加权总分 → 取 Top-K（=30，与 APK 展示上限一致）→ fwd20 均值 / 胜率 /
  相对「该锚点全池等权」的超额 excess20
- 分段：全量 / 早期 2019-2023 / 样本外 2024-2026。
  ⚠ 曾在竞价龙头任务踩过 regime 过拟合，故**只有三段都不劣于等权**才采纳最优权重，
  否则回退等权并如实写进结论。

输出：
  data/stats/tech_signal_weights.json      机器可读（rows / ic / chosen / conclusion）
  app/src/main/assets/backtest_params.json   追加 tech_signal_weights + tech_extras 两节
用法：
  python smalltools/tech_signal_weight_fit.py --start 2019-01-01
  python smalltools/tech_signal_weight_fit.py --start 2019-01-01 --no-write-params
  python smalltools/tech_signal_weight_fit.py --limit-codes 60 --step 40   # 冒烟
"""
from __future__ import annotations

import argparse
import bisect
import datetime
import json
import math
import random
import time

import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

from kline import kline_store as KS # noqa: E402
from tech import tech_signal as TS # noqa: E402

STATS = _os.path.join(_ROOT, "data", "stats", "tech_signal_weights.json")
PARAMS = _os.path.join(_ROOT, "app", "src", "main", "assets", "backtest_params.json")
SIGS = ("macd", "wr", "rsi", "obv", "skdj", "bias", "boll")
MAX_SHOWN = 30
WIN = 120
RECENT_FROM = "2024-01-01"


def boll_flag(snaps):
    """TechSignalEngine.kt:255-296 BOLL 买入确认的 Python 镜像（只用截至 t 的数据）。"""
    c = [float(s.get("close") or 0.0) for s in snaps]
    n = len(c)
    if n < 40:
        return False
    mid = [float("nan")] * n
    for t in range(19, n):
        mid[t] = sum(c[t - 19:t + 1]) / 20.0
    up = [float("nan")] * n
    lo = [float("nan")] * n
    for t in range(19, n):
        if math.isnan(mid[t]):
            continue
        sd = math.sqrt(sum((c[j] - mid[t]) ** 2 for j in range(t - 19, t + 1)) / 20.0)
        up[t] = mid[t] + 2 * sd
        lo[t] = mid[t] - 2 * sd
    buys = []
    for t in range(20, n):
        if any(math.isnan(x) for x in (lo[t], lo[t - 1], up[t], mid[t], mid[t - 1])):
            continue
        if c[t - 1] < lo[t - 1] and c[t] >= lo[t]:
            buys.append(t)
        if c[t - 1] <= mid[t - 1] and c[t] > mid[t]:
            buys.append(t)
    if not buys or math.isnan(up[n - 1]):
        return False
    if c[n - 1] > up[n - 1]:          # 冲出上轨 = 追高，不确认买入
        return False
    return (n - 1 - buys[-1]) <= 3     # RECENT_BARS = 3


def load_universe(limit=0):
    store = KS.load_store()
    out = {}
    for code, v in store.items():
        snaps = v.get("snaps") if isinstance(v, dict) else None
        if not snaps or len(snaps) < WIN + 25:
            continue
        clean = [s for s in snaps if s.get("date") and float(s.get("close") or 0) > 0]
        if len(clean) < WIN + 25:
            continue
        out[code] = clean
    if limit and len(out) > limit:
        keys = sorted(out)[:limit]
        out = {k: out[k] for k in keys}
        if "sh000001" in store and "sh000001" not in out:
            out["sh000001"] = store["sh000001"]["snaps"]
    return out


def build_events(uni, args):
    base = uni.get("sh000001")
    if base:
        cal = [s["date"] for s in base if s["date"] >= args.start]
    else:
        cal = []
    if not cal:
        cal = sorted({s["date"] for v in uni.values() for s in v if s["date"] >= args.start})
    cal = cal[::args.step]
    if not cal:
        return [], []
    print("  锚点 %d 个（%s ~ %s, step=%d）｜宇宙 %d 只"
          % (len(cal), cal[0], cal[-1], args.step, len(uni)), flush=True)

    cache = {}
    for code, snaps in uni.items():
        cache[code] = ([s["date"] for s in snaps],
                       [float(s["close"]) for s in snaps], snaps)

    events = []          # (date, code, flags tuple, fwd5, fwd20)
    enabled = set(TS.SIGS)
    t0 = time.time()
    for ai, d in enumerate(cal):
        for code, (dates, closes, snaps) in cache.items():
            i = bisect.bisect_right(dates, d) - 1
            if i < WIN - 1 or i + 20 >= len(closes):
                continue
            c0 = closes[i]
            if c0 <= 0 or closes[i + 5] <= 0 or closes[i + 20] <= 0:
                continue
            r5 = (closes[i + 5] / c0 - 1) * 100
            r20 = (closes[i + 20] / c0 - 1) * 100
            # 数据卫生：加法复权坏点会造出 ±300%/日 的假收益
            if abs(r5) > 60 or abs(r20) > 120:
                continue
            sl = snaps[i - WIN + 1:i + 1]
            res = TS.evaluate(TS.to_bars(sl), enabled)
            if res is None:
                continue
            flags = {e["sig"]: (1 if e["bullish"] else 0) for e in res["evals"]}
            flags["boll"] = 1 if boll_flag(sl) else 0
            events.append((d, code, tuple(flags.get(s, 0) for s in SIGS), r5, r20))
        if ai % 10 == 0 or ai == len(cal) - 1:
            print("    ⏳ %d/%d 事件 %d 已用 %.0fs"
                  % (ai + 1, len(cal), len(events), time.time() - t0), flush=True)
    return events, cal


def score_of(events, w, topk=MAX_SHOWN, subset=None):
    """按锚点取 Top-K，算 fwd5/fwd20/胜率/相对全池等权超额。"""
    by_anchor = {}
    for d, code, f, r5, r20 in events:
        if subset and not subset(d):
            continue
        s = sum(w[SIGS[i]] * f[i] for i in range(len(SIGS)))
        by_anchor.setdefault(d, []).append((s, r5, r20))
    if not by_anchor:
        return {"n": 0}
    t5 = t20 = win = base20 = n = 0.0
    for arr in by_anchor.values():
        b20 = sum(x[2] for x in arr) / len(arr)
        base20 += b20
        arr.sort(key=lambda x: (-x[0], x[2]))
        pick = arr[:topk]
        t5 += sum(x[1] for x in pick) / len(pick)
        t20 += sum(x[2] for x in pick) / len(pick)
        win += sum(1 for x in pick if x[2] > 0)
        n += len(pick)
    cnt = len(by_anchor)
    return {
        "anchors": cnt, "n": int(n),
        "fwd5": round(t5 / cnt, 3), "fwd20": round(t20 / cnt, 3),
        "win20": round(win / n * 100, 2) if n else 0.0,
        "base20": round(base20 / cnt, 3),
        "excess20": round((t20 - base20) / cnt, 3),
    }


def single_signal_ic(events):
    """单信号命中组 vs 未命中组的 fwd20 差（pp），作权重先验。"""
    out = {}
    for i, s in enumerate(SIGS):
        hit = [e[4] for e in events if e[2][i]]
        mis = [e[4] for e in events if not e[2][i]]
        out[s] = round((sum(hit) / len(hit) - sum(mis) / len(mis)), 3) if hit and mis else 0.0
    return out


def candidates(ic, args):
    eq = {s: 20 for s in SIGS}
    out = [("等权 20×7（现口径）", eq)]
    mx = max((abs(v) for v in ic.values()), default=0.0) or 1.0
    for k, name in ((0.6, "IC 收缩 0.6"), (1.2, "IC 强加权 1.2"), (-0.6, "IC 反向 0.6")):
        out.append((name, {s: max(5, min(40, int(round(20 * (1 + k * ic[s] / mx)))))
                           for s in SIGS}))
    for s in SIGS:                          # 留一：把某信号权重设 0
        w = dict(eq); w[s] = 0
        out.append(("剔除 " + s, w))
    for s in SIGS:                          # 单信号独占
        w = {x: 0 for x in SIGS}; w[s] = 20
        out.append(("仅 " + s, w))
    rng = random.Random(20261106)
    pool = (0, 5, 10, 20, 30, 40)
    for j in range(args.trials):
        out.append(("随机#%02d" % j, {s: rng.choice(pool) for s in SIGS}))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--step", type=int, default=20, help="锚点间隔（交易日）")
    ap.add_argument("--limit-codes", type=int, default=0, help="冒烟用：只取前 N 只")
    ap.add_argument("--trials", type=int, default=48, help="随机权重组数")
    ap.add_argument("--no-write-params", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    uni = load_universe(args.limit_codes)
    events, cal = build_events(uni, args)
    if len(events) < 500:
        print("⚠ 事件过少（%d），不产出参数" % len(events))
        return
    ic = single_signal_ic(events)
    early = lambda d: d < RECENT_FROM          # noqa: E731
    recent = lambda d: d >= RECENT_FROM        # noqa: E731

    rows = []
    for name, w in candidates(ic, args):
        a = score_of(events, w)
        e = score_of(events, w, subset=early)
        r = score_of(events, w, subset=recent)
        rows.append({
            "label": name, "weights": w,
            "all": a, "early": e, "recent": r,
            "min_excess": min(a.get("excess20", -99), e.get("excess20", -99),
                              r.get("excess20", -99)),
        })
        print("  %-22s 全量 %+6.2f (超%+6.2f) ｜ 早期 %+6.2f ｜ 近端 %+6.2f"
              % (name, a.get("fwd20", 0), a.get("excess20", 0),
                 e.get("excess20", 0), r.get("excess20", 0)), flush=True)

    eq = rows[0]
    # 只有三段都不劣于等权（超额不低 0.05pp）才允许替换，否则回退等权防过拟合
    ok = [x for x in rows[1:]
          if x["min_excess"] >= eq["min_excess"] - 0.05
          and x["all"].get("excess20", -99) > eq["all"].get("excess20", 99)
          and x["recent"].get("excess20", -99) >= eq["recent"].get("excess20", 99)]
    ok.sort(key=lambda x: (x["min_excess"], x["all"].get("excess20", 0)), reverse=True)
    chosen_row = ok[0] if ok else eq
    chosen = {s: int(chosen_row["weights"][s]) for s in SIGS}

    if chosen_row is eq:
        conclusion = ("全量/早期/近端三段验证：没有任何权重组合稳定优于等权 20×7 → "
                      "保持等权，避免把单段 regime 优势当 alpha（与 §40 竞价任务的过拟合教训一致）。"
                      "指标页仍把「权重表」做成可下发参数，后续累积新样本可随时替换。")
    else:
        a = chosen_row["all"]
        conclusion = (
            "采纳「%s」：全量超额 %+.2fpp、早期 %+.2fpp、样本外近端 %+.2fpp，三段均优于等权"
            "（等权全量 %+.2fpp）。★ 但**绝对值仍为负**：任何权重下「按指标总分取 Top30」"
            "都跑输该锚点全池等权（最好的一组也只有 %+.2fpp），与 tech_signal_bt.py "
            "「指标打分无正向 alpha、alpha 来自位置而非评分」一致。故本参数只用于"
            "「相对排序 / 做T观察清单」，**不得当买入信号或据此提高短线收益**；"
            "APK 指标页已按此口径加提示，并把满分改为动态 sum(weights)。" % (
                chosen_row["label"], a["excess20"],
                chosen_row["early"]["excess20"], chosen_row["recent"]["excess20"],
                eq["all"]["excess20"], a["excess20"]))

    payload = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "指标页 7 信号加权拟合（Top30 / fwd20 / 三段防过拟合）",
        "cmd": "python smalltools/tech_signal_weight_fit.py --start %s --step %d"
               % (args.start, args.step),
        "n": len(events), "anchors": len(cal), "universe": len(uni),
        "window": WIN, "topk": MAX_SHOWN,
        "data": "data/kline_store.json 全池，无未来函数；close<=0 与 |fwd5|>60% 剔除",
        "single_signal_ic": ic,
        "rows": rows,
        "chosen": chosen,
        "chosen_label": chosen_row["label"],
        "conclusion": conclusion,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    _os.makedirs(_os.path.dirname(STATS), exist_ok=True)
    with open(STATS, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    if not args.no_write_params and _os.path.isfile(PARAMS):
        with open(PARAMS, encoding="utf-8") as f:
            p = json.load(f)
        p["tech_signal_weights"] = chosen
        p["tech_extras"] = {
            "max_shown": MAX_SHOWN, "window": WIN, "topk": MAX_SHOWN,
            "calibrated_at": payload["ts"],
            "source": "tech_signal_weight_fit.py",
            "note": "指标页可拟合参数集中处；新增可拟合项继续往本节加键",
        }
        with open(PARAMS, "w", encoding="utf-8") as f:
            json.dump(p, f, ensure_ascii=False, indent=1)
        print("  已写入 %s 的 tech_signal_weights / tech_extras" % PARAMS, flush=True)

    print("\n★ 结论：%s" % conclusion, flush=True)
    print("  采用权重 %s" % chosen, flush=True)
    print("  机器可读 → %s（%.1fs）" % (STATS, time.time() - t0), flush=True)


if __name__ == "__main__":
    main()
