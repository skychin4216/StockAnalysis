# -*- coding: utf-8 -*-
"""三类买点右侧入场确认 A/B 形态回测 + 满仓滚动自适应放弃阈值分档表（2026-12-27）。

输出 data/stats_archive/right_confirm_bt.json；对应手册 §257.8。
口径：
  · 中阳线日 D0 = 近5日内有左侧买点 + 上证中阳(>=1.0%收阳) + 放量(量比>=1.0且多数指数>=1.2)；
  · D1 入场确认 A = 缩量小阴冲高回落（实体<=0.8%、量<=中阳量×0.85、high>中阳收盘）；
  · D1 入场确认 B = 放量低开探底回升暴力洗盘（平/低开、无冲高、下探后拉回、量>=中阳量）。
  · 全部只用 D1 及之前数据，无未来函数；前向收益按 D1 收盘起算。
"""
from __future__ import annotations

import json
import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

OUT = os.path.join(ROOT, "data", "stats_archive", "right_confirm_bt.json")


def _mean(v):
    v = [x for x in v if x is not None]
    return round(statistics.mean(v), 3) if v else None


def _win(v):
    v = [x for x in v if x is not None]
    return round(100.0 * sum(1 for x in v if x > 0) / len(v), 1) if v else None


def main():
    from market import buy_point_signal as B
    from qmt import qmt_order_monitor as QM

    st = B.read_store()
    f = B.compute_flags(st, recent_bars=0)
    cal = f["calendar"]
    feats = f["features"]
    sh = feats["sh000001"]["map"]
    left = f["left"]
    right = f["right"]
    mkt = f["market"]

    def fwd(day, n):
        try:
            i = cal.index(day)
        except ValueError:
            return None
        return (sh[cal[i + n]]["close"] / sh[day]["close"] - 1.0) * 100.0 if i + n < len(cal) else None

    def pool_fwd(day, n):
        try:
            i = cal.index(day)
        except ValueError:
            return None
        if i + n >= len(cal):
            return None
        return sum(mkt[d]["avg"] for d in cal[i + 1:i + n + 1] if d in mkt)

    groups = {"BASE": [], "A": [], "B": [], "NEITHER": []}
    for d in cal:
        r = right.get(d) or {}
        if not (r.get("left_within") and r.get("mid_yang") and r.get("vol_ok")):
            continue
        try:
            d1 = cal[cal.index(d) + 1]
        except IndexError:
            continue
        y, c = sh[d], sh[d1]
        entity = (c["open"] - c["close"]) / y["close"] * 100.0 if c["close"] < c["open"] else 0.0
        a_ok = (c["close"] < c["open"] and entity <= B.RIGHT_CONFIRM_A_ENTITY_MAX
                and c["vol"] <= y["vol"] * B.RIGHT_CONFIRM_A_VOL_MAX and c["high"] > y["close"])
        b_ok = (c["close"] < c["open"] and c["open"] <= y["close"] * B.RIGHT_CONFIRM_B_OPEN_MAX
                and c["high"] <= y["close"] * B.RIGHT_CONFIRM_B_HIGH_MAX
                and c["low"] < c["open"] * B.RIGHT_CONFIRM_B_LOW_MAX
                and c["close"] > c["low"] * B.RIGHT_CONFIRM_B_REBOUND_MIN
                and c["vol"] >= y["vol"] * B.RIGHT_CONFIRM_B_VOL_MIN)
        k = "A" if a_ok else ("B" if b_ok else "NEITHER")
        row = {"d0": d, "d1": d1, "kind": k, "entity_pct": round(entity, 2),
               "vol_ratio_yang": round(c["vol"] / max(1, y["vol"]), 2)}
        for n in (1, 3, 5):
            row["f%d" % n] = fwd(d1, n)
            row["p%d" % n] = pool_fwd(d1, n)
        groups["BASE"].append(row)
        groups[k].append(row)

    tbl = {}
    for k, rows in groups.items():
        tbl[k] = {
            "n": len(rows),
            "sh_d1_mean": _mean([r["f1"] for r in rows]),
            "sh_d1_win": _win([r["f1"] for r in rows]),
            "sh_d3_mean": _mean([r["f3"] for r in rows]),
            "sh_d3_win": _win([r["f3"] for r in rows]),
            "sh_d5_mean": _mean([r["f5"] for r in rows]),
            "pool5_cum": _mean([r["p5"] for r in rows]),
        }

    # 四大指数任一满足的确认日频率（与生产 right_confirm_map 一致）
    rc = f.get("right_confirm") or {}
    rc_days = [(d, rc[d].get("kinds") or []) for d in cal if (rc.get(d) or {}).get("ok")]
    by_kind = {"A": 0, "B": 0}
    for _d, kinds in rc_days:
        for k in kinds:
            if k.startswith("A"):
                by_kind["A"] += 1
            elif k.startswith("B"):
                by_kind["B"] += 1

    # 满仓滚动自适应放弃阈值分档（588170 用单票手动 4tick；其余自动）
    cfg = {"full_roll_abandon_mode": "auto",
           "full_roll_abandon_by_code": {"588170": {"mode": "ticks", "ticks": 4, "cap_ticks": 1}}}
    samples = []
    for code, px in (("sh588170", 0.706), ("sh512880", 0.961), ("sh510300", 3.99),
                     ("sh601398", 9.0), ("sh600519", 1531.44)):
        r = QM.adaptive_abandon_threshold(code, px, cfg)
        samples.append({"code": code, "price": px, "tick": r["tick"],
                        "amp20_yuan": round(r["amp20"], 4), "abandon_ticks": r["ticks"],
                        "abandon_yuan": r["yuan"], "abandon_pct": round(r["pct"], 2),
                        "cap_ticks": r["cap_ticks"], "cap_price": r["cap_price"],
                        "source": r["source"]})

    doc = {
        "date": "2026-12-27",
        "method": "三类买点右侧确认 A/B 形态回测（上证中阳 D0 后 D1 入场确认）+ 满仓滚动自适应阈值分档",
        "rules": {
            "A_缩量小阴冲高回落": "实体<=0.8%、量<=中阳量×0.85、high>中阳收盘",
            "B_放量低开探底回升": "平/低开<=1.003×中阳收、high<=1.015×中阳收、low<开盘×0.990、close>low×1.003、量>=中阳量",
        },
        "sh_groups": tbl,
        "four_index_confirm_days": len(rc_days),
        "four_index_kind_hits": by_kind,
        "recent_confirm_examples": rc_days[-8:],
        "adaptive_abandon_samples": samples,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fo:
        json.dump(doc, fo, ensure_ascii=False, indent=2)
    print("saved:", OUT)
    for k, v in tbl.items():
        print("%-8s n=%3d  D1 %+.2f%%(%s%%)  D3 %+.2f%%  D5 %+.2f%%  pool5 %+.2f%%" % (
            k, v["n"], v["sh_d1_mean"] or 0, v["sh_d1_win"], v["sh_d3_mean"] or 0,
            v["sh_d5_mean"] or 0, v["pool5_cum"] or 0))
    print("four_index_confirm_days:", len(rc_days), by_kind)


if __name__ == "__main__":
    main()
