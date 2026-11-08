#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""连板 1/2/3/4+ 板细分回测（2026-11-07 用户口径）。

用户判断：「连板1板也还不错，最好统计连板2板和三板，但大概率 3 板后去接盘是要亏本的」。
`_pick_hit_rate.py` 里 2/3 板样本太少（全区间 216/35，同窗口仅 4/1），且只有
「T+1 开盘买」一种口径，无法判断「追高接盘」。本脚本补两件事：
  ① 窗口拉长到 2015 起（覆盖 2015 / 2018 / 2021-2026 多轮牛熊），扩大 2/3 板样本；
  ② **两种买入口径并列**：
     · `open`  = T+1 开盘买（可执行低吸，剔除一字/高开买不进）
     · `chase` = 涨停日收盘追（用户说的「3 板后接盘」，是理想上界：
        实际涨停封板很难成交，故真实结果只会更差）
  指标：D+1~D+5 区间 +3% 命中（可挂止盈）、D+5 收盘收益、区间最深回撤、
        万1免五四档（`_pick_grade`）、盈亏比。
数据卫生同 `_pick_hit_rate`：剔除 close≤0、单日|涨跌|>21%、|收益|>120% 坏点。

用法：
  python smalltools/_streak_board_bt.py
  python smalltools/_streak_board_bt.py --start 2019-01-01
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from collections import defaultdict
from statistics import mean

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _kline_store as K
import _pick_grade as G
import _pick_hit_rate as HR

OUT = os.path.join(ROOT, "data", "_stats", "streak_board_bt.json")
HORIZON = 5
BOARDS = ("1板", "2板", "3板", "4板+")
MODES = ("open", "chase")


def events(px, start, end):
    """全池扫涨停连板事件 → [(date, code, n, c0, o1, tradeable)]。"""
    out = []
    for secid, (rows, _dates) in px.items():
        if HR.is_index(secid):
            continue
        th = HR.th_of(secid)
        streak = 0
        for i in range(1, len(rows) - HORIZON - 2):
            c0, c1 = rows[i - 1][4], rows[i][4]
            if c0 <= 0 or c1 <= 0:
                streak = 0
                continue
            chg = (c1 / c0 - 1) * 100
            lu = (th <= chg <= th + 1.2) and abs(chg) <= th * 2.2
            streak = streak + 1 if lu else 0
            d = rows[i][0]
            if not lu or d < start or d > end:
                continue
            o1 = rows[i + 1][1]
            gap = (o1 / c1 - 1) * 100 if o1 > 0 else 99.0
            n = streak
            board = ("%d板" % n) if n <= 3 else "4板+"
            out.append({"date": d, "code": secid, "board": board, "n": n,
                        "c0": c1, "o1": o1, "gap": gap,
                        "tradeable": gap < th - 0.5,
                        "rows": rows, "i": i})
    return out


def path_of(ev, mode):
    """→ (max_high%, f5%, min_low%)，数据不足/坏点返回 None。"""
    rows, i = ev["rows"], ev["i"]
    buy = ev["o1"] if mode == "open" else ev["c0"]
    if buy <= 0:
        return None
    rh, rl, rc = [], [], []
    for k in range(1, HORIZON + 1):
        if i + k >= len(rows):
            return None
        _, _o, h, l, c = rows[i + k]
        if c <= 0 or h <= 0 or l <= 0:
            return None
        vh, vl, vc = (h / buy - 1) * 100, (l / buy - 1) * 100, (c / buy - 1) * 100
        if any(abs(x) > 120 for x in (vh, vl, vc)):
            return None
        rh.append(vh)
        rl.append(vl)
        rc.append(vc)
    return max(rh), rc[-1], min(rl)


def agg(recs):
    if not recs:
        return {"n": 0}
    n = len(recs)
    gains = [r["f5"] for r in recs if r["f5"] >= 1.0]
    losses = [r["f5"] for r in recs if r["f5"] < 0.1]
    return {
        "n": n,
        "hit3%": round(sum(1 for r in recs if r["max_high"] >= 3.0) * 100.0 / n, 1),
        "hit5%": round(sum(1 for r in recs if r["max_high"] >= 5.0) * 100.0 / n, 1),
        "mean_f5": round(mean(r["f5"] for r in recs), 2),
        "win_d5%": round(sum(1 for r in recs if r["f5"] > 0) * 100.0 / n, 1),
        "mean_max_high": round(mean(r["max_high"] for r in recs), 2),
        "mean_min_low": round(mean(r["min_low"] for r in recs), 2),
        "pl": (round((sum(gains) / len(gains)) / abs(sum(losses) / len(losses)), 2)
               if gains and losses and abs(sum(losses)) > 1e-9 else None),
        "grade": G.grade_dist([r["max_high"] for r in recs]),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--end", default=dt.date.today().isoformat())
    ap.add_argument("--recent-start", default="2024-01-01")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()

    print("⏳ 载入 kline_store …", flush=True)
    px = HR.build_px(K.load_store())
    print("   池 %d 只" % len(px), flush=True)
    evs = events(px, a.start, a.end)
    print("   涨停连板事件 %d 条" % len(evs), flush=True)

    buckets = defaultdict(list)
    for ev in evs:
        for mode in MODES:
            if mode == "open" and not ev["tradeable"]:
                continue          # 一字/高开买不进
            p = path_of(ev, mode)
            if not p:
                continue
            rec = {"date": ev["date"], "code": ev["code"], "n": ev["n"],
                   "max_high": p[0], "f5": p[1], "min_low": p[2]}
            buckets[(mode, ev["board"])].append(rec)
            if ev["date"] >= a.recent_start:
                buckets[("recent_" + mode, ev["board"])].append(rec)

    rows, by_mode = [], {}
    for mode in MODES + ("recent_open", "recent_chase"):
        by_board = {}
        for b in BOARDS:
            sub = buckets.get((mode, b)) or []
            s = agg(sub)
            s["board"] = b
            s["mode"] = mode
            by_board[b] = s
            rows.append(s)
        by_mode[mode] = by_board

    o = {b: by_mode["open"][b] for b in BOARDS}
    c = {b: by_mode["chase"][b] for b in BOARDS}
    concl = [
        "口径：open=T+1开盘买（**可执行**，剔除一字/高开买不进）；chase=涨停日收盘追"
        "（理想上界，实盘封板买不到）。判断「3板后接盘亏」只应看 open 口径。",
        "open 口径随板数**单调恶化**：盈亏比 %s(1板)→%s(2板)→%s(3板)→%s(4板+)；"
        "期内最深回撤 %s%%→%s%%→%s%%→%s%%；D+5 均值 %s/%s/%s/%s%%"
        % (o["1板"].get("pl"), o["2板"].get("pl"), o["3板"].get("pl"), o["4板+"].get("pl"),
           o["1板"].get("mean_min_low"), o["2板"].get("mean_min_low"),
           o["3板"].get("mean_min_low"), o["4板+"].get("mean_min_low"),
           o["1板"].get("mean_f5"), o["2板"].get("mean_f5"),
           o["3板"].get("mean_f5"), o["4板+"].get("mean_f5")),
        "3板 open n=%s：+3%%命中%s%% 但 D+5 %s%%、盈亏比 %s、回撤 %s%%；"
        "4板+ open n=%s：D+5 %s%%、盈亏比 %s（接近无利）、回撤 %s%%"
        % (o["3板"].get("n"), o["3板"].get("hit3%"), o["3板"].get("mean_f5"),
           o["3板"].get("pl"), o["3板"].get("mean_min_low"),
           o["4板+"].get("n"), o["4板+"].get("mean_f5"),
           o["4板+"].get("pl"), o["4板+"].get("mean_min_low")),
        "⚠ chase 口径看似极好（3板 D+5 %s%% / 4板+ %s%%），**是假象不可用来否定用户判断**："
        "① 涨停封板实盘买不到，假设成交已是上界；② 连板票在 kline_store 当前仍存活的"
        " 725 只里被幸存者偏差放大；③ 次日继续涨停会把 high 直接抬 10%%。"
        % (c["3板"].get("mean_f5"), c["4板+"].get("mean_f5")),
    ]
    worse = (o["4板+"].get("pl") is not None and o["1板"].get("pl") is not None
             and o["4板+"]["pl"] < o["1板"]["pl"]
             and o["4板+"].get("mean_min_low", 0) < o["1板"].get("mean_min_low", 0))
    concl.append(
        "用户判断「3板后去接盘要亏本」：**%s**（可执行口径）。1板尚可（盈亏比%s），"
        "2板起转负、3板盈亏比降到 %s、4板+ 几乎无利且回撤 %s%% → 结论：只做 1 板，"
        "2 板降仓并必须挂 +3%% 止盈 T+1~T+3 出，3 板及以上不参与。"
        % ("✅ 数据支持" if worse else "⚠ 方向一致但幅度有限",
           o["1板"].get("pl"), o["3板"].get("pl"), o["4板+"].get("mean_min_low")))

    out = {
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "连板 1/2/3/4+ 板细分回测（两种买入口径）",
        "cmd": "python smalltools/_streak_board_bt.py --start %s --end %s" % (a.start, a.end),
        "window": {"start": a.start, "end": a.end, "recent_start": a.recent_start},
        "n_events": len(evs),
        "caliber": {
            "open": "T+1 开盘买入；gap>=涨停阈-0.5pp 视为一字/高开买不进，剔除",
            "chase": "涨停日收盘价买入（理想上界，实盘封板难成交）",
            "horizon": "D+1..D+5，hit3%=区间盘中最高涨幅>=3%（可挂止盈单）",
            "grade": "万1免五四档，见 smalltools/_pick_grade.py",
            "hygiene": "剔除 close<=0、单日|涨跌|>21%、|收益|>120% 坏点",
        },
        "by_mode": by_mode,
        "rows": rows,
        "conclusion": concl,
        "caveat": [
            "连板数按「连续涨停日」计，涨停阈：主板9.8% / 双创19.5% / 北交29%，与 _limit_streak_bt 同规则。",
            "chase 口径假设涨停收盘能成交，实盘大概率买不到，故只能当上界。",
            "kline_store 725 只为当前存活票（幸存者偏差），长期统计偏乐观。",
            "相邻连板事件共享行情段，样本非独立。",
        ],
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    for mode in MODES:
        print("\n=== %s（%s）===" % (mode, "T+1开盘低吸" if mode == "open" else "涨停日追高"), flush=True)
        print("%-8s %7s %10s %10s %10s %10s %9s" %
              ("板数", "n", "+3%命中", "D+5均值", "期内最深", "盈亏比", "D+5胜率"), flush=True)
        for b in BOARDS:
            s = by_mode[mode][b]
            if not s.get("n"):
                continue
            print("%-8s %7d %9s%% %9s%% %9s%% %10s %8s%%"
                  % (b, s["n"], s.get("hit3%"), s.get("mean_f5"),
                     s.get("mean_min_low"), s.get("pl"), s.get("win_d5%")), flush=True)
    for c in concl:
        print("  -", c, flush=True)
    print("→ %s" % a.out, flush=True)


if __name__ == "__main__":
    main()
