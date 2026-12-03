# -*- coding: utf-8 -*-
"""中线「六项严选」参数集 A/B：中线参数 vs 长线参数（2026-11-30）

背景：中线三态链的 `n_strict`（均线粘合六项严选）已在 2026-11-29 按「没用就删」删掉；
用户追问「把长线的六项严选参数套到中线选股，会不会有提升」。

长线参数集 = `backtest_guangmo.PARAMS['长线']`，与中线的关键差别：
  · requireAboveAllMAs  True → **False**（不要求站上所有均线，适配下跌趋势里的高息周期股）
  · requireAboveYearLine False → **True** + requireMA250Rising False → **True**
  · requireVolumeShrink False → **True**（volumeShrinkRatio 0.7）
  · lookbackDays 120 → 250、convergenceDurationDays 15 → 20、maRisingDays 5 → 10
  · minDrawdownPct 15 → 10、moderateVolume 1.2/1.8 → 0/0

口径（无未来函数）：
  · 锚点 = 每月 15 日窗口最后交易日，`--step` 抽样；跑生产同一份 `mid_term_period` DAG；
  · 取样节点 = `n_merge`（六项严选原本就作用在它之后、`n_orders` 之前）；
  · 三组对照都是「同池 → 排序不变 → 取前 k」：
      A 基线     池内原始排序前 k
      B 中线筛   `analyze_snaps(pool, PARAMS['中线'])` 过滤后前 k
      C 长线筛   `analyze_snaps(pool, PARAMS['长线'])` 过滤后前 k
  · 前向收益 = asof 收盘 → 第 n 个交易日收盘，坏点窗口（close<=0 / 单日 |涨跌|>21%）整笔丢弃
    （复用 `_phase_chain_bt.fwd_ret`，与手册 §32/§140 同口径）。

用法：
    python smalltools/term/mid_six_screen_bt.py --run --start 2008-01-01 --end 2026-11-27 --step 4
    python smalltools/term/mid_six_screen_bt.py --report
结果：`data/_mid_six_screen.jsonl`（逐锚点逐票）+ `data/_stats/mid_six_screen_paramset.json`
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT_JSONL = os.path.join(ROOT, "data", "_mid_six_screen.jsonl")
OUT_STATS = os.path.join(ROOT, "data", "_stats", "mid_six_screen_paramset.json")


def _stats(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return {"n": 0}
    win = [v for v in vals if v > 0]
    los = [v for v in vals if v <= 0]
    pf = round(sum(win) / abs(sum(los)), 2) if los and sum(los) != 0 else None
    return {"n": len(vals), "wr": round(len(win) / len(vals) * 100, 1),
            "avg": round(sum(vals) / len(vals), 2), "pf": pf}


def run(args):
    from kline.kline_store import load_store_sanitized
    import usecase_pipeline as up
    from usecase_pipeline import UseCaseRunner
    from bt.usecase_bt_accuracy import month_anchors, asof_slice, dir_of
    from bt.full_cycle_backtest import market_state
    from backtest import backtest_guangmo as bg 
    from phase.phase_chain_bt import fwd_ret

    cache, dirty = load_store_sanitized()
    all_dates = sorted({s["date"] for e in cache.values() for s in e.get("snaps", [])})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    anchors = month_anchors(all_dates, args.start, args.end, args.step)
    horizons = [int(x) for x in args.fwd.split(",") if x.strip()]
    print("池 %d 只（消毒 %d）| 锚点 %d | 前向 %s | 取样节点 %s | 前 k=%d"
          % (len(cache), dirty, len(anchors), horizons, args.cand_node, args.k))

    fh = open(OUT_JSONL, "w", encoding="utf-8")
    for i, asof in enumerate(anchors):
        t0 = time.time()
        a_cache = asof_slice(cache, asof)
        idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in
                     ("sh000001", "sz399001", "sz399006", "sh000688")}
        idx_snaps = {k: v for k, v in idx_snaps.items() if v}
        state = market_state(idx_snaps, asof, all_dates, date_to_idx)
        seed = {"n_market_direction": {"direction": dir_of(state), "state": state}}
        try:
            res = UseCaseRunner("mid_term_period", cache=a_cache, asof=asof, period="mid",
                                seed_stage_outputs=seed).run(with_stages=True)
        except Exception as e:  # noqa: BLE001
            print("[%2d/%2d] %s 失败 %s" % (i + 1, len(anchors), asof, str(e)[:60]))
            continue
        stages = res.get("stages") or {}
        pool = stages.get(args.cand_node) or []
        if not isinstance(pool, (list, tuple)):
            pool = []
        rows = []
        for item in pool:
            if not (isinstance(item, (tuple, list)) and len(item) >= 2):
                continue
            code, sc = str(item[0]), float(item[1] or 0)
            if code not in cache:
                continue
            snaps = [dict(s) for s in cache[code].get("snaps", []) if s["date"] <= asof]
            if len(snaps) < 30:
                rows.append({"code": code, "score": sc, "mid": None, "long": None,
                             "fwd": {str(n): None for n in horizons}, "thin": True})
                continue
            snaps[-1]["name"] = cache[code].get("name", "")
            fl = {}
            for tag, key in (("mid", "中线"), ("long", "长线")):
                try:
                    r = bg.analyze_snaps([dict(s) for s in snaps], bg.PARAMS[key],
                                         dir_of(state))
                    fl[tag] = bool(r and r.get("passed"))
                except Exception:  # noqa: BLE001
                    fl[tag] = None
            rows.append({"code": code, "score": sc, "mid": fl["mid"], "long": fl["long"],
                         "fwd": {str(n): fwd_ret(cache, code, asof, n) for n in horizons}})
        fh.write(json.dumps({"anchor": asof, "state": state, "n_pool": len(rows),
                             "rows": rows}, ensure_ascii=False) + "\n")
        fh.flush()
        pm = sum(1 for r in rows if r.get("mid"))
        pl = sum(1 for r in rows if r.get("long"))
        print("[%2d/%2d] %s %-12s 池=%-3d 中线筛过=%-3d 长线筛过=%-3d %.1fs"
              % (i + 1, len(anchors), asof, state, len(rows), pm, pl, time.time() - t0),
              flush=True)
    fh.close()
    print("明细：%s" % OUT_JSONL)


def report(args):
    if not os.path.exists(OUT_JSONL):
        raise SystemExit("无明细，先 --run")
    horizons = [int(x) for x in args.fwd.split(",") if x.strip()]
    recs = [json.loads(l) for l in open(OUT_JSONL, encoding="utf-8") if l.strip()]
    groups = {"A_基线": lambda r: True,
              "B_中线筛": lambda r: r.get("mid") is True,
              "C_长线筛": lambda r: r.get("long") is True}
    out = {"ts": time.time(), "anchors": len(recs), "k": args.k,
           "cand_node": args.cand_node, "horizons": horizons,
           "pass_rate": {}, "pool": {}, "all_pool": {}, "by_state": {}}
    tot = len([r for x in recs for r in x["rows"]])
    out["pool"] = {"anchors": len(recs), "candidates": tot,
                   "passed_mid": sum(1 for x in recs for r in x["rows"] if r.get("mid")),
                   "passed_long": sum(1 for x in recs for r in x["rows"] if r.get("long")),
                   "anchors_with_pool": sum(1 for x in recs if x["rows"])}
    for name, keep in groups.items():
        per_h = {}
        for n in horizons:
            # 同池排序（DAG 输出已按分数降序）→ 过滤 → 取前 k
            vals = []
            for x in recs:
                sel = [r for r in x["rows"] if keep(r)][:args.k]
                vals.extend([r["fwd"].get(str(n)) for r in sel])
            per_h["f%d" % n] = _stats(vals)
        out["pass_rate"][name] = per_h
        # 全池（不截断）口径：滤掉噪声地看筛选本身的 alpha
        per_h_all = {}
        for n in horizons:
            vals = [r["fwd"].get(str(n)) for x in recs for r in x["rows"] if keep(r)]
            per_h_all["f%d" % n] = _stats(vals)
        out["all_pool"][name] = per_h_all
    # 分市场状态（top-k 口径）
    states = sorted({x["state"] for x in recs})
    for name, keep in groups.items():
        out["by_state"][name] = {}
        for st in states:
            d = {}
            for n in horizons:
                vals = []
                for x in recs:
                    if x["state"] != st:
                        continue
                    sel = [r for r in x["rows"] if keep(r)][:args.k]
                    vals.extend([r["fwd"].get(str(n)) for r in sel])
                d["f%d" % n] = _stats(vals)
            out["by_state"][name][st] = d

    print("\n池：%d 锚点 / %d 只候选（有票锚点 %d）| 中线参数过 %d | 长线参数过 %d"
          % (out["pool"]["anchors"], out["pool"]["candidates"],
             out["pool"]["anchors_with_pool"], out["pool"]["passed_mid"],
             out["pool"]["passed_long"]))
    for scope in ("pass_rate", "all_pool"):
        print("\n== %s ==" % ("top%d 口径" % args.k if scope == "pass_rate" else "全池口径"))
        print("%-10s %s" % ("组", "  ".join("f%-3d n/wr/avg/pf" % n for n in horizons)))
        for name in groups:
            cells = []
            for n in horizons:
                s = out[scope][name]["f%d" % n]
                cells.append("%3d %5s %6s %5s" % (s["n"], s.get("wr", "-"),
                                                  s.get("avg", "-"), s.get("pf", "-")))
            print("%-10s %s" % (name, "  ".join(cells)))
    print("\n分市场状态（top%d）：" % args.k)
    for st in states:
        print(" %s" % st)
        for name in groups:
            cells = []
            for n in horizons:
                s = out["by_state"][name][st]["f%d" % n]
                cells.append("%3d %5s %6s" % (s["n"], s.get("wr", "-"), s.get("avg", "-")))
            print("   %-10s %s" % (name, "  ".join(cells)))
    os.makedirs(os.path.dirname(OUT_STATS), exist_ok=True)
    with open(OUT_STATS, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("\n已写：%s" % OUT_STATS)


def main():
    ap = argparse.ArgumentParser(description="中线六项严选：中线参数 vs 长线参数 A/B")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--start", default="2008-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=4)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--fwd", default="5,20,60")
    ap.add_argument("--cand-node", default="n_merge")
    args = ap.parse_args()
    if args.end is None:
        from kline.kline_store import load_store
        st = load_store()
        args.end = max(s["date"] for e in st.values() for s in e.get("snaps", []))
    if args.run:
        run(args)
    if args.report:
        report(args)


if __name__ == "__main__":
    main()
