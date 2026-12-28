# -*- coding: utf-8 -*-
"""
SSA 混合策略 × OBV 闸门 · 买卖点可视化
=====================================
每只票一张 PNG，三行子图：
  ① 收盘价 + 基线（无 OBV 闸门）买卖点
  ② 收盘价 + pos20 闸门买卖点（标注买卖原因）
  ③ OBV + 20 日唐奇安通道（绿底 = pos20 > 0，即允许买入区间）

数据：data/_dct_kline_cache.json（日线）
输出：data/review_tables/ssa_obv_<code>.png
"""
import importlib.util
import json
import os
import sys

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

SPEC = importlib.util.spec_from_file_location("bt", os.path.join(HERE, "_ssa_hybrid_obv_backtest.py"))
bt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bt)

CACHE = os.path.join(ROOT, "data", "_dct_kline_cache.json")
OUT_DIR = os.path.join(ROOT, "data", "review_tables")
START = "2023-01-01"
END = "2026-12-31"

PREFER = ["000001", "600519", "002594", "300750", "000858", "601318", "600036", "000651"]


def load_bars(code, snaps):
    sel = [b for b in snaps if START <= b["date"] <= END]
    return [dict(date=b["date"].replace("-", ""), open=float(b["open"]), close=float(b["close"]),
                 volume=float(b.get("volume") or 0.0)) for b in sel]


def plot(code, name, bars, ts, tl, cy, obv, pos, trades_base, trades_pos20, total_base, total_pos20):
    n = len(bars)
    close = np.array([b["close"] for b in bars])
    x = np.arange(n)
    dates = [b["date"] for b in bars]

    fig, axes = plt.subplots(3, 1, figsize=(15, 11), sharex=True,
                             gridspec_kw={"height_ratios": [1.15, 1.15, 0.85]})
    fig.suptitle(f"{code} {name}  SSA混合(5/10:60) + OBV闸门  {dates[0][:4]}-{dates[0][4:6]} ~ "
                 f"{dates[-1][:4]}-{dates[-1][4:6]}", fontsize=14, fontweight="bold")

    def draw_trades(ax, trades, title, color_note):
        ax.plot(x, close, color="#333", lw=1.0, label="收盘价")
        for t in trades:
            c = "#d62728" if t["ret"] > 0 else "#2ca02c"
            ax.scatter(t["bi"], t["bp"], marker="^", s=70, color=c, zorder=5,
                       edgecolors="white", linewidths=0.6)
            ax.scatter(t["si"], t["sp"], marker="v", s=70, color=c, zorder=5,
                       edgecolors="white", linewidths=0.6)
        ax.set_ylabel("价格")
        ax.set_title(title, fontsize=11, loc="left")
        ax.grid(alpha=0.25, ls="--")
        handles = [Line2D([], [], color="#333", lw=1.0, label="收盘价"),
                   Line2D([], [], marker="^", ls="", color="#d62728", ms=7, label="买入(盈利单)"),
                   Line2D([], [], marker="v", ls="", color="#d62728", ms=7, label="卖出(盈利单)"),
                   Line2D([], [], marker="^", ls="", color="#2ca02c", ms=7, label="买入(亏损单)"),
                   Line2D([], [], marker="v", ls="", color="#2ca02c", ms=7, label="卖出(亏损单)")]
        ax.legend(handles=handles, loc="upper left", fontsize=8, ncol=3, framealpha=0.85)
        ax.text(0.995, 0.04, color_note, transform=ax.transAxes, ha="right", fontsize=9,
                bbox=dict(boxstyle="round", fc="white", ec="#bbb", alpha=0.9))

    draw_trades(axes[0], trades_base, "① 基线（无 OBV 闸门）", f"收益 {total_base:+.1f}%  "
                                                             f"{len(trades_base)} 笔")
    draw_trades(axes[1], trades_pos20, "② pos20 闸门（OBV 位于 20 日通道上半才允许买入）",
                f"收益 {total_pos20:+.1f}%  {len(trades_pos20)} 笔")

    # 标注 pos20 的买卖原因
    last = -10
    for t in trades_pos20:
        if t["bi"] - last > n * 0.035:
            axes[1].annotate(t["reason"], (t["bi"], t["bp"]), textcoords="offset points",
                             xytext=(0, 10), fontsize=7.5, color="#d62728", ha="center",
                             arrowprops=dict(arrowstyle="-", color="#d62728", lw=0.5, alpha=0.6))
            last = t["bi"]

    # OBV 通道
    ax3 = axes[2]
    obv_s = obv / 1e8
    hi = np.full(n, np.nan)
    lw_ = np.full(n, np.nan)
    for t in range(n):
        lo = max(0, t - 19)
        seg = obv[lo:t + 1]
        hi[t], lw_[t] = seg.max() / 1e8, seg.min() / 1e8
    ax3.plot(x, obv_s, color="#1f77b4", lw=1.0, label="OBV(亿)")
    ax3.plot(x, (hi + lw_) / 2, color="#9467bd", lw=0.9, ls="--", label="20日通道中位")
    ax3.fill_between(x, lw_, hi, color="#9467bd", alpha=0.12)
    ax3.fill_between(x, lw_, hi, where=(pos > 0), color="#2ca02c", alpha=0.22,
                     label="允许买入(pos20>0)")
    ax3.set_ylabel("OBV(亿股)")
    ax3.set_title("③ OBV 能量潮 + 20 日唐奇安通道", fontsize=11, loc="left")
    ax3.grid(alpha=0.25, ls="--")
    ax3.legend(loc="upper left", fontsize=8.5, framealpha=0.85)

    # x 轴按年打点
    ticks, labels = [], []
    for i, d in enumerate(dates):
        if d[4:6] == "01" and (not ticks or labels[-1] != d[:4]):
            ticks.append(i)
            labels.append(d[:4])
    axes[2].set_xticks(ticks)
    axes[2].set_xticklabels(labels)
    axes[2].set_xlabel("年份")

    fig.tight_layout(rect=[0, 0, 1, 0.97])
    path = os.path.join(OUT_DIR, f"ssa_obv_{code}.png")
    fig.savefig(path, dpi=130, facecolor="white")
    plt.close(fig)
    return path


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    raw = json.load(open(CACHE, encoding="utf-8"))
    codes = [c for c in PREFER if c in raw]
    if len(codes) < 4:
        codes += [c for c in sorted(raw) if c not in codes][:4 - len(codes)]

    for code in codes[:4]:
        name = raw[code].get("name", "")
        bars = load_bars(code, raw[code]["snaps"])
        if len(bars) < 300:
            print(f"跳过 {code}：仅 {len(bars)} 根")
            continue
        ts = bt.ema(bt.trend_cycle_at(bars, 5)[0], bt.SMOOTH)
        tl = bt.ema(bt.trend_cycle_at(bars, 10)[0], bt.SMOOTH)
        cy = bt.ema(bt.trend_cycle_at(bars, 60)[1], bt.SMOOTH)

        cl = np.array([b["close"] for b in bars])
        vol = np.array([b["volume"] for b in bars])
        obv = bt.obv_series(cl, vol)
        pos = bt.donchian_pos(obv, 20)
        gates = bt.build_gates(obv, pos)

        tb, eb, _ = bt.sim(bars, ts, tl, cy, None, None, None)
        g_cross, g_trough, g_exit = gates["pos20"]
        tp, ep, _ = bt.sim(bars, ts, tl, cy, g_cross, g_trough, g_exit)

        total_b = (eb[-1] / eb[0] - 1) * 100
        total_p = (ep[-1] / ep[0] - 1) * 100
        path = plot(code, name, bars, ts, tl, cy, obv, pos, tb, tp, total_b, total_p)
        print(f"{code} {name}: 基线 {total_b:+.1f}% ({len(tb)}笔) → pos20 {total_p:+.1f}% ({len(tp)}笔)  → {path}")


if __name__ == "__main__":
    main()
