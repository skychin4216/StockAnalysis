# -*- coding: utf-8 -*-
"""每日自动化流水线：选股 → 分析选中票 → 做T计划 → 生成总结（2026-10-27）

把 exe 里要手点的几步串成一条命令（等价「模拟人操作」的脚本版）：

    ① 选股     : 调 `_quad_refresh.py`（= 工作台「⟳ 四周期刷新」，同一份 XML usecase）
                 产物 JSON：data/quad_refresh/<asof>.json
    ② 读结果   : 优先读该 JSON（结构化 code/name/score）；缺失时回退
                 data/selection_records/engine_live/_pick_ledger.jsonl 最近一条有候选的记录
    ③ 逐票分析 : 实时价 / pos60 / 距52周高 / MA20 / 主力阶段 / 控盘类型
    ④ 做T计划  : `_t_range.build_plan` 的 T-1 区间 + 振幅门槛 + 低吸/高抛提示
    ⑤ 总结     : Markdown 表格落 data/reports/，可选 `--push` / `--auto-buy`

用法：
    python smalltools/_daily_auto_pipeline.py                # 全跑（选股 + 分析 + 总结）
    python smalltools/_daily_auto_pipeline.py --no-select    # 不选股，直接用已有产物
    python smalltools/_daily_auto_pipeline.py --periods short,mid --top 3
    python smalltools/_daily_auto_pipeline.py --asof 2026-10-26 --no-select
    python smalltools/_daily_auto_pipeline.py --push --auto-buy
    python smalltools/_daily_auto_pipeline.py --install-task # 每个交易日 15:35 跑一次
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live", "_pick_ledger.jsonl")
QUAD_OUT = os.path.join(ROOT, "data", "quad_refresh")
REPORT_DIR = os.path.join(ROOT, "data", "reports")
TASK_NAME = "StockAnalysis_DailyAuto"

PERIOD_CN = {"short": "短线", "mid": "中线", "long": "长线", "fund": "基金"}


# ── ① 选股 ────────────────────────────────────────────────────────────
def run_select(periods, asof=None, timeout=2400):
    """调 _quad_refresh 跑选股（与 exe「⟳ 四周期刷新」同一条链路）。"""
    types = [PERIOD_CN[p] for p in periods if p in PERIOD_CN]
    if not types:
        return False, "无有效周期（可选 short/mid/long/fund）"
    script = os.path.join(HERE, "_quad_refresh.py")
    if not os.path.exists(script):
        return False, "_quad_refresh.py 不存在"
    cmd = [sys.executable, script, "--types", ",".join(types)]
    if asof:
        cmd += ["--asof", asof]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        tail = [x for x in (r.stdout or "").strip().splitlines() if x.strip()][-2:]
        msg = "rc=%s %.0fs ｜ %s" % (r.returncode, time.time() - t0, " ｜ ".join(tail))
        if r.returncode != 0 and (r.stderr or "").strip():
            msg += " ｜ ERR: " + (r.stderr or "").strip().splitlines()[-1][:160]
        print("[选股] %s 完成 %s" % (",".join(types), msg))
        return r.returncode == 0, msg
    except subprocess.TimeoutExpired:
        return False, "超时 %ds" % timeout
    except Exception as e:  # noqa: BLE001
        return False, "%s: %s" % (type(e).__name__, e)


# ── ② 读结果 ──────────────────────────────────────────────────────────
def quad_picks(periods, top=5, asof=None):
    """读 data/quad_refresh/<asof>.json；按文件内 asof 取最新一份。"""
    if not os.path.isdir(QUAD_OUT):
        return [], {"found": False}
    files = sorted(f for f in os.listdir(QUAD_OUT) if f.endswith(".json"))
    if not files:
        return [], {"found": False}
    if asof and (asof + ".json") in files:
        files = [asof + ".json"]
    data = {}
    for fn in reversed(files):
        try:
            with open(os.path.join(QUAD_OUT, fn), encoding="utf-8") as f:
                data = json.load(f)
            break
        except Exception:  # noqa: BLE001
            continue
    if not data:
        return [], {"found": False}
    want = [PERIOD_CN[p] for p in periods if p in PERIOD_CN]
    picks, seen = [], set()
    for t in want:
        for p in (data.get("types") or {}).get(t) or []:
            code = p.get("code") or ""
            if not code or code in seen:
                continue
            seen.add(code)
            picks.append({"code": code, "name": p.get("name") or "", "period": t,
                          "ratio": p.get("score") or 0.0, "price0": p.get("price")})
    today = datetime.now().strftime("%Y-%m-%d")
    return picks[:top], {"found": True, "source": "quad_refresh", "asof": data.get("asof"),
                         "state": data.get("state"),
                         "stale": data.get("asof") != today,
                         "n_types": {t: len((data.get("types") or {}).get(t) or [])
                                     for t in want}}


def ledger_picks(periods, top=5):
    """账本兜底：取「最近一条有候选」的记录（末条可能 0 票）。"""
    if not os.path.exists(LEDGER):
        return [], {}
    rows = []
    with open(LEDGER, encoding="utf-8-sig") as f:      # 账本首行带 BOM
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    if not rows:
        return [], {}
    want = {PERIOD_CN[p] for p in periods if p in PERIOD_CN}
    for last in reversed(rows):
        picks, seen = [], set()
        for p in last.get("picks") or []:
            per = p.get("period") or ""
            if want and per not in want:
                continue
            code = p.get("secid") or p.get("symbol") or ""
            if not code or code in seen:
                continue
            seen.add(code)
            picks.append({"code": code, "name": p.get("name") or "", "period": per,
                          "ratio": p.get("ratio") or 0.0, "price0": p.get("close")})
        if picks:
            picks.sort(key=lambda x: x["ratio"], reverse=True)
            return picks[:top], {"source": "pick_ledger", "asof": last.get("asof"),
                                 "state": last.get("state"),
                                 "stale": last.get("asof") != datetime.now().strftime("%Y-%m-%d")}
    return [], {"source": "pick_ledger", "asof": rows[-1].get("asof"),
                "state": rows[-1].get("state")}


def collect_picks(periods, top=5, asof=None):
    """优先用 quad_refresh 产物（即使 0 命中也是真实结论）；无产物才回退账本。"""
    picks, meta = quad_picks(periods, top, asof)
    if meta.get("found"):
        return picks, meta
    return ledger_picks(periods, top)


# ── ③④ 逐票分析 ───────────────────────────────────────────────────────
def _store():
    try:
        from _kline_store import load_store
        return load_store()
    except Exception:  # noqa: BLE001
        return {}


_SNAP = {}


def _snap():
    """市值/换手快照（classify 判「机构票/游资」必需 mv_total_yi）。"""
    if not _SNAP:
        p = os.path.join(ROOT, "data", "_market_snapshot.json")
        try:
            with open(p, encoding="utf-8") as f:
                _SNAP.update(json.load(f) or {})
        except Exception:  # noqa: BLE001
            pass
    return _SNAP


def _norm_code(code):
    c = (code or "").strip().lower()
    if c.startswith(("sh", "sz", "bj")) and len(c) >= 8:
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "69" else "sz" if c[0] in "03"
                else "bj" if c[0] in "48" else "sh") + c
    return c


def _pos_dist(snaps):
    if len(snaps) < 61:
        return None, None
    seg = snaps[-60:]
    lo = min(s["low"] for s in seg)
    hi = max(s["high"] for s in seg)
    pos = (seg[-1]["close"] - lo) / (hi - lo) if hi > lo else None
    seg52 = snaps[-250:] if len(snaps) >= 250 else snaps
    hi52 = max(s["high"] for s in seg52)
    dist = seg[-1]["close"] / hi52 - 1.0 if hi52 > 0 else None
    return pos, dist


def analyze_one(pick, st, quotes):
    code = _norm_code(pick["code"])
    snaps = (st.get(code) or {}).get("snaps") or []
    q = quotes.get(code) or {}
    price = float(q.get("price") or (snaps[-1]["close"] if snaps else 0) or 0)
    chg = float(q.get("chg_pct") or 0)
    pos, dist = _pos_dist(snaps)
    out = {"code": code, "name": pick["name"], "period": pick["period"],
           "ratio": pick["ratio"] or 0.0, "price": round(price, 2), "chg_pct": round(chg, 2),
           "pos60": None if pos is None else round(pos, 3),
           "dist52w": None if dist is None else round(dist, 3),
           "ma20": None, "main_force": "", "control": "", "t_plan": {}, "t_hint": ""}
    if len(snaps) >= 20:
        out["ma20"] = round(sum(s["close"] for s in snaps[-20:]) / 20, 2)
    try:
        from _main_force import detect
        mf = detect(snaps[-120:]) if snaps else None
        if mf:
            stage = mf.get("stage") or ""
            conf = mf.get("conf") or 0
            out["main_force"] = "%s%.0f%%" % (stage, conf * 100) if stage and stage != "NONE" else ""
    except Exception:  # noqa: BLE001
        pass
    try:
        from _control_identify import classify
        c = classify(code, st, _snap(), {})
        if c:
            out["control"] = c.get("label") or ""
    except Exception:  # noqa: BLE001
        pass
    try:
        from _t_range import build_plan
        plan = build_plan(code) or {}
        if plan and not plan.get("error"):
            out["t_plan"] = {k: plan.get(k) for k in
                             ("pred_low", "pred_high", "amp_pct", "buy_tiers", "sell_tiers")}
            lo, hi = plan.get("pred_low"), plan.get("pred_high")
            reg = plan.get("amp_regime") or {}
            if lo and hi:
                if reg.get("t_ok") is False or plan.get("enough") is False:
                    out["t_hint"] = "振幅不足(A20=%.2f%%)不做T" % (plan.get("amp_pct") or 0)
                elif price <= lo * 1.01:
                    out["t_hint"] = "贴低吸档(%.2f~%.2f)可低吸" % (lo, hi)
                elif price >= hi * 0.99:
                    out["t_hint"] = "贴高抛档(%.2f~%.2f)先减后接" % (lo, hi)
                else:
                    out["t_hint"] = "区间中部(%.2f~%.2f)等两头" % (lo, hi)
    except Exception:  # noqa: BLE001
        pass
    return out


# ── ⑤ 总结 ────────────────────────────────────────────────────────────
def to_markdown(rows, meta, sel_log, asof):
    L = ["# 每日自动分析 %s" % datetime.now().strftime("%Y-%m-%d %H:%M"), ""]
    L.append("来源=%s ｜ asof=%s ｜ 市场状态=%s%s" % (
        meta.get("source") or "—", asof or "—", meta.get("state") or "—",
        " ｜ ⚠️非今日" if meta.get("stale") else ""))
    if sel_log:
        L.append("本次选股：" + "；".join("%s %s" % (p, m) for p, m in sel_log))
    L.append("")
    L.append("| 名称 | 代码 | 周期 | 评分 | 现价 | 今日% | pos60 | 距52周高 | MA20 | 主力阶段 | 控盘 | 做T区间 | 做T提示 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        lo, hi = (r["t_plan"].get("pred_low"), r["t_plan"].get("pred_high"))
        L.append("| %s | %s | %s | %.2f | %.2f | %+.2f%% | %s | %s | %s | %s | %s | %s | %s |" % (
            r["name"] or "—", r["code"], r["period"], r["ratio"], r["price"], r["chg_pct"],
            "—" if r["pos60"] is None else "%.2f" % r["pos60"],
            "—" if r["dist52w"] is None else "%.0f%%" % (r["dist52w"] * 100),
            "—" if r["ma20"] is None else "%.2f" % r["ma20"],
            r["main_force"] or "—", r["control"] or "—",
            ("%.2f~%.2f" % (lo, hi)) if lo and hi else "—",
            r["t_hint"] or "—"))
    L.append("")
    if rows:
        low = [r for r in rows if r["pos60"] is not None and r["pos60"] <= 0.35]
        high = [r for r in rows if r["pos60"] is not None and r["pos60"] >= 0.8]
        L.append("**结论**：")
        if low:
            L.append("- 低位可埋伏（pos60≤0.35）：%s" % "、".join(r["name"] for r in low))
        if high:
            L.append("- 高位别追（pos60≥0.8）：%s" % "、".join(r["name"] for r in high))
        L.append("- 做T纪律：底仓不动，只在贴区间两端才动；短线跌破买点 -3% 止损")
    return "\n".join(L)


def push_report(rows, md_path):
    try:
        import push_channel as PC
        if not rows:
            return False
        title = "📊 每日自动分析 %s" % datetime.now().strftime("%m-%d %H:%M")
        lines = [title]
        for r in rows[:8]:
            lo, hi = (r["t_plan"].get("pred_low"), r["t_plan"].get("pred_high"))
            lines.append("%s %s(%s) %.2f %+.1f%% pos%s 区间%s~%s %s" % (
                r["period"] or "", r["name"], r["code"], r["price"], r["chg_pct"],
                "-" if r["pos60"] is None else "%.2f" % r["pos60"],
                "-" if lo is None else "%.2f" % lo, "-" if hi is None else "%.2f" % hi,
                r["t_hint"] or ""))
        lines.append("详情：" + os.path.basename(md_path))
        return bool(PC.push(title, "\n".join(lines), PC.load_notify_cfg() or {},
                            kind="candidates"))
    except Exception as e:  # noqa: BLE001
        print("[warn] 推送失败: %s" % e)
        return False


def _jobs_path():
    """任务账本真实路径。

    坑：`autoquant.paths.app_path()` 源码模式根 = AutoQuant/，而打包后的 exe 读的是
    **exe 同级** `dist/data/auto_jobs.json`。计划任务用 python 跑本脚本 → 源码模式，
    默认会写进 `AutoQuant/data/`，exe 那边根本看不到。故优先并入 exe 的账本。
    """
    cand = os.path.join(ROOT, "AutoQuant", "dist", "data", "auto_jobs.json")
    return cand if os.path.exists(cand) else None


def make_jobs(rows, only_periods=("短线", "中线")):
    sys.path.insert(0, os.path.join(ROOT, "AutoQuant"))
    try:
        from autoquant import auto_jobs as AJ
    except Exception as e:  # noqa: BLE001
        print("[warn] auto_jobs 不可用: %s" % e)
        return 0
    jp = _jobs_path()
    jobs = AJ.load_jobs()
    if jp:
        try:
            with open(jp, encoding="utf-8") as f:
                jobs = (json.load(f) or {}).get("jobs") or []
        except Exception:  # noqa: BLE001
            pass
    exist = {j.get("symbol") for j in jobs}
    n = 0
    for r in rows:
        if r["period"] not in only_periods or r["code"] in exist or not r["price"]:
            continue
        if r["pos60"] is not None and r["pos60"] > 0.6:
            continue                       # 高位不建仓
        j = AJ.new_job("single_buy", name="每日自动-%s" % r["name"], symbol=r["code"])
        j["params"].update({"trigger": "price_le", "target": round(r["price"] * 1.005, 2),
                            "max_amount": 8000.0, "max_qty": 500,
                            "allow_add": False, "valid_days": 3, "max_per_day": 1})
        j["enabled"] = True          # new_job 默认 False，不开启永远不会触发
        jobs.append(j)
        n += 1
    if n:
        if jp:
            try:
                os.makedirs(os.path.dirname(jp), exist_ok=True)
                with open(jp, "w", encoding="utf-8") as f:
                    json.dump({"updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                               "jobs": jobs}, f, ensure_ascii=False, indent=1)
                print("[自动交易] 任务写入 exe 账本: %s" % jp)
            except OSError as e:
                print("[warn] 写 exe 账本失败（改回默认）: %s" % e)
                AJ.save_jobs(jobs)
        else:
            AJ.save_jobs(jobs)
    return n


def install_task():
    cmd = ('"%s" "%s" --push' % (sys.executable, os.path.abspath(__file__)))
    r = subprocess.run(["schtasks", "/Create", "/F", "/SC", "WEEKLY",
                        "/D", "MON,TUE,WED,THU,FRI", "/ST", "15:35",
                        "/TN", TASK_NAME, "/TR", cmd],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    print((r.stdout or "") + (r.stderr or ""))
    return r.returncode == 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="每日自动化：选股→分析→做T→总结")
    ap.add_argument("--periods", default="short,mid,long")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--asof", default=None, help="选股锚点交易日（默认最新）")
    ap.add_argument("--no-select", action="store_true", help="不重跑选股，只用已有产物")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--auto-buy", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--install-task", action="store_true")
    a = ap.parse_args(argv)

    if a.install_task:
        return 0 if install_task() else 1

    periods = [p.strip() for p in a.periods.split(",") if p.strip()]
    sel_log = []
    if not a.no_select:
        ok, msg = run_select(periods, asof=a.asof)
        sel_log.append(("四周期", msg))
        if not ok:
            print("[warn] 选股未成功，改用已有产物")
    picks, meta = collect_picks(periods, top=a.top, asof=a.asof)
    if not picks:
        extra = ""
        if meta.get("n_types"):
            extra = " ｜ 各周期命中：" + "、".join(
                "%s %d" % (k, v) for k, v in meta["n_types"].items())
        print("无候选（来源=%s，asof=%s）%s" % (
            meta.get("source") or "—", meta.get("asof") or "—", extra))
        return 1
    if meta.get("stale"):
        print("[warn] asof=%s 非今日（来源=%s）" % (meta.get("asof"), meta.get("source")))

    st = _store()
    try:
        from _rt_quote import rt_quote
        quotes = rt_quote([_norm_code(p["code"]) for p in picks]) or {}
    except Exception:  # noqa: BLE001
        quotes = {}
    rows = [analyze_one(p, st, quotes) for p in picks]

    os.makedirs(REPORT_DIR, exist_ok=True)
    md = to_markdown(rows, meta, sel_log, meta.get("asof"))
    md_path = os.path.join(REPORT_DIR, "daily_auto_%s.md" % datetime.now().strftime("%Y%m%d_%H%M"))
    try:
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(md + "\n")
    except OSError as e:
        print("[warn] 写报告失败: %s" % e)

    if a.json:
        print(json.dumps({"rows": rows, "meta": meta, "report": md_path},
                         ensure_ascii=False, indent=1))
    else:
        print(md)
    if a.auto_buy:
        print("已生成自动交易任务 %d 个" % make_jobs(rows))
    if a.push:
        print("推送%s" % ("成功" if push_report(rows, md_path) else "跳过"))
    print("报告：%s" % md_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
