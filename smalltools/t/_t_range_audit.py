# -*- coding: utf-8 -*-
"""
做T 区间预测口径审计（2026-10-18）

背景：用户反馈「我的工作台 → 做T(#6A1B9A)」给出的做T买卖区间严重背离实际走势。
代码溯源发现两条链路本就不同：
  · 通知链路(KIND_T_TRADE / TTradeSignal)：**配对触发价**——围绕实时价给「建议价 + 目标价(±pairProfitPct)」，
    是事件驱动的单价位信号，不是区间预测（TTradeEngine / TTradeEvalNode / AppBackgroundRunner 生成）。
  · 做T视图(TTradeWorkbenchFragment.localTRange)：**次日区间预测**——低吸档(下半部)/高抛档(上半部)，
    口径自称同 PC smalltools/_t_range.py。

本脚本离线复刻三种口径，用 kline_store 全池历史逐个交易日预测「次日」区间并对照实际
次日 low/high，回答"哪个准"。

  A apk_as_is   ：完全照抄 Kotlin localTRange 的行为（含 snaps 未按日期排序的后果：
                  DAO 是 ORDER BY date DESC，代码却当升序用 → 中枢取到"最老一根"、
                  振幅分母取到"更新的收盘"、gapOpen 方向反）
  B apk_fixed   ：修正排序（升序），中枢=最新收盘（离线无实时价，以 t 日收盘代理），其余同 A
  C pc_t_range  ：直接调用 smalltools/_t_range.predict_range（PC 官方口径）

用法：python smalltools/t/_t_range_audit.py [--step 5] [--start 2025-01-01] [--limit 0]
输出：控制台 + data/_t_range_audit.json + data/_t_range_audit.txt
"""
import argparse
import json
import os
import sys
from collections import defaultdict

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

LOOKBACK = 21
MIN_BARS = 60


def med(xs):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return 0.0
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def typ_avg(b):
    return (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0


def apk_style(window_desc, base_mode):
    """复刻 Kotlin localTRange。

    window_desc：按 date **降序**（最新在前，即 DAO 返回的顺序）
    base_mode：
      "as_is"  → base = tp.last()（= 窗口内最老一根，Kotlin 现状）
                 prev = snaps[i-1]（= 更新的收盘，Kotlin 现状）
      "fixed"  → 先转升序，base = 最新一根 typprice 的代理（t 日收盘），prev = 前一日收盘
    """
    if len(window_desc) < 5:
        return None
    if base_mode == "as_is":
        # 保持 DAO 原始顺序（DESC），照抄 Kotlin 的索引用法
        amps = []
        up_sum = 0.0
        up_n = 0
        for i in range(1, len(window_desc)):
            prev = float(window_desc[i - 1]["close"])
            h = float(window_desc[i]["high"])
            lo = float(window_desc[i]["low"])
            o = float(window_desc[i]["open"])
            if prev <= 0 or h <= 0 or lo <= 0:
                continue
            amps.append((h - lo) / prev * 100)
            if h > lo:
                up_sum += (h - o) / (h - lo)
                up_n += 1
        if not amps:
            return None
        amp = med(amps)
        up = (up_sum / up_n) if up_n else 0.5
        up = min(max(up, 0.15), 0.85)
        tp = [typ_avg(b) for b in window_desc if typ_avg(b) > 0]
        if not tp:
            return None
        base = 0.7 * tp[-1] + 0.3 * (sum(tp[-10:]) / len(tp[-10:]))   # 注意：tp[-1] 是最老一根
        tail = window_desc[:20]
        lo20 = min(float(b["low"]) for b in tail)
        hi20 = max(float(b["high"]) for b in tail)
    else:
        w = list(reversed(window_desc))          # 转升序（旧→新）
        amps = []
        up_sum = 0.0
        up_n = 0
        for i in range(1, len(w)):
            prev = float(w[i - 1]["close"])
            h = float(w[i]["high"])
            lo = float(w[i]["low"])
            o = float(w[i]["open"])
            if prev <= 0 or h <= 0 or lo <= 0:
                continue
            amps.append((h - lo) / prev * 100)
            if h > lo:
                up_sum += (h - o) / (h - lo)
                up_n += 1
        if not amps:
            return None
        amp = med(amps)
        up = (up_sum / up_n) if up_n else 0.5
        up = min(max(up, 0.15), 0.85)
        base = float(w[-1]["close"])             # 最新收盘（代理"实时价"）
        tail = w[-20:]
        lo20 = min(float(b["low"]) for b in tail)
        hi20 = max(float(b["high"]) for b in tail)
    if base <= 0:
        return None
    pred_low = base * (1 - amp * (1 - up) / 100)
    pred_high = base * (1 + amp * up / 100)
    if lo20 > 0 and hi20 > 0:
        pred_low = min(max(pred_low, lo20 * 0.95), hi20 * 1.05)
        pred_high = min(max(pred_high, lo20 * 0.95), hi20 * 1.05)
        if pred_high <= pred_low:
            pred_low, pred_high = base * 0.98, base * 1.02
    mid = (pred_low + pred_high) / 2
    gap = (pred_high - pred_low) * 0.18
    buy_hi = max(mid - gap, pred_low)
    sell_lo = min(mid + gap, pred_high)
    return {"pred_low": pred_low, "pred_high": pred_high, "buy_hi": buy_hi,
            "sell_lo": sell_lo, "amp": amp}


def pc_style(window_asc):
    """PC smalltools/_t_range.predict_range（官方口径）。"""
    try:
        import _t_range as tr
    except Exception:  # noqa: BLE001
        return None
    r = tr.predict_range(window_asc, lookback=20)
    if not r:
        return None
    # tiers：低吸档=下半部、高抛档=上半部
    try:
        t = tr.tiers(r)
        buy_hi = (t.get("buy") or [None, None])[1] if isinstance(t, dict) else None
        sell_lo = (t.get("sell") or [None, None])[0] if isinstance(t, dict) else None
    except Exception:  # noqa: BLE001
        buy_hi = sell_lo = None
    lo, hi = r["pred_low"], r["pred_high"]
    if buy_hi is None or sell_lo is None:
        mid = (lo + hi) / 2
        gap = (hi - lo) * 0.18
        buy_hi, sell_lo = mid - gap, mid + gap
    return {"pred_low": lo, "pred_high": hi, "buy_hi": buy_hi, "sell_lo": sell_lo,
            "amp": r["amp_pct"]}


def evaluate(pred, nxt, prev_close):
    """用次日实际 bar 评估预测。"""
    lo1 = float(nxt["low"])
    hi1 = float(nxt["high"])
    op1 = float(nxt["open"])
    if prev_close <= 0 or lo1 <= 0:
        return None
    act_amp = (hi1 - lo1) / prev_close * 100
    pl, ph = pred["pred_low"], pred["pred_high"]
    pc_center = (pl + ph) / 2
    act_center = (lo1 + hi1) / 2
    inter = max(0.0, min(ph, hi1) - max(pl, lo1))
    union = max(ph, hi1) - min(pl, lo1)
    return {
        "covered": 1 if (pl <= lo1 and hi1 <= ph) else 0,        # 次日整根被预测区间包住
        "buy_ok": 1 if lo1 <= pred["buy_hi"] else 0,              # 低吸档能成交
        "sell_ok": 1 if hi1 >= pred["sell_lo"] else 0,            # 高抛档能成交
        "both_ok": 1 if (lo1 <= pred["buy_hi"] and hi1 >= pred["sell_lo"]) else 0,
        "iou": inter / union if union > 0 else 0.0,
        "center_err_amp": abs(pc_center - act_center) / prev_close * 100 / max(act_amp, 0.2),
        "width_ratio": (ph - pl) / (prev_close * max(act_amp, 0.2) / 100),
        "act_amp": act_amp,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--start", default="2025-01-01")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    store = json.load(open(os.path.join(ROOT, "data", "kline_store.json"), encoding="utf-8"))
    codes = [c for c in store if not c.startswith(("sh000", "sz399"))]
    if args.limit:
        codes = codes[:args.limit]

    acc = defaultdict(lambda: defaultdict(list))
    n_eval = 0
    for code in codes:
        snaps = (store.get(code) or {}).get("snaps") or []
        if len(snaps) < MIN_BARS + LOOKBACK:
            continue
        for t in range(MIN_BARS, len(snaps) - 1, args.step):
            d = snaps[t]["date"][:10]
            if d < args.start:
                continue
            prev_close = float(snaps[t]["close"])
            if prev_close <= 0:
                continue
            win_asc = snaps[t - LOOKBACK + 1:t + 1]
            win_asc_pc = snaps[t - 24:t + 1]            # PC predict_range 需 >= lookback+2 = 22 根
            win_desc = list(reversed(win_asc))          # 模拟 DAO ORDER BY date DESC
            nxt = snaps[t + 1]
            for name, pred in (
                ("A apk现状(as_is)", apk_style(win_desc, "as_is")),
                ("B apk修正(升序)", apk_style(win_desc, "fixed")),
                ("C PC _t_range", pc_style(win_asc_pc)),
            ):
                if not pred:
                    continue
                e = evaluate(pred, nxt, prev_close)
                if not e:
                    continue
                for k, v in e.items():
                    acc[name][k].append(v)
                acc[name]["_n"].append(1)
                n_eval += 1

    def agg(name):
        m = acc[name]
        n = len(m["_n"])
        if not n:
            return None
        return {
            "n": n,
            "整根覆盖%": round(sum(m["covered"]) / n * 100, 1),
            "低吸可成交%": round(sum(m["buy_ok"]) / n * 100, 1),
            "高抛可成交%": round(sum(m["sell_ok"]) / n * 100, 1),
            "双边可成交%": round(sum(m["both_ok"]) / n * 100, 1),
            "区间IoU%": round(sum(m["iou"]) / n * 100, 1),
            "中枢误差(振幅倍数)": round(sorted(m["center_err_amp"])[n // 2], 2),
            "宽度比(预测/实际)": round(sum(m["width_ratio"]) / n, 2),
        }

    order = ["A apk现状(as_is)", "B apk修正(升序)", "C PC _t_range"]
    lines = ["=== 做T区间口径审计（预测次日区间 vs 实际次日 low/high）===",
             "%-20s %7s %9s %10s %10s %10s %8s %10s %10s" %
             ("口径", "样本", "整根覆盖%", "低吸可成交%", "高抛可成交%", "双边可成交%", "IoU%", "中枢误差", "宽度比")]
    rows = []
    for name in order:
        r = agg(name)
        if not r:
            continue
        rows.append((name, r))
        lines.append("%-20s %7d %9.1f %10.1f %10.1f %10.1f %8.1f %10.2f %10.2f" %
                     (name, r["n"], r["整根覆盖%"], r["低吸可成交%"], r["高抛可成交%"],
                      r["双边可成交%"], r["区间IoU%"], r["中枢误差(振幅倍数)"], r["宽度比(预测/实际)"]))
    txt = "\n".join(lines)
    print("评估样本（口径×窗口）: %d" % n_eval)
    print(txt)

    json.dump({k: agg(k) for k in order},
              open(os.path.join(ROOT, "data", "_t_range_audit.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    open(os.path.join(ROOT, "data", "_t_range_audit.txt"), "w", encoding="utf-8").write(txt + "\n")


if __name__ == "__main__":
    main()
