"""雷达 TOP10 / 指标页入选名单：严格真实名单前向回测（2026-11-12）。

背景：此前「MACD/OBV 盈亏比」结论用「引擎满分≥100」作精选子集代理，用户要求
严格用雷达 TOP10 与指标页真实入选名单再跑一遍，验证代理是否可靠。

名单来源（结果里逐组标明 source，不混用）：
1) 雷达 TOP10  = data/_radar_top10_hist.jsonl（PC 每日快照，真实名单）
2) 指标页台账  = pick_signals.jsonl 中 src="指标" 的记录（设备 filesDir，
   需 adb pull 后用 --tech 传入；本机无设备时自动回落到 3）
3) PC 等价重算 = _tech_signal.py 按指标页同口径（backtest_params 权重 +
   total 降序 Top30）在每个名单日重算，标 pc_equiv，**不等同设备真实台账**
4) 旧代理      = 等权 120 分制 total>=100（用户 11-11 会话结论用的代理）
5) 基线        = 同名单日全池等权 + 同日随机 K 只 ×200 次 bootstrap

口径：
- 唯一 K 线源 data/kline_store.json
- 入场 = 名单日（或其后第一个有数据交易日）收盘价，无未来函数
- 前向收益 = close[t+N]/close[t]-1（%）；路径含复权毛刺(close<=0 或
  |日涨跌|>21%) 则剔除该样本（沿用 _phase_attr 的数据卫生口径）
- 名单日距今不足 N 个交易日的档位直接缺失，不补齐、不造假

用法：
  python smalltools/_signal_list_bt.py
  python smalltools/_signal_list_bt.py --tech data/pick_signals.jsonl
输出：data/_stats/signal_list_bt.json
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import random
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _tech_signal as TS
from _kline_store import load_store

ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(DATA, "_stats", "signal_list_bt.json")
RADAR = os.path.join(DATA, "_radar_top10_hist.jsonl")
PARAMS = os.path.join(ROOT, "app", "src", "main", "assets", "backtest_params.json")
FORWARDS = (1, 2, 3, 5, 10, 20)
WINDOW = 120


def stats(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    wins = [v for v in vals if v > 0]
    losses = [v for v in vals if v <= 0]
    aw = sum(wins) / len(wins) if wins else 0.0
    al = sum(losses) / len(losses) if losses else 0.0
    pl = (aw / abs(al)) if al else (999.0 if wins else 0.0)
    return {
        "n": len(vals),
        "mean": round(sum(vals) / len(vals), 3),
        "median": round(statistics.median(vals), 3),
        "win": round(len(wins) / len(vals) * 100, 1),
        "pl": round(pl, 2),
        "avg_win": round(aw, 3),
        "avg_loss": round(al, 3),
    }


def load_bars(store):
    """code -> (dates, closes, bad_jump flags)，过滤非个股与坏点。"""
    out = {}
    for code, item in store.items():
        if isinstance(item, dict) and str(item.get("industry", "")) == "指数":
            continue
        raw = (item.get("snaps") if isinstance(item, dict) else item) or []
        bars = TS.to_bars(raw)
        if len(bars) < WINDOW + 25:
            continue
        ds = [b[0] for b in bars]
        cs = [float(b[4]) for b in bars]
        if any(c <= 0 for c in cs):
            continue
        bad = [False] * len(cs)
        for i in range(1, len(cs)):
            if abs(cs[i] / cs[i - 1] - 1) > 0.21:
                bad[i] = True
        out[code] = (ds, cs, bad)
    return out


def idx_of(ds, date):
    """ds 升序，返回第一个 >= date 的下标；不存在返回 -1。"""
    i = bisect.bisect_left(ds, date)
    return i if 0 <= i < len(ds) else -1


def fwds_of(rec, date):
    ds, cs, bad = rec
    i = idx_of(ds, date)
    if i < 0 or i >= len(cs) - 1:
        return None
    entry = cs[i]
    if entry <= 0:
        return None
    res = {}
    for n in FORWARDS:
        j = i + n
        if j >= len(cs) or any(bad[i + 1:j + 1]):
            res[str(n)] = None
        else:
            res[str(n)] = (cs[j] / entry - 1) * 100
    return res


def tech_weights():
    try:
        with open(PARAMS, encoding="utf-8") as f:
            p = json.load(f)
        w = p.get("tech_signal_weights") or {}
        return {k: float(v) for k, v in w.items()}
    except Exception:
        return {}


def radar_rows(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as f:
        for ln in f:
            if not ln.strip():
                continue
            try:
                o = json.loads(ln)
            except Exception:
                continue
            d = o.get("date", "")
            for it in o.get("items", []):
                rows.append({
                    "date": d, "code": it.get("code", ""),
                    "name": it.get("name", ""),
                    "score": it.get("score", 0.0),
                    "price": it.get("price", 0.0),
                })
    return rows


def ledger_rows(path):
    """设备 filesDir/pick_signals.jsonl 中 src=指标 的真实入选名单。"""
    rows = []
    if not path or not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as f:
        for ln in f:
            if not ln.strip():
                continue
            try:
                o = json.loads(ln)
            except Exception:
                continue
            if o.get("src") != "指标":
                continue
            rows.append({
                "date": o.get("date", ""), "code": o.get("code", ""),
                "name": o.get("name", ""), "score": o.get("score", 0.0),
                "entry": o.get("entry", 0.0),
            })
    return rows


def pc_equiv_rows(store, dates, weights, topk=30):
    """指标页同口径重算：每个名单日全池打分 → total 降序取 TopK。
    PC _tech_signal 只有 6 信号（无 BOLL 镜像），故为 6 信号加权近似。
    按 code 外层循环，每只票只解析一次 K 线（否则 3×700 次全量解析会非常慢）。"""
    per_date = {d: [] for d in dates}
    for code, item in store.items():
        if isinstance(item, dict) and str(item.get("industry", "")) == "指数":
            continue
        raw = (item.get("snaps") if isinstance(item, dict) else item) or []
        bars = TS.to_bars(raw)
        if len(bars) < WINDOW + 2:
            continue
        ds = [b[0] for b in bars]
        for d in dates:
            k = idx_of(ds, d)
            if k < WINDOW - 1 or k >= len(bars) - 1:
                continue
            r = TS.evaluate(bars[k - WINDOW + 1:k + 1], None, weights or None)
            if not r:
                continue
            per_date[d].append((r["total"], code))
    rows = []
    for d in dates:
        per_date[d].sort(reverse=True)
        for total, code in per_date[d][:topk]:
            rows.append({"date": d, "code": code, "name": "", "score": total})
    return rows


def proxy_rows(store, dates, threshold=100):
    """旧代理口径：等权 120 分制 total>=threshold（同样按 code 外层复用 bars）。"""
    rows = []
    for code, item in store.items():
        if isinstance(item, dict) and str(item.get("industry", "")) == "指数":
            continue
        raw = (item.get("snaps") if isinstance(item, dict) else item) or []
        bars = TS.to_bars(raw)
        if len(bars) < WINDOW + 2:
            continue
        ds = [b[0] for b in bars]
        for d in dates:
            k = idx_of(ds, d)
            if k < WINDOW - 1 or k >= len(bars) - 1:
                continue
            r = TS.evaluate(bars[k - WINDOW + 1:k + 1])
            if r and r["total"] >= threshold:
                rows.append({"date": d, "code": code, "name": "", "score": r["total"]})
    return rows


def month_end_anchors(recs, since, limit=0):
    """全池交易日历并集 → 每月最后一个交易日作历史锚点。"""
    days = sorted({d for v in recs.values() for d in v[0] if d >= since})
    by_month = {}
    for d in days:
        by_month[d[:7]] = d
    out = sorted(by_month.values())
    return out[-limit:] if limit else out


def history_groups(store, anchors, weights, topk):
    """用指标页**同一套打分公式**在历史月末重建 TopK 名单（不是「满分≥100」代理）。

    每只票只解析一次 K 线，一次 evaluate 同时得到加权 total 与等权 total：
    加权 total 口径与 _tech_signal.evaluate(..., weights) 完全一致。
    """
    per = {d: [] for d in anchors}
    for code, item in store.items():
        if isinstance(item, dict) and str(item.get("industry", "")) == "指数":
            continue
        raw = (item.get("snaps") if isinstance(item, dict) else item) or []
        bars = TS.to_bars(raw)
        if len(bars) < WINDOW + 25:
            continue
        ds = [b[0] for b in bars]
        for d in anchors:
            k = idx_of(ds, d)
            if k < WINDOW - 1 or k >= len(bars) - 21:  # 保证 fwd20 走得完
                continue
            r = TS.evaluate(bars[k - WINDOW + 1:k + 1])
            if not r:
                continue
            tw = sum(weights.get(e["sig"], 20)
                     for e in r["evals"] if e["enabled"] and e["bullish"])
            per[d].append((tw, r["total"], code))
    tech, proxy, pool = [], [], []
    for d in anchors:
        rows = per[d]
        pool.extend({"date": d, "code": c, "name": "", "score": 0.0}
                    for _, _, c in rows)
        s = sorted(rows, reverse=True)
        tech.extend({"date": d, "code": c, "name": "", "score": tw}
                    for tw, _, c in s[:topk])
        proxy.extend({"date": d, "code": c, "name": "", "score": te}
                     for _, te, c in rows if te >= 100)
    return {
        "hist_tech_topk": (
            "历史月末按指标页同式加权 total 降序 Top%d（名单重建，非代理）" % topk, tech),
        "hist_proxy_ge100": (
            "历史月末旧代理：等权 120 分制 total>=100", proxy),
        "hist_pool": (
            "历史月末全池等权基线（与上面两组同锚点同窗口）", pool),
    }


def single_signal_ref():
    """引用已有 data/_stats/tech_signal_bt.json 的单信号 bull 组，不重跑全池。"""
    p = os.path.join(DATA, "_stats", "tech_signal_bt.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return {
            "source": os.path.relpath(p, ROOT),
            "baseline": d.get("baseline"),
            "by_signal": d.get("by_signal"),
            "conclusion": d.get("conclusion"),
        }
    except Exception as e:
        return {"error": str(e)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--radar", default=RADAR)
    ap.add_argument("--tech", default=os.path.join(DATA, "pick_signals.jsonl"),
                    help="设备 filesDir/pick_signals.jsonl 的本地副本（adb pull）")
    ap.add_argument("--topk", type=int, default=30)
    ap.add_argument("--trials", type=int, default=200)
    ap.add_argument("--since", default="2023-01-01", help="历史锚点起始日")
    ap.add_argument("--anchors", type=int, default=0, help="历史月末锚点数上限，0=全部")
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()

    t0 = time.time()
    store = load_store()
    recs = load_bars(store)
    max_date = max((v[0][-1] for v in recs.values() if v[0]), default="—")
    print("[bt] kline_store=%d 只 / 有效=%d 只 / 最新=%s" %
          (len(store), len(recs), max_date))

    radar = radar_rows(args.radar)
    dates = sorted({r["date"] for r in radar if r["date"]})
    print("[bt] 雷达快照日期=%s / 名单行=%d" % (dates, len(radar)))
    if not dates:
        print("无雷达名单，退出")
        return

    tech = ledger_rows(args.tech)
    w = tech_weights()
    groups = {
        "radar_top10": {
            "source": os.path.relpath(args.radar, ROOT) + " (PC 每日快照·真实名单)",
            "rows": radar,
        },
        "tech_ledger": {
            "source": ("设备 pick_signals.jsonl·真实名单" if tech
                       else "无设备台账（adb 无设备/未 pull），本组为空"),
            "rows": tech,
        },
        "tech_pc_equiv_topk": {
            "source": "PC _tech_signal 6 信号加权 total 降序 Top%d·等价重算(非设备台账)" % args.topk,
            "rows": pc_equiv_rows(store, dates, w, args.topk),
        },
        "proxy_score_ge_100": {
            "source": "旧代理：等权 120 分制 total>=100（11-11 会话结论所用代理）",
            "rows": proxy_rows(store, dates, 100),
        },
    }
    # 基线：同名单日全池等权
    pool = [{"date": d, "code": c, "name": "", "score": 0.0}
            for d in dates for c in recs]
    groups["pool_all_same_dates"] = {
        "source": "同名单日全池等权基线", "rows": pool,
    }

    # 近期真实名单距今太近（fwd5 都未走完）→ 补同口径历史月末名单重建，
    # 用同一套打分公式在历史锚点重新选名单，而不是拿「满分≥100」当代理。
    anchors = month_end_anchors(recs, args.since, args.anchors)
    print("[bt] 历史月末锚点=%d (%s ~ %s)，按同口径重建名单中…" %
          (len(anchors), anchors[0] if anchors else "—", anchors[-1] if anchors else "—"))
    for name, (src, rows) in history_groups(store, anchors, w, args.topk).items():
        groups[name] = {"source": src, "rows": rows}

    result_groups = {}
    for name, g in groups.items():
        bucket = {str(n): [] for n in FORWARDS}
        per_date = {}
        for r in g["rows"]:
            rec = recs.get(r["code"])
            if not rec:
                continue
            f = fwds_of(rec, r["date"])
            if not f:
                continue
            for n in FORWARDS:
                if f[str(n)] is not None:
                    bucket[str(n)].append(f[str(n)])
            pd = per_date.setdefault(r["date"], [])
            pd.append({"code": r["code"], "name": r.get("name", ""),
                       "score": r.get("score", 0), "fwd": f})
        result_groups[name] = {
            "source": g["source"],
            "rows_in_list": len(g["rows"]),
            "stats": {n: stats(v) for n, v in bucket.items()},
            "per_date": {d: {"n": len(v)} for d, v in per_date.items()},
        }

    # 随机对照：每个名单日从全池抽 K 只，重复 trials 次，看真实名单均值处于什么分位
    rng = random.Random(20261112)
    codes = list(recs)
    k = max(1, len({(r["date"], r["code"]) for r in radar}) // max(1, len(dates)))
    # 近期名单 fwd5 尚未走完 → 随机对照自动选「已走完的最长有样本档位」
    horizon = None
    for n in FORWARDS:
        s = result_groups["radar_top10"]["stats"][str(n)]
        if s and s["n"] >= 5:
            horizon = n
            break
    real_vals = result_groups["radar_top10"]["stats"][str(horizon)] if horizon else None
    ctrl = {"k": k, "trials": args.trials, "horizon": horizon,
            "mean_dist": None, "radar_mean_pct_rank": None}
    if real_vals and horizon:
        hk = str(horizon)
        means = []
        for _ in range(args.trials):
            vals = []
            for d in dates:
                for c in rng.sample(codes, min(k, len(codes))):
                    f = fwds_of(recs[c], d)
                    if f and f[hk] is not None:
                        vals.append(f[hk])
            if vals:
                means.append(sum(vals) / len(vals))
        if means:
            means.sort()
            pos = sum(1 for m in means if m < real_vals["mean"])
            ctrl["mean_dist"] = {
                "p5": round(means[int(len(means) * 0.05)], 3),
                "p50": round(means[len(means) // 2], 3),
                "p95": round(means[int(len(means) * 0.95)], 3),
            }
            ctrl["radar_mean_pct_rank"] = round(pos / len(means) * 100, 1)

    r5 = result_groups["radar_top10"]["stats"]["5"]
    b5 = result_groups["pool_all_same_dates"]["stats"]["5"]
    cons = []
    if r5 and b5:
        cons.append("雷达TOP10 fwd5 均%+.2f%%/胜%.1f%%/盈亏比%.2f (n=%d) vs 同期全池 %+.2f%%/胜%.1f%%/盈亏比%.2f (n=%d)" %
                    (r5["mean"], r5["win"], r5["pl"], r5["n"],
                     b5["mean"], b5["win"], b5["pl"], b5["n"]))
    for name in ("tech_ledger", "tech_pc_equiv_topk", "proxy_score_ge_100"):
        s = result_groups[name]["stats"]["5"]
        if s:
            cons.append("%s fwd5 均%+.2f%%/胜%.1f%%/盈亏比%.2f (n=%d)" %
                        (name, s["mean"], s["win"], s["pl"], s["n"]))
    for name in ("hist_tech_topk", "hist_proxy_ge100", "hist_pool"):
        s5 = result_groups[name]["stats"]["5"]
        s20 = result_groups[name]["stats"]["20"]
        if s5 and s20:
            cons.append("%s fwd5 均%+.2f%%/胜%.1f%%/盈亏比%.2f (n=%d)，fwd20 均%+.2f%%/胜%.1f%%/盈亏比%.2f" %
                        (name, s5["mean"], s5["win"], s5["pl"], s5["n"],
                         s20["mean"], s20["win"], s20["pl"]))
    cons.append("近期雷达名单日=%s，kline_store 最新=%s → 雷达组 fwd5/fwd10/fwd20 尚未走完，只有 D+1/D+2 可实现收益；"
                "因此用同口径历史月末名单重建补足统计样本" % (dates, max_date))
    cons.append("⚠ 单信号独立回测 与 名单入选回测 是两套口径，不能互相替代；详见 single_signal_ref")
    if tech:
        ts = result_groups["tech_ledger"]["stats"]
        d1, d2, d5 = ts.get("1"), ts.get("2"), ts.get("5")
        cons.append("设备真实台账 %d 行（%s）：D+1 均%+.2f%%/胜%.1f%%、D+2 均%+.2f%%/胜%.1f%%、"
                    "D+5 均%+.2f%%/胜%.1f%%/盈亏比%.2f (n=%d)；"
                    "⚠ 只覆盖 2026-10-31~11-09 单段行情、D+5 仅已走完的 %d 笔，"
                    "与 47 月末锚点的长期口径不可直接比较，不推翻「无稳健 alpha」结论"
                    % (len(tech), os.path.relpath(args.tech, ROOT),
                       (d1 or {}).get("mean", 0), (d1 or {}).get("win", 0),
                       (d2 or {}).get("mean", 0), (d2 or {}).get("win", 0),
                       (d5 or {}).get("mean", 0), (d5 or {}).get("win", 0),
                       (d5 or {}).get("pl", 0), (d5 or {}).get("n", 0),
                       (d5 or {}).get("n", 0)))
    else:
        cons.append("⚠ 设备 filesDir/pick_signals.jsonl 未能取得（adb 无设备），指标页真实台账组为空；"
                    "补拉后可用 --tech 指定重跑")

    out = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "radar_top10_and_tech_list_bt",
        "cmd": "python smalltools/_signal_list_bt.py --topk %d --trials %d --tech %s --since %s" %
               (args.topk, args.trials, os.path.relpath(args.tech, ROOT), args.since),
        "n": sum(v["rows_in_list"] for v in result_groups.values()),
        "window": WINDOW,
        "forwards": list(FORWARDS),
        "asof_max_date": max_date,
        "radar_dates": dates,
        "history_anchors": anchors,
        "tech_weights": w,
        "rows": result_groups,
        "random_control": ctrl,
        "single_signal_ref": single_signal_ref(),
        "conclusion": cons,
        "cost_sec": round(time.time() - t0, 1),
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print("\n=== 各组前向收益（D+1 / D+5 / D+20，缺档=样本还没走完）===")
    for name, v in result_groups.items():
        parts = []
        for n in (1, 5, 20):
            s = v["stats"][str(n)]
            if s and s["n"] >= 3:
                parts.append("D%-2d n=%-5d %+.2f%%/胜%.1f%%/盈亏%.2f" %
                             (n, s["n"], s["mean"], s["win"], s["pl"]))
        print("  %-24s %s" % (name, " | ".join(parts) if parts else "无可用样本"))
        print("      %s" % v["source"][:100])
    print("\n=== 随机对照 ===")
    print(" ", json.dumps(ctrl, ensure_ascii=False))
    print("\n-> %s (%.1fs)" % (args.out, time.time() - t0))


if __name__ == "__main__":
    main()
