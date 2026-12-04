# -*- coding: utf-8 -*-
"""亏损 vs 绩优 超跌反弹差异统计（2026-11-03，问题1 方案②）

验证「周期股铁律：买在利润低/亏损（PE 高）、卖在利润爆表（PE 低）」。
命题：超跌反弹场景下，亏损股 vs 绩优股，谁反弹更强？
  · 若亏损股前向收益显著 > 绩优股 → 印证「买亏损、卖绩优」；
  · 反之则证伪。

数据：
  · 业绩 = 东财 RPT_LICO_FN_CPD（sjltz 净利同比% / roe 加权ROE%）
      --hist     历史回溯（默认）：拉全历史报告期缓存 data/_em_perf_hist.json，
                 按「t 日前最近已披露报告期」给每个超跌日归类（无未来函数）
      --snapshot 当前快照代理：用 data/_em_perf_*.json 最新报告期（项目既有做法，
                 快但有时点偏差，适合快速交叉验证）
  · 日K = data/kline_store.json 全池（剔除 sh000*/sz399* 指数）

分类（按 roe 四档，贴合「亏损 → 利润爆表」谱系）：
      loss    亏损     roe < 0
      micro   微利     0 <= roe < 8
      mid     中利     8 <= roe < 15
      quality 绩优     roe >= 15
  另附 sjltz 两档：down(sjltz<0 利润下滑) / up(sjltz>0 利润增长)

超跌事件：距60日高回撤 dd60 <= -25%（主口径，可 --min-dd60 调整）

收益：t 日收盘买入 → t+N 收盘卖出，N ∈ {5,10,20,60}，无未来函数

输出：分组 × 窗口 的 n / 胜率 / 均值 / 中位，落 data/stats/_loss_vs_quality_bt.json

用法：
  python smalltools/loss_vs_quality_bt.py --snapshot      # 快照代理，秒级出结论
  python smalltools/loss_vs_quality_bt.py --hist          # 历史回溯（首次拉缓存较慢）
  python smalltools/loss_vs_quality_bt.py --start 2018-01-01 --min-dd60 -30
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
from datetime import date, datetime

import numpy as np

sys.path.insert(0, TOOLS)
from kline import kline_store as K # noqa: E402
from market.board_peg_report import _em_fetch_period, em_perf_map  # noqa: E402

ROOT = _ROOT
DATA_DIR = os.path.join(ROOT, "data")
HIST_CACHE = os.path.join(DATA_DIR, "_em_perf_hist.json")
OUT_JSON = os.path.join(DATA_DIR, "stats", "_loss_vs_quality_bt.json")

WINDOWS = (5, 10, 20, 60)
INDEX_PREFIX = ("sh000", "sz399")

ROE_GROUPS = [
    ("亏损 roe<0", "loss"),
    ("微利 0<=roe<8", "micro"),
    ("中利 8<=roe<15", "mid"),
    ("绩优 roe>=15", "quality"),
]
SJLTZ_GROUPS = [
    ("利润下滑 sjltz<0", "down"),
    ("利润增长 sjltz>0", "up"),
]

_DEADLINE = {
    (3, 31): lambda p: date(p.year, 4, 30),
    (6, 30): lambda p: date(p.year, 8, 31),
    (9, 30): lambda p: date(p.year, 10, 31),
    (12, 31): lambda p: date(p.year + 1, 4, 30),
}
_avail_cache = {}


def avail_period(t_str):
    """t_str 'YYYY-MM-DD' -> 该日已披露的最新报告期 'YYYY-MM-DD'（无未来函数）。

    披露截止：一季报04-30 / 中报08-31 / 三季报10-31 / 年报次年04-30。
    """
    if t_str in _avail_cache:
        return _avail_cache[t_str]
    t = date.fromisoformat(t_str)
    cands = []
    for yy in (t.year, t.year - 1, t.year - 2):
        cands += [date(yy, 3, 31), date(yy, 6, 30),
                  date(yy, 9, 30), date(yy, 12, 31)]
    res = None
    for c in sorted(cands, reverse=True):
        if c <= t and _DEADLINE[(c.month, c.day)](c) <= t:
            res = c.isoformat()
            break
    _avail_cache[t_str] = res
    return res


def _all_periods(start_year, end_year):
    out = []
    for yy in range(start_year, end_year + 1):
        for m, d in ((3, 31), (6, 30), (9, 30), (12, 31)):
            dt = date(yy, m, d)
            if dt <= date.today():
                out.append(dt)
    return out


def load_perf_hist(store_codes, start_year, log=print):
    """{报告期'YYYY-MM-DD': {code6: [sjltz, roe]}}。拉全历史报告期，缓存 _em_perf_hist.json。"""
    if os.path.isfile(HIST_CACHE):
        try:
            with open(HIST_CACHE, encoding="utf-8") as f:
                d = json.load(f)
            if (d.get("meta") or {}).get("start_year") == start_year:
                log("  历史业绩：读缓存（%d 期）" % len(d.get("perf") or {}))
                return d.get("perf") or {}
        except Exception:  # noqa: BLE001
            pass
    periods = _all_periods(start_year, date.today().year)
    perf = {}
    for i, p in enumerate(periods):
        m = _em_fetch_period(p, log=log)
        sub = {c: [m[c]["sjltz"], m[c].get("roe")]
               for c in store_codes if c in m and m[c].get("sjltz") is not None}
        if sub:
            perf[p.isoformat()] = sub
        log("  历史业绩 %s：%d 只（%d/%d）" % (p.isoformat(), len(sub), i + 1, len(periods)))
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(HIST_CACHE, "w", encoding="utf-8") as f:
            json.dump({"meta": {"generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                "start_year": start_year}, "perf": perf},
                      f, ensure_ascii=False)
    except OSError as e:
        log("  历史业绩缓存写盘失败：%s" % e)
    return perf


def load_perf_snapshot(store_codes, log=print):
    """当前快照代理：固定用最新报告期（data/_em_perf_*.json），映射到虚拟报告期 'SNAPSHOT'。"""
    snap = em_perf_map(list(store_codes), log=log)
    sub = {c: [snap[c]["sjltz"], snap[c].get("roe")]
           for c in store_codes if c in snap and snap[c].get("sjltz") is not None}
    return {"SNAPSHOT": sub}


def _snaps_of(store, code):
    v = store.get(code)
    if isinstance(v, dict):
        return v.get("snaps") or []
    return v or []


def _roll_dd60(c, win=60):
    """dd60[i] = (close[i] - max(近60日含当前)) / max * 100，距60日高回撤%（<=0）。"""
    n = len(c)
    dd = np.full(n, np.nan)
    if n < win:
        return dd
    sw = np.lib.stride_tricks.sliding_window_view(c, win)
    hi = sw.max(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        dd[win - 1:] = np.where(hi > 0, (c[win - 1:] - hi) / hi * 100.0, np.nan)
    return dd


def _roll_pos(c, win=60):
    """pos60 = (收盘 - 60日最低) / (60日最高 - 60日最低)，含当前。"""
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


def _fwd_close(c, w):
    """r[i] = (c[i+w] / c[i] - 1) * 100，持到 t+N 收盘，尾部补 nan。"""
    n = len(c)
    r = np.full(n, np.nan)
    if n <= w:
        return r
    fc = np.full(n, np.nan)
    fc[:n - w] = c[w:]
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where((c > 0) & ~np.isnan(fc), (fc / c - 1.0) * 100.0, np.nan)
    return r


def classify(sjltz, roe):
    """返回 (roe_group, sjltz_group)。"""
    if roe is None:
        rg = None
    elif roe < 0:
        rg = "loss"
    elif roe < 8:
        rg = "micro"
    elif roe < 15:
        rg = "mid"
    else:
        rg = "quality"
    if sjltz is None:
        sg = None
    elif sjltz < 0:
        sg = "down"
    else:
        sg = "up"
    return rg, sg


def run(start="2018-01-01", min_dd60=-25.0, hist=True, log=print):
    store = K.load_store()
    codes = [c for c in store if not c.startswith(INDEX_PREFIX)]
    store_codes = set()
    for c in codes:
        store_codes.add(c[2:] if len(c) > 2 else c)

    start_year = int(start[:4])
    if hist:
        perf = load_perf_hist(store_codes, max(start_year - 1, 2008), log=log)
        mode = "hist"
    else:
        perf = load_perf_snapshot(store_codes, log=log)
        mode = "snapshot"

    # acc[key][w] = 收益列表
    acc = {"base": {w: [] for w in WINDOWS}}
    for _, k in ROE_GROUPS:
        acc[k] = {w: [] for w in WINDOWS}
    for _, k in SJLTZ_GROUPS:
        acc[k] = {w: [] for w in WINDOWS}

    used = 0
    for code in codes:
        snaps = _snaps_of(store, code)
        if len(snaps) < 90:
            continue
        code6 = code[2:] if len(code) > 2 else code
        dates = [x.get("date") for x in snaps]
        c = np.array([x.get("close") or np.nan for x in snaps], dtype=float)
        n = len(c)
        dd60 = _roll_dd60(c)
        rB = {w: _fwd_close(c, w) for w in WINDOWS}
        base = ~np.isnan(dd60) & ~np.isnan(c) & (c > 0)
        mask = base & (dd60 <= min_dd60)
        if not mask.any():
            continue
        used += 1
        idxs = np.where(mask)[0]
        for i in idxs:
            t = dates[i]
            if t < start:
                continue
            period = "SNAPSHOT" if mode == "snapshot" else avail_period(t)
            if period is None:
                continue
            pd = perf.get(period)
            if not pd:
                continue
            rec = pd.get(code6)
            if not rec:
                continue
            sjltz, roe = rec[0], rec[1]
            rg, sg = classify(sjltz, roe)
            for w in WINDOWS:
                r = rB[w][i]
                if np.isnan(r):
                    continue
                acc["base"][w].append(float(r))
                if rg:
                    acc[rg][w].append(float(r))
                if sg:
                    acc[sg][w].append(float(r))

    res = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "mode": mode, "start": start, "min_dd60": min_dd60,
           "n_stocks": used}
    for key in acc:
        res[key] = {}
        for w in WINDOWS:
            arr = np.array(acc[key][w], dtype=float)
            arr = arr[~np.isnan(arr)]
            res[key][w] = {
                "n": int(arr.size),
                "win": round(float((arr > 0).mean() * 100), 1) if arr.size else None,
                "mean": round(float(arr.mean()), 2) if arr.size else None,
                "median": round(float(np.median(arr)), 2) if arr.size else None,
                "p25": round(float(np.percentile(arr, 25)), 2) if arr.size else None,
                "p75": round(float(np.percentile(arr, 75)), 2) if arr.size else None,
            }
    return res


def _row(label, s, w):
    if not s or s["n"] == 0:
        return "  %-22s %8s" % (label, "—")
    return ("  %-22s %8d %7.1f%% %8.2f%% %8.2f%% %7.2f%% %7.2f%%"
            % (label, s["n"], s["win"], s["mean"], s["median"], s["p25"], s["p75"]))


def print_report(res):
    print("亏损 vs 绩优 超跌反弹差异 ｜ 模式=%s ｜ 起始=%s ｜ 超跌阈值 dd60<=%.0f%% ｜ 股票%d只"
          % (res["mode"], res["start"], res["min_dd60"], res["n_stocks"]))
    print("口径：t 日收盘买入 → t+N 收盘卖出；胜率 = 收益>0 占比\n")

    for w in WINDOWS:
        print("【前向 N=%d 日】" % w)
        print("  %-22s %8s %7s %8s %8s %7s %7s"
              % ("组别", "样本n", "胜率", "均值%", "中位%", "P25%", "P75%"))
        print("  " + "-" * 72)
        print(_row("全部(不分类)", res["base"][w], w))
        for label, key in ROE_GROUPS:
            print(_row(label, res[key][w], w))
        print("  " + "-" * 72)
        for label, key in SJLTZ_GROUPS:
            print(_row(label, res[key][w], w))

    # 结论：铁律是否成立（loss vs quality，fwd20/60 均值）
    print("\n【结论】周期股铁律（买亏损、卖绩优）验证：")
    for w in (20, 60):
        a = res["loss"][w]
        b = res["quality"][w]
        if a["n"] and b["n"]:
            spread = round(a["mean"] - b["mean"], 2)
            verdict = "印证（亏损反弹更强）" if spread > 0 else "证伪（绩优反弹更强）"
            print("  fwd%d：亏损均 %+.2f%% vs 绩优均 %+.2f%% → spread %+.2f%% → %s"
                  % (w, a["mean"], b["mean"], spread, verdict))
        else:
            print("  fwd%d：样本不足" % w)


def main(argv=None):
    ap = argparse.ArgumentParser(description="亏损 vs 绩优 超跌反弹差异统计")
    ap.add_argument("--start", default="2018-01-01")
    ap.add_argument("--min-dd60", type=float, default=-25.0, help="超跌阈值（距60日高回撤%%，默认-25）")
    ap.add_argument("--snapshot", action="store_true", help="当前快照代理（快，不拉历史）")
    ap.add_argument("--hist", action="store_true", help="历史回溯（默认）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = run(a.start, a.min_dd60, hist=not a.snapshot)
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
