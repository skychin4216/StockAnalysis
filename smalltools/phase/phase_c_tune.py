# -*- coding: utf-8 -*-
"""四相 C 相旋钮寻优（2026-11-04）。

问题：C 相 n_score1/n_score2 的旋钮（minScore / scorePct / topK / c1MaxOut / wLaunch）
此前是"拍"出来的，没有用「前向 20 日胜率 + 盈亏比」双指标验证过。

做法（省算力）：
  1) --dump    每个锚点**只跑一次**真实四相链，把 C2 的完整打分池 n_score2 与
               每只票的前向 5/20 日收益存盘 -> data/_stats/phase_c_pool_<period>.json
  2) --grid    在落盘的池子上做**离线**网格（绝对分 minScore x 池内分位 scorePct x topK），
               秒级出「胜率 / 盈亏比 / 均值 / 样本数」，选最优
  3) --wlaunch wLaunch 会改变分数本身，必须重跑；用环境变量 PHASE_TUNE_WLAUNCH 逐个试

口径：前向收益 = 锚点收盘 -> 第 N 个交易日收盘；胜率 = 前向>0 占比；
      盈亏比 = 平均盈利 / 平均亏损绝对值。只统计真实 DAG 输出，不重写打分逻辑。

用法：
  python smalltools/phase/phase_c_tune.py --period short --dump --start 2023-01-01
  python smalltools/phase/phase_c_tune.py --period short --grid
  python smalltools/phase/phase_c_tune.py --period short --wlaunch 0,0.5,1.0 --recent 18
"""
import argparse
import io
import json
import os
import subprocess
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 回测禁网：LLM agent 打分单锚点会阻塞 5~10 分钟，且与"链结构对比"无关。
# 子进程（--wlaunch-child）也必须关，否则子进程会联网打分导致寻优卡死。
for _k in ("AGENT_ORDER_SCORE", "SCORE_LAYER"):
    os.environ[_k] = "off"

DATA = os.path.join(ROOT, "data", "_stats")
_STAKE_OF = {"BULLISH": "bullish", "OSCILLATION": "oscillation",
             "BEARISH": "bearish", "CRASH": "bearish"}
_IDX = ("sh000001", "sz399001", "sz399006")


def pool_path(period, tag=""):
    return os.path.join(DATA, "phase_c_pool_{p}{t}.json".format(p=period, t=tag))


def build_asof_cache(cache, asof):
    out = {}
    for code, ent in cache.items():
        sub = [s for s in (ent.get("snaps") or []) if s["date"] <= asof]
        if len(sub) >= 20:
            out[code] = {"name": ent.get("name") or code, "snaps": sub}
    return out


def norm_code(cache, code):
    c = str(code or "").strip()
    if not c:
        return None
    if c in cache:
        return c
    bare = c[-6:]
    for pref in ("sh", "sz", "bj"):
        k = pref + bare
        if k in cache:
            return k
    return bare if bare in cache else None


def fwd_ret(cache, code, asof, n):
    snaps = (cache.get(code) or {}).get("snaps") or []
    idx = None
    for i, s in enumerate(snaps):
        if s["date"] >= asof:
            idx = i
            break
    if idx is None or idx + n >= len(snaps):
        return None
    c0 = snaps[idx].get("close")
    c1 = snaps[idx + n].get("close")
    if not c0 or not c1:
        return None
    return (c1 / c0 - 1.0) * 100.0


def month_anchors(all_dates, start):
    from datetime import date as _d
    y, m = int(start[:4]), int(start[5:7])
    wins = []
    cur = _d(y, m, 20)
    end = date.today().isoformat()
    while cur.isoformat() < end:
        ny = cur.year + (1 if cur.month == 12 else 0)
        nm = 1 if cur.month == 12 else cur.month + 1
        nxt = _d(ny, nm, 20)
        wins.append((cur.isoformat(), nxt.isoformat()))
        cur = nxt
    anchors = []
    for ws, we in wins:
        cands = [d for d in all_dates if ws <= d < we]
        if cands:
            anchors.append(cands[-1])
    return anchors


def do_dump(args):
    from bt.full_cycle_backtest import load_cache, market_state
    from usecase_pipeline import UseCaseRunner

    print("加载 K 线库 ...")
    cache = load_cache()
    all_dates = sorted({s["date"] for e in cache.values() for s in (e.get("snaps") or [])})
    d2i = {d: i for i, d in enumerate(all_dates)}
    anchors = month_anchors(all_dates, args.start)
    if args.recent:
        anchors = anchors[-args.recent:]
    print("周期={p} 锚点 {n} 个：{a} ~ {b}".format(p=args.period, n=len(anchors),
                                                a=anchors[0], b=anchors[-1]))
    rows = []
    t0 = time.time()
    for i, asof in enumerate(anchors, 1):
        idx_snaps = {s: (cache.get(s) or {}).get("snaps") or [] for s in _IDX}
        st = market_state(idx_snaps, asof, all_dates, d2i)
        state = str(st.get("state") if isinstance(st, dict) else (st or "OSCILLATION")).upper()
        stake = _STAKE_OF.get(state, "oscillation")
        ac = build_asof_cache(cache, asof)
        uid = "phase_{p}_{s}".format(p=args.period, s=stake)
        pool = []
        gate = None
        try:
            runner = UseCaseRunner(uid, cache=ac, asof=asof, period=args.period)
            runner.run()
            raw = (runner.ctx.stage_outputs.get("n_score2") or [])
            for it in raw:
                if isinstance(it, (list, tuple)) and len(it) >= 2:
                    pool.append([str(it[0]), float(it[1] or 0)])
            gate = runner.ctx.stage_outputs.get("phase_veto")
        except Exception as e:
            print("  WARN {a} 失败 {t}: {m}".format(a=asof, t=type(e).__name__, m=e))
        fw = {}
        for c, _s in pool:
            k = norm_code(cache, c) or c
            fw[k] = {str(n): fwd_ret(cache, k, asof, n) for n in args.fwd}
        rows.append({"asof": asof, "state": state, "stake": stake,
                     "gate_n": (len(gate) if isinstance(gate, list) else None),
                     "pool": pool, "fwd": fw})
        print("  [{i}/{n}] {a} {s} 池 {p} 只".format(i=i, n=len(anchors), a=asof,
                                                     s=state, p=len(pool)))
    out = pool_path(args.period, args.tag)
    io.open(out, "w", encoding="utf-8").write(json.dumps(
        {"period": args.period, "start": args.start, "fwd": args.fwd,
         "generated": time.strftime("%Y-%m-%d %H:%M:%S"), "rows": rows},
        ensure_ascii=False))
    print("已落盘 " + out + "  耗时 {:.0f}s".format(time.time() - t0))


def _stat(vals):
    if not vals:
        return None
    wins = [v for v in vals if v > 0]
    loss = [v for v in vals if v < 0]
    avg_w = (sum(wins) / len(wins)) if wins else 0.0
    avg_l = (sum(loss) / len(loss)) if loss else 0.0
    pl = (avg_w / abs(avg_l)) if (wins and loss and avg_l) else None
    return {"n": len(vals), "mean": round(sum(vals) / len(vals), 2),
            "win": round(len(wins) * 100.0 / len(vals), 1),
            "pl": round(pl, 2) if pl else None}


def do_grid(args):
    d = json.load(io.open(pool_path(args.period, args.tag), encoding="utf-8"))
    rows = d.get("rows") or []
    fwd_key = str(args.horizon)
    tops = [int(x) for x in args.topk.split(",") if x.strip()]
    mins = [float(x) for x in args.minscore.split(",") if x.strip() != ""]
    pcts = [float(x) for x in args.scorepct.split(",") if x.strip() != ""]
    table = []
    for pct in pcts:
        for ms in mins:
            for tk in tops:
                vals = []
                for r in rows:
                    pool = [x for x in (r.get("pool") or []) if x[1] >= ms]
                    if pct > 0 and pool:
                        keep = max(1, int(round(len(pool) * pct)))
                        pool = pool[:keep]
                    pool = pool[:tk]
                    for c, _s in pool:
                        v = (r.get("fwd") or {}).get(c, {}).get(fwd_key)
                        if v is not None:
                            vals.append(v)
                st = _stat(vals)
                if st:
                    item = {"scorePct": pct, "minScore": ms, "topK": tk}
                    item.update(st)
                    table.append(item)
    table.sort(key=lambda x: (-(x["win"] or 0), -(x["pl"] or 0)))
    print("周期={p} 前向={h}日  按胜率降序（目标：胜率高 + 盈亏比>1.5 + 样本>=30）".format(
        p=args.period, h=args.horizon))
    print("scorePct minScore topK   n    胜率   均值   盈亏比")
    print("-" * 56)
    for t in table[: int(args.show)]:
        print("{p:<8} {m:<8} {k:<5} {n:<5} {w:<6} {a:<6} {pl}".format(
            p=t["scorePct"], m=t["minScore"], k=t["topK"], n=t["n"],
            w=t["win"], a=t["mean"], pl=t["pl"]))
    out = os.path.join(DATA, "phase_c_tune_{p}_{h}.json".format(p=args.period, h=args.horizon))
    io.open(out, "w", encoding="utf-8").write(json.dumps(table, ensure_ascii=False, indent=1))
    print("已落盘 " + out)


def do_wlaunch(args):
    vals = [x for x in args.wlaunch.split(",") if x.strip() != ""]
    print("wLaunch 寻优：值 " + ",".join(vals) + "  锚点最近 " + str(args.recent))
    for v in vals:
        env = dict(os.environ)
        env["PHASE_TUNE_WLAUNCH"] = v
        tag = "_wl" + v.replace(".", "_")
        cmd = [sys.executable, os.path.abspath(__file__), "--period", args.period,
               "--dump", "--start", args.start, "--recent", str(args.recent),
               "--tag", tag, "--wlaunch-child"]
        print("  >> wLaunch=" + v)
        subprocess.call(cmd, env=env)
        d = json.load(io.open(pool_path(args.period, tag), encoding="utf-8"))
        vals2 = []
        for r in (d.get("rows") or []):
            for c, _s in (r.get("pool") or [])[: args.wk]:
                x = (r.get("fwd") or {}).get(c, {}).get(str(args.horizon))
                if x is not None:
                    vals2.append(x)
        print("     wLaunch={v} top{wk} -> {s}".format(v=v, wk=args.wk, s=_stat(vals2)))


def main():
    ap = argparse.ArgumentParser(description="四相 C 相旋钮寻优")
    ap.add_argument("--period", default="short", choices=["short", "mid", "long"])
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--recent", type=int, default=0)
    ap.add_argument("--fwd", default="5,20")
    ap.add_argument("--tag", default="")
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--grid", action="store_true")
    ap.add_argument("--wlaunch", default="")
    ap.add_argument("--wlaunch-child", action="store_true")
    ap.add_argument("--wk", type=int, default=3)
    ap.add_argument("--horizon", type=int, default=20)
    ap.add_argument("--topk", default="1,2,3,5")
    ap.add_argument("--minscore", default="0,40,50,55,60,65,70")
    ap.add_argument("--scorepct", default="0,0.1,0.2,0.3,0.5")
    ap.add_argument("--show", type=int, default=25)
    args = ap.parse_args()
    args.fwd = [int(x) for x in args.fwd.split(",") if x.strip()]
    if args.dump:
        do_dump(args)
    if args.grid:
        do_grid(args)
    if args.wlaunch:
        do_wlaunch(args)


if __name__ == "__main__":
    main()
