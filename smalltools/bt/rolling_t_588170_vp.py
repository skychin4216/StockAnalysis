# -*- coding: utf-8 -*-
"""588170 滚动做T × 分时量价四象限 回测（2026-12-25）。

数据：data/minute_history/20261217/18/23/24.json + 当日 minute_export（实际仅 4 个交易日）。
口径（1 分钟事件驱动，无未来函数）：
  · 反T：锚定当日开盘价（09:30 首分钟 open，无未来函数），高抛价 = 锚 + step/2，
    成交后回落至 高抛价 - step 买回；每日最多 3 轮、窗口 09:30~14:30；
    窗口内未回落买回 → 14:45 后首根（或收盘）强制买回。
  · 费用：ETF 单边万 3、单笔最低 6 元（2×max(6, qty×px×0.0003)）。
  · A 基线：无任何量价过滤。
  · B 量价闸：盘中逐分钟用「截至当时」的最近 30 分钟窗算四象限
    （量比 vs 当日均量、窗涨跌、当日区间分位）：
      - 买回时 放量下跌 且 高位/中位 → 暂不低吸（防接飞刀），等象限转好或尾盘；
      - 高抛时 缩量拉升 且 低位 → 暂缓高抛（后 30m 统计延续上涨）；
    其余情况与基线相同。
输出 data/stats_archive/rolling_t_588170_vp.json。
用法：python smalltools/bt/rolling_t_588170_vp.py
"""
from __future__ import print_function

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from intraday_vp_quadrant import load_days, classify  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "rolling_t_588170_vp.json")
CODE_KEYS = ("588170.SH", "588170")
QTY = 20000
STEPS = [0.004, 0.006, 0.008, 0.010, 0.012, 0.015]
MAX_ROUNDS = 3
FEE_RATE = 0.0003
FEE_MIN = 6.0


def load_focus():
    """返回 [(day, bars)]，仅 588170，按日期升序。"""
    out = []
    for day, by in load_days():
        bars = None
        for k in CODE_KEYS:
            if by.get(k):
                bars = by[k]
                break
        if bars:
            out.append((day, sorted(bars, key=lambda x: x["t"])))
    return out


def quad_at(bars, i):
    """截至第 i 根分钟线的最近 30 分钟窗四象限 + 当日区间分位（无未来数据）。"""
    prev = bars[: i + 1]
    if len(prev) < 8:
        return None
    day_avg = sum(b["v"] for b in prev) / len(prev)
    if day_avg <= 0:
        return None
    win = prev[-30:]
    vr = (sum(b["v"] for b in win) / len(win)) / day_avg
    chg = (win[-1]["c"] - win[0]["c"]) / win[0]["c"] * 100.0 if win[0]["c"] else 0.0
    hi = max(b["h"] for b in prev)
    lo = min(b["l"] for b in prev)
    pos = (win[-1]["c"] - lo) / (hi - lo) if hi > lo else 0.5
    label = classify(vr, chg)
    bucket = "高位" if pos >= 0.7 else ("低位" if pos <= 0.3 else "中位")
    return {"label": label, "bucket": bucket, "vr": round(vr, 2),
            "chg": round(chg, 2), "pos": round(pos, 2)}


def round_fee(qty, px):
    return 2.0 * max(FEE_MIN, qty * px * FEE_RATE)


def simulate_day(bars, step, use_vp):
    """单日模拟：返回 (pnl, rounds, forced, blocked_buy, deferred_sell)。"""
    if len(bars) < 60:
        return 0.0, 0, 0, 0, 0
    anchor = float(bars[0]["o"])
    if anchor <= 0:
        return 0.0, 0, 0, 0, 0
    pnl = 0.0
    rounds = forced = blocked = deferred = 0
    sold = False
    sell_px = 0.0
    sell_i = -1
    for i, b in enumerate(bars):
        hhmm = b["hhmm"]
        if not sold:
            if rounds >= MAX_ROUNDS or hhmm > 1430:
                continue
            target_sell = round(anchor + step / 2.0, 3)
            if b["h"] < target_sell:
                continue
            if use_vp:
                q = quad_at(bars, i)
                if q and q["label"] == "缩量拉升" and q["bucket"] == "低位":
                    deferred += 1
                    continue
            sold = True
            sell_px = target_sell
            sell_i = i
            continue
        if i <= sell_i:
            continue
        target_buy = round(sell_px - step, 3)
        hit = b["l"] <= target_buy
        tail = hhmm >= 1445 or i == len(bars) - 1
        if hit and use_vp:
            q = quad_at(bars, i)
            if q and q["label"] == "放量下跌" and q["bucket"] != "低位":
                blocked += 1
                hit = False
        if hit:
            fee = round_fee(QTY, target_buy)
            pnl += (sell_px - target_buy) * QTY - fee
            rounds += 1
            anchor = target_buy
            sold = False
        elif tail:
            px = float(b["c"])
            fee = round_fee(QTY, px)
            pnl += (sell_px - px) * QTY - fee
            rounds += 1
            forced += 1
            anchor = px
            sold = False
    return pnl, rounds, forced, blocked, deferred


def run_variant(focus, step, use_vp):
    total = 0.0
    n_rounds = n_forced = n_blocked = n_deferred = 0
    by_day = []
    for day, bars in focus:
        pnl, r, f, bl, df = simulate_day(bars, step, use_vp)
        total += pnl
        n_rounds += r
        n_forced += f
        n_blocked += bl
        n_deferred += df
        by_day.append({"day": day, "pnl": round(pnl, 1), "rounds": r,
                       "forced": f, "blocked_buy": bl, "deferred_sell": df})
    days = len(focus)
    return {
        "step": step, "lot": QTY, "days": days,
        "rounds": n_rounds, "forced": n_forced,
        "blocked_buy": n_blocked, "deferred_sell": n_deferred,
        "total_yuan": round(total, 1),
        "per_day_yuan": round(total / max(1, days), 1),
        "rounds_per_day": round(n_rounds / max(1, days), 2),
        "forced_rate": round(100.0 * n_forced / n_rounds, 1) if n_rounds else 0.0,
        "by_day": by_day,
    }


def main():
    focus = load_focus()
    days = [d for d, _ in focus]
    variants = {}
    for step in STEPS:
        key = "%.3f" % step
        variants[key] = {
            "baseline": run_variant(focus, step, False),
            "vp_gate": run_variant(focus, step, True),
        }
    # 汇总对照：选基线最佳 step 看量价闸差异
    best_key = max(STEPS, key=lambda s: variants["%.3f" % s]["baseline"]["total_yuan"])
    bk = "%.3f" % best_key
    doc = {
        "asof": time.strftime("%Y-%m-%d %H:%M:%S"),
        "code": "588170",
        "source": "data/minute_history/20261217,18,23,24.json (+minute_export)",
        "days": days,
        "caliber": "1m 事件驱动反T：锚定当日开盘，高抛=开盘+step/2 → 回落 高抛-step 买回；"
                   "每日≤3轮、窗口09:30~14:30、14:45后未回落强平；qty=%d；"
                   "费=2×max(6, qty×px×0.0003)" % QTY,
        "vp_rules": "买回：放量下跌·高位/中位 → 暂不低吸；高抛：缩量拉升·低位 → 暂缓高抛",
        "steps": ["%.3f" % s for s in STEPS],
        "variants": variants,
        "best_step": bk,
        "summary": {
            "baseline": variants[bk]["baseline"],
            "vp_gate": variants[bk]["vp_gate"],
            "delta_yuan": round(variants[bk]["vp_gate"]["total_yuan"]
                                - variants[bk]["baseline"]["total_yuan"], 1),
        },
        "caveat": "仅 588170 4 个交易日分钟线（12/17 10:58 起、12/23 到 14:47），"
                  "样本极小；结论只作方向参考，不能据此调参。",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("588170 4 天 %s，qty=%d" % (",".join(days), QTY))
    print("step   基线总/轮  量价闸总/轮  前后笔数(闸/缓)  强平")
    for s in STEPS:
        k = "%.3f" % s
        a, b = variants[k]["baseline"], variants[k]["vp_gate"]
        print("  %-5s %7.1f/%-2d  %7.1f/%-2d   %d/%d  A%d B%d"
              % (k, a["total_yuan"], a["rounds"], b["total_yuan"], b["rounds"],
                 b["blocked_buy"], b["deferred_sell"], a["forced"], b["forced"]))
    s = doc["summary"]
    print("最佳基线 step=%s：基线 %.1f 元 → 量价闸 %.1f 元（差 %+.1f 元）"
          % (bk, s["baseline"]["total_yuan"], s["vp_gate"]["total_yuan"], s["delta_yuan"]))
    print("输出 →", OUT)


if __name__ == "__main__":
    main()
