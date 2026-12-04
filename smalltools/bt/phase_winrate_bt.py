# -*- coding: utf-8 -*-
"""四相 vs 三态「正确率 / 盈亏比」测量（2026-11-03，用户新口径）。

成功定义（用户 2026-11-03 定）：
    买入后 D+1~D+5 期间上涨幅度：
        < 0.2%       失败
        0.2% ~ 1%    合格
        1%  ~ 2%     良
        > 2%         优秀
    正确率 = 合格以上（≥0.2%）占比。

两套口径：
    peak   峰值口径：D+1~D+5 任一日最高价 ≥ 买入收盘×1.002（=「弹了就跑」给过机会）
    close  收盘口径：D+5 收盘 ≥ 买入收盘×1.002（= 持有 5 日不亏）

输入：已有的 _phase_chain_bt_*.json（含 rows.asof + phase_codes + state3_codes），
用全量 cache 重算峰值/收盘收益 —— **不重跑慢链**，秒级出结果。

盈亏比 = 平均盈利 / |平均亏损|（按收盘口径，0.2% 为盈亏分界）。

用法：
    python smalltools/phase_winrate_bt.py --in data/stats/_phase_chain_bt_mid_main_v9.json
    python smalltools/phase_winrate_bt.py --in data/stats/_phase_chain_bt_long_main_v1.json --k 1,3
"""
from __future__ import annotations
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---


import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, TOOLS)
from phase.phase_chain_bt import load_cache, cache_key  # noqa: E402

ROOT = _ROOT
WINDOW = 5


def _snaps(cache, code):
    return (cache.get(code) or {}).get("snaps") or []


def gains(cache, code, asof, n=WINDOW):
    """返回 (peak_gain, term_gain, entry_close)。数据不足返回 None。"""
    snaps = _snaps(cache, code)
    idx = None
    for i, s in enumerate(snaps):
        if s.get("date") >= asof:
            idx = i
            break
    if idx is None or idx + n >= len(snaps):
        return None
    c0 = snaps[idx].get("close")
    if not c0:
        return None
    highs = [s.get("high") for s in snaps[idx + 1:idx + 1 + n]]
    highs = [h for h in highs if h]
    c1 = snaps[idx + n].get("close")
    if not highs or not c1:
        return None
    peak = (max(highs) / c0 - 1.0) * 100.0
    term = (c1 / c0 - 1.0) * 100.0
    return (peak, term, c0)


def grade(v):
    if v < 0.2:
        return "失败"
    if v < 1.0:
        return "合格"
    if v < 2.0:
        return "良"
    return "优秀"


class Acc:
    def __init__(self):
        self.n = 0
        self.gp = {"失败": 0, "合格": 0, "良": 0, "优秀": 0}
        self.gc = {"失败": 0, "合格": 0, "良": 0, "优秀": 0}
        self.sum_p = 0.0
        self.sum_c = 0.0
        self.win_c = 0.0     # 收盘口径盈利合计
        self.loss_c = 0.0    # 收盘口径亏损合计
        self.n_win = 0
        self.n_loss = 0

    def add(self, g):
        if not g:
            return
        peak, term, _c0 = g
        self.n += 1
        self.gp[grade(peak)] += 1
        self.gc[grade(term)] += 1
        self.sum_p += peak
        self.sum_c += term
        if term >= 0.2:
            self.win_c += term
            self.n_win += 1
        else:
            self.loss_c += term
            self.n_loss += 1

    def stat(self):
        if not self.n:
            return None
        ok_p = (self.n - self.gp["失败"]) * 100.0 / self.n
        ok_c = (self.n - self.gc["失败"]) * 100.0 / self.n
        avg_win = self.win_c / self.n_win if self.n_win else 0.0
        avg_loss = abs(self.loss_c / self.n_loss) if self.n_loss else 0.0
        ratio = (avg_win / avg_loss) if avg_loss else None
        return {
            "n": self.n,
            "win_peak": round(ok_p, 1), "mean_peak": round(self.sum_p / self.n, 2),
            "win_close": round(ok_c, 1), "mean_close": round(self.sum_c / self.n, 2),
            "pl_ratio": round(ratio, 2) if ratio is not None else None,
            "grade_peak": {k: round(100.0 * v / self.n, 1) for k, v in self.gp.items()},
            "grade_close": {k: round(100.0 * v / self.n, 1) for k, v in self.gc.items()},
        }


def run(infile, ks=(1, 3, 5)):
    d = json.load(open(infile, encoding="utf-8"))
    rows = d.get("rows") or []
    cache = load_cache()
    period = d.get("period", "?")
    board = d.get("board", "?")
    res = {}
    for k in ks:
        acc = {"phase": Acc(), "state3": Acc()}
        for r in rows:
            asof = r["asof"]
            for side in ("phase", "state3"):
                codes = (r.get("%s_codes" % side) or [])[:k]
                for c in codes:
                    ck = cache_key(cache, c) or c
                    g = gains(cache, ck, asof)
                    acc[side].add(g)
        res["k%d" % k] = {"phase": acc["phase"].stat(), "state3": acc["state3"].stat()}
    return {"period": period, "board": board, "anchors": len(rows),
            "window": WINDOW, "infile": infile, "k": res}


def print_report(res):
    print("四相 vs 三态 正确率/盈亏比 ｜ period=%s board=%s 锚点=%d ｜ 窗口 D+1~D+%d"
          % (res["period"], res["board"], res["anchors"], res["window"]))
    print("%-4s %-7s | %-26s | %-26s" % ("k", "侧", "峰值口径(弹了就跑)", "收盘口径(持5日)"))
    print("  %-5s %-5s | %s | %s" % ("", "",
                                     "正确率 均值 失败/合格/良/优秀",
                                     "正确率 均值 盈亏比 失败/合格/良/优秀"))
    for k, v in res["k"].items():
        for side in ("phase", "state3"):
            s = v[side]
            if not s:
                print("  %-5s %-5s | %s" % (k, side, "—"))
                continue
            gp, gc = s["grade_peak"], s["grade_close"]
            print("  %-5s %-5s | %5.1f%% %+6.2f %s/%s/%s/%s | %5.1f%% %+6.2f %5s %s/%s/%s/%s"
                  % (k, side, s["win_peak"], s["mean_peak"],
                     gp["失败"], gp["合格"], gp["良"], gp["优秀"],
                     s["win_close"], s["mean_close"],
                     ("%.2f" % s["pl_ratio"]) if s["pl_ratio"] is not None else "—",
                     gc["失败"], gc["合格"], gc["良"], gc["优秀"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description="四相 vs 三态 正确率测量")
    ap.add_argument("--in", dest="infile", required=True)
    ap.add_argument("--k", default="1,3,5")
    a = ap.parse_args(argv)
    ks = [int(x) for x in a.k.split(",") if x.strip()]
    res = run(a.infile, ks)
    print_report(res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
