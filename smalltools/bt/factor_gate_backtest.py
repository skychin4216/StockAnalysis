# -*- coding: utf-8 -*-
"""技术因子闸门回溯验证（用户 2026-09-24 ①+②）：
在 _low_win_recon 的「无未来函数 5日真实路径」框架上，新增两个技术面闸门候选因子：
  ① 距60日高回撤 dd60 = 入场收盘 / max(近60日收盘) - 1   （越负=越破位）
  ② 量比 vratio    = 入场成交量 / 近5日均量            （异常高=派发/异动）
对历史 selected_*.json 信号，按因子分桶看 5日胜率/均值，找「剔除最差桶后能提升期望收益」的
经验阈值（不抄通用文档数字，完全本项目数据实测）。

用法：
  python factor_gate_backtest.py
  python factor_gate_backtest.py --periods ,短线
"""
import bisect
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bt.full_cycle_backtest import load_cache  # noqa: E402

RECORD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_records")
HORIZON = 5
WIN = 60


def load_paths(cache):
    """selected_*.json 信号 → DataFrame(secid,date,period,fwd5,dd60,vratio)，无未来函数。"""
    rows = []
    for f in sorted(os.listdir(RECORD_DIR)):
        if not (f.startswith("selected_") and f.endswith(".json")):
            continue
        rec = json.load(open(os.path.join(RECORD_DIR, f), encoding="utf-8"))
        for period, sigs in (rec.get("signals") or {}).items():
            for sig in sigs:
                code, asof = sig[0], sig[2]
                snaps = cache.get(code, {}).get("snaps") or []
                if len(snaps) < WIN + HORIZON:
                    continue
                dates = [s["date"] for s in snaps]
                idx = bisect.bisect_right(dates, asof) - 1
                if idx < WIN - 1 or idx + HORIZON >= len(snaps):
                    continue
                entry = snaps[idx]["close"]
                if not entry:
                    continue
                hi60 = max(s["close"] for s in snaps[idx - WIN + 1: idx + 1])
                dd60 = entry / hi60 - 1.0 if hi60 else 0.0
                v_today = snaps[idx]["volume"]
                v_avg5 = np.mean([s["volume"] for s in snaps[idx - 5: idx]]) if idx >= 5 else v_today
                vratio = (v_today / v_avg5) if v_avg5 else 1.0
                nx = snaps[idx + 1: idx + HORIZON + 1]
                fwd = nx[-1]["close"] / entry - 1.0
                rows.append((code, asof, period, fwd, dd60, vratio))
    return pd.DataFrame(rows, columns=["secid", "date", "period", "fwd5", "dd60", "vratio"])


def stat(df, label):
    if len(df) == 0:
        print("%-28s n=    0 (无样本)" % label)
        return
    wr = (df["fwd5"] > 0).mean() * 100
    mean = df["fwd5"].mean() * 100
    print("%-28s n=%6d  胜率=%5.1f%%  均值=%+6.2f%%" % (label, len(df), wr, mean))


def band_stats(df, col, edges):
    print("\n按 %s 分桶（5日胜率/均值）：" % col)
    print("%-28s %8s %10s %10s" % ("桶", "n", "胜率%", "均值%"))
    print("-" * 60)
    for i in range(len(edges) + 1):
        if i == 0:
            sub = df[df[col] < edges[0]]; lab = "<%.2f" % edges[0]
        elif i == len(edges):
            sub = df[df[col] >= edges[-1]]; lab = ">=%.2f" % edges[-1]
        else:
            sub = df[(df[col] >= edges[i - 1]) & (df[col] < edges[i])]
            lab = "[%.2f,%.2f)" % (edges[i - 1], edges[i])
        stat(sub, lab)


def main():
    cache = load_cache()
    df = load_paths(cache)
    if len(df) == 0:
        print("无信号样本")
        return 1
    print("样本 %d 条 | 标的 %d 只 | 技术因子闸门回溯（无未来函数）"
          % (len(df), df["secid"].nunique()))
    print("全池基线：胜率 %.1f%% | 均值 %+.2f%%"
          % ((df["fwd5"] > 0).mean() * 100, df["fwd5"].mean() * 100))

    band_stats(df, "dd60", [-0.5, -0.3, -0.2, -0.1, 0.0])
    band_stats(df, "vratio", [0.5, 1.0, 2.0, 3.0])

    print("\n候选闸门组合（剔除最差桶后期望收益变化）：")
    print("-" * 78)
    base_mean = df["fwd5"].mean() * 100
    base_wr = (df["fwd5"] > 0).mean() * 100
    for dd_th, vr_th in [(-0.5, 3.0), (-0.3, 3.0), (-0.2, 3.0),
                         (-0.3, 2.0), (-0.2, 2.0), (-0.5, 2.0)]:
        keep = (df["dd60"] >= dd_th) & (df["vratio"] < vr_th)
        sub = df[keep]
        sub_mean = sub["fwd5"].mean() * 100
        sub_wr = (sub["fwd5"] > 0).mean() * 100
        print("dd60>=%.2f & vratio<%.1f : 保留 %5d/%5d | 胜率 %.1f%%→%.1f%% | 均值 %+.2f%%→%+.2f%% %s"
              % (dd_th, vr_th, len(sub), len(df), base_wr, sub_wr, base_mean, sub_mean,
                 "↑提升" if sub_mean > base_mean + 0.3 else "≈持平"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
