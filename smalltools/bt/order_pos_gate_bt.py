# -*- coding: utf-8 -*-
"""订单层位置超买否决 A/B 对照（2026-12-01）。

与做T腿 `t_position_gate_bt.py` 的区别：本脚本复刻 **generate_orders 建仓候选**口径，
不复用 `_t_decision.decide` 的缺口档。基线候选 = 过订单三重拦截（趋势非下跌 + 形态非看空
+ 口诀非否决）的票；再用 `_t_position_gate` 读数分「超买 / 非超买」，比前向 1/3/5 日收益。

口径（对齐 `gate_isolation_intraday.py`）：买入价 = t 日收盘；fwd h = t+h 收盘 / 买入价 − 1。
取数走 `load_store_sanitized()` 消毒；前向窗口内含脏点（close≤0 或单日 |涨跌|>21%）整笔剔除。

用法：
  python order_pos_gate_bt.py --step 5
  python order_pos_gate_bt.py --max-stocks 40 --step 10   # 抽样快验
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (os.path.join(ROOT, "smalltools"),
          os.path.join(ROOT, "app", "src", "main", "assets", "usecases")):
    if p not in sys.path:
        sys.path.insert(0, p)

import usecase_pipeline as up          # noqa: E402
from kline.kline_store import load_store_sanitized   # noqa: E402
from t.t_position_gate import evaluate, block_buy  # noqa: E402

HOLDS = (1, 3, 5)
MAX_CHG = 0.21


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _window_dirty(closes, i, h):
    """前向窗口 i+1..i+h 内有无脏点：close≤0 或相对前一有效收盘 |涨跌|>21%。"""
    prev = closes[i]
    for k in range(i + 1, i + h + 1):
        c = closes[k]
        if c <= 0:
            return True
        if prev > 0 and abs(c / prev - 1) > MAX_CHG:
            return True
        prev = c
    return False


def _acc():
    return {"n": 0, "wins": {h: 0 for h in HOLDS}, "fwd": {h: 0.0 for h in HOLDS}}


def _up(d, fwds):
    d["n"] += 1
    for h, r in fwds.items():
        if r is None:
            continue
        d["fwd"][h] += r
        if r > 0:
            d["wins"][h] += 1


def _row(name, d):
    n = d["n"]
    if not n:
        return "%-16s n=0" % name
    parts = ["%-16s n=%d" % (name, n)]
    for h in HOLDS:
        parts.append("fwd%d均%.2f%%/胜%.0f%%" % (
            h, 100 * d["fwd"][h] / n, 100 * d["wins"][h] / n))
    return "  ".join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--max-stocks", type=int, default=0)
    a = ap.parse_args()
    step = max(1, a.step)
    t0 = time.time()

    print("⏳ 加载消毒 kline_store ...")
    store, _fixed = load_store_sanitized()
    store = store or {}
    items = [(c, e) for c, e in store.items() if isinstance(e, dict)]
    if a.max_stocks:
        items = items[:a.max_stocks]

    trend_fn = up._trend_match_3way
    pat_fn = up._candle_veto_bearish
    idiom_fn = up._idiom_buy_veto

    blocked, passed = _acc(), _acc()
    naive_all, naive_gated = _acc(), _acc()
    n_scan = 0

    for ci, (secid, ent) in enumerate(items):
        snaps = ent.get("snaps") or []
        if len(snaps) < 70:
            continue
        closes = [_f(s.get("close")) for s in snaps]
        dates = [str(s.get("date") or "")[:10] for s in snaps]
        for i in range(61, len(snaps) - max(HOLDS), step):
            if dates[i] and dates[i] < a.start:
                continue
            n_scan += 1
            asof = snaps[:i + 1]
            # ── 基线订单三重拦截复刻 ──
            try:
                tm = trend_fn(asof)
                if (tm.get("label") or "") == "下跌":
                    continue
                if pat_fn(asof):
                    continue
                if idiom_fn(asof):
                    continue
            except Exception:
                continue
            entry = closes[i]
            if entry <= 0:
                continue
            fwds = {}
            dirty = False
            for h in HOLDS:
                if i + h >= len(closes):
                    fwds[h] = None
                    continue
                if _window_dirty(closes, i, h):
                    dirty = True
                    break
                fwds[h] = closes[i + h] / entry - 1.0
            if dirty:
                continue

            pg = evaluate(asof)
            is_block = block_buy(pg)
            _up(naive_all, fwds)
            if is_block:
                _up(blocked, fwds)
            else:
                _up(passed, fwds)
                _up(naive_gated, fwds)

        if (ci + 1) % 100 == 0:
            print("   …%d/%d 只 | %d 扫描点 | %.1fs" % (ci + 1, len(items), n_scan, time.time() - t0))

    print("\n" + "=" * 90)
    print("订单层位置超买否决 A/B（扫描 %d 点，无未来函数；收盘口径）" % n_scan)
    print("=" * 90)
    print("\n【① 拦截(超买) vs 放行(非超买)】")
    print("  " + _row("拦截(超买)", blocked))
    print("  " + _row("放行(非超买)", passed))
    print("\n【② 全做 vs 剔超买】")
    print("  " + _row("全做(基线)", naive_all))
    print("  " + _row("剔超买", naive_gated))

    def mean(d, h):
        return d["fwd"][h] / d["n"] if d["n"] else None

    summary = {
        "scan_points": n_scan, "step": step, "start": a.start, "holds": list(HOLDS),
        "blocked": {h: {"n": blocked["n"], "fwd": mean(blocked, h),
                        "win": blocked["wins"][h] / blocked["n"] if blocked["n"] else None}
                    for h in HOLDS},
        "passed": {h: {"n": passed["n"], "fwd": mean(passed, h),
                        "win": passed["wins"][h] / passed["n"] if passed["n"] else None}
                   for h in HOLDS},
        "naive_all": {h: {"n": naive_all["n"], "fwd": mean(naive_all, h)} for h in HOLDS},
        "naive_gated": {h: {"n": naive_gated["n"], "fwd": mean(naive_gated, h)} for h in HOLDS},
    }
    out = os.path.join(HERE, "_records", "order_pos_gate_bt.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fp:
        json.dump(summary, fp, ensure_ascii=False, indent=1)
    print("\n✅ 汇总已写 %s（%.1fs）" % (out, time.time() - t0))


if __name__ == "__main__":
    main()
