# -*- coding: utf-8 -*-
"""龙头节点选股 · 短线回测验证（2026-11-05）

回答用户的问题：「把龙头打分 + 一字板/两板/三板用到短线，到底有没有盈利空间？」

口径（全部无未来函数，除明确标注的「理想」列）：
    候选池   = 当日涨幅 ≥5% 的个股（短线情绪票的实际来源）
    买入     = **T+1 开盘价**（当日涨停根本买不到，这是唯一可执行价）
    卖出     = T+N 收盘（N=1/3/5），另给「理想：T 日收盘买入」做信号强度参考
    分组     = 龙头总分档 / 真龙头 / 空间龙 / 跟风 / 情绪周期 / 均线粘合对照

为什么要分「理想 / 可执行」：
    打板买入当日已经涨停，用 T 日收盘价算收益 = 自欺欺人。T+1 开盘往往是高开，
    溢价被吃掉，这才是真实的短线盈亏。用户如果 T+1 高开 5% 才追，等于把 5 个点送给别人。

用法：
    python smalltools/_dragon_head_bt.py                    # 2019 起全样本
    python smalltools/_dragon_head_bt.py --start 2022-01-01
    python smalltools/_dragon_head_bt.py --json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _dragon_head as D  # noqa: E402

DATA = D.DATA
OUT_JSON = os.path.join(DATA, "_stats", "dragon_head_bt.json")


def _fwd(P: D.Panel, i: int, t: int) -> dict:
    """前向收益（%）：可执行口径从 T+1 开盘算起。"""
    c, o = P.C[i], P.O[i]
    out = {}
    n = len(P.dates)
    if t + 1 >= n:
        return out
    buy = o[t + 1]
    if not np.isfinite(buy) or buy <= 0:
        return out
    out["open_prem"] = (buy / c[t] - 1.0) * 100.0 if np.isfinite(c[t]) else np.nan
    for h in (1, 3, 5):
        if t + h < n and np.isfinite(c[t + h]):
            out["r%d" % h] = (c[t + h] / buy - 1.0) * 100.0
        else:
            out["r%d" % h] = np.nan
    if t + 5 < n and np.isfinite(c[t + 5]) and np.isfinite(c[t]):
        out["ideal5"] = (c[t + 5] / c[t] - 1.0) * 100.0
    # 持有期内最大浮亏（用最低价）
    lows = [P.L[i, k] for k in range(t + 1, min(t + 6, n)) if np.isfinite(P.L[i, k])]
    out["mdd5"] = (min(lows) / buy - 1.0) * 100.0 if lows else np.nan
    return out


def stat(vals) -> dict:
    a = np.array([x for x in vals if np.isfinite(x)], dtype=float)
    if a.size == 0:
        return {"n": 0}
    win = a[a > 0]
    los = a[a <= 0]
    return {
        "n": int(a.size),
        "win": round(float((a > 0).mean() * 100), 1),
        "mean": round(float(a.mean()), 2),
        "med": round(float(np.median(a)), 2),
        "pl": round(float(win.mean() / abs(los.mean())), 2) if win.size and los.size and los.mean() != 0 else None,
        "best": round(float(a.max()), 1),
        "worst": round(float(a.min()), 1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--min-chg", type=float, default=5.0)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-st", action="store_true", default=True)
    a = ap.parse_args()

    print("⏳ 构建面板 …", flush=True)
    P = D.Panel(start=a.start)
    smap = D.load_sector_map()
    mcap = D.load_mcap()
    names = D.load_names()
    S = D.sector_series(P, smap)
    idx = P.index()
    emos = D.emotion_series(P)
    t0 = next((k for k, d in enumerate(P.dates) if d >= a.start), P.start_idx)
    print("⏳ 面板 %d 只 / %d 日，评估区间 %s ~ %s"
          % (len(P.codes), len(P.dates), P.dates[t0], P.dates[-1]), flush=True)

    buckets = {}          # name -> {r1:[], r3:[], r5:[], ideal5:[], prem:[], mdd5:[]}

    def push(bk: str, rec: dict):
        b = buckets.setdefault(bk, {k: [] for k in ("r1", "r3", "r5", "ideal5", "prem", "mdd5")})
        for k in ("r1", "r3", "r5"):
            b[k].append(rec.get(k, np.nan))
        b["ideal5"].append(rec.get("ideal5", np.nan))
        b["prem"].append(rec.get("open_prem", np.nan))
        b["mdd5"].append(rec.get("mdd5", np.nan))

    n_ev = 0
    nd = len(P.dates)
    for t in range(t0, nd - 6):
        if t % 100 == 0:
            print("   … %s  累计事件 %d" % (P.dates[t], n_ev), flush=True)
        chg_today = P.CHG[:, t]
        cand = np.where(np.isfinite(chg_today) & (chg_today >= a.min_chg))[0]
        if cand.size == 0:
            continue
        phase = emos[t]["phase"]
        for i in cand:
            nm = names.get(P.codes[i], "")
            if a.no_st and ("ST" in nm or "退" in nm):
                continue
            sc = D.score_at(P, S, idx, smap, mcap, int(i), t, confirm=True)
            if sc is None:
                continue
            fw = _fwd(P, int(i), t)
            if not fw:
                continue
            n_ev += 1
            glue = D.ma_glue(P, int(i), t)
            rec = dict(fw)

            # ① 全候选（对照基线）
            push("全候选(涨≥%.0f%%)" % a.min_chg, rec)
            # ② 打分档
            tot = sc["adj"]
            push("打分≥8" if tot >= 8 else ("打分6-7" if tot >= 6 else "打分≤5"), rec)
            # ③ 命中线（方案 §3.3：≥8 且 情绪≥3）
            good = tot >= 8 and sc["emo"] >= 3 and not sc["veto"]
            if good:
                push("★好节点(≥8且情绪≥3)", rec)
            prem = rec.get("open_prem", np.nan)
            cheap_open = np.isfinite(prem) and prem <= 1.0        # 不打高开（唯一能控的成本）
            if good and cheap_open:
                push("★好节点 + 开盘溢价≤1%", rec)
            if sc["true_dragon"] and cheap_open:
                push("🐉真龙头 + 开盘溢价≤1%", rec)
                if phase != "主升":
                    push("🐉真龙头+低开 + 非主升期", rec)
            # ④ 身份
            push(sc["kind"], rec)
            if sc["true_dragon"]:
                push("🐉真龙头", rec)
            # ⑤ 一字板否决样本（供验证「连续一字无换手=踩踏」）
            if sc["veto"]:
                push("一字板否决(连板≥2且振幅≤1.5%)", rec)
            # ⑥ 情绪周期
            push("情绪·%s" % phase, rec)
            # ⑦ 连板梯队
            st = sc["streak"]
            push("连板·%s" % ("0板" if st == 0 else ("1板" if st == 1 else ("2板" if st == 2 else "3板+"))), rec)
            # ⑧ 均线粘合对照（用户：纯粘合很难选）
            if np.isfinite(glue) and glue <= 4.0:
                push("均线粘合≤4%(只看粘合)", rec)
                if tot >= 6:
                    push("粘合≤4% + 打分≥6", rec)
                if phase == "主升":
                    push("情绪主升 + 粘合≤4%", rec)
                else:
                    push("粘合≤4% + 非主升期", rec)
            # ⑨ 组合：周期 × 身份（方案「先定天花板，再定人选」）
            if phase == "主升":
                if sc["true_dragon"]:
                    push("情绪主升 + 真龙头", rec)
                if st >= 1:
                    push("情绪主升 + 有板(≥1板)", rec)

    # ── 汇总 ──
    order = ["全候选(涨≥%.0f%%)" % a.min_chg, "打分≤5", "打分6-7", "打分≥8",
             "★好节点(≥8且情绪≥3)", "★好节点 + 开盘溢价≤1%",
             "🐉真龙头", "🐉真龙头 + 开盘溢价≤1%", "空间龙(高度板)", "备选", "跟风",
             "一字板否决(连板≥2且振幅≤1.5%)",
             "连板·0板", "连板·1板", "连板·2板", "连板·3板+",
             "均线粘合≤4%(只看粘合)", "粘合≤4% + 打分≥6",
             "情绪·冰点", "情绪·修复", "情绪·主升", "情绪·高潮", "情绪·分歧", "情绪·退潮",
             "情绪主升 + 真龙头", "情绪主升 + 有板(≥1板)", "情绪主升 + 粘合≤4%",
             "粘合≤4% + 非主升期", "🐉真龙头+低开 + 非主升期"]
    keys = [k for k in order if k in buckets] + [k for k in buckets if k not in order]
    rows = []
    for k in keys:
        b = buckets[k]
        rows.append({
            "bucket": k,
            "prem": stat(b["prem"]),
            "r1": stat(b["r1"]), "r3": stat(b["r3"]), "r5": stat(b["r5"]),
            "ideal5": stat(b["ideal5"]),
            "mdd5": stat(b["mdd5"]),
        })

    def line(r):
        r1, r3, r5, pr = r["r1"], r["r3"], r["r5"], r["prem"]
        return ("%-28s n=%-6d 次日开盘溢价%+6.2f%% | T+1 %+6.2f%%(胜%4.1f%%) | "
                "T+3 %+6.2f%%(胜%4.1f%%) | T+5 %+6.2f%%(胜%4.1f%% 盈亏比%s) | 理想T+5 %+6.2f%% | 期內最低%+6.2f%%"
                % (r["bucket"], r5["n"],
                   pr.get("mean", 0), r1.get("mean", 0), r1.get("win", 0),
                   r3.get("mean", 0), r3.get("win", 0),
                   r5.get("mean", 0), r5.get("win", 0), r5.get("pl"),
                   r["ideal5"].get("mean", 0), r["mdd5"].get("mean", 0)))

    print("\n" + "=" * 150)
    print("🐉 龙头节点 · 短线回测（买=T+1开盘，卖=T+N收盘）  %s ~ %s  事件 %d"
          % (P.dates[t0], P.dates[-1], n_ev))
    print("=" * 150)
    for r in rows:
        print(line(r))
    print("=" * 150)

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    payload = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "start": P.dates[t0], "end": P.dates[-1], "events": n_ev,
               "universe": len(P.codes), "rows": rows}
    try:
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        print("落盘 → %s" % OUT_JSON)
    except Exception as e:
        print("落盘失败:", e)
    if a.json:
        print(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
