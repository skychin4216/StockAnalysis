# -*- coding: utf-8 -*-
"""基本面闸门回溯验证（用户 2026-09-24）：
对历史候选池（_records/selected_*.json 四周期信号 = 上游输入池）分别应用
  A. 剔除总市值<100亿  +  板块内总市值前10龙头
  B. 利润正增长（净利同比 > 0）
用「当前快照」市值/利润作代理过滤（行业地位近似稳定，本仓既有做法），
对比各子集的 5 日前向胜率/均值，看闸门是否提升输入源质量。

用法：
  python _fund_gate_backtest.py                # 全周期
  python _fund_gate_backtest.py --periods ,短线
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

import numpy as np
import pandas as pd

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (HERE, TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from ai.ml_predict import build_stock_features, PERIODS  # noqa: E402
from bt.regime.full_cycle_backtest import load_cache             # noqa: E402
from signals.fund_guard import (load_market_cap_map, load_profit_map,  # noqa: E402
                         leader_set, MIN_MARKET_CAP_YI, LEADER_TOPN)
from publish_candidates import build_industry          # noqa: E402

RECORD_DIR = os.path.join(TOOLS, "_records")


def load_universe(cache, want):
    """selected_*.json 信号 -> DataFrame(secid, date, period, y[5日涨=1], fwd[5日收益])。"""
    feat_cache = {}
    rows = []
    for f in sorted(os.listdir(RECORD_DIR)):
        if not (f.startswith("selected_") and f.endswith(".json")):
            continue
        rec = json.load(open(os.path.join(RECORD_DIR, f), encoding="utf-8"))
        for period, sigs in (rec.get("signals") or {}).items():
            if period not in want:
                continue
            for sig in sigs:
                code, asof = sig[0], sig[2]
                df = feat_cache.get(code)
                if df is None:
                    df = build_stock_features(cache.get(code, {}).get("snaps") or [])
                    if df is None:
                        continue
                    feat_cache[code] = df
                idx = df["date"].searchsorted(asof, side="right") - 1
                if idx < 0:
                    continue
                row = df.iloc[idx]
                y = row.get("y_h5")
                if y is None or (isinstance(y, float) and np.isnan(y)):
                    continue
                rows.append(dict(secid=code, date=row["date"], period=period,
                                 y=int(y), fwd=float(row["fwd_h5"])))
    return pd.DataFrame(rows).dropna().reset_index(drop=True) if rows else None


def stat(df, label):
    if len(df) == 0:
        print("%-22s n=    0  (无样本)" % label)
        return
    wr = df["y"].mean() * 100
    mean = df["fwd"].replace([np.inf, -np.inf], np.nan).mean() * 100
    print("%-22s n=%5d  胜率=%5.1f%%  均值=%+6.2f%%" % (label, len(df), wr, mean))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--periods", default=",".join(PERIODS))
    args = ap.parse_args()
    want = set(p for p in args.periods.split(",") if p in PERIODS)

    cache = load_cache()
    industry = build_industry()
    uni = load_universe(cache, want)
    if uni is None or len(uni) == 0:
        print("无候选样本")
        return 1
    secids = uni["secid"].unique().tolist()
    print("候选池 %d 条 | 标的 %d 只 | 抓取市值/利润(当前快照代理)..." % (len(uni), len(secids)))
    cap = load_market_cap_map(secids)
    prof = load_profit_map(secids)
    leaders = leader_set(cap, industry, LEADER_TOPN)

    uni["cap"] = uni["secid"].map(cap)
    uni["sjltz"] = uni["secid"].map(prof)
    uni["a_pass"] = uni["cap"].apply(lambda c: c is not None and c >= MIN_MARKET_CAP_YI)
    uni["leader"] = uni["secid"].isin(leaders)
    uni["b_pass"] = uni["sjltz"].apply(lambda v: v is not None and v > 0)

    print("\n%-22s %s" % ("子集", "n / 5日胜率 / 5日均值"))
    print("-" * 62)
    stat(uni, "ALL(全输入池)")
    stat(uni[uni.a_pass], "A:市值>=100亿(剔小票)")
    stat(uni[uni.leader], "A':板块前10龙头")
    stat(uni[uni.b_pass], "B:利润正增长")
    stat(uni[uni.a_pass & uni.b_pass], "A+B:大市值且利润增")
    stat(uni[uni.a_pass & uni.b_pass & uni.leader], "A+B+龙头")

    base = uni["y"].mean() * 100
    ab = uni[uni.a_pass & uni.b_pass]["y"].mean() * 100
    abl = uni[uni.a_pass & uni.b_pass & uni.leader]["y"].mean() * 100
    print("-" * 62)
    print("逐周期（全池 vs A+B:大市值+利润增）：")
    for p in PERIODS:
        wr_all = uni[uni.period == p]["y"].mean() * 100
        wr_ab = uni[(uni.period == p) & uni.a_pass & uni.b_pass]["y"].mean() * 100
        print("  %-4s 全池 %.1f%% → A+B %.1f%%  (%s)" %
              (p, wr_all, wr_ab, "↑" if wr_ab > wr_all + 0.5 else "≈"))
    print("-" * 62)
    print("基线全池胜率 %.1f%%" % base)
    print("  A+B(大市值+利润增) 胜率 %.1f%%  -> %s"
          % (ab, "YES提升" if ab > base + 1 else "WARN未明显提升"))
    print("  A+B+龙头          胜率 %.1f%%  -> %s"
          % (abl, "YES提升" if abl > base + 1 else "WARN未明显提升"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
