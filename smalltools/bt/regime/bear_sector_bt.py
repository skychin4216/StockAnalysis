# -*- coding: utf-8 -*-
"""熊市超跌反弹「板块 + 形态 + 深度」统计（2026-11-03，用户需求：数据驱动，不拍脑袋）。

回答三个问题：
  ① 超跌反弹该选哪些板块？为什么？—— 分板块统计反弹胜率/收益，并关联板块前期跌幅、市值。
  ② 下跌中的 β 该怎么操作才拿到最大收益？—— 分下跌形态（急跌/SELL_OFF深跌/一路拉低/高位回踩/缓跌）
     统计各形态的前向收益，明确「哪些该买、哪些该拦」。
  ③ 超跌深度 × 持有期 的反弹路径。

口径：
  熊市 = 科创50空头 或 上证跌透（复用 _bear_rebound_bt.build_bear_index）
  买入价 = 当日收盘；深跌超跌 = 5日跌≥8% 且 pos60≤20
  板块 = _industry_ext()（东财行业，98.3% 覆盖）
  基本面代理 = _market_snapshot.json 的市值/换手（离线，无偏）；历史 ROE/净利本机不可得，用市值/换手近似

用法：
    python smalltools/bear_sector_bt.py
    python smalltools/bear_sector_bt.py --min-n 80 --top 20 --json
"""
from __future__ import annotations
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---


import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from datetime import datetime

import numpy as np

sys.path.insert(0, TOOLS)
from kline import kline_store as K # noqa: E402
from bt.forward.bear_rebound_bt import (  # noqa: E402
    build_bear_index, _snaps_of, _roll_pos, _ret_n, _fwd_extreme)

DATA = os.path.join(_ROOT, "data")
OUT_JSON = os.path.join(DATA, "stats", "bear_sector_bt.json")


def _sec_map():
    m = {}
    try:
        from util.industry_map import build_industry
        m.update(build_industry())
    except Exception:  # noqa: BLE001
        pass
    try:
        snap = json.load(open(os.path.join(DATA, "_market_snapshot.json"), encoding="utf-8")) or {}
        for full, info in snap.items():
            code = str(full)[-6:]
            if code in m:
                continue
            sec = (info or {}).get("industry") or ""
            if sec:
                m[code] = sec
    except Exception:  # noqa: BLE001
        pass
    return m


def _fund_map():
    m = {}
    try:
        snap = json.load(open(os.path.join(DATA, "_market_snapshot.json"), encoding="utf-8")) or {}
        for full, info in snap.items():
            code = str(full)[-6:]
            m[code] = {"mcap": (info or {}).get("mv_total_yi") or 0.0,
                       "turn": (info or {}).get("turnover") or 0.0}
    except Exception:  # noqa: BLE001
        pass
    return m


def _mcap_bucket(mcap):
    if not mcap or mcap <= 0:
        return "未知"
    if mcap >= 500:
        return "大盘>=500亿"
    if mcap >= 100:
        return "中盘100-500亿"
    return "小盘<100亿"


def _shape_mask(cl, hi, lo, pos, drop5, i):
    """返回形态标签（单日优先，互斥）。cl/hi/lo 为整段数组，i 为 asof 索引。"""
    if i < 3:
        return "数据不足"
    today = (cl[i] / cl[i - 1] - 1) * 100 if cl[i - 1] > 0 else 0.0
    seg_hi = hi[i - 19:i + 1].max() if i >= 19 else hi[:i + 1].max()
    seg_lo = lo[i - 19:i + 1].min() if i >= 19 else lo[:i + 1].min()
    rp = (cl[i] - seg_lo) / (seg_hi - seg_lo) if seg_hi > seg_lo else 0.5
    consec = (cl[i] < cl[i - 1]) and (cl[i - 1] < cl[i - 2]) and (cl[i - 2] < cl[i - 3])
    if today <= -5.0:
        return "急跌(单日<=-5%)"
    if today <= -3.0 and rp <= 0.33:
        return "SELL_OFF深跌(跌>3%收低位)"
    if consec and drop5 <= -5.0:
        return "一路拉低(连跌)"
    if pos > 40.0 and drop5 <= -5.0:
        return "高位回踩(pos60>40)"
    if drop5 <= -5.0:
        return "缓跌(5日跌但温和)"
    return "其他"


class Acc:
    def __init__(self):
        self.n = 0
        self.peak5 = []
        self.c5 = []
        self.c10 = []
        self.c20 = []

    def add(self, peak5, c5, c10, c20):
        for v in (peak5, c5, c10, c20):
            if v is None or (isinstance(v, float) and np.isnan(v)):
                return
        self.n += 1
        self.peak5.append(peak5)
        self.c5.append(c5)
        self.c10.append(c10)
        self.c20.append(c20)

    def stat(self):
        if not self.n:
            return None
        a = np.array(self.peak5)
        return {
            "n": self.n,
            "peak_win": round(100.0 * (a >= 0.2).mean(), 1),
            "c5_win": round(100.0 * (np.array(self.c5) >= 0.2).mean(), 1),
            "c5": round(float(np.mean(self.c5)), 2),
            "c10_win": round(100.0 * (np.array(self.c10) >= 0.2).mean(), 1),
            "c10": round(float(np.mean(self.c10)), 2),
            "c20_win": round(100.0 * (np.array(self.c20) >= 0.2).mean(), 1),
            "c20": round(float(np.mean(self.c20)), 2),
        }


def _agg(items, sort_key="c20", reverse=True):
    out = {}
    for k, a in items.items():
        s = a.stat()
        if s:
            out[k] = s
    return sorted(out.items(), key=lambda kv: kv[1].get(sort_key) or -999, reverse=reverse)


def run(start="2015-01-01", min_n=80):
    store = K.load_store()
    bear = build_bear_index(store)
    sec = _sec_map()
    fund = _fund_map()
    by_sec, by_mcap, by_shape, by_depth = {}, {}, {}, {}
    codes = [c for c in store.keys() if not (c.startswith("sh000") or c.startswith("sz399"))]
    used = 0
    for code in codes:
        snaps = _snaps_of(store, code)
        if len(snaps) < 90:
            continue
        code6 = str(code)[-6:]
        s = sec.get(code6, "未知")
        f = fund.get(code6, {})
        dates = [x.get("date") for x in snaps]
        n = len(snaps)
        cl = np.array([x.get("close") or np.nan for x in snaps], dtype=float)
        hi = np.array([x.get("high") or np.nan for x in snaps], dtype=float)
        lo = np.array([x.get("low") or np.nan for x in snaps], dtype=float)
        # 数据卫生：复权/除权毛刺（close<=0 或 单日涨跌>21% 超出涨跌停上限）标记为坏点，
        # 前向收益窗口跨过坏点的样本直接跳过（避免航运/银行高分红"加法复权"把均值吹到 +133%）。
        day_chg = np.zeros(n)
        day_chg[1:] = np.where(cl[:-1] > 0, (cl[1:] / cl[:-1] - 1.0) * 100.0, 0.0)
        bad = ((cl <= 0) | (np.abs(day_chg) > 21.0)).astype(float)
        bad_cum = np.cumsum(bad)
        pos = _roll_pos(cl) * 100.0
        drop5 = _ret_n(cl, 5)
        fmax5 = _fwd_extreme(hi, 5, np.nanmax)
        peak5 = (fmax5 / cl - 1.0) * 100.0
        c5 = np.full(n, np.nan); c5[:n - 5] = (cl[5:] / cl[:-5] - 1) * 100
        c10 = np.full(n, np.nan); c10[:n - 10] = (cl[10:] / cl[:-10] - 1) * 100
        c20 = np.full(n, np.nan); c20[:n - 20] = (cl[20:] / cl[:-20] - 1) * 100
        is_bear = np.array([bool(bear.get(d, False)) for d in dates])
        base = (~np.isnan(peak5)) & (~np.isnan(pos)) & (cl > 0) & is_bear
        base &= np.array([d >= start for d in dates])
        base &= (drop5 <= -8.0) & (pos <= 20.0)  # 深跌超跌
        idxs = np.where(base)[0]
        if not idxs.size:
            continue
        used += 1
        mcb = _mcap_bucket(f.get("mcap"))
        for i in idxs:
            if bad_cum[min(int(i) + 20, n - 1)] - bad_cum[int(i)] > 0:
                continue  # 前向 20 日窗口跨过复权/除权毛刺，跳过
            p5 = peak5[i]; c5v = c5[i]; c10v = c10[i]; c20v = c20[i]
            if np.isnan(c5v) or np.isnan(c20v):
                continue
            by_sec.setdefault(s, Acc()).add(p5, c5v, c10v, c20v)
            by_mcap.setdefault(mcb, Acc()).add(p5, c5v, c10v, c20v)
            shp = _shape_mask(cl, hi, lo, float(pos[i]), float(drop5[i]), int(i))
            by_shape.setdefault(shp, Acc()).add(p5, c5v, c10v, c20v)
            d = -drop5[i]
            db = ("跌8-12%" if d < 12 else "跌12-15%" if d < 15 else "跌15-20%" if d < 20 else "跌>=20%")
            by_depth.setdefault(db, Acc()).add(p5, c5v, c10v, c20v)
    res = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "start": start, "n_stocks": used, "min_n": min_n,
        "sec_top": _agg(by_sec, "c20")[:30],
        "sec_bottom": _agg(by_sec, "c20", False)[:15],
        "by_mcap": _agg(by_mcap, "c20"),
        "by_shape": _agg(by_shape, "c20"),
        "by_depth": _agg(by_depth, "c20"),
    }
    # 过滤 n 太小的板块
    res["sec_top"] = [kv for kv in res["sec_top"] if kv[1]["n"] >= min_n]
    return res


def _line(tag, s):
    if not s:
        return "%-22s %s" % (tag, "—")
    return ("%-22s n=%6d 峰值胜%5.1f%% | 5日 %+6.2f(%4.1f%%) | 10日 %+6.2f(%4.1f%%) | "
            "20日 %+6.2f(%4.1f%%)"
            % (tag, s["n"], s["peak_win"], s["c5"], s["c5_win"],
               s["c10"], s["c10_win"], s["c20"], s["c20_win"]))


def print_report(res):
    print("熊市超跌反弹·板块/形态统计 ｜ 起始 %s ｜ 覆盖股票 %d 只" % (res["start"], res["n_stocks"]))
    print("条件：熊市 + 5日跌≥8% 且 pos60≤20（深跌超跌），买入价=当日收盘\n")
    print("① 反弹最猛板块 Top15（按 20日收盘均值）")
    for k, s in res["sec_top"][:15]:
        print("  " + _line(k, s))
    print("\n② 反弹最弱板块 Bottom10")
    for k, s in res["sec_bottom"][:10]:
        print("  " + _line(k, s))
    print("\n③ 按市值分组")
    for k, s in res["by_mcap"]:
        print("  " + _line(k, s))
    print("\n④ 按下跌形态（哪些该买、哪些该拦）")
    for k, s in res["by_shape"]:
        print("  " + _line(k, s))
    print("\n⑤ 按超跌深度")
    for k, s in res["by_depth"]:
        print("  " + _line(k, s))


def main(argv=None):
    ap = argparse.ArgumentParser(description="熊市超跌反弹 板块/形态统计")
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--min-n", type=int, default=80)
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = run(a.start, a.min_n)
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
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
