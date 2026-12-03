# -*- coding: utf-8 -*-
"""
高控盘态图表（2026-09-30）
================================================================================
画「高控盘态」对比图（呼应 花博财经 视频里的 K 线对比）：
  - 上图：近 120 日蜡烛 + 主力成本线(橙虚) + 主成本线(紫点) + 现价/MA 标注
  - 下图：成交量（红涨绿跌）
  - 标题：控盘标签 + 加减分 + 关键特征（换手/振幅/OBV/获利/套牢/机构数）
用途：对「四周期+ETF全行业+ETFtop5」并集里的票，逐一生成「是不是主力在控盘」的可视化。
依赖：smalltools/_chip_dist（筹码）、smalltools/_control_identify（分类）。
用法：
  python control_chart.py sz000651          # 单只
  python control_chart.py                   # 批量画并集（data/_control_identify.jsonl）
输出：data/control_charts/<code>.png
"""
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.font_manager as _fm

for _fp in ("C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/msyh.ttc",
           "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"):
    if os.path.exists(_fp):
        _fm.fontManager.addfont(_fp)
        plt.rcParams["font.sans-serif"] = ["SimHei", "WenQuanYi Zen Hei", "DejaVu Sans"]
        break
plt.rcParams["axes.unicode_minus"] = False

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from signals import chip_dist as _chip_dist # noqa: E402
from node import control_identify as ci # noqa: E402


def _draw(code, store, snap, inst, out_dir):
    k = store.get(code)
    if not isinstance(k, dict) or not k.get("snaps"):
        return None
    s = k["snaps"][-120:]
    n = len(s)
    closes = [b["close"] for b in s]
    dates = [b["date"][5:] for b in s]
    r = ci.classify(code, store, snap, inst)
    if not r:
        return None
    fig, ax = plt.subplots(2, 1, figsize=(12, 6.2),
                           gridspec_kw={"height_ratios": [3.2, 1]})
    # 蜡烛
    for i, b in enumerate(s):
        up = b["close"] >= b["open"]
        c = "#c62828" if up else "#1b7a3d"
        ax[0].plot([i, i], [b["low"], b["high"]], color=c, lw=0.6)
        ax[0].plot([i - 0.32, i + 0.32], [b["open"], b["open"]], color=c, lw=1.4)
        ax[0].plot([i - 0.32, i + 0.32], [b["close"], b["close"]], color=c, lw=1.4)
    ax[0].plot(range(n), closes, color="#888", lw=0.5)
    # 筹码线
    try:
        chip = _chip_dist.compute(s)
        if chip.get("avg_cost"):
            ax[0].axhline(chip["avg_cost"], color="orange", ls="--", lw=1.1,
                          label="主力成本 %.2f" % chip["avg_cost"])
        if chip.get("main_cost"):
            ax[0].axhline(chip["main_cost"], color="purple", ls=":", lw=1.1,
                          label="主成本 %.2f" % chip["main_cost"])
    except Exception:
        pass
    ax[0].set_xticks(range(0, n, 20))
    ax[0].set_xticklabels([dates[i] for i in range(0, n, 20)])
    d = r["score_delta"]
    sd = ("+%d" % d) if d >= 0 else str(d)
    ax[0].set_title("%s %s | %s %s | 换手%.2f%% 振幅%.1f%% OBV%+.1f 获利%s 套牢%s 机构%d"
                    % (r["name"], code, r["label"], sd, r["avg_turn"], r["amp20"],
                       r["obv_slope"], r["profit"], r["trapped"], r["n_fund"]),
                    fontsize=10)
    ax[0].legend(loc="upper left", fontsize=8)
    ax[0].grid(alpha=0.25)
    # 量
    cols = ["#c62828" if b["close"] >= b["open"] else "#1b7a3d" for b in s]
    ax[1].bar(range(n), [b.get("volume", 0) for b in s], color=cols, width=0.7)
    ax[1].set_xticks(range(0, n, 20))
    ax[1].set_xticklabels([dates[i] for i in range(0, n, 20)])
    ax[1].set_title("成交量（红涨绿跌）", fontsize=9)
    fn = os.path.join(out_dir, "%s.png" % code)
    fig.tight_layout()
    fig.savefig(fn, dpi=110)
    plt.close(fig)
    return fn


def main():
    store, snap, inst, pool = ci._load()
    out_dir = os.path.join(ROOT, "data", "control_charts")
    os.makedirs(out_dir, exist_ok=True)
    arg = sys.argv[1] if len(sys.argv) > 1 else None
    if arg:
        fn = _draw(arg, store, snap, inst, out_dir)
        print("→", fn if fn else "无法绘制(%s)" % arg)
        return
    rows = []
    if os.path.exists(os.path.join(ROOT, "data", "_control_identify.jsonl")):
        with open(os.path.join(ROOT, "data", "_control_identify.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(l) for l in f if l.strip()]
    else:
        rows = [{"code": c} for c in ci._union_codes()]
    done = 0
    for r in rows:
        if _draw(r["code"], store, snap, inst, out_dir):
            done += 1
    print("批量绘制 %d 张 → %s" % (done, out_dir))


if __name__ == "__main__":
    main()
