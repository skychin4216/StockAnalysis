# -*- coding: utf-8 -*-
"""四相 vs 三态「弹了就跑」退出纪律回测（2026-11-03）。

为什么需要它：
    `_phase_chain_bt` 的 fwd_ret 是「死拿 N 日收盘」口径，天然低估盈亏比；
    用户口径「在 D+1~D+5 之间只要涨到 0.2% 以上就是成功」本质是「峰值止盈（弹了就跑）」。
    本脚本按日模拟：买入后 D+1..D+5，任一日盘中触及 +tp 止盈即卖、触及 −sl 止损即卖，
    否则 D+5 收盘卖出。据此算真实「正确率 / 盈亏比 / 均值」。

盈亏比 = 平均盈利 / |平均亏损|（按止盈/止损后实现口径）。

用法：
    python smalltools/_phase_tp_sl_bt.py --in data/_phase_chain_bt_mid_main_v12.json \
        --tp 0.5,1,2 --sl 3,5 --k 1,3
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _phase_chain_bt import load_cache, cache_key  # noqa: E402

WINDOW = 5


def _snaps(cache, code):
    return (cache.get(code) or {}).get("snaps") or []


def _idx(snaps, asof):
    for i, s in enumerate(snaps):
        if s.get("date") >= asof:
            return i
    return None


def simulate(cache, code, asof, tp, sl, n=WINDOW):
    """返回 (realized_pct, 是否止盈, 是否止损)。tp/sl 为百分比正数（如 1.0 表示 +1%）。"""
    snaps = _snaps(cache, code)
    i = _idx(snaps, asof)
    if i is None or i + n >= len(snaps):
        return None
    entry = snaps[i].get("close")
    if not entry:
        return None
    tp_px = entry * (1 + tp / 100.0)
    sl_px = entry * (1 - sl / 100.0)
    for k in range(1, n + 1):
        bar = snaps[i + k]
        hi = bar.get("high")
        lo = bar.get("low")
        if hi and hi >= tp_px:
            return (tp, True, False)
        if lo and lo <= sl_px:
            return (-sl, False, True)
    close = snaps[i + n].get("close")
    if not close:
        return None
    return ((close / entry - 1.0) * 100.0, False, False)


class Acc:
    def __init__(self):
        self.n = 0
        self.wins = []   # 正收益
        self.losses = []  # 负收益

    def add(self, r):
        if r is None:
            return
        self.n += 1
        if r >= 0:
            self.wins.append(r)
        else:
            self.losses.append(r)

    def stat(self):
        if not self.n:
            return None
        avg_win = sum(self.wins) / len(self.wins) if self.wins else 0.0
        avg_loss = abs(sum(self.losses) / len(self.losses)) if self.losses else 0.0
        ratio = (avg_win / avg_loss) if avg_loss else None
        win_rate = len(self.wins) * 100.0 / self.n
        mean = (sum(self.wins) + sum(self.losses)) / self.n
        return {"n": self.n, "win": round(win_rate, 1), "mean": round(mean, 2),
                "ratio": round(ratio, 2) if ratio is not None else None,
                "avg_win": round(avg_win, 2), "avg_loss": round(avg_loss, 2)}


def run(infile, tps=(1.0,), sls=(3.0,), ks=(1, 3, 5)):
    d = json.load(open(infile, encoding="utf-8"))
    rows = d.get("rows") or []
    cache = load_cache()
    out = {}
    for k in ks:
        for tp in tps:
            for sl in sls:
                acc = {"phase": Acc(), "state3": Acc()}
                for r in rows:
                    asof = r["asof"]
                    for side in ("phase", "state3"):
                        codes = (r.get("%s_codes" % side) or [])[:k]
                        for c in codes:
                            ck = cache_key(cache, c) or c
                            res = simulate(cache, ck, asof, tp, sl)
                            if res:
                                acc[side].add(res[0])
                key = "k%d_tp%.1f_sl%.1f" % (k, tp, sl)
                out[key] = {"phase": acc["phase"].stat(), "state3": acc["state3"].stat()}
    return {"period": d.get("period", "?"), "infile": infile, "k": out}


def print_report(res):
    print("「弹了就跑」退出纪律 ｜ period=%s ｜ 窗口 D+1~D+5" % res["period"])
    print("%-16s | %-22s | %-22s" % ("配置", "四相 胜率/均值/盈亏比", "三态 胜率/均值/盈亏比"))
    for k, v in res["k"].items():
        p, l = v["phase"], v["state3"]
        if not p and not l:
            print("%-16s | %s" % (k, "—"))
            continue
        def f(s):
            if not s:
                return "—"
            return "%5.1f%% / %+6.2f / %s" % (s["win"], s["mean"],
                                              ("%.2f" % s["ratio"]) if s["ratio"] is not None else "—")
        print("%-16s | %-22s | %s" % (k, f(p), f(l)))


def main(argv=None):
    ap = argparse.ArgumentParser(description="弹了就跑 退出纪律回测")
    ap.add_argument("--in", dest="infile", required=True)
    ap.add_argument("--tp", default="1")
    ap.add_argument("--sl", default="3")
    ap.add_argument("--k", default="1,3,5")
    a = ap.parse_args(argv)
    tps = [float(x) for x in a.tp.split(",") if x.strip()]
    sls = [float(x) for x in a.sl.split(",") if x.strip()]
    ks = [int(x) for x in a.k.split(",") if x.strip()]
    res = run(a.infile, tps, sls, ks)
    print_report(res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
