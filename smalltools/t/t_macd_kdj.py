# -*- coding: utf-8 -*-
"""MACD × KDJ 做T A/B（2026-12-21）。

问题：MACD 大方向做T 加上 KDJ 会不会更好？
口径：分片日线（350 根/只，约 1.4 年），MACD(12,26,9) 与 KDJ(9,3,3) 均用 t-1 收盘/最高最低算
（无未来函数）；同日 T 腿沿用 t_macd_ab 的限价单口径（entry 1% / tgt 1.5% / cost 0.15%）。
分桶：MACD 红/绿区间 × KDJ 超买(J>=80)/超卖(J<=20)/中性、KD 金叉/死叉；
另测 MACD 红转绿日「卖多留少 5 日」叠加 KDJ 的 trim5 收益/PF。

用法：python smalltools/t/t_macd_kdj.py --json data/stats_archive/t_macd_kdj_20261221.json
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import pickle
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from t.t_macd_ab import clean_snaps, macd_hist, leg_ret, _stats, SHARD_DIR, COST


def classify(key, name):
    c6 = key[-6:]
    nm = str(name or "")
    if c6.startswith(("000", "399")) and key[:2] in ("sh", "sz"):
        return None
    if "ETF" in nm.upper() or "基金" in nm or c6.startswith(("51", "56", "58", "15", "16", "18")):
        return "etf"
    return "stock"


def kdj_series(snaps, n=9):
    K, D, J = [], [], []
    k = d = 50.0
    for i, s in enumerate(snaps):
        lo = min(x["low"] for x in snaps[max(0, i - n + 1):i + 1])
        hi = max(x["high"] for x in snaps[max(0, i - n + 1):i + 1])
        rsv = 50.0 if hi <= lo else (s["close"] - lo) / (hi - lo) * 100.0
        k = 2.0 / 3.0 * k + 1.0 / 3.0 * rsv
        d = 2.0 / 3.0 * d + 1.0 / 3.0 * k
        K.append(k); D.append(d); J.append(3 * k - 2 * d)
    return K, D, J


def run(limit=0):
    files = sorted(glob.glob(os.path.join(SHARD_DIR, "*.pkl")))
    if limit:
        files = files[::max(1, len(files) // limit)][:limit]
    acc = {}
    trim = {}
    for f in files:
        try:
            d = pickle.load(open(f, "rb"))
        except Exception:
            continue
        key = os.path.basename(f)[:-4]
        g = classify(key, d.get("name"))
        if not g:
            continue
        snaps = clean_snaps(d.get("snaps") or [])
        if len(snaps) < 60:
            continue
        closes = [s["close"] for s in snaps]
        _, _, hist = macd_hist(closes)
        K, D, J = kdj_series(snaps)
        for i in range(40, len(snaps)):
            h, hp = hist[i - 1], hist[i - 2]
            state = "red" if h > 0 else "green"
            j, k, dd = J[i - 1], K[i - 1], D[i - 1]
            kd = "超买J>=80" if j >= 80 else ("超卖J<=20" if j <= 20 else "中性")
            kd2 = "KD金叉" if k > dd else "KD死叉"
            s = snaps[i]
            rs = leg_ret(s["open"], s["high"], s["low"], s["close"], side="sell_first")
            rb = leg_ret(s["open"], s["high"], s["low"], s["close"], side="buy_first")
            for tag in (state, state + "|" + kd, state + "|" + kd2):
                b = acc.setdefault((g, tag), {"sell": [], "buy": []})
                if rs is not None:
                    b["sell"].append(rs)
                if rb is not None:
                    b["buy"].append(rb)
            # 红转绿降仓 5 日
            if hp > 0 >= h and i + 5 < len(snaps):
                tr = (s["open"] - snaps[i + 5]["close"]) / s["open"] * 100 - COST
                fwd = (snaps[i + 5]["close"] / s["close"] - 1) * 100
                for tag in ("ALL", "J<=20", "J>=80", "J20-80", "KD死叉", "KD金叉"):
                    ok = (tag == "ALL" or (tag == "J<=20" and j <= 20) or (tag == "J>=80" and j >= 80)
                          or (tag == "J20-80" and 20 < j < 80) or (tag == "KD死叉" and k <= dd)
                          or (tag == "KD金叉" and k > dd))
                    if ok:
                        t = trim.setdefault((g, tag), {"trim": [], "fwd": []})
                        t["trim"].append(tr); t["fwd"].append(fwd)
    out = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "window": "kline_shards 350 bars (~2025-06~2026-12), daily MACD(12,26,9)+KDJ(9,3,3) asof t-1",
           "intraday_t": {}, "red_to_green_trim5": {}}
    for g in ("etf", "stock"):
        gd = {}
        for st in ("red", "green"):
            for sub in ("", "超买J>=80", "超卖J<=20", "中性", "KD金叉", "KD死叉"):
                tag = st if not sub else st + "|" + sub
                b = acc.get((g, tag))
                if not b:
                    continue
                gd[tag] = {"all": _stats(b["sell"] + b["buy"]),
                           "sell_first": _stats(b["sell"]), "buy_first": _stats(b["buy"])}
        out["intraday_t"][g] = gd
        td = {}
        for tag in ("ALL", "J<=20", "J>=80", "J20-80", "KD死叉", "KD金叉"):
            t = trim.get((g, tag))
            if not t:
                continue
            td[tag] = {"trim5": _stats(t["trim"]),
                       "fwd5_mean": round(sum(t["fwd"]) / len(t["fwd"]), 3) if t["fwd"] else 0.0}
        out["red_to_green_trim5"][g] = td
    return out


def main():
    ap = argparse.ArgumentParser(description="MACD×KDJ 做T A/B")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    out = run(limit=a.limit)
    for g in ("etf", "stock"):
        print("\n=== %s · MACD 区间 × KDJ 日内做T ===" % g.upper())
        for tag, d in out["intraday_t"].get(g, {}).items():
            if "|" not in tag:
                continue
            print("  %-16s n=%-6d ALL PF=%.2f mean=%+.3f | 反T PF=%.2f | 正T PF=%.2f"
                  % (tag, d["all"]["n"], d["all"]["pf"], d["all"]["mean"],
                     d["sell_first"]["pf"], d["buy_first"]["pf"]))
        print("=== %s · 红转绿 卖多留少 5 日 ===" % g.upper())
        for tag, d in out["red_to_green_trim5"].get(g, {}).items():
            t = d["trim5"]
            print("  %-8s n=%-5d trim5 mean=%+.3f%% PF=%.2f win=%.1f%% | fwd5=%+.3f%%"
                  % (tag, t["n"], t["mean"], t["pf"], t["win"], d["fwd5_mean"]))
    if a.json:
        os.makedirs(os.path.dirname(a.json), exist_ok=True)
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("\n归档 -> %s" % a.json)


if __name__ == "__main__":
    main()
