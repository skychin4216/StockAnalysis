# -*- coding: utf-8 -*-
"""板块资金流「流入后还有多少次流入」纵向统计（2026-09-27 新增，配套固化机制）。

背景：data/_sector_flow_daily.json 由 _sector_heatmap.save_flow_daily() 在守护每日
15:20 复盘后自动按日 key 追加固化（见 publish_candidates.py）。本脚本消费该文件，
回答用户问题：某板块资金流入后，后续还有多少次资金继续流入（中间允许间断？这里统计
连续流入天数 + 5日内净流入持续度）。

字段：_sector_flow_daily.json = {日期: {板块名: {main_yi, main_pct, zdf_pct, ...}}}
  · 资金流入日 = main_yi > 0
  · 连续流入 = 从某流入日起，之后连续 main_yi>0 的天数（不含起点本身）
  · 5日持续度 = 流入日起 5 个交易日内，流入天数 / 5

用法：
  python sector_flow_stats.py                 # 全部板块汇总 + 重点板块
  python sector_flow_stats.py --min-days 30  # 至少需累积 30 个交易日
  python sector_flow_stats.py --sectors 半导体,种植业,医药生物
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import sys, os, json, argparse
from collections import defaultdict

D = os.path.join(_ROOT, "data")
FLOW = os.path.join(D, "_sector_flow_daily.json")


def load():
    if not os.path.exists(FLOW):
        return {}
    return json.load(open(FLOW, encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-days", type=int, default=20)
    ap.add_argument("--sectors", help="逗号分隔的板块名（模糊匹配）")
    a = ap.parse_args()

    data = load()
    dates = sorted(data.keys())
    print("板块资金流固化文件：%d 个交易日 (%s ~ %s)" % (
        len(dates), dates[0] if dates else "-", dates[-1] if dates else "-"))
    if len(dates) < a.min_days:
        print("\n⚠ 数据不足 %d 天，暂无法做纵向统计。" % a.min_days)
        print("   机制已就位：守护每日 15:20 复盘后会自动调用 save_flow_daily() 追加固化。")
        print("   请先累积若干交易日（建议≥%d 天）后再跑本脚本。" % a.min_days)
        return

    # 板块 → 按日期排序的 main_yi 序列
    sec_series = defaultdict(list)
    for d in dates:
        for sec, v in data[d].items():
            try:
                sec_series[sec].append((d, float(v.get("main_yi") or 0)))
            except (TypeError, ValueError):
                pass

    want = None
    if a.sectors:
        want = [s.strip() for s in a.sectors.split(",")]

    print("\n%-14s %6s %8s %10s %12s %12s" % (
        "板块", "天数", "流入日%", "均连续流入", "中位连续", "5日持续%"))
    print("-" * 70)
    all_runs, all_follow, all_persist = [], [], []
    for sec in sorted(sec_series, key=lambda s: -len(sec_series[s])):
        if want and not any(w in sec for w in want):
            continue
        srs = sec_series[sec]
        if len(srs) < a.min_days:
            continue
        n = len(srs)
        inflow = [1 if y > 0 else 0 for _, y in srs]
        n_in = sum(inflow)
        # 连续流入 run length（从每个流入日后数连续流入日）
        runs = []
        for i in range(n):
            if inflow[i] == 1:
                r = 0
                j = i + 1
                while j < n and inflow[j] == 1:
                    r += 1
                    j += 1
                runs.append(r)
                # 5日持续度：起点后5日内流入天数
                win = inflow[i + 1:i + 6]
                all_persist.append(sum(win) / max(1, len(win)))
        if runs:
            all_runs += runs
            all_follow.append(1 if runs[0] >= 1 else 0)  # 首日流入后续是否还有
        if not runs:
            continue
        mean_r = sum(runs) / len(runs)
        med_r = sorted(runs)[len(runs) // 2]
        pct_in = 100.0 * n_in / n
        print("%-14s %6d %7.1f%% %10.2f %12.1f %11.1f%%" % (
            sec[:14], n, pct_in, mean_r, med_r,
            100.0 * sum(all_persist[-len(runs):]) / len(runs)))

    if all_runs:
        print("-" * 70)
        print("全样本：流入日 %d 次，均连续流入=%.2f 天，中位=%.1f 天" % (
            len(all_runs), sum(all_runs) / len(all_runs),
            sorted(all_runs)[len(all_runs) // 2]))
        print("   流入日后5日内平均还有 %.1f 天继续流入（持续度%.1f%%）" % (
            sum(all_persist) / len(all_persist),
            100.0 * sum(all_persist) / len(all_persist)))


if __name__ == "__main__":
    main()
