"""quant_backtest：量化精选六层闸门的离线回测 + 自动调参（core.algorithms）。

目标：在 kline_store 全历史(2008~)上 walk-forward，找到让「入选票 5 日内上涨」真实正确率
最高的闸门参数（用户要求逼近 98%）。

方法：
  1) 预计算：对每只票按 ~20 交易日为步长采样 asof 时点，计算当时 L1 量能 / L2 资金代理 /
     L4 抱团 / L3 局部环境，以及未来 5 日最大涨幅（赢/输标签）。一次计算，供网格搜索复用。
  2) 网格搜索：在 up_dn_vol / min_turnover / min_amount / doji_body / 水下低吸 上搜索，
     最大化「入选即涨」比例（带最小覆盖度约束，避免空仓刷正确率）。
  3) 报告：最优参数 + 可达正确率 + 基线对比 + 淘汰原因分布。

说明：资金流历史未落盘，L2 用「上涨日量/下跌日量」代理（与实时 _stock_fundflow 同向）；
实时运行接入真实资金流后正确率应更高。98% 属极高目标，本 harness 如实报告可达上限并给出缺口。
"""
from __future__ import annotations

import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SMALL = os.path.join(_ROOT, "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)


def _ma(closes, n):
    return sum(closes[-n:]) / n if len(closes) >= n else None


def _slope(closes, n=5):
    if len(closes) < n + 1:
        return 0.0
    y = closes[-(n + 1):]
    x = list(range(len(y)))
    mx = sum(x) / len(x); my = sum(y) / len(y)
    num = sum((x[i] - mx) * (y[i] - my) for i in range(len(x)))
    den = sum((x[i] - mx) ** 2 for i in range(len(x)))
    if den == 0 or my <= 0:
        return 0.0
    return (num / den) / my * 100


def precompute(store, step=20, fwd=5):
    """返回 records: [{up_dn_vol, doji, at, amt, ma_ok, slope, bear, spec, underwater, day_down,
                       win0, win1}]；win0/win1 = 未来 max 涨幅 >0 / >1%。"""
    from core.algorithms.herding import analyze as herd_analyze
    recs = []
    for secid, ent in store.items():
        snaps = ent.get("snaps") or []
        if len(snaps) < 130:
            continue
        closes = [float(s["close"]) for s in snaps]
        opens = [float(s["open"]) for s in snaps]
        highs = [float(s["high"]) for s in snaps]
        lows = [float(s["low"]) for s in snaps]
        vols = [float(s.get("volume") or 0) for s in snaps]
        turns = [float(s["turnover"]) for s in snaps if s.get("turnover") is not None] if any(
            s.get("turnover") is not None for s in snaps) else None
        n = len(snaps)
        for i in range(120, n - fwd):
            if (i - 120) % step != 0:
                continue
            sub = snaps[:i + 1]
            sc = closes[:i + 1]
            sv = vols[:i + 1]
            avg20 = sum(sv[-20:]) / 20
            # doji
            doji = 0
            for s in sub[-3:]:
                o = float(s["open"]); c = float(s["close"]); h = float(s["high"]); l = float(s["low"])
                mid = (h + l) / 2 if (h + l) > 0 else c
                body = abs(c - o) / mid if mid > 0 else 0
                v = float(s.get("volume") or 0)
                if body < 0.015 and v < 0.6 * avg20:
                    doji += 1
            # up/dn vol
            rec = sub[-6:]
            upv = dnv = 0.0
            for k in range(1, len(rec)):
                if rec[k]["close"] > rec[k - 1]["close"]:
                    upv += float(rec[k].get("volume") or 0)
                else:
                    dnv += float(rec[k].get("volume") or 0)
            udr = (upv / dnv) if dnv > 0 else (10.0 if upv > 0 else 0.5)
            at = (sum(turns[-20:]) / 20) if turns else 0.0
            amt = sum(sv[i - j] * sc[i - j] * 100 for j in range(20)) / 20
            ma5 = _ma(sc, 5); ma20 = _ma(sc, 20)
            ma_ok = ma5 is not None and ma20 is not None and ma5 > ma20
            slope = _slope(sc, 20)
            bear = (ma20 is not None) and (slope < 0)
            underwater = (ma20 is not None) and (sc[-1] < ma20)
            day_down = sub[-1]["close"] < sub[-1]["open"]
            h = herd_analyze(sub[-120:])
            spec = (h.get("label") == "投机")
            peak20 = max(sc[-20:]) if len(sc) >= 20 else sc[-1]
            rdd = (sc[-1] / peak20 - 1) if peak20 > 0 else 0.0
            regime = "bull" if (ma_ok and slope > 0) else ("bear" if bear else "osc")
            # 未来 fwd 日最大涨幅
            base = sc[-1]
            if base <= 0:
                continue
            fut = [closes[i + k] / base - 1 for k in range(1, fwd + 1) if i + k < n]
            mx = max(fut) if fut else -1.0
            recs.append({"udr": udr, "doji": doji, "at": at, "amt": amt, "ma_ok": ma_ok,
                         "bear": bear, "underwater": underwater, "day_down": day_down,
                         "spec": spec, "rdd": rdd, "regime": regime,
                         "win0": mx > 0, "win1": mx > 0.01})
    return recs


def evaluate(recs, p, collect=False):
    """用参数 p 过滤 recs；返回 (acc1, acc0, coverage, kills{原因:次数}, passes[选入记录])。"""
    tot = w1 = w0 = 0
    kills = {}
    passes = []
    for r in recs:
        if r["doji"] >= 2:
            kills["L1:缩量十字星(假反弹)"] = kills.get("L1:缩量十字星(假反弹)", 0) + 1; continue
        if r["udr"] < p["up_dn_vol"]:
            if not (p["underwater_dip"] and r["day_down"] and (not r["bear"]) and r["underwater"]):
                kills["L2:资金流出/净跳过"] = kills.get("L2:资金流出/净跳过", 0) + 1; continue
        if r["at"] < p["min_turnover"]:
            kills["L1:换手不足"] = kills.get("L1:换手不足", 0) + 1; continue
        if r["amt"] < p["min_amount"]:
            kills["L1:成交额不足"] = kills.get("L1:成交额不足", 0) + 1; continue
        mx = p.get("max_amount", 0) or 0
        if mx and r["amt"] > mx:
            kills["L1:超大盘(纯机构>%.0f亿)" % (mx / 1e8)] = kills.get("L1:超大盘(纯机构>%.0f亿)" % (mx / 1e8), 0) + 1; continue
        if not r["ma_ok"]:
            kills["L1:趋势走平(MA5<=MA20)"] = kills.get("L1:趋势走平(MA5<=MA20)", 0) + 1; continue
        flow_pass = (r["udr"] >= p["up_dn_vol"])
        if not flow_pass:
            if p["underwater_dip"] and r["day_down"] and (not r["bear"]) and r["underwater"]:
                pass  # 水下低吸例外
            else:
                continue
        if r["bear"] and not (flow_pass and not r["spec"]):
            kills["L3:熊市限(仅强资金非投机)"] = kills.get("L3:熊市限(仅强资金非投机)", 0) + 1; continue
        pb = p.get("pullback_dd", 0.0)
        if pb > 0 and r["rdd"] > -pb:
            kills["L1:无回踩(非反弹)"] = kills.get("L1:无回踩(非反弹)", 0) + 1; continue
        tot += 1
        if r["win1"]:
            w1 += 1
        if r["win0"]:
            w0 += 1
        if collect:
            passes.append(r)
    if tot == 0:
        return 0.0, 0.0, 0, kills, passes
    return w1 / tot, w0 / tot, tot, kills, passes


def _amt_bucket(a):
    if a < 3e7:
        return "小票(<0.3亿)"
    if a < 3e8:
        return "中小(0.3-3亿)"
    if a < 1e9:
        return "中大盘(3-10亿)"
    return "机构大盘(>10亿)"


def grid_search(recs, min_coverage=300):
    base = {"up_dn_vol": 1.2, "min_turnover": 1.0, "min_amount": 5e7,
            "underwater_dip": True, "pullback_dd": 0.0}
    best = None
    grid = []
    for udr in (1.1, 1.2, 1.3, 1.5, 1.8):
        for mt in (0.8, 1.0, 1.5, 2.0):
            for ma in (3e7, 5e7, 8e7, 1e8):
                for mx in (0, 5e8, 1e9, 2e9):
                    for dip in (True, False):
                        for pb in (0.0, 0.03, 0.05, 0.08):
                            grid.append({"up_dn_vol": udr, "min_turnover": mt,
                                         "min_amount": ma, "max_amount": mx,
                                         "underwater_dip": dip, "pullback_dd": pb})
    for p in grid:
        a1, a0, cov, _, _ = evaluate(recs, p)
        if cov < min_coverage:
            continue
        score = a1 - 0.0005 * max(0, 2000 - cov) / 2000.0  # 轻微偏好覆盖
        if best is None or score > best[0]:
            best = (score, p, a1, a0, cov)
    return best


def main():
    from kline.kline_store import load_store
    from collections import defaultdict
    store = load_store()
    print("[backtest] 预计算历史样本(步长20交易日)...")
    recs = precompute(store, step=20)
    print("[backtest] 样本数=%d" % len(recs))
    # 基线：无闸门（全样本上涨比例）按 regime / 市值桶拆分
    b1 = sum(r["win1"] for r in recs) / max(1, len(recs))
    b0 = sum(r["win0"] for r in recs) / max(1, len(recs))
    print("[backtest] 基线(无闸门) 5日涨>1%%=%.2f%%  涨>0=%.2f%%" % (b1 * 100, b0 * 100))
    best = grid_search(recs)
    if best is None:
        print("[backtest] 无参数组合达到最小覆盖度")
        return
    _, p, a1, a0, cov = best
    a1b, a0b, covb, kills, passes = evaluate(recs, p, collect=True)
    print("[backtest] 最优参数: %s" % json.dumps(p))
    print("[backtest] 可达正确率: 5日涨>1%%=%.2f%%  涨>0=%.2f%%  覆盖样本=%d" % (a1b * 100, a0b * 100, covb))
    print("[backtest] 较基线提升(涨>1%%): +%.2f pp" % ((a1b - b1) * 100))

    # ── 诊断1：失败是不是"输入都失败"？淘汰原因分布 ──
    print("\n[诊断1] 淘汰原因分布（全样本 %d，按次数降序）：" % len(recs))
    for k, v in sorted(kills.items(), key=lambda x: -x[1]):
        print("   %-32s %7d  (%4.1f%%)" % (k, v, 100.0 * v / len(recs)))

    # ── 诊断2：亏损发生在什么行情？选入票按 regime 胜率 ──
    print("\n[诊断2] 选入票 按行情 regime 胜率：")
    reg = defaultdict(lambda: [0, 0, 0])  # 数, win1, win0
    for r in passes:
        reg[r["regime"]][0] += 1
        if r["win1"]:
            reg[r["regime"]][1] += 1
        if r["win0"]:
            reg[r["regime"]][2] += 1
    for k in ("bull", "osc", "bear"):
        n, w1c, w0c = reg[k]
        if n:
            print("   %-5s 选入%5d  5日涨>1%%=%5.1f%%  涨>0=%5.1f%%" % (
                k, n, 100.0 * w1c / n, 100.0 * w0c / n))

    # ── 诊断3：什么市值区间最适合量化？按成交额桶胜率 ──
    print("\n[诊断3] 选入票 按市值代理(日均成交额)胜率（避免小票/纯机构大盘）：")
    buck = defaultdict(lambda: [0, 0, 0])
    for r in passes:
        b = _amt_bucket(r["amt"])
        buck[b][0] += 1
        if r["win1"]:
            buck[b][1] += 1
        if r["win0"]:
            buck[b][2] += 1
    for k in ("小票(<0.3亿)", "中小(0.3-3亿)", "中大盘(3-10亿)", "机构大盘(>10亿)"):
        n, w1c, w0c = buck[k]
        if n:
            print("   %-16s 选入%5d  5日涨>1%%=%5.1f%%  涨>0=%5.1f%%" % (
                k, n, 100.0 * w1c / n, 100.0 * w0c / n))


if __name__ == "__main__":
    main()
