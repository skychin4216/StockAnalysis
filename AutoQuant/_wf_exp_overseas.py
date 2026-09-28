# -*- coding: utf-8 -*-
"""外围隔夜大跌禁开仓实验：对比 baseline 与「外围大跌日禁开仓」策略。

外围代理：A股纳指100ETF(sh513100) + 中韩半导体ETF(sh513310)，双代理加权
          （见 smalltools/_overseas_fetch.py / _overseas_factor.py）。
逻辑：A股 T 日开盘时已知道 T-1 夜外围走势（ETF[T-1] 相对 ETF[T-2] 涨跌幅）。
      外围加权跌幅 ≤ 阈值（-1.0% / -1.5%）判定外围大跌 → T 日禁开仓。

用法:
  python _wf_exp_overseas.py --step week --start 2025-05-01 --modes baseline,guard_1.5_short
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SMALLTOOLS = os.path.normpath(os.path.join(HERE, "..", "smalltools"))
sys.path.insert(0, HERE)
sys.path.insert(0, SMALLTOOLS)

import walk_forward as runner      # noqa: E402
import _walk_forward as wf         # noqa: E402
from _overseas_factor import OverseasFactor, PROXY_WEIGHTS  # noqa: E402


def overseas_guard_collect(factor, only_short=False):
    """包装 collect_signals_window：外围隔夜大跌日禁开仓。

    only_short=True：只禁超短/短线（短周期受外围情绪冲击最大，
    长/中线超跌企稳逻辑在外围大跌次日反而是买点，不应拦截）。
    """
    orig = wf.collect_signals_window
    SHORT_PERIODS = ("超短", "短线")

    def collect(cache, all_dates, date_to_idx, period, w_start, w_end, verbose=False):
        sigs, counter = orig(cache, all_dates, date_to_idx, period, w_start, w_end, verbose)
        if only_short and period not in SHORT_PERIODS:
            return sigs, counter
        out = [s for s in sigs if factor.check(s[2], period)[0] != "BLOCKED"]
        if verbose and len(out) < len(sigs):
            print(f"    外围大跌禁开仓 {len(sigs)-len(out)} 笔 (only_short={only_short})")
        return out, counter
    return collect


MODES = {
    "baseline": (None, None),
    "guard_1.0": (1.0, "guard"),
    "guard_1.5": (1.5, "guard"),
    "guard_2.0": (2.0, "guard"),
    "guard_1.5_short": (1.5, "short"),   # 只禁超短/短线
    "guard_2.0_short": (2.0, "short"),
}


def fmt(agg, label):
    b, a = agg["before"], agg["after"]
    return (f"{label:<14} | 拟合前 {b['n']}笔 胜率{b['win_rate']:.1f}% 累计{b['total_ret']:+.1f}%"
            f" | 拟合后 {a['n']}笔 胜率{a['win_rate']:.1f}% 累计{a['total_ret']:+.1f}% 超额{a['excess']:+.1f}%")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", default="week", choices=["week", "month"])
    ap.add_argument("--start", default="2025-05-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--threshold", type=float, default=None,
                    help="只跑单个阈值（覆盖 MODES）")
    ap.add_argument("--modes", default="all")
    args = ap.parse_args()

    import _overseas_factor
    factor = OverseasFactor()
    if not factor.weights:
        print("缺少外围缓存，请先运行: python smalltools/_overseas_fetch.py")
        return 1

    modes = list(MODES) if args.modes == "all" else [m.strip() for m in args.modes.split(",")]
    if args.threshold is not None:
        modes = [f"guard_{args.threshold}".replace(".", "_")]
        MODES[modes[0]] = (args.threshold, "guard")

    print("=" * 130)
    print(f"外围隔夜大跌禁开仓实验 | step={args.step} start={args.start} | "
          f"代理权重={PROXY_WEIGHTS}")
    print("=" * 130)

    import _walk_forward as _wf_raw
    orig_collect = _wf_raw.collect_signals_window  # 原始实现（baseline 用）

    results = {}
    for mode in modes:
        thr, kind = MODES[mode]
        if kind == "guard":
            wf.collect_signals_window = overseas_guard_collect(OverseasFactor(hard=thr))
        elif kind == "short":
            wf.collect_signals_window = overseas_guard_collect(OverseasFactor(hard=thr), only_short=True)
        else:
            wf.collect_signals_window = orig_collect
        runner._TRADE_MEMO.clear()
        result = runner.run_walk_forward(step=args.step, start=args.start, end=args.end,
                                         progress_cb=lambda t: None)
        agg = result["aggregate"]
        results[mode] = agg["after"]
        print(fmt(agg, mode))

    if "baseline" in results:
        base = results["baseline"]
        print("-" * 130)
        for mode in modes:
            if mode == "baseline":
                continue
            a = results[mode]
            print("vs baseline: %s 笔 %+d | 胜率 %+.1fpp | 累计 %+.1fpp | 超额 %+.1fpp"
                  % (mode, a["n"] - base["n"], a["win_rate"] - base["win_rate"],
                     a["total_ret"] - base["total_ret"], a["excess"] - base["excess"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
