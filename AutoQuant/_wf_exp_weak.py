# -*- coding: utf-8 -*-
"""弱势状态动态调整实验：对比 baseline 与多种「BEARISH/CRASH 收紧」策略。

思路（用户提出的方向）：
  1. CRASH 状态禁止超短/短线开仓（弱势减少短周期开仓）
  2. BEARISH/CRASH 下超短/短线信号减半（保留更近的信号）
  3. 弱势下短周期减半 + 中长线削减 1/4

用法:
  python _wf_exp_weak.py --step week --start 2026-06-01 --modes all
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import walk_forward as runner          # noqa: E402
import _walk_forward as wf             # noqa: E402

WEAK_STATES = ("BEARISH", "CRASH")


def weak_collect(weak_mode):
    """包装 collect_signals_window，按弱势模式过滤信号。"""
    orig = wf.collect_signals_window

    def collect(cache, all_dates, date_to_idx, period, w_start, w_end, verbose=False):
        sigs, counter = orig(cache, all_dates, date_to_idx, period, w_start, w_end, verbose)
        if weak_mode in (None, "none", "baseline"):
            return sigs, counter
        out = []
        if weak_mode == "crash_skip_short":
            # ① CRASH 禁止超短/短线
            for s in sigs:
                if s[4] == "CRASH" and period in ("超短", "短线"):
                    continue
                out.append(s)
        elif weak_mode == "weak_halve_short":
            # ② 弱势短周期信号减半（保留后半 = 更新/更接近当前）
            if period in ("超短", "短线"):
                weak = [s for s in sigs if s[4] in WEAK_STATES]
                strong = [s for s in sigs if s[4] not in WEAK_STATES]
                out = strong + weak[len(weak) // 2:]
            else:
                out = sigs
        elif weak_mode == "weak_tighten_all":
            # ③ 弱势短周期减半 + 中长线削减 1/4
            if period in ("超短", "短线"):
                weak = [s for s in sigs if s[4] in WEAK_STATES]
                strong = [s for s in sigs if s[4] not in WEAK_STATES]
                out = strong + weak[len(weak) // 2:]
            else:
                weak = [s for s in sigs if s[4] in WEAK_STATES]
                strong = [s for s in sigs if s[4] not in WEAK_STATES]
                out = strong + weak[:int(len(weak) * 0.75)]
        return out, counter
    return collect


MODES = {
    "baseline": None,
    "crash_skip_short": "crash_skip_short",
    "weak_halve_short": "weak_halve_short",
    "weak_tighten_all": "weak_tighten_all",
}


def run_mode(step, start, mode, end=None):
    wf.collect_signals_window = weak_collect(MODES[mode])
    runner._TRADE_MEMO.clear()
    result = runner.run_walk_forward(step=step, start=start, end=end)
    agg = result["aggregate"]
    return result, agg


def fmt(agg, label):
    b, a = agg["before"], agg["after"]
    s = f"{label:<18} | 拟合前 {b['n']}笔 胜率{b['win_rate']:.1f}% 累计{b['total_ret']:+.1f}% 超额{b['excess']:+.1f}%"
    s += f" | 拟合后 {a['n']}笔 胜率{a['win_rate']:.1f}% 累计{a['total_ret']:+.1f}% 超额{a['excess']:+.1f}%"
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", default="week", choices=["week", "month"])
    ap.add_argument("--start", default="2026-06-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--modes", default="all", help="逗号分隔；all=全部模式")
    args = ap.parse_args()

    modes = list(MODES) if args.modes == "all" else [m.strip() for m in args.modes.split(",")]
    print("=" * 120)
    print("弱势状态收紧实验 | step=%s start=%s | %s" % (args.step, args.start, ", ".join(modes)))
    print("=" * 120)

    results = {}
    for mode in modes:
        result, agg = run_mode(args.step, args.start, mode, args.end)
        results[mode] = agg
        print(fmt(agg, mode))

    # 与 baseline 的差异
    if "baseline" in results:
        base = results["baseline"]
        print("-" * 120)
        for mode in modes:
            if mode == "baseline":
                continue
            a = results[mode]["after"]
            ba = base["after"]
            print("vs baseline 拟合后: %s 笔 %+d | 胜率 %+.1fpp | 累计 %+.1fpp | 超额 %+.1fpp"
                  % (mode, a["n"] - ba["n"], a["win_rate"] - ba["win_rate"],
                     a["total_ret"] - ba["total_ret"], a["excess"] - ba["excess"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
