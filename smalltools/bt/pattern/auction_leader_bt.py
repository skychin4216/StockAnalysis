# -*- coding: utf-8 -*-
"""集合竞价龙头 · 短线回测（2026-11-05）

回答用户的两个问题：
  ① 「9:25 竞价阶段统计到的龙头，能不能直接进生成订单？」
  ② 「能不能提高短线收益？」

## 口径（严格无未来函数）
- **买入 = 当日 open**（9:25 集合竞价撮合价，L1 真值，不是模拟价）。
  这是唯一在竞价阶段真能成交的价，也是「打板追高」问题的解药。
- **卖出最早 T+1 收盘**（A 股 T+1，当天买不能当天卖）。
  另外给 T+3 / T+5 收盘。当日 C[t]/O[t]-1 只作「信号强度」参考，标注为不可执行。
- 9:25 那一刻**已知**：全市场撮合价、竞价涨幅、竞价量(免费源为近似)、
  t-1 及更早的连板/量比/均线粘合/20 日涨幅/板块归属/流通市值。
- 9:25 那一刻**未知**：当日 close、当日成交量、当日涨停家数。
  → 情绪阶段一律用 **emos[t-1]**（昨收后已知），绝不用当日。
- 打分函数 = `_auction_leader.score_quotes()`（与实盘预览**同一个函数**），
  所以这里的结论可以直接搬到生产，不存在「回测一套、实盘一套」。

## 落盘
- `data/stats/auction_leader_bt.json`          分桶统计
- `data/stats/auction_leader_reference.json`  推荐阈值/权重（生产 `_auction_leader.reference()` 读它）
- `data/_auction_leaders/leaders_history.jsonl` 历史每日 Top3 + 前向收益（后续选股/复盘参考）

用法：
    python smalltools/bt/pattern/auction_leader_bt.py
    python smalltools/bt/pattern/auction_leader_bt.py --start 2022-01-01 --json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict
from datetime import datetime

import numpy as np

ROOT = os.path.dirname(HERE)
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from screen import auction_leader as AL # noqa: E402
from dragon import dragon_head as D # noqa: E402

DATA = os.path.join(ROOT, "data")
BT_JSON = os.path.join(DATA, "stats", "auction_leader_bt.json")
REF_JSON = os.path.join(DATA, "stats", "auction_leader_reference.json")
HIST_JSONL = os.path.join(DATA, "_auction_leaders", "leaders_history.jsonl")


def stat(vals) -> dict:
    a = np.array([x for x in vals if np.isfinite(x)], dtype=float)
    if a.size == 0:
        return {"n": 0}
    win, los = a[a > 0], a[a <= 0]
    return {
        "n": int(a.size), "win": round(float((a > 0).mean() * 100), 1),
        "mean": round(float(a.mean()), 2), "med": round(float(np.median(a)), 2),
        "pl": round(float(win.mean() / abs(los.mean())), 2)
        if win.size and los.size and los.mean() != 0 else None,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--end", default=None, help="分段样本外验证用（含该日）")
    ap.add_argument("--no-save", action="store_true", help="只打印不落盘（分段对照跑）")
    ap.add_argument("--min-gap", type=float, default=2.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    print("⏳ 构建面板 …", flush=True)
    P = D.Panel(start="2018-01-01")
    smap = D.load_sector_map()
    mcap = D.load_mcap()
    names = D.load_names()
    emos = D.emotion_series(P)
    t0 = max(P.start_idx, next((k for k, d in enumerate(P.dates) if d >= a.start), P.start_idx))
    nd = len(P.dates)
    t_end = nd - 6
    if a.end:
        t_end = min(t_end, next((k for k in range(t0, nd) if P.dates[k] > a.end), nd))
    ref = AL.DEFAULT_REF
    print("⏳ 面板 %d 只 / %d 日；回测 %s ~ %s" %
          (len(P.codes), nd, P.dates[t0], P.dates[t_end - 1]), flush=True)

    code_idx = {c: i for i, c in enumerate(P.codes)}
    sec_of = {}
    for i, c in enumerate(P.codes):
        v = smap.get(c)
        sec_of[c] = (v[0] if isinstance(v, (list, tuple)) else v) or "（无板块）"

    buckets = defaultdict(lambda: defaultdict(list))
    hist = []
    n_ev = 0

    def push(bk, rec, r):
        for k in ("r0", "r1", "r3", "r5", "mdd5"):
            buckets[bk][k].append(rec.get(k, np.nan))

    for t in range(t0, t_end):
        if t % 100 == 0:
            print("   … %s  事件 %d" % (P.dates[t], n_ev), flush=True)
        prev_c = P.C[:, t - 1]
        op = P.O[:, t]
        with np.errstate(divide="ignore", invalid="ignore"):
            gap_all = (op / prev_c - 1.0) * 100.0
        # ★ 板块横截面必须用**全池**快照，不能只喂 gap≥min_gap 的候选：
        #   否则每个板块的「上涨占比」恒等于 100%（候选本身就是全涨的），
        #   板块第一也退化成「候选内第一」，特征完全失真。
        #   打分后只把 gap≥min_gap 的票纳入事件统计。
        valid = np.where(np.isfinite(gap_all) & (np.abs(gap_all) < 25) &
                         np.isfinite(P.C[:, t]))[0]
        if valid.size == 0:
            continue

        phase = emos[t - 1]["phase"] if t >= 1 else "分歧"
        day = P.dates[t]
        quotes = []
        for i in valid:
            i = int(i)
            code = P.codes[i]
            is_cand = bool(gap_all[i] >= a.min_gap)
            # 昨日量比代理（竞价量无历史；capabilities 里标 proxy）
            v5 = P.V[i, t - 6:t - 1]
            v5 = v5[np.isfinite(v5) & (v5 > 0)]
            vr = (float(P.V[i, t - 1]) / float(v5.mean())) if v5.size else None
            glue = D.ma_glue(P, i, t - 1) if is_cand else np.nan
            quotes.append({
                "code": code, "name": names.get(code, ""),
                "gap_pct": round(float(gap_all[i]), 3),
                "auction_price": float(op[i]), "pre_close": float(prev_c[i]),
                "vol_ratio": vr, "quality": "offline",
                "prev_limit_days": int(P.STREAK[i, t - 1]),
                "sector": sec_of.get(code, ""),
                "mcap_yi": float(mcap.get(code, 0) or 0),
                "glue": None if not np.isfinite(glue) else round(float(glue), 2),
                "c20": float(P.C20[i, t - 1]) if np.isfinite(P.C20[i, t - 1]) else 0.0,
                "source": "offline", "ts": day,
            })
        # 板块 20 日中位（老龙头滞涨判据）
        med_by_sec = defaultdict(list)
        for q in quotes:
            med_by_sec[q["sector"]].append(q["c20"])
        med_map = {k: float(np.median(v)) for k, v in med_by_sec.items()}
        for q in quotes:
            q["sector_med_c20"] = med_map.get(q["sector"], 0.0)

        rows = AL.score_quotes(quotes, smap=smap, meta={}, ref=ref, asof=day,
                               enrich=False)
        rows = [r for r in rows if r["gap_pct"] >= a.min_gap]
        if not rows:
            continue
        # ★ 生产口径：每日最多 max_direct 只，来自**稳定层**（direct_hits 的 tier=stable）。
        #   同时对照三种 Top3 排序（粘合最紧 / gap 最大 / 分数最高），用数据定生产排序。
        block_ph = set(ref.get("block_phases") or [])
        daily = [r for r in rows if AL.is_stable_entry(r, ref) and phase not in block_ph]
        top_by_glue = {r["code"] for r in sorted(
            daily, key=lambda x: (AL._f(x.get("glue"), 99), -x.get("score", 0)))[:3]}
        top_by_gap = {r["code"] for r in sorted(
            daily, key=lambda x: -x["gap_pct"])[:3]}
        top_by_score = {r["code"] for r in sorted(
            daily, key=lambda x: (-x.get("score", 0), -x["gap_pct"]))[:3]}
        # 生产口径：全量稳定层并入候选池，不精选、不重排（保险丝 max_direct=20）
        top_codes = {r["code"] for r in daily[:int(AL._f(ref.get("max_direct"), 20))]}

        for r in rows:
            # 前向收益（买 O[t]，最早 T+1 卖）
            ci = code_idx[r["code"]]
            o = float(P.O[ci, t])
            if not np.isfinite(o) or o <= 0:
                continue
            rec = {}
            for k, h in (("r0", 0), ("r1", 1), ("r3", 3), ("r5", 5)):
                c = float(P.C[ci, t + h])
                rec[k] = (c / o - 1.0) * 100.0 if np.isfinite(c) and c > 0 else np.nan
            lows = P.L[ci, t:t + 6]
            lows = lows[np.isfinite(lows) & (lows > 0)]
            rec["mdd5"] = (float(lows.min()) / o - 1.0) * 100.0 if lows.size else np.nan
            n_ev += 1
            g, sc, rk = r["gap_pct"], r["score"], r["sector_rank"]
            dragon = AL.is_true_dragon(r, ref)
            glue = r.get("glue")
            streak = r["prev_limit_days"]

            push("全候选(gap≥%.0f%%)" % a.min_gap, rec, r)
            push("打分≤5" if sc <= 5 else ("打分6-7" if sc < 8 else "打分≥8"), rec, r)
            push("🐉真龙头" if dragon else "非真龙头", rec, r)
            push("板块第1" if rk == 1 else ("板块2-3" if rk <= 3 else "板块≥4"), rec, r)
            push("gap 1~3%" if g < 3 else ("gap 3~5%" if g < 5 else ("gap 5~7%" if g < 7 else "gap≥7%")), rec, r)
            push("共振≥70%" if r["sector_breadth"] >= 0.7 else (
                "共振50~70%" if r["sector_breadth"] >= 0.5 else "共振<50%"), rec, r)
            push("昨连板·0" if streak == 0 else ("昨连板·1" if streak == 1 else (
                "昨连板·2" if streak == 2 else "昨连板·3+")), rec, r)
            if glue is not None and glue <= 4.0:
                push("均线粘合≤4%", rec, r)
                if dragon:
                    push("真龙头 + 粘合≤4%", rec, r)
            push("情绪(昨收)·" + phase, rec, r)
            if dragon:
                push("真龙头 + 阶段可交易" if phase not in (ref.get("block_phases") or [])
                     else "真龙头 + 阶段被屏蔽", rec, r)
                if phase == "主升":
                    push("真龙头 + 情绪主升", rec, r)
            # 直达候选（生产口径 = 真龙头 + 情绪阶段不在屏蔽表）
            if dragon and phase not in block_ph:
                push("★直达订单候选", rec, r)
            if AL.is_stable_entry(r, ref):
                push("★稳定层直达(全量,不限只数)", rec, r)
                # 2026-12-06：生产两闸门互搏修复后，直达层会拦掉 gap≥5% 的稳定层票。
                # 这两桶给出「拦得对不对」的直接证据（按生产 gap_decision 的 5% 阈值分组）。
                push("DIAG 稳定层 gap<5(闸后保留)" if g < 5
                     else "DIAG 稳定层 gap≥5(闸后剔除)", rec, r)
            # 诊断：粘合层被 is_stable_entry 的哪一条附加条件砍掉了赢家
            if glue is not None and glue <= 4.0:
                if g >= 7:
                    push("DIAG 粘合≤4% 但 gap≥7(被砍)", rec, r)
                    # 2026-12-06：该组全量 T+5 看着 +16%，先判定是不是「开盘即封板」。
                    # O[t] 是 9:25 撮合价；若当日最低价≈开盘且收在涨停，
                    # 9:25 根本排不到成交 → 这段收益不可执行，不能据此撤掉 gap 闸。
                    lo = float(P.L[ci, t])
                    locked = (bool(P.LU[ci, t]) and np.isfinite(lo)
                              and lo >= o * 0.995)
                    push("DIAG gap≥7 且当日封板(9:25难成交)" if locked
                         else "DIAG gap≥7 且未封板(可成交)", rec, r)
                if streak >= 1:
                    push("DIAG 粘合≤4% 但 昨连板≥1(被砍)", rec, r)
                if r.get("lagging_giant"):
                    push("DIAG 粘合≤4% 但 滞涨老龙头(被砍)", rec, r)
                if AL.is_stable_entry(r, ref):
                    push("DIAG 粘合≤4% 且 保留", rec, r)
            if r["code"] in top_codes:
                push("★全量直达(生产口径)", rec, r)
            if r["code"] in top_by_glue:
                push("★Top3按粘合", rec, r)
            if r["code"] in top_by_gap:
                push("★Top3按gap", rec, r)
            if r["code"] in top_by_score:
                push("★Top3按分数", rec, r)
            # 纯特征组合（不看打分，验证打分有没有把好票选出来）
            if r["sector_breadth"] >= 0.7 and streak == 0 and 3 <= g < 7:
                push("纯组合:共振≥70%+昨0板+gap3~7", rec, r)
            if r["sector_breadth"] >= 0.7 and streak == 0 and 3 <= g < 7 and rk != 1:
                push("组合+非板块第一", rec, r)

        # 每日 Top3 台账（供后续选股/训练）
        for r in rows[:3]:
            ci = code_idx[r["code"]]
            o = float(P.O[ci, t])
            fwd = {}
            for k, h in (("r1", 1), ("r3", 3), ("r5", 5)):
                c = float(P.C[ci, t + h])
                fwd[k] = round((c / o - 1.0) * 100, 2) if np.isfinite(c) and c > 0 else None
            hist.append({"asof": day, "code": r["code"], "name": r["name"],
                         "sector": r["sector"], "gap_pct": r["gap_pct"],
                         "score": r["score"], "sector_rank": r["sector_rank"],
                         "sector_breadth": r["sector_breadth"],
                         "prev_limit_days": r["prev_limit_days"],
                         "glue": r.get("glue"), "phase_prev": phase,
                         "true_dragon": AL.is_true_dragon(r, ref), "fwd": fwd})

    # ── 汇总 ──
    order = ["全候选(gap≥%.0f%%)" % a.min_gap, "打分≤5", "打分6-7", "打分≥8",
             "🐉真龙头", "非真龙头", "★直达订单候选",
             "★稳定层直达(全量,不限只数)", "★全量直达(生产口径)",
             "★Top3按粘合", "★Top3按gap", "★Top3按分数",
             "纯组合:共振≥70%+昨0板+gap3~7", "组合+非板块第一",
             "板块第1", "板块2-3", "板块≥4",
             "gap 1~3%", "gap 3~5%", "gap 5~7%", "gap≥7%",
             "共振≥70%", "共振50~70%", "共振<50%",
             "昨连板·0", "昨连板·1", "昨连板·2", "昨连板·3+",
             "均线粘合≤4%", "真龙头 + 粘合≤4%",
             "真龙头 + 阶段可交易", "真龙头 + 阶段被屏蔽", "真龙头 + 情绪主升",
             "情绪(昨收)·冰点", "情绪(昨收)·修复", "情绪(昨收)·主升",
             "情绪(昨收)·高潮", "情绪(昨收)·分歧", "情绪(昨收)·退潮"]
    keys = [k for k in order if k in buckets] + [k for k in buckets if k not in order]
    rows_out = []
    for k in keys:
        b = buckets[k]
        rows_out.append({"bucket": k, **{m: stat(b[m]) for m in ("r0", "r1", "r3", "r5", "mdd5")}})

    print("\n" + "=" * 148)
    print("⏱ 竞价龙头回测（买=9:25撮合价 O[t]，最早 T+1 收盘卖）  %s ~ %s  事件 %d"
          % (P.dates[t0], P.dates[t_end - 1], n_ev))
    print("=" * 148)
    print("%-28s %7s %10s %10s %10s %10s %10s %10s" %
          ("分组", "n", "当日不可卖", "T+1", "T+3", "T+5", "T+5胜率", "期内最低"))
    for r in rows_out:
        r5, r1 = r["r5"], r["r1"]
        print("%-28s %7d %+9.2f%% %+9.2f%% %+9.2f%% %+9.2f%% %9.1f%% %+9.2f%%" % (
            r["bucket"], r5["n"], r["r0"].get("mean", 0), r1.get("mean", 0),
            r["r3"].get("mean", 0), r5.get("mean", 0), r5.get("win", 0),
            r["mdd5"].get("mean", 0)))
    print("=" * 148)

    os.makedirs(os.path.dirname(BT_JSON), exist_ok=True)
    payload = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "start": P.dates[t0], "end": P.dates[t_end - 1], "events": n_ev,
               "universe": len(P.codes),
               "strict_mode": AL.strict_mode(),
               "note": "买=当日open(9:25撮合价)；A股T+1，最早T+1收盘卖；情绪阶段用emos[t-1]",
               "rows": rows_out}
    if a.json:
        print(json.dumps(payload, ensure_ascii=False))
    if a.no_save:
        print("（--no-save：本次不落盘，仅做分段对照）")
        return
    with open(BT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    # 推荐参数（供生产 _auction_leader.reference() 直接读）
    by = {r["bucket"]: r for r in rows_out}
    star = by.get("★全量直达(生产口径)", {}).get("r5", {})
    base = by.get("全候选(gap≥%.0f%%)" % a.min_gap, {}).get("r5", {})
    ref_out = {
        **AL.DEFAULT_REF,
        "generated_at": payload["generated_at"],
        "calibrated_from": BT_JSON,
        "evidence": {
            "direct_n": star.get("n"), "direct_t5": star.get("mean"),
            "direct_win": star.get("win"), "direct_pl": star.get("pl"),
            "baseline_n": base.get("n"), "baseline_t5": base.get("mean"),
            "baseline_win": base.get("win"),
        },
        "note": "由 auction_leader_bt.py 生成；min_gap/max_gap/min_score 为 9:25 竞价口径",
    }
    with open(REF_JSON, "w", encoding="utf-8") as f:
        json.dump(ref_out, f, ensure_ascii=False, indent=1)

    os.makedirs(os.path.dirname(HIST_JSONL), exist_ok=True)
    with open(HIST_JSONL, "w", encoding="utf-8") as f:
        for x in hist:
            f.write(json.dumps(x, ensure_ascii=False, default=str) + "\n")
    print("落盘 → %s / %s / %s（%d 行历史台账）" %
          (BT_JSON, REF_JSON, HIST_JSONL, len(hist)))


if __name__ == "__main__":
    main()
