# -*- coding: utf-8 -*-
"""涨停强趋势规则回测（2026-12-21，规则1/4落地验证）。

口径：
  信号日 i（只用 <=i 的日线）：近10交易日有涨停 + MA5>MA10>MA20 且 MA20>=5日前
  + 收盘>=MA10（未破10日线）。
  入场：信号日收盘（简化，不扣成本）；持有上限 10 个交易日。
  · baseline hold5：收盘跌破 -6% 止损，否则第 5 日收盘出。
  · limit_guard：收盘跌破 MA10 或跌破涨停日低点 → 次日收盘出（移动止盈），
    不设 -6% 硬止损，最长 20 日。
  另统计信号日后 D+5 / D+10 前向收益（规则4候选池效果）。

用法：python smalltools/bt/limit_guard_bt.py [--start 2023-01-01]
输出：data/stats_archive/limit_guard_bt_20261221.json
"""
from __future__ import print_function

import argparse
import io
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)
ROOT = os.path.dirname(SMALL)
for _p in (SMALL, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = os.path.join(ROOT, "data", "stats_archive", "limit_guard_bt_20261221.json")


def _thr(code, name=""):
    c = str(code or "")[-6:]
    nm = str(name or "").upper().replace("*", "")
    if nm.startswith("ST") or "退" in str(name or ""):
        return 4.8
    if c.startswith(("30", "68")):
        return 19.0
    if c.startswith(("8", "4")):
        return 29.0
    return 9.5


def _stat(xs):
    if not xs:
        return None
    wins = sum(1 for x in xs if x > 0)
    pos = sum(x for x in xs if x > 0)
    neg = abs(sum(x for x in xs if x < 0))
    mean = sum(xs) / len(xs)
    sd = statistics.pstdev(xs) if len(xs) > 1 else 0.0
    return {"n": len(xs), "win": round(wins / len(xs) * 100.0, 1),
            "mean": round(mean, 3), "median": round(statistics.median(xs), 3),
            "pf": round(pos / neg, 2) if neg > 0 else (99.0 if pos > 0 else 0.0),
            "sd": round(sd, 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-01-01")
    a = ap.parse_args()
    from kline.kline_store import load_store
    store = load_store()
    base_ret, guard_ret, nostop5_ret, ma10_5_ret, fwd5, fwd10 = [], [], [], [], [], []
    st = {"scanned": 0, "signals": 0}
    sigs = []
    for code, ent in store.items():
        if str(code).startswith(("sh000", "sz399")):
            continue
        if str(code)[-6:][:2] in ("51", "56", "58", "15", "16", "18"):
            continue
        snaps = [s for s in ((ent or {}).get("snaps") or [])
                 if float(s.get("close") or 0) > 0]
        n = len(snaps)
        if n < 80:
            continue
        st["scanned"] += 1
        cl = [float(s["close"]) for s in snaps]
        lo = [float(s.get("low") or s["close"]) for s in snaps]
        dt = [str(s.get("date") or "") for s in snaps]
        thr = _thr(code, (ent or {}).get("name") or "")
        # 预计算 MA / 涨停 / 前缀和
        ma5 = [0.0] * n; ma10 = [0.0] * n; ma20 = [0.0] * n
        s5 = s10 = s20 = 0.0
        for i in range(n):
            s5 += cl[i]; s10 += cl[i]; s20 += cl[i]
            if i >= 5: s5 -= cl[i - 5]
            if i >= 10: s10 -= cl[i - 10]
            if i >= 20: s20 -= cl[i - 20]
            if i >= 5: ma5[i] = s5 / 5.0
            if i >= 10: ma10[i] = s10 / 10.0
            if i >= 20: ma20[i] = s20 / 20.0
        lu_idxs = []
        for i in range(1, n):
            if cl[i - 1] > 0 and (cl[i] / cl[i - 1] - 1.0) * 100.0 >= thr:
                lu_idxs.append(i)
        if not lu_idxs:
            continue
        lu_set = set(lu_idxs)
        last_trade_end = -1
        for i in range(25, n - 6):
            if dt[i] < a.start:
                continue
            # 近 10 日有涨停（含当日）
            lu = None
            for j in range(max(1, i - 9), i + 1):
                if j in lu_set:
                    lu = j
            if lu is None:
                continue
            if not (ma5[i] > ma10[i] > ma20[i] and ma20[i] >= ma20[i - 5]):
                continue
            if cl[i] < ma10[i] * 0.99 or lo[i] < ma10[i] * 0.99:
                continue
            st["signals"] += 1
            fw5 = (cl[i + 5] / cl[i] - 1.0) * 100.0 if i + 5 < n else None
            fw10 = (cl[i + 10] / cl[i] - 1.0) * 100.0 if i + 10 < n else None
            if fw5 is not None: fwd5.append(fw5)
            if fw10 is not None: fwd10.append(fw10)
            if i <= last_trade_end:
                continue
            lu_low = min(lo[max(0, lu - 1):min(n, lu + 2)])
            # baseline: -6% 止损 / 第5日收盘
            cost = cl[i]
            r_base = None
            for k in range(i + 1, min(n, i + 6)):
                if cl[k] <= cost * 0.94:
                    r_base = (cl[k] / cost - 1.0) * 100.0
                    break
            if r_base is None:
                kk = min(n - 1, i + 5)
                r_base = (cl[kk] / cost - 1.0) * 100.0
            base_ret.append(r_base)
            # nostop5：无 -6% 止损、第5日收盘出（检验灾难止损是否误杀）
            kk5 = min(n - 1, i + 5)
            nostop5_ret.append((cl[kk5] / cost - 1.0) * 100.0)
            # ma10_5：破 MA10/涨停低点出，最长 5 日（检验短线豁免+移动止盈）
            r_m5 = None
            for k in range(i + 1, min(n, i + 6)):
                if cl[k] < ma10[k] * 0.99 or cl[k] < lu_low * 0.99:
                    r_m5 = (cl[k] / cost - 1.0) * 100.0
                    break
            if r_m5 is None:
                r_m5 = (cl[kk5] / cost - 1.0) * 100.0
            ma10_5_ret.append(r_m5)
            # guard: 破 MA10 或破涨停日低点 → 收盘出；最长 20 日
            r_gd = None
            for k in range(i + 1, min(n, i + 21)):
                if cl[k] < ma10[k] * 0.99 or cl[k] < lu_low * 0.99:
                    r_gd = (cl[k] / cost - 1.0) * 100.0
                    break
            if r_gd is None:
                kk = min(n - 1, i + 20)
                r_gd = (cl[kk] / cost - 1.0) * 100.0
            guard_ret.append(r_gd)
            last_trade_end = i + 20
            sigs.append({"code": code, "date": dt[i], "base": round(r_base, 2),
                         "guard": round(r_gd, 2)})
    out = {
        "ts": "2026-12-21",
        "window": "%s ~ 最新" % a.start,
        "rule": "近10日涨停 + MA5>MA10>MA20 且 MA20 上行 + 守MA10；"
                "baseline=-6%止损/持5日；guard=破MA10或涨停低点移动止盈(最长20日)",
        "scanned": st["scanned"], "signals": st["signals"],
        "baseline_hold5": _stat(base_ret),
        "nostop5": _stat(nostop5_ret),
        "ma10_5": _stat(ma10_5_ret),
        "limit_guard": _stat(guard_ret),
        "fwd5": _stat(fwd5), "fwd10": _stat(fwd10),
        "rows": [
            {"arm": "baseline_hold5", **(_stat(base_ret) or {})},
            {"arm": "nostop5", **(_stat(nostop5_ret) or {})},
            {"arm": "ma10_5", **(_stat(ma10_5_ret) or {})},
            {"arm": "limit_guard", **(_stat(guard_ret) or {})},
            {"arm": "signal_fwd5", **(_stat(fwd5) or {})},
            {"arm": "signal_fwd10", **(_stat(fwd10) or {})},
        ],
        "conclusion": (
            "信号 %d 笔（%d 只扫描）：baseline 均%.2f%%/胜%.0f%%/PF%.2f；"
            "无硬止损持5日 均%.2f%%/胜%.0f%%/PF%.2f；"
            "破MA10移动止盈(≤5日) 均%.2f%%/胜%.0f%%/PF%.2f；"
            "破MA10移动止盈(≤20日) 均%.2f%%/胜%.0f%%/PF%.2f；"
            "信号后 D+5 均%.2f%%/胜%.0f%%，D+10 均%.2f%%/胜%.0f%%。"
            % (st["signals"], st["scanned"],
               (_stat(base_ret) or {}).get("mean", 0), (_stat(base_ret) or {}).get("win", 0),
               (_stat(base_ret) or {}).get("pf", 0),
               (_stat(nostop5_ret) or {}).get("mean", 0), (_stat(nostop5_ret) or {}).get("win", 0),
               (_stat(nostop5_ret) or {}).get("pf", 0),
               (_stat(ma10_5_ret) or {}).get("mean", 0), (_stat(ma10_5_ret) or {}).get("win", 0),
               (_stat(ma10_5_ret) or {}).get("pf", 0),
               (_stat(guard_ret) or {}).get("mean", 0), (_stat(guard_ret) or {}).get("win", 0),
               (_stat(guard_ret) or {}).get("pf", 0),
               (_stat(fwd5) or {}).get("mean", 0), (_stat(fwd5) or {}).get("win", 0),
               (_stat(fwd10) or {}).get("mean", 0), (_stat(fwd10) or {}).get("win", 0))),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    print(out["conclusion"])
    print("落盘", OUT)


if __name__ == "__main__":
    main()
