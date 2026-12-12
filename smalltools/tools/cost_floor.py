# -*- coding: utf-8 -*-
"""主力成本算法（第三法）：「被守护的底线」法（阶梯式）。

用户思路（2026-10-21）：一只股票上下浮动，但某段交易日内永远不跌破某一个值，
那个值就是主力的成本线；主力获利后可以把股价慢慢下调——一旦跌破这条底线，
说明主力在派发/降成本。前段时间晋控、兖矿就呈现这种「守而不破、破则下移」的形态。

实现：阶梯式底线
  floor 从首根 low 起；之后每日：
    · low < floor*(1-tol)  → 跌破底线（主力下调成本/派发），floor 下移到 low，记一次破底
    · low > floor*(1+tol)  → 价格抬升，支撑上移（新平台），floor 上移到 low
    · 否则                  → 在底线附近震荡，守住（连守天数+1）
  「连守交易日数」的分布直接回答用户的问题「这个时间到底是几个交易日」。

用法：
  python cost_floor.py 601001 600188 002281            # 回溯 + 当前底线 + 回测
  python cost_floor.py 600188 --backtest --tol 0.015   # 单票底线回测
"""
import os, sys, json, argparse, statistics
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)      # smalltools/
_ROOT = os.path.dirname(_TOOLS)      # 仓库根
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
ROOT = _ROOT  # 兼容正文原变量名
from kline.kline_store import load_store
from signals import chip_dist as _chip_dist 

STORE = load_store()


def full_code(code):
    c = (code or "").strip()
    if c.startswith(("sh", "sz", "bj")):
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "56" else ("bj" if c[0] in "48" else "sz")) + c
    return c


def load_snaps(code):
    ent = STORE.get(code)
    if not ent:
        return None
    snaps = ent.get("snaps") or []
    return [s for s in snaps
            if (float(s.get("close") or 0) > 0 and float(s.get("low") or 0) > 0
                and float(s.get("high") or 0) > 0)]


def stepping_floor(lows, tol=0.015):
    """返回 (floor序列, 连守天数序列, 跌破日索引列表)。"""
    n = len(lows)
    floor = [0.0] * n
    ep = [0] * n
    downs = []
    f = lows[0]; e = 1
    for i in range(n):
        if lows[i] < f * (1 - tol):
            downs.append(i)
            f = lows[i]; e = 1
        elif lows[i] > f * (1 + tol):
            f = lows[i]                 # 支撑上移（未被跌破，连守继续）
        else:
            e += 1
        floor[i] = f; ep[i] = e
    return floor, ep, downs


def analyze(code, tols=(0.01, 0.015, 0.02, 0.03), recent=250):
    snaps = load_snaps(code)
    if not snaps:
        return {"code": code, "error": "无数据"}
    ent = STORE.get(code)
    name = ent.get("name") or code
    lows = [float(s["low"]) for s in snaps]
    closes = [float(s["close"]) for s in snaps]
    dates = [s["date"] for s in snaps]
    n = len(snaps)
    if n < recent:
        recent = n
    chip = _chip_dist.summary(code, store=STORE, window=120)
    ma20 = []
    for i in range(n):
        s = min(i + 1, 20)
        ma20.append(sum(closes[max(0, i - 19 + j)] for j in range(s)) / s)

    print("=" * 80)
    print("%s %s  现价 %.2f | chip_dist主力成本 %.2f(%+.1f%%) | MA20 %.2f"
          % (name, code, closes[-1], chip.get("main_cost"),
             (chip.get("main_vs_now") or 0) * 100, ma20[-1]))
    print("-" * 80)
    print("  %-6s %8s %8s %8s %8s | %10s %8s" % ("tol", "中位连守", "最长连守", "均连守", "破底次数", "当前底线", "守/破"))
    for tol in tols:
        f, ep, downs = stepping_floor(lows, tol)
        # 连守段 = 相邻「向下破底」之间的交易日数（回答"几个交易日"）
        bounds = [n - recent] + downs + [n - 1]
        segs = [bounds[k + 1] - bounds[k] for k in range(len(bounds) - 1)]
        segs = [s for s in segs if s > 0]
        med = statistics.median(segs) if segs else 0
        mx = max(segs) if segs else 0
        mean = statistics.mean(segs) if segs else 0
        recent_downs = sum(1 for d in downs if d >= n - recent)
        cur = f[-1]; held = lows[-1] >= cur * (1 - tol)
        last_dn = dates[downs[-1]] if downs else "—"
        print("  %-6.3f %8.0f %8d %8.1f %8d | %10.2f %8s"
              % (tol, med, mx, mean, recent_downs, cur, "守" if held else "破@" + last_dn))
    # 主 tol=0.015 的当前底线 + 最近破底
    f, ep, downs = stepping_floor(lows, 0.015)
    print("  -> tol=1.5%% 当前被守护底线 %.2f（现价下方 %.1f%%），已连守 %d 日；最近一次跌破=%s"
          % (f[-1], (closes[-1] / f[-1] - 1) * 100, ep[-1],
             dates[downs[-1]] if downs else "—"))
    return {"code": code, "name": name, "floor": f[-1], "held": held, "last_break": last_dn}


def backtest_floor(code, tol=0.015, K=5, take=0.05, stop=0.03, min_bars=250):
    snaps = load_snaps(code)
    if not snaps or len(snaps) < min_bars:
        print("    [%s] 数据不足" % code); return
    lows = [float(s["low"]) for s in snaps]
    closes = [float(s["close"]) for s in snaps]
    dates = [s["date"] for s in snaps]
    n = len(snaps)
    floor, ep, downs = stepping_floor(lows, tol)
    trades = []
    entry = None; entry_floor = None
    for i in range(1, n):
        c = closes[i]; fl = floor[i]
        if entry is None:
            if ep[i] >= K and lows[i] <= fl * 1.01:
                entry = fl; entry_floor = fl
        else:
            if c >= entry * (1 + take):
                trades.append(c / entry - 1); entry = None
            elif lows[i] < entry_floor * (1 - stop):
                trades.append(c / entry - 1); entry = None
    if entry is not None:
        trades.append(closes[-1] / entry - 1)
    if not trades:
        print("    [%s tol=%.3f] 无信号" % (code, tol)); return
    wr = sum(1 for t in trades if t > 0) / len(trades)
    mean = statistics.mean(trades)
    print("  [%s tol=%.3f K=%d take=%.0f%% stop=%.0f%%] 信号%d 胜率%.1f%% 均值%+.2f%%"
          % (code, tol, K, take * 100, stop * 100, len(trades), wr * 100, mean * 100))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*")
    ap.add_argument("--backtest", action="store_true")
    ap.add_argument("--tol", type=float, default=0.015)
    ap.add_argument("--K", type=int, default=5)
    args = ap.parse_args()
    codes = args.codes or ["601001", "600188", "002281"]
    for code in codes:
        c = full_code(code)
        r = analyze(c)
        if "error" in r:
            print(c, r["error"]); continue
        if args.backtest:
            backtest_floor(c, tol=args.tol, K=args.K)
        else:
            for tol in (0.015, 0.02, 0.03):
                backtest_floor(c, tol=tol, K=args.K)


if __name__ == "__main__":
    main()
