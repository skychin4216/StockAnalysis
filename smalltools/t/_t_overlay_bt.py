#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""做T方向叠加层回测（2026-10-07 ③）。

对单票/全持仓，用 kline_store 历史 K 线滚动验证 _t_range.predict_range 的
低吸/高抛区间在次日的「可成交性」与「一轮做T收益」：
  - 用截至 t 的近20日算 pred_low/pred_high（无未来函数）；
  - 次日实际 low<=pred_low 视为低吸可成交、high>=pred_high 视为高抛可成交；
  - 一轮做T收益 = (pred_high-pred_low)/prev_close。
汇总：样本数 / 双边界都触达占比 / 平均一轮收益% / 平均真实振幅%。
"""
import os
import sys
import json

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

from _kline_store import load_store


def _snaps_of(secid, n=999999):
    st = load_store()
    k = str(secid)
    ent = st.get(k)
    if not ent:
        code6 = k.split(".")[-1] if "." in k else k
        ent = st.get(code6) or st.get(
            ("sh" if code6.startswith(("6", "9", "5")) else "sz") + code6) or {}
    bars = (ent.get("snaps") if isinstance(ent, dict) else ent) or []
    return bars[-n:]


def backtest(code, secid=None, ctx=120):
    """ctx=回测上下文窗口（与守护 _snaps_of 默认 120 根一致；predict_range 内部取最后20根）。"""
    import _t_range as tr
    if secid is None:
        secid = ("1." if code.startswith(("6", "9")) else "0.") + code
    snaps = _snaps_of(secid)[-750:]   # 近 ~3 年，避免远古脏数据拖偏均值
    if len(snaps) < ctx + 5:
        return None
    n = both = 0
    profit_sum = amp_sum = 0.0
    for t in range(ctx - 1, len(snaps) - 1):
        win = snaps[t - ctx + 1: t + 1]
        pr = tr.predict_range(win)
        if not pr or pr.get("amp_pct") is None:
            continue
        pred_low, pred_high = pr.get("pred_low"), pr.get("pred_high")
        if not (pred_low and pred_high):
            continue
        nd = snaps[t + 1]
        nl, nh, prev = nd.get("low"), nd.get("high"), win[-1].get("close")
        if not (nl and nh and prev):
            continue
        n += 1
        amp_sum += pr["amp_pct"]
        if nl <= pred_low and nh >= pred_high:
            both += 1
            profit_sum += (pred_high - pred_low) / prev * 100.0
    if n == 0:
        return None
    return dict(
        code=code, n=n, fill_rate=both / n,
        avg_round_profit=profit_sum / both if both else 0.0,
        avg_amp=amp_sum / n,
    )


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*", help="股票代码，缺省=当前实仓代码")
    ap.add_argument("--all", action="store_true", help="对全部实仓回测")
    args = ap.parse_args()
    codes = args.codes
    if not codes:
        try:
            arr = json.load(open(os.path.join(ROOT, "data", "_holdings.json"), encoding="utf-8"))
            codes = [h.get("code") for h in arr if isinstance(h, dict) and h.get("code")]
        except Exception:
            codes = []
    print("做T方向叠加层回测（predict_range 次日可成交性）")
    for code in codes:
        r = backtest(code)
        if not r:
            print("  %s: 样本不足(不在 kline_store 池或数据短)" % code)
            continue
        print("  %s: 样本%d 双边界触达率%.1f%% 平均一轮收益%.2f%% 平均振幅%.2f%%"
              % (r["code"], r["n"], r["fill_rate"] * 100,
                 r["avg_round_profit"], r["avg_amp"]))


if __name__ == "__main__":
    main()
