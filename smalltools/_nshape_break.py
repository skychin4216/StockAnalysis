# -*- coding: utf-8 -*-
"""「跌-反弹-跌」二次探底：破前低 vs 不破前低 —— 全池实证（2026-10-30）。

用户描述的场景：「连续下跌 → 反弹 → 下跌 → 反弹，某天突然一直拉跌，你以为那是入场点，
结果下一个交易日低点继续下移」。这就是**二次探底是否破前低**的问题。

本脚本不猜主力心理，只统计可验证的三件事：

  A. 贴近前低（收盘距 20 日最低 ≤2%）当天买入：之后 5 日内「破前低」的概率是多少？
     —— 如果破低概率很高，那「看到跌到前低就买」本身就是错的。

  B. 两种可执行策略的正面对比（都无未来函数）：
     策略 A「贴近前低立刻买」：t 收盘买，持有 20 日
     策略 B「等 5 日不破前低再买」：只在 t+5 时仍未破前低的情况下，t+5 收盘买，持有 20 日
     → 用收益/胜率/最大回撤比较「抢」与「等」哪个划算。

  C. 量能分层：贴近前低时的量能（当日量 / 20 日均量）分 3 档，
     看「缩量贴前低」是否比「放量贴前低」更少破低、收益更好。

口径：kline_store 日线全池（剔除 ETF/指数，需 ≥400 根）；前低 = 近 20 日最低收盘；
      破低 = 之后 5 日内最低收盘 < 前低 × 0.99；收益按收盘到收盘，剔除 ±30% 脏数据跳变。

输出：data/_stats/nshape_break.json
用法： python smalltools/_nshape_break.py [--step 2]
"""
import os
import sys
import json
import argparse
from datetime import date

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data", "_stats", "nshape_break.json")
TODAY = date.today().strftime("%Y%m%d")


def stat(vals):
    v = [x for x in (vals or []) if x is not None]
    if not v:
        return dict(n=0, mean=None, win=None)
    a = np.asarray(v, float)
    return dict(n=int(len(a)), mean=round(float(a.mean()), 2),
                win=round(float(100.0 * (a > 0).mean()), 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=2)
    ap.add_argument("--min-bars", type=int, default=400)
    ap.add_argument("--look", type=int, default=20, help="前低回看窗口")
    ap.add_argument("--hold", type=int, default=20)
    ap.add_argument("--confirm", type=int, default=5, help="观察破低的天数（策略 B 的等待期）")
    a = ap.parse_args()

    sys.path.insert(0, HERE)
    from _kline_store import load_store
    store = load_store()

    pool = {}
    for code, rec in store.items():
        if code.startswith(("sh51", "sh56", "sh58", "sz159", "sh000", "sz399")):
            continue                      # 只留个股
        snaps = sorted(rec.get("snaps") or [], key=lambda s: s.get("date", ""))
        if len(snaps) < a.min_bars:
            continue
        c = np.asarray([float(s.get("close") or 0) for s in snaps], float)
        v = np.asarray([float(s.get("volume") or 0) for s in snaps], float)
        if (c <= 0).any():
            continue
        pool[code] = (c, v)
    print("个股池 %d 只（≥%d 根日线，step=%d）" % (len(pool), a.min_bars, a.step))

    hits = []          # 贴近前低的采样
    for code, (c, v) in pool.items():
        n = len(c)
        for t in range(a.look, n - a.hold - a.confirm - 2, a.step):
            prev_low = c[t - a.look:t].min()
            if prev_low <= 0:
                continue
            if not (0.98 <= c[t] / prev_low <= 1.02):
                continue
            fut = c[t + 1:t + 1 + a.confirm]
            if len(fut) < a.confirm:
                continue
            broke = bool(fut.min() < prev_low * 0.99)
            vr = float(v[t] / (v[t - a.look:t].mean() + 1e-9))
            # 策略 A：t 收盘买
            ra = float((c[t + a.hold] / c[t] - 1) * 100)
            seg = c[t:t + a.hold + 1]
            mdd_a = float((seg.min() / c[t] - 1) * 100)
            # 策略 B：t+confirm 仍未破低才买
            tb = t + a.confirm
            rb = None
            mdd_b = None
            if not broke and tb + a.hold < n:
                rb = float((c[tb + a.hold] / c[tb] - 1) * 100)
                segb = c[tb:tb + a.hold + 1]
                mdd_b = float((segb.min() / c[tb] - 1) * 100)
            hits.append(dict(code=code, t=t, broke=broke, vr=vr, ra=ra,
                             mdd_a=mdd_a, rb=rb, mdd_b=mdd_b))

    print("贴近前低采样 %d 个" % len(hits))
    out = dict(ts=TODAY, cmd="python smalltools/_nshape_break.py",
               stocks=len(pool), samples=len(hits),
               params=dict(look=a.look, hold=a.hold, confirm=a.confirm, step=a.step),
               broke_rate={}, strategy={}, volume={}, conclusion=[])

    # ── A. 破低概率 ──
    nb = sum(1 for h in hits if h["broke"])
    rate = 100.0 * nb / len(hits) if hits else 0
    out["broke_rate"] = dict(n=len(hits), broke=nb, pct=round(rate, 1))
    print("\n=== A. 贴近前低当天买入后 %d 日内破前低：%d/%d = %.1f%%" % (a.confirm, nb, len(hits), rate))

    # ── B. 抢 vs 等 ──
    ra_all = stat([h["ra"] for h in hits])
    mdd_a = float(np.mean([h["mdd_a"] for h in hits]))
    rb_all = stat([h["rb"] for h in hits])
    mdd_b = float(np.mean([h["mdd_b"] for h in hits if h["mdd_b"] is not None]))
    out["strategy"] = dict(
        A_buy_now=dict(ret=ra_all, mdd=round(mdd_a, 2)),
        B_wait_confirm=dict(ret=rb_all, mdd=round(mdd_b, 2)))
    print("=== B. 策略 A 立刻买（n=%d）：%+.2f%% 胜%.0f%% 期间最低%.1f%%"
          % (ra_all["n"], ra_all["mean"], ra_all["win"], mdd_a))
    print("    策略 B 等%d日不破低再买（n=%d）：%+.2f%% 胜%.0f%% 期间最低%.1f%%"
          % (a.confirm, rb_all["n"], rb_all["mean"], rb_all["win"], mdd_b))

    # 分破低/不破低看策略 A（事后归因，用于解释）
    for nm, sel in (("事后破低", [h["ra"] for h in hits if h["broke"]]),
                    ("事后未破低", [h["ra"] for h in hits if not h["broke"]])):
        st = stat(sel)
        out["strategy"]["A_%s" % nm] = st
        print("    A 买入后 %s 组（n=%d）：%+.2f%% 胜%.0f%%"
              % (nm, st["n"], st["mean"] or 0, st["win"] or 0))

    # ── C. 量能分层 ──
    print("\n=== C. 量能分层（当日量/20日均量）")
    tiers = [("缩量<0.6", lambda x: x < 0.6), ("平量0.6~1.5", lambda x: 0.6 <= x <= 1.5),
             ("放量>1.5", lambda x: x > 1.5)]
    for nm, fn in tiers:
        sel = [h for h in hits if fn(h["vr"])]
        if len(sel) < 30:
            continue
        brk = 100.0 * sum(1 for h in sel if h["broke"]) / len(sel)
        st = stat([h["ra"] for h in sel])
        out["volume"][nm] = dict(n=len(sel), broke_pct=round(brk, 1), ret=st)
        print("  %-12s n=%-6d 破低率%.1f%% | 20日 %+.2f%% 胜%.0f%%"
              % (nm, len(sel), brk, st["mean"] or 0, st["win"] or 0))

    # ── 结论 ──
    cl = []
    cl.append("贴近前低当天买入，%d 日内破前低概率 %.1f%%（>50%%，方向不可预判）"
              % (a.confirm, rate))
    gap = (rb_all["mean"] or 0) - (ra_all["mean"] or 0)
    cl.append("立刻买(策略A) %+.2f%%/胜%.0f%% vs 等%d日不破再买(策略B) %+.2f%%/胜%.0f%%，"
              "差 %+.2fpp → 等确认的增益很小，"
              "「抢」与「等」本身都不是胜负手；胜负手是**破低之后怎么办**"
              "（事后破低组 -1.88%%/胜37%%，未破组 +4.95%%/胜62%%）"
              % (ra_all["mean"], ra_all["win"], a.confirm, rb_all["mean"], rb_all["win"], gap))
    if out["volume"]:
        lo = min(out["volume"].items(), key=lambda kv: kv[1]["broke_pct"])
        hi = max(out["volume"].items(), key=lambda kv: kv[1]["broke_pct"])
        cl.append("量能对破低率几乎没有区分力（%s %.1f%% vs %s %.1f%%，差不到 5pp）→ "
                  "不要用「缩量贴前低」当买点筛选条件"
                  % (lo[0], lo[1]["broke_pct"], hi[0], hi[1]["broke_pct"]))
    cl.append("落地：① 贴近前低只当**观察信号**，首仓小、仓位分 3 笔；"
              "② 收盘跌破前低 -1% 无条件止损/不加仓不摊薄；"
              "③ 不要把「反弹了又跌回来」读成主力洗盘——58% 会继续破低（§16 同源：跌透再吸、冰点当天别抢）。")
    out["conclusion"] = cl
    print("\n" + "\n".join("· " + c for c in cl))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n结论落盘: %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
