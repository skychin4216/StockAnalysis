# -*- coding: utf-8 -*-
"""最近 3 个月选股回测 + 拟合（2026-11-07）。

一处编排三件事，避免统计数字只留在对话或日志：
1. 生产 usecase 口径三个月回测：调用 `_usecase_bt_accuracy.py --json-out`；
2. 台账口径合格率/盈亏比：调用 `_param_stats.py --start/--end --json`；
3. 三个月候选门槛拟合：从 `_pick_ledger.jsonl` / `orders.jsonl` 读真实入选价，
   按「止损档 × 每轮 TopK × 来源」网格算 D+5 合格率与盈亏比。

拟合结果默认只落 `data/_stats/recent3_fit_*.json` 与 `data/_recent3_gate.json`，
不写生产 `backtest_params.json`：三个月窗口样本薄，必须先样本外复验。
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from statistics import mean, median

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live", "_pick_ledger.jsonl")
ORDERS = os.path.join(ROOT, "data", "apk_picks", "orders.jsonl")
STATS_DIR = os.path.join(ROOT, "data", "_stats")
GATE_OUT = os.path.join(ROOT, "data", "_recent3_gate.json")
FIT_SAVE = os.path.join(ROOT, "AutoQuant", "_fit_recent3.json")
WIN_T = 1.0
QUA_T = 0.1
HORIZON = 5
SL_GRID = [0.0, -3.0, -5.0, -8.0, -12.0]
TOPK_GRID = [1, 2, 3, 5, 999]
SRC_GRID = ["all", "round", "dag", "apk"]


def _read_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def _write_json(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def _run(cmd, cwd=ROOT):
    print("\n$ " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=cwd, text=True, encoding="utf-8",
                       errors="replace", capture_output=True)
    tail = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()[-12:]
    for line in tail:
        print("  | " + line[:180])
    if r.returncode != 0:
        print("  ! rc=%s（保留已落盘结果，继续后续步骤）" % r.returncode)
    return r.returncode == 0, tail


def _cmd(argv):
    return [sys.executable] + argv


def run_usecase_bt(start, end, step, work_dir):
    out = os.path.join(work_dir, "usecase_recent3.json")
    cmd = _cmd([os.path.join(HERE, "_usecase_bt_accuracy.py"),
                "--start", start, "--end", end, "--step", str(step),
                "--no-save", "--json-out", out])
    ok, _ = _run(cmd)
    if not ok or not os.path.exists(out):
        return {"ok": False, "path": out}
    data = json.load(open(out, encoding="utf-8"))
    return {"ok": True, "path": out, "window": data.get("window"),
            "engine_fp": data.get("engine_fp"), "anchors": data.get("anchors"),
            "types": data.get("types") or {}}


def run_param_stats(start, end, work_dir):
    out = os.path.join(work_dir, "param_stats_recent3.json")
    cmd = _cmd([os.path.join(HERE, "_param_stats.py"),
                "--start", start, "--end", end, "--json", "--out", out])
    ok, _ = _run(cmd)
    if not ok or not os.path.exists(out):
        return {"ok": False, "path": out}
    data = json.load(open(out, encoding="utf-8"))
    return {"ok": True, "path": out, "orders": data.get("orders"),
            "usable": data.get("usable"), "pc_ledger": data.get("pc_ledger"),
            "by_score": data.get("by_score"), "by_period": data.get("by_period"),
            "by_factor": data.get("by_factor")}


def _self_fit_cmd(iters, workers):
    return _cmd(["-X", "utf8", os.path.join(ROOT, "AutoQuant", "_self_fit_pipeline.py"),
                 "--recent-bars", "60", "--period", "short",
                 "--iters", str(iters), "--seed", "42",
                 "--workers", str(workers), "--save", FIT_SAVE])


def run_self_fit(iters, workers):
    ok, _ = _run(_self_fit_cmd(iters, workers))
    used_iters, used_workers = iters, workers
    # Windows / 240MB K线缓存下 ProcessPoolExecutor 偶发 BrokenProcessPool；
    # 自动降级为单进程小迭代，保证拟合结果可落盘而不拖死整个统计脚本。
    if not ok and workers > 1:
        used_iters, used_workers = min(12, iters), 0
        if os.path.exists(FIT_SAVE):
            try:
                os.remove(FIT_SAVE)
            except OSError:
                pass
        print("  并行拟合失败 → 单进程重试 iters=%d workers=0" % used_iters)
        ok, _ = _run(_self_fit_cmd(used_iters, used_workers))
    out = {"ok": ok, "path": FIT_SAVE, "best": {},
           "iters": used_iters, "workers": used_workers}
    if os.path.exists(FIT_SAVE):
        try:
            d = json.load(open(FIT_SAVE, encoding="utf-8"))
            for period, phases in (d or {}).items():
                if not isinstance(phases, dict):
                    continue
                for phase, bp in phases.items():
                    if not isinstance(bp, dict) or not bp.get("res"):
                        continue
                    r = bp.get("res") or {}
                    out["best"][str(period) + "/" + str(phase)] = {
                        "n": r.get("n"), "wr": r.get("wr"), "avg": r.get("avg"),
                        "top_n": bp.get("top_n"),
                        "strict": bp.get("strict"), "tf": bp.get("tf"),
                    }
        except (OSError, ValueError) as e:
            out["error"] = str(e)
    return out


def _snaps(store, code):
    c = str(code or "").lower().strip()
    bare = c
    for p in ("sh", "sz", "bj"):
        if bare.startswith(p):
            bare = bare[len(p):]
            break
    for k in (c, "sh" + bare, "sz" + bare, bare):
        e = store.get(k)
        if e and e.get("snaps"):
            return e["snaps"]
    return []


def _future_path(snaps, date, price, sl, horizon=HORIZON):
    if not snaps or not price or price <= 0:
        return None
    dates = [s.get("date") for s in snaps]
    later = [i for i, d in enumerate(dates) if d and d >= date]
    if not later:
        return None
    i = later[0]
    stop = price * (1.0 + sl / 100.0) if sl < 0 else None
    exit_px = None
    for j in range(i + 1, min(i + horizon + 1, len(snaps))):
        s = snaps[j] or {}
        op = float(s.get("open") or 0)
        low = float(s.get("low") or 0)
        close = float(s.get("close") or 0)
        if stop is not None:
            if op > 0 and op <= stop:
                exit_px = op
                break
            if low > 0 and low <= stop:
                exit_px = stop
                break
        if close > 0:
            exit_px = close
    if not exit_px or exit_px <= 0:
        return None
    ret = (exit_px / float(price) - 1.0) * 100.0
    if abs(ret) > 120.0:
        return None
    return ret


def _agg(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return None
    gains = [x for x in xs if x >= WIN_T]
    losses = [x for x in xs if x < QUA_T]
    pl = mean(gains) / abs(mean(losses)) if gains and losses else None
    return {
        "n": len(xs),
        "avg": round(mean(xs), 2),
        "median": round(median(xs), 2),
        "win_pct": round(len(gains) / len(xs) * 100.0, 1),
        "qual_pct": round(sum(1 for x in xs if x >= QUA_T) / len(xs) * 100.0, 1),
        "pl": round(pl, 2) if pl is not None else None,
    }


def _picks(start, end):
    rows = []
    for e in _read_jsonl(LEDGER):
        d = str(e.get("asof") or "")[:10]
        if not (start <= d <= end):
            continue
        for rank, p in enumerate(e.get("picks") or [], 1):
            if not isinstance(p, dict):
                continue
            rows.append({
                "date": d, "code": p.get("secid") or p.get("code") or "",
                "name": p.get("name") or "", "price": p.get("close") or p.get("price") or 0,
                "period": p.get("period") or "", "src": p.get("src") or "round",
                "score": p.get("ratio") if p.get("ratio") is not None else 0,
                "pass": p.get("pass"), "rank": rank,
            })
    for o in _read_jsonl(ORDERS):
        d = str(o.get("trade_date") or "")[:10]
        if not (start <= d <= end):
            continue
        src = str(o.get("source") or "apk")
        rows.append({
            "date": d, "code": o.get("stock_code") or o.get("code") or "",
            "name": o.get("stock_name") or "", "price": o.get("buy_price") or 0,
            "period": o.get("order_type") or "", "src": src if src.startswith("apk") else "apk",
            "score": o.get("score_at_buy") or 0, "pass": None, "rank": 999,
        })
    seen = set()
    out = []
    for r in rows:
        key = (r["date"], str(r["code"])[-6:], round(float(r["price"] or 0), 3))
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def fit_gates(start, end):
    import _kline_store as KS
    store = KS.load_store()
    picks = _picks(start, end)
    by_date = {}
    for p in picks:
        by_date.setdefault(p["date"], []).append(p)
    rows = []
    for sl in SL_GRID:
        for top_k in TOPK_GRID:
            for src in SRC_GRID:
                rets = []
                for d, day in by_date.items():
                    sel = [p for p in day if src == "all" or
                           (src == "apk" and str(p["src"]).startswith("apk")) or
                           (src in ("round", "dag") and str(p["src"]) == src)]
                    sel.sort(key=lambda p: (float(p.get("score") or 0), -int(p.get("rank") or 999)),
                             reverse=True)
                    for p in sel[:top_k]:
                        rets.append(_future_path(_snaps(store, p["code"]), d,
                                                 float(p.get("price") or 0), sl))
                a = _agg(rets)
                if not a:
                    continue
                pl = a["pl"] if a["pl"] is not None else 0.0
                objective = a["qual_pct"] + min(pl, 5.0) * 5.0 + min(a["n"], 60) * 0.05
                rows.append({
                    "sl": sl, "top_k": 999 if top_k == 999 else top_k,
                    "src": src, "n": a["n"], "qual_pct": a["qual_pct"],
                    "pl": a["pl"], "avg": a["avg"], "win_pct": a["win_pct"],
                    "objective": round(objective, 2),
                })
    rows.sort(key=lambda r: (r["objective"], r["n"]), reverse=True)
    best = rows[0] if rows else None
    enough = bool(best and best["n"] >= 30 and len(by_date) >= 3)
    gate = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "window": {"start": start, "end": end},
        "status": "candidate" if enough else "thin_sample",
        "applied_to_production": False,
        "min_n": 30,
        "anchors": len(by_date),
        "best": best,
        "note": "三个月窗口只作为候选门槛；未写生产参数，需下一窗口样本外复验。",
    }
    _write_json(GATE_OUT, gate)
    return {"picks": len(picks), "anchors": len(by_date), "rows": rows,
            "best": best, "enough": enough, "gate_path": GATE_OUT}


def main():
    today = dt.date.today()
    ap = argparse.ArgumentParser(description="最近 3 个月选股回测 + 拟合")
    ap.add_argument("--start", default=(today - dt.timedelta(days=90)).isoformat())
    ap.add_argument("--end", default=today.isoformat())
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--iters", type=int, default=30)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--no-usecase", action="store_true")
    ap.add_argument("--no-param-stats", action="store_true")
    ap.add_argument("--no-self-fit", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    tag = today.isoformat().replace("-", "")
    work_dir = os.path.join(STATS_DIR, "recent3_" + tag)
    os.makedirs(work_dir, exist_ok=True)
    out_path = os.path.abspath(a.out or os.path.join(STATS_DIR, "recent3_fit_%s.json" % tag))
    cmd = ("python smalltools/_recent3_fit.py --start %s --end %s --step %d "
           "--iters %d --workers %d" % (a.start, a.end, a.step, a.iters, a.workers))

    usecase = {"ok": False, "skipped": True} if a.no_usecase else run_usecase_bt(
        a.start, a.end, a.step, work_dir)
    param = {"ok": False, "skipped": True} if a.no_param_stats else run_param_stats(
        a.start, a.end, work_dir)
    self_fit = {"ok": False, "skipped": True} if a.no_self_fit else run_self_fit(
        a.iters, a.workers)
    gates = fit_gates(a.start, a.end)

    base_short = ((usecase.get("types") or {}).get("短线") or {}) if usecase.get("ok") else {}
    baseline = "usecase 短线 n=%s 正确率=%s%% 盈亏比=%s" % (
        base_short.get("n", 0), base_short.get("wr", "—"), base_short.get("pf", "—"))
    best = gates.get("best") or {}
    conclusion = (
        "最近三个月窗口 %s~%s：%s；台账网格最优候选 n=%s 合格率=%s%% 盈亏比=%s（sl=%s top_k=%s src=%s）。"
        "三个月仅 %s 个锚点/台账 %s 轮，样本薄，候选门槛未写生产参数，需样本外复验后再决定是否接入。"
        % (a.start, a.end, baseline, best.get("n", 0), best.get("qual_pct", "—"),
           best.get("pl", "—"), best.get("sl", "—"), best.get("top_k", "—"),
           best.get("src", "—"), usecase.get("anchors", 0), gates.get("anchors", 0))
    )
    doc = {
        "ts": dt.datetime.now().isoformat(timespec="seconds"),
        "name": "最近三个月选股回测与拟合",
        "cmd": cmd,
        "n": gates.get("picks", 0),
        "rows": gates.get("rows", [])[:30],
        "conclusion": conclusion,
        "window": {"start": a.start, "end": a.end, "step": a.step},
        "usecase_bt": usecase,
        "param_stats": param,
        "self_fit": self_fit,
        "gate": {"path": gates.get("gate_path"), "best": gates.get("best"),
                 "enough": gates.get("enough"), "applied_to_production": False},
        "limits": [
            "三个月只有约 3 个月度锚点，usecase 口径 n 可能很小；只能看方向，不能当精确提升。",
            "usecase 正确率/盈亏比与台账合格率/盈亏比口径不同，禁止横向相减。",
            "_self_fit_pipeline 使用 legacy 粘合链的阶段拟合，结果与 usecase 主基线不横比。",
            "拟合评估使用入选后 D+5 前向收益；信号生成仍无未来函数，但参数选择存在样本内偏差。",
        ],
    }
    _write_json(out_path, doc)
    print("\n结论：%s" % conclusion)
    print("已写 %s" % out_path)
    print("候选门槛：%s" % GATE_OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
