# -*- coding: utf-8 -*-
"""熊市超跌 β反弹成功率统计（2026-11-03，用户需求：熊市不能完全空仓）。

回答的问题：
    「科创50 空头(熊市) + 个股超跌时，博一把反弹、弹了就跑，成功率到底有多少？」
    按用户新定义的成功分级（D+1~D+5 期间上涨幅度）：
        < 0.2%       失败
        0.2% ~ 1%    合格
        1%  ~ 2%     良
        > 2%         优秀
    正确率 = 合格以上（≥0.2%）占比。

两套口径（缺一不可，见 _left_low_bt 结论：只有收盘口径可执行）：
    A 峰值口径：D+1~D+5 期间任一日最高价 ≥ 买入收盘 ×(1+0.2%)（= 曾给过盈利机会）
    B 收盘口径：D+5 收盘价 ≥ 买入收盘 ×(1+0.2%)（= 持有 5 日不亏）

买入价 = 当日**收盘**（四相/三态的真实下单价，不是最低价挂单，比 _left_low_bt 更真实）。

熊市判定（与四相 gate_of 的 stock 模式空仓条件一致）：
    科创50 sh000688 空头排列（close<MA20<MA60） 或 上证 sh000001 跌透（state3）

无未来函数：只用 date<=t 的历史算超跌特征，前向收益只取 t+1..t+5。

用法：
    python smalltools/_bear_rebound_bt.py
    python smalltools/_bear_rebound_bt.py --start 2019-01-01 --json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _kline_store as K  # noqa: E402

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
OUT_JSON = os.path.join(DATA_DIR, "_bear_rebound_bt.json")
WINDOW = 5

# 超跌分组定义（每组独立统计，用于找「哪种超跌最有反弹价值」）
GROUPS = [
    ("熊市+5日跌>=5%", "drop5"),
    ("熊市+5日跌>=8%", "drop8"),
    ("熊市+5日跌>=12%", "drop12"),
    ("熊市+pos60<=30", "pos30"),
    ("熊市+pos60<=20", "pos20"),
    ("熊市+pos60<=10", "pos10"),
    ("熊市+5日跌>=8%且pos60<=20", "deep"),
]


def _snaps_of(store, code):
    v = store.get(code)
    if isinstance(v, dict):
        return v.get("snaps") or []
    return v or []


def _roll_pos(c, win=60):
    n = len(c)
    pos = np.full(n, np.nan)
    if n < win + 1:
        return pos
    sw = np.lib.stride_tricks.sliding_window_view(c, win)
    lo = sw.min(axis=1)
    hi = sw.max(axis=1)
    rng = hi - lo
    with np.errstate(invalid="ignore", divide="ignore"):
        pos[win - 1:] = np.where(rng > 0, (c[win - 1:] - lo) / rng, np.nan)
    return pos


def _ma_arr(c, n):
    m = np.full(len(c), np.nan)
    if len(c) < n:
        return m
    cs = np.cumsum(np.insert(c, 0, 0.0))
    m[n - 1:] = (cs[n:] - cs[:-n]) / n
    return m


def _ret_n(c, n):
    r = np.full(len(c), np.nan)
    if len(c) > n:
        r[n:] = (c[n:] / c[:-n] - 1.0) * 100.0
    return r


def _fwd_extreme(arr, n, fn):
    L = len(arr)
    out = np.full(L, np.nan)
    if L <= n:
        return out
    stack = np.vstack([arr[k:L - n + k] for k in range(1, n + 1)])
    with np.errstate(invalid="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            out[:L - n] = fn(stack, axis=0)
    return out


def build_bear_index(store):
    """返回 {date: bool} —— 该日是否处于「熊市」（科创50空头 或 上证跌透）。"""
    sh = _snaps_of(store, "sh000001")
    kc = _snaps_of(store, "sh000688")
    if not sh:
        return {}
    sh_dates = [x.get("date") for x in sh]
    sh_c = np.array([x.get("close") or np.nan for x in sh], dtype=float)
    sh_chg5 = _ret_n(sh_c, 5)
    sh_chg20 = _ret_n(sh_c, 20)
    sh_ma20 = _ma_arr(sh_c, 20)
    sh_ma60 = _ma_arr(sh_c, 60)
    sh_pos60 = _roll_pos(sh_c, 60) * 100.0
    # 上证 state3 跌透：近5日<=-4% 或 (收盘<MA60 且 pos60<=20 且 近20日<=-5%)
    sh_dip = (sh_chg5 <= -4.0) | ((sh_c < sh_ma60) & (sh_pos60 <= 20.0) & (sh_chg20 <= -5.0))

    bear = dict.fromkeys(sh_dates, False)
    # 科创50 空头：close < MA20 < MA60
    kc_date_map = {}
    if kc:
        kc_dates = [x.get("date") for x in kc]
        kc_c = np.array([x.get("close") or np.nan for x in kc], dtype=float)
        kc_ma20 = _ma_arr(kc_c, 20)
        kc_ma60 = _ma_arr(kc_c, 60)
        kc_bear = (kc_c < kc_ma20) & (kc_ma20 < kc_ma60)
        for i, d in enumerate(kc_dates):
            kc_date_map[d] = bool(kc_bear[i])
    for i, d in enumerate(sh_dates):
        bear[d] = bool(sh_dip[i]) or bool(kc_date_map.get(d, False))
    return bear


def grade_of(v):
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
        self.gradeA = {"失败": 0, "合格": 0, "良": 0, "优秀": 0}
        self.gradeB = {"失败": 0, "合格": 0, "良": 0, "优秀": 0}
        self.sumA = 0.0
        self.sumB = 0.0

    def add(self, mask, peak, term):
        p = peak[mask]
        t = term[mask]
        p = p[~np.isnan(p)]
        t = t[~np.isnan(t)]
        if not p.size:
            return
        self.n += len(p)
        for v in p:
            self.gradeA[grade_of(v)] += 1
            self.sumA += v
        for v in t:
            self.gradeB[grade_of(v)] += 1
            self.sumB += v

    def stat(self):
        if not self.n:
            return None
        okA = (self.n - self.gradeA["失败"]) * 100.0 / self.n
        okB = (self.n - self.gradeB["失败"]) * 100.0 / self.n
        return {
            "n": self.n,
            "meanA": round(self.sumA / self.n, 3),
            "meanB": round(self.sumB / self.n, 3),
            "winA": round(okA, 1),          # 峰值口径正确率（合格以上）
            "winB": round(okB, 1),          # 收盘口径正确率
            "gradeA": {k: round(100.0 * v / self.n, 1) for k, v in self.gradeA.items()},
            "gradeB": {k: round(100.0 * v / self.n, 1) for k, v in self.gradeB.items()},
        }


def run(start="2015-01-01"):
    store = K.load_store()
    bear = build_bear_index(store)
    acc = {k: Acc() for _, k in GROUPS}
    codes = [c for c in store.keys()
             if not (c.startswith("sh000") or c.startswith("sz399"))]
    used = 0
    for code in codes:
        snaps = _snaps_of(store, code)
        if len(snaps) < 90:
            continue
        dates = [x.get("date") for x in snaps]
        n = len(snaps)
        c = np.array([x.get("close") or np.nan for x in snaps], dtype=float)
        hi = np.array([x.get("high") or np.nan for x in snaps], dtype=float)
        pos60 = _roll_pos(c) * 100.0
        drop5 = _ret_n(c, 5)
        # 前向峰值 / 前向 5 日收盘（相对当日收盘）
        fmax = _fwd_extreme(hi, WINDOW, np.nanmax)
        fc = np.full(n, np.nan)
        fc[:n - WINDOW] = c[WINDOW:]
        peak = (fmax / c - 1.0) * 100.0
        term = (fc / c - 1.0) * 100.0
        peak[-WINDOW:] = np.nan
        term[-WINDOW:] = np.nan
        is_bear = np.array([bool(bear.get(d, False)) for d in dates])
        base = (~np.isnan(peak)) & (~np.isnan(pos60)) & (c > 0) & is_bear
        base &= np.array([d >= start for d in dates])
        if not base.any():
            continue
        used += 1
        masks = {
            "drop5": base & (drop5 <= -5.0),
            "drop8": base & (drop5 <= -8.0),
            "drop12": base & (drop5 <= -12.0),
            "pos30": base & (pos60 <= 30.0),
            "pos20": base & (pos60 <= 20.0),
            "pos10": base & (pos60 <= 10.0),
            "deep": base & (drop5 <= -8.0) & (pos60 <= 20.0),
        }
        for _, key in GROUPS:
            acc[key].add(masks[key], peak, term)
    return {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "start": start, "window": WINDOW, "n_stocks": used,
            "groups": {label: acc[key].stat() for label, key in GROUPS}}


def print_report(res):
    print("熊市超跌 β反弹成功率 ｜ 起始 %s ｜ 股票 %d 只 ｜ 生成 %s"
          % (res["start"], res["n_stocks"], res["generated_at"]))
    print("熊市 = 科创50空头排列 或 上证跌透；买入价 = 当日收盘；窗口 D+1~D+%d" % res["window"])
    print("\n%-26s %9s | %-28s | %-28s" % ("超跌条件", "样本n",
                                            "峰值口径(曾涨到)", "收盘口径(持5日)"))
    print("  %-24s %9s | %s | %s" % ("", "",
                                     "正确率 均值 失败/合格/良/优秀",
                                     "正确率 均值 失败/合格/良/优秀"))
    for label in [g[0] for g in GROUPS]:
        s = res["groups"].get(label)
        if not s:
            print("  %-24s %9s" % (label, "—"))
            continue
        ga = s["gradeA"]; gb = s["gradeB"]
        print("  %-24s %9d | %5.1f%% %+6.2f %s/%s/%s/%s | %5.1f%% %+6.2f %s/%s/%s/%s"
              % (label, s["n"],
                 s["winA"], s["meanA"], ga["失败"], ga["合格"], ga["良"], ga["优秀"],
                 s["winB"], s["meanB"], gb["失败"], gb["合格"], gb["良"], gb["优秀"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description="熊市超跌 β反弹成功率统计")
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = run(a.start)
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    except OSError as e:
        print("落盘失败: %s" % e)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print_report(res)
        print("\n已落盘 %s" % OUT_JSON)
    return 0


if __name__ == "__main__":
    sys.exit(main())
