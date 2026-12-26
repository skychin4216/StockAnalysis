# -*- coding: utf-8 -*-
"""中线选股回测：按大盘行情（牛/熊/震荡）对比五种选股思路（2026-12-01 改名）。

口径
----
- 锚点 = 每月 15 日 ~ 次月 15 日窗口内最后一个交易日（与 `_usecase_bt_accuracy.month_anchors` 完全同源）。
- **每个锚点只跑一次** `UseCaseRunner('mid')`，再用 `usecase_pipeline.eval_mid_arms`
  在同一份 stage 输出上重算五种思路（只重跑 n_ai→n_orders，毫秒级）。
- 每种思路订单取前 `--k` 只（默认 3），收益 = 收盘→收盘 fwd5/fwd20/fwd60。
- 持仓窗口内含脏 K 线（close<=0 或单日 |涨跌|>21%）的样本整笔剔除。
- ⚠ 与 `docs/量化统计与算法手册.md` §140.12 的「次开买入 + 做T」逐笔口径**不同**，
  这里只用于**思路间相对强弱**排序，不可与 §140.12 的 n/胜率/盈亏比横减。

五种选股思路（usecase_pipeline.MID_ARMS）
----------------------------------------
  A 修前基线（兜底缺4键）              B 兜底补齐 + n_merge 先 + 牛市高位闸 -8
  C B + 牛市关高位闸(0)                 D n_defensive 先 + 关高位闸(0)（生产）
  E D 折中：牛市高位闸 -3

用法
----
    python smalltools/term/mid_select_bt.py --start 2008-01-01 --end 2026-11-27 --step 4
    python smalltools/term/mid_select_bt.py --start 2016-01-01 --step 1 --k 5
"""
import argparse
import io
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "app", "src", "main", "assets", "usecases"))

# 2026-12-01 改名：五臂 → 中线选股回测（按行情对比五种选股思路）。
# 旧产物 `mid_arms_bt.json/.jsonl` 保留为历史，不删；新结果统一落 mid_select_bt.*
OUT_JSON = os.path.join(ROOT, "data", "stats", "mid_select_bt.json")
LEGACY_JSON = os.path.join(ROOT, "data", "stats", "mid_arms_bt.json")
BAD_CHG = 0.21


def _fwd_ret(snaps, asof, n):
    """asof 收盘 → n 交易日后收盘；窗口内含脏点返回 None。"""
    if not snaps:
        return None
    idx = None
    for i, s in enumerate(snaps):
        if s.get("date") == asof:
            idx = i
            break
    if idx is None or idx + n >= len(snaps):
        return None
    c0 = float(snaps[idx].get("close") or 0)
    if c0 <= 0:
        return None
    prev = c0
    for j in range(idx + 1, idx + n + 1):
        c = float(snaps[j].get("close") or 0)
        if c <= 0:
            return None
        if prev > 0 and abs(c / prev - 1.0) > BAD_CHG:
            return None
        prev = c
    return (prev / c0 - 1.0) * 100.0


def _stat(vals):
    if not vals:
        return {"n": 0, "win": 0.0, "avg": 0.0, "pf": 0.0}
    gain = sum(v for v in vals if v > 0)
    loss = -sum(v for v in vals if v < 0)
    return {"n": len(vals),
            "win": sum(1 for v in vals if v > 0) / len(vals),
            "avg": sum(vals) / len(vals),
            "pf": (gain / loss) if loss > 0 else (999.0 if gain > 0 else 0.0)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2008-01-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--step", type=int, default=4)
    ap.add_argument("--k", type=int, default=3, help="每种思路取前 k 只")
    ap.add_argument("--fwd", default="5,20,60")
    ap.add_argument("--periods", default="mid",
                    help="逗号分隔周期：short/mid/long 或 all；默认 mid（保持历史产物口径）")
    ap.add_argument("--out", default="",
                    help="产物路径（默认 data/stats/mid_select_bt.json；"
                         "小样本冒烟测试请指到别的文件，否则会覆盖全量结果）")
    ap.add_argument("--codes", default="",
                    help="2026-12-24：限定股票池（逗号分隔代码，指数自动保留），用于小样本验证")
    args = ap.parse_args()
    # 2026-12-24 修：多周期默认落 period_select_bt.json（原 out_json 先取 OUT_JSON 导致
    # 下面的 periods>1 默认分支成死代码，exe 跑完三周期却写进旧 mid_select_bt.json）。
    out_json = args.out

    # 回测口径：关掉 n_orders 的 agent 打分（可能走 LLM，每锚点 3s+×5 臂，且与选股成员无关）
    os.environ.setdefault("AGENT_ORDER_SCORE", "off")

    from kline import kline_store as KS 
    from usecase_pipeline import UseCaseRunner, eval_mid_arms, MID_ARMS
    from bt.usecase_bt_accuracy import month_anchors, asof_slice, dir_of, INDEXES
    from bt.regime.full_cycle_backtest import market_state

    cache = KS.load_store() or {}
    if args.codes.strip():
        def _full(c6):
            c6 = "".join(ch for ch in str(c6) if ch.isdigit())[-6:]
            if len(c6) != 6:
                return ""
            if c6[0] in "69":
                return "sh" + c6
            if c6[0] in "48":
                return "bj" + c6
            return "sz" + c6
        _want = {_full(x) for x in args.codes.split(",") if str(x).strip()}
        _want = {x for x in _want if x}
        cache = {k: v for k, v in cache.items()
                 if k in _want or str(k).startswith(("sh000", "sz399", "bj899"))}
    all_dates = sorted({s.get("date") for e in cache.values()
                        for s in e.get("snaps") or [] if s.get("date")})
    end = args.end or (all_dates[-1] if all_dates else "")
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    anchors = month_anchors(all_dates, args.start, end, args.step)
    fwds = [int(x) for x in args.fwd.split(",") if x.strip()]
    periods = (["short", "mid", "long"] if args.periods.strip().lower() == "all"
               else [x.strip().lower() for x in args.periods.split(",") if x.strip()])
    if not out_json:
        out_json = os.path.join(ROOT, "data", "stats",
                                "period_select_bt.json" if len(periods) > 1 else "mid_select_bt.json")
    print("池 %d 只 | 交易日 %s~%s | 锚点 %d 个 | step=%d | k=%d | fwd=%s | 周期=%s"
          % (len(cache), all_dates[0] if all_dates else "-", end, len(anchors),
             args.step, args.k, fwds, ",".join(periods)))

    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}
    idx_snaps = {k: v for k, v in idx_snaps.items() if v}

    rows = []
    arm_names = {p: (list(MID_ARMS) + ["prod"] if p == "mid" else ["prod"]) for p in periods}
    per_arm = {(p, a): {n: [] for n in fwds} for p in periods for a in arm_names[p]}
    agree_hist = {}
    for i, asof in enumerate(anchors, 1):
        try:
            a_cache = asof_slice(cache, asof)
            state = market_state(idx_snaps, asof, all_dates, date_to_idx)
            seed = {"n_market_direction": {"direction": dir_of(state), "state": state}}
        except Exception as e:  # noqa: BLE001
            print("  [%d/%d] %s 准备失败: %s" % (i, len(anchors), asof, str(e)[:90]))
            continue
        for period in periods:
            try:
                # 2026-12-24：短/中/长三周期完整 pipeline 同锚点对照
                r = UseCaseRunner(period, cache=a_cache, asof=asof, period=period,
                                  seed_stage_outputs=seed)
                r.run()
                arms = dict(eval_mid_arms(r.ctx) or {}) if period == "mid" else {}
                arms["prod"] = list(getattr(r.ctx, "orders", None) or [])
            except Exception as e:  # noqa: BLE001
                print("  [%d/%d] %s/%s 失败: %s" % (i, len(anchors), asof, period, str(e)[:90]))
                continue
            if not arms:
                print("  [%d/%d] %s/%s 思路重算为空" % (i, len(anchors), asof, period))
                continue
            cnt = {}
            anchor_rows = []
            for arm, orders in arms.items():
                cnt[arm] = len(orders or [])
                for o in (orders or [])[:args.k]:
                    code = o.get("secid") or o.get("code")
                    if not code:
                        continue
                    snaps = cache.get(code, {}).get("snaps") or []
                    rec = {"period": period, "asof": asof, "state": state, "arm": arm,
                           "code": code, "arm_tag": o.get("arm")}
                    for n in fwds:
                        v = _fwd_ret(snaps, asof, n)
                        rec["f%d" % n] = v
                        if v is not None:
                            per_arm[(period, arm)][n].append(v)
                    anchor_rows.append(rec)
            rows.extend(anchor_rows)
            for rec in anchor_rows:
                agree_hist[rec["arm_tag"]] = agree_hist.get(rec["arm_tag"], 0) + 1
    _bk = "f%d" % (20 if 20 in fwds else max(fwds))

    def _build_res(period, prows):
        arms = arm_names[period]
        out = {"period": period, "arms": {}, "overlap": agree_hist, "rows": prows}
        for arm in arms:
            desc = MID_ARMS[arm]["desc"] if arm in MID_ARMS else "生产pipeline"
            out["arms"][arm] = {"desc": desc,
                                "stat": {"f%d" % n: _stat(per_arm[(period, arm)][n]) for n in fwds}}
            s = out["arms"][arm]["stat"][_bk]
            print("  %-6s %-28s n=%-4d 胜%5.1f%% 均%+6.2f%% PF%5.2f"
                  % (period, (arm + " " + desc)[:28], s["n"], s["win"] * 100, s["avg"], s["pf"]))
        by_state = {}
        for st in ("BULLISH", "OSCILLATION", "BEARISH", "CRASH"):
            sub = {}
            for arm in arms:
                vals = [r[_bk] for r in prows
                        if r.get("state") == st and r.get("arm") == arm
                        and r.get(_bk) is not None]
                if vals:
                    sub[arm] = _stat(vals)
            if sub:
                by_state[st] = sub
        out["by_state"] = by_state
        out["by_state_fwd"] = _bk
        return out

    if len(periods) == 1:
        res = {"cmd": " ".join(sys.argv), "anchors": len(anchors), "k": args.k,
               "fwd": fwds,
               "note": "候选级 收盘→收盘；不可与 §140.12 次开买入+做T 逐笔口径横减"}
        res.update(_build_res(periods[0], rows))
    else:
        res = {"cmd": " ".join(sys.argv), "anchors": len(anchors), "k": args.k,
               "fwd": fwds, "periods": {}, "rows": rows, "overlap": agree_hist,
               "note": "短/中/长三周期完整 pipeline 同锚点对照；候选级 收盘→收盘"}
        for p in periods:
            res["periods"][p] = _build_res(p, [r for r in rows if r.get("period") == p])

    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with io.open(out_json, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("落盘 %s" % out_json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
