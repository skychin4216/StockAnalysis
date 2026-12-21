# -*- coding: utf-8 -*-
"""近10个月「强势连板主升」股票 · 首次涨停前5~10日特征分析 + 预封板龙头打分。

用户口径（2026-12-21 修正版）：
  ① 统计近10个月「涨停≥3次」的强势股，形态要求（两种满足其一）：
     · 连涨节奏：任意连续4个交易日中最多只有1天回撤（其余交易日连续上涨，无连续阴跌）；
     · 或首板后出现几天连续调整（整理），但调整段必须明显放量（均量≥前5日均量1.5倍，
       放量=主力吸筹，不论调整日涨跌）。
     （注：第一版误写成「至少一次间隔=2日」，已按用户更正重写。）
  ② 看它们第一次涨停前 5~10 个交易日的特征；
  ③ 综合成一张选股算法，用来优化现有龙头选股算法。

口径定义：
  · 涨停阈值：主板 9.5% / 双创(30/68) 19.0% / 北交(8/4) 29.0% / ST 4.8%；
  · 涨停簇：相邻涨停间隔 <=4 个交易日（中间允许回调/整理）；
  · 目标形态（pattern）：簇内涨停 >=3 次、跨度 <=15 交易日，且满足
      clean = 窗口内任意滚动4个交易日中「回撤日(close<前收)」<=1 天；
      voladj = 首板后有调整日(非涨停日)，调整日均量 / 调整日前5日均量 >= 1.5；
    pattern = clean or voladj；
  · 特征窗口：首次涨停 t0 之前的第 5~10 个交易日（t0-10 .. t0-5），只用截至 t0-5 的日线；
  · 对照组：同一时间窗内、未形成目标形态的其他涨停簇（取簇首次涨停前的同一窗口）。

用法：
  python smalltools/leader/limit_streak3_pattern.py [--months 10] [--json]
产物：
  data/stats_archive/limit_streak3_pattern.json
  data/leader/limit_streak3_weights.json（供 leader_score / dragon_head / APK 同口径消费）
"""
from __future__ import print_function

import argparse
import datetime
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

OUT = os.path.join(ROOT, "data", "stats_archive", "limit_streak3_pattern.json")
WEIGHTS_OUT = os.path.join(ROOT, "data", "leader", "limit_streak3_weights.json")
MARKET_DB = os.path.join(ROOT, "data", "market_data.db")


def _f(x):
    try:
        v = float(x or 0)
        return v
    except (TypeError, ValueError):
        return 0.0


def limit_thr(code, name=""):
    c = str(code or "")[-6:]
    nm = str(name or "").upper().replace("*", "")
    if nm.startswith("ST") or "退" in str(name or ""):
        return 4.8
    if c.startswith(("30", "68")):
        return 19.0
    if c.startswith(("8", "4")):
        return 29.0
    return 9.5


def _is_etf(code):
    c = str(code or "")[-6:]
    return c[:2] in ("51", "56", "58", "15", "16", "18")


def _load_turnover(codes, start):
    if not os.path.exists(MARKET_DB):
        return {}
    try:
        import sqlite3
        con = sqlite3.connect(MARKET_DB)
        codes = list(codes)
        out = {}
        # 分块查，避免 SQLite 变量上限
        for k in range(0, len(codes), 500):
            part = codes[k:k + 500]
            q = ("SELECT secid, date, turnover FROM kline WHERE turnover>0 AND date>=? "
                 "AND secid IN (%s)" % ",".join("?" for _ in part))
            for secid, date, tv in con.execute(q, [start] + part):
                out.setdefault(str(secid), {})[str(date)] = float(tv)
        con.close()
        return out
    except Exception:
        return {}


def find_episodes(snaps, code, name, start, end):
    """返回涨停簇列表：每个簇含 lu_idx 列表、gaps、是否 pattern(clean/voladj)。"""
    cl = [_f(s.get("close")) for s in snaps]
    vol = [_f(s.get("volume")) for s in snaps]
    dt = [str(s.get("date") or "") for s in snaps]
    thr = limit_thr(code, name)
    lu = []
    for i in range(1, len(cl)):
        if not (start <= dt[i] <= end):
            continue
        if cl[i - 1] > 0 and (cl[i] / cl[i - 1] - 1.0) * 100.0 >= thr:
            lu.append(i)
    if not lu:
        return []
    clusters, cur = [], [lu[0]]
    for x in lu[1:]:
        if x - cur[-1] <= 4:
            cur.append(x)
        else:
            clusters.append(cur)
            cur = [x]
    clusters.append(cur)
    out = []
    for clu in clusters:
        gaps = [clu[k + 1] - clu[k] for k in range(len(clu) - 1)]
        span = clu[-1] - clu[0]
        strict = bool(len(clu) >= 3 and all(g == 2 for g in gaps))
        # ── 2026-12-21 修正口径 ──
        # clean：任意滚动4个交易日窗口内回撤日(close<前收)≤1
        i0, i1 = clu[0], clu[-1]
        downs = [k for k in range(i0 + 1, i1 + 1) if cl[k] < cl[k - 1]]
        max_down4 = 0
        for s in range(i0, i1 - 2):
            w = 0
            for k in range(s + 1, min(s + 3, i1) + 1):
                if cl[k] < cl[k - 1]:
                    w += 1
            max_down4 = max(max_down4, w)
        clean = bool(len(clu) >= 3 and span <= 15 and max_down4 <= 1)
        # voladj：首板后到末板前的非涨停调整日，均量≥前5日均量1.5倍
        lu_set = set(clu)
        adj = [k for k in range(i0 + 1, i1) if k not in lu_set]
        ratios = []
        for k in adj:
            if k >= 5:
                vprev = sum(vol[k - 5:k]) / 5.0
                if vprev > 0:
                    ratios.append(vol[k] / vprev)
        adj_vr_mean = round(sum(ratios) / len(ratios), 2) if ratios else 0.0
        adj_vr_min = round(min(ratios), 2) if ratios else 0.0
        voladj = bool(len(clu) >= 3 and span <= 15 and ratios and adj_vr_mean >= 1.5)
        pattern = bool(clean or voladj)
        out.append({
            "code": code, "name": name, "lu_idx": clu,
            "lu_dates": [dt[i] for i in clu], "gaps": gaps,
            "span": span, "strict": strict, "pattern": pattern,
            "clean": clean, "voladj": voladj,
            "max_down4": max_down4,
            "adj_days": len(adj), "adj_vr_mean": adj_vr_mean, "adj_vr_min": adj_vr_min,
            "first_idx": clu[0], "first_date": dt[clu[0]],
        })
    return out


def _compute_features(snaps, t_end, t_start, code="", name="", turnover=None, lu_scan_end=None):
    """在 [t_start, t_end] 窗口（含）上计算特征；只用 <= t_end 的数据。"""
    if t_end < 25 or t_start < 0:
        return None
    cl = [_f(s.get("close")) for s in snaps]
    op = [_f(s.get("open")) or _f(s.get("close")) for s in snaps]
    hi = [_f(s.get("high")) or _f(s.get("close")) for s in snaps]
    lo = [_f(s.get("low")) or _f(s.get("close")) for s in snaps]
    vol = [_f(s.get("volume")) for s in snaps]
    dt = [str(s.get("date") or "") for s in snaps]

    def ma(arr, end, w):
        if end - w + 1 < 0:
            return 0.0
        return sum(arr[end - w + 1:end + 1]) / w

    def mean(a):
        return sum(a) / len(a) if a else 0.0

    c = cl[t_end]
    if c <= 0:
        return None
    ma5 = ma(cl, t_end, 5)
    ma10 = ma(cl, t_end, 10)
    ma20 = ma(cl, t_end, 20)
    ma60 = ma(cl, t_end, 60) if t_end >= 59 else ma20
    ma20_prev = ma(cl, t_end - 5, 20) if t_end - 5 >= 19 else ma20
    ma60_prev = ma(cl, t_end - 5, 60) if t_end - 5 >= 59 else ma60
    w_cl = cl[t_start:t_end + 1]
    w_hi = hi[t_start:t_end + 1]
    w_lo = lo[t_start:t_end + 1]
    w_vol = vol[t_start:t_end + 1]
    v_prev = vol[max(0, t_start - 5):t_start]
    v20 = vol[max(0, t_end - 19):t_end + 1]
    amps = []
    for k in range(t_start, t_end + 1):
        if k >= 1 and cl[k - 1] > 0:
            amps.append((hi[k] - lo[k]) / cl[k - 1] * 100.0)
    gains = []
    for k in range(t_start, t_end + 1):
        if k >= 1 and cl[k - 1] > 0:
            gains.append((cl[k] / cl[k - 1] - 1.0) * 100.0)
    lo60 = min(lo[max(0, t_end - 59):t_end + 1])
    hi60 = max(hi[max(0, t_end - 59):t_end + 1])
    pos60 = ((c - lo60) / (hi60 - lo60)) if hi60 > lo60 else 0.5
    from_high60 = (c / hi60 - 1.0) * 100.0 if hi60 > 0 else 0.0
    tight10 = ((max(w_hi) - min(w_lo)) / c * 100.0) if c > 0 else 0.0
    thr = limit_thr(code, name)
    scan_end = lu_scan_end if lu_scan_end is not None else t_end + 1
    lu_prev60 = 0
    for k in range(max(1, scan_end - 60), min(scan_end, len(cl))):
        if cl[k - 1] > 0 and (cl[k] / cl[k - 1] - 1.0) * 100.0 >= thr:
            lu_prev60 += 1
    tv = {}
    if isinstance(turnover, dict) and turnover:
        if isinstance(turnover.get(code), dict):
            tv = turnover.get(code) or {}
        else:
            # 兼容调用方已传入「date -> turnover」单票映射
            _k0 = next(iter(turnover.keys()))
            if isinstance(_k0, str) and len(_k0) == 10 and _k0[4] == "-":
                tv = turnover
    tvals = [tv.get(dt[k], 0.0) for k in range(t_start, t_end + 1)]
    tvals = [x for x in tvals if x > 0]
    turnover5 = mean(tvals) if tvals else 0.0
    vol5 = mean(w_vol)
    vol20 = mean(v20)
    return {
        "ret5": round((c / cl[t_start] - 1.0) * 100.0 if cl[t_start] > 0 else 0.0, 2),
        "ret10": round((c / cl[t_end - 10] - 1.0) * 100.0 if t_end >= 10 and cl[t_end - 10] > 0 else 0.0, 2),
        "ret20": round((c / cl[t_end - 20] - 1.0) * 100.0 if t_end >= 20 and cl[t_end - 20] > 0 else 0.0, 2),
        "ma_bull": 1 if (ma5 > ma10 > ma20) else 0,
        "above_ma20": 1 if c > ma20 else 0,
        "ma20_up": 1 if ma20 >= ma20_prev else 0,
        "ma60_up": 1 if ma60 >= ma60_prev else 0,
        "dist_ma20": round((c / ma20 - 1.0) * 100.0 if ma20 > 0 else 0.0, 2),
        "dist_ma60": round((c / ma60 - 1.0) * 100.0 if ma60 > 0 else 0.0, 2),
        "vol_ratio5_20": round(vol5 / vol20, 2) if vol20 > 0 else 0.0,
        "vol_expand": round(vol5 / mean(v_prev), 2) if mean(v_prev) > 0 else 0.0,
        "amp5": round(statistics.median(amps), 2) if amps else 0.0,
        "pos60": round(pos60, 3),
        "from_high60": round(from_high60, 2),
        "tight10": round(tight10, 2),
        "lu_prev60": lu_prev60,
        "up_days5": sum(1 for k in range(t_start + 1, t_end + 1) if cl[k] > cl[k - 1]),
        "big_yang5": round(max(gains), 2) if gains else 0.0,
        "turnover5": round(turnover5, 2),
        "board_20cm": 1 if str(code or "")[-6:].startswith(("30", "68")) else 0,
    }


def prelimit_features(snaps, t0, turnover=None, code="", name=""):
    """首次涨停 t0 之前第 5~10 个交易日（t0-10..t0-5）的特征（回测/分析用）。"""
    return _compute_features(snaps, t0 - 5, t0 - 10, code=code, name=name,
                             turnover=turnover, lu_scan_end=t0)


def prelimit_features_now(snaps, code="", name="", turnover=None):
    """实盘/选股当日：以当前最后一天为 T-5 窗口末端（最近6根，含当日），无未来函数。"""
    rows = [s for s in (snaps or []) if _f(s.get("close")) > 0]
    if len(rows) < 30:
        return None
    t_end = len(rows) - 1
    return _compute_features(rows, t_end, max(0, t_end - 5), code=code, name=name,
                             turnover=turnover, lu_scan_end=t_end + 1)


def score_now(snaps, code="", name="", turnover=None, weights=None):
    """实盘预封板龙头打分：返回 (score 0~100, reasons, features)。"""
    feat = prelimit_features_now(snaps, code=code, name=name, turnover=turnover)
    if not feat:
        return 0.0, [], None
    sc, why = score_features(feat, weights)
    return sc, why, feat


NUMERIC_FEATURES = [
    "ret5", "ret10", "ret20", "dist_ma20", "dist_ma60", "vol_ratio5_20",
    "vol_expand", "amp5", "pos60", "from_high60", "tight10", "lu_prev60",
    "up_days5", "big_yang5", "turnover5",
]
BOOL_FEATURES = ["ma_bull", "above_ma20", "ma20_up", "ma60_up", "board_20cm"]


def fit_weights(rows):
    """按经验命中率拟合简单规则打分权重（可解释、可落盘给 PC/APK 同口径）。"""
    base = sum(1 for r in rows if r["pattern"]) / max(1, len(rows))
    weights = []
    for f in NUMERIC_FEATURES:
        vals = sorted(r["features"].get(f, 0.0) for r in rows if r.get("features"))
        if len(vals) < 8:
            continue
        # 用中位数与 60 分位两种切分，取 lift 更高的一侧
        best = None
        for qname, q in (("median", 0.5), ("p60", 0.6), ("p40", 0.4)):
            thr = vals[min(len(vals) - 1, int(len(vals) * q))]
            for op in (">=", "<"):
                sub = [r for r in rows if r.get("features") and
                       ((r["features"].get(f, 0.0) >= thr) if op == ">=" else
                        (r["features"].get(f, 0.0) < thr))]
                if len(sub) < 5:
                    continue
                rate = sum(1 for r in sub if r["pattern"]) / len(sub)
                lift = rate - base
                if best is None or lift > best["lift"]:
                    best = {"feature": f, "op": op, "threshold": round(thr, 4),
                            "q": qname, "rate": rate, "n": len(sub), "lift": lift}
        if best and best["lift"] > 0.01:
            weights.append(best)
    for f in BOOL_FEATURES:
        sub = [r for r in rows if r.get("features") and r["features"].get(f) == 1]
        if len(sub) < 5:
            continue
        rate = sum(1 for r in sub if r["pattern"]) / len(sub)
        if rate - base > 0.01:
            weights.append({"feature": f, "op": "==", "threshold": 1,
                            "q": "bool", "rate": rate, "n": len(sub), "lift": rate - base})
    if weights:
        mx = max(w["lift"] for w in weights) or 1.0
        for w in weights:
            w["points"] = round(10.0 * w["lift"] / mx, 2)
    weights.sort(key=lambda x: -x["lift"])
    return weights, base


def score_features(feat, weights=None):
    """预封板龙头打分（0~100）：特征满足权重条件则累加 points，归一化。"""
    if not feat:
        return 0.0, []
    if weights is None:
        weights = _load_weights()
    if not weights:
        return 0.0, []
    got, why = 0.0, []
    for w in weights:
        f = w.get("feature")
        v = feat.get(f, 0.0)
        op = w.get("op")
        thr = w.get("threshold")
        ok = ((op == ">=" and v >= thr) or (op == "<" and v < thr) or
              (op == "==" and v == thr))
        if ok:
            got += float(w.get("points") or 0.0)
            why.append("%s%s%s" % (f, op, thr))
    total = sum(float(w.get("points") or 0.0) for w in weights) or 1.0
    return round(min(100.0, 100.0 * got / total), 1), why


def _load_weights():
    try:
        doc = json.load(io.open(WEIGHTS_OUT, encoding="utf-8"))
        return doc.get("weights") or []
    except Exception:
        return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=10)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    from kline import kline_store as K
    store = K.load_store()
    # 以最新交易日为终点，往前 months 个自然月
    all_dates = [str(s.get("date") or "") for s in (store.get("sh000001", {}).get("snaps") or []) if s.get("date")]
    end = all_dates[-1]
    ed = datetime.date.fromisoformat(end)
    # 10 个月 ≈ 305 天
    start = (ed - datetime.timedelta(days=int(a.months * 30.5))).isoformat()
    codes = [c for c, e in store.items()
             if not str(c).startswith(("sh000", "sz399")) and not _is_etf(c)
             and len((e or {}).get("snaps") or []) >= 80]
    turnover = _load_turnover(codes, start)
    rows = []
    strict_eps, pattern_eps, clean_eps, voladj_eps = [], [], [], []
    for code in codes:
        ent = store.get(code) or {}
        snaps = [s for s in (ent.get("snaps") or []) if _f(s.get("close")) > 0]
        eps = find_episodes(snaps, code, ent.get("name") or code, start, end)
        for ep in eps:
            t0 = ep["first_idx"]
            feat = prelimit_features(snaps, t0, turnover=turnover.get(code),
                                     code=code, name=ent.get("name") or "")
            if feat is None:
                continue
            row = {"code": code, "name": ent.get("name") or code,
                   "first_date": ep["first_date"], "lu_dates": ep["lu_dates"],
                   "gaps": ep["gaps"], "n_lu": len(ep["lu_idx"]),
                   "pattern": ep["pattern"], "strict": ep["strict"],
                   "clean": ep.get("clean"), "voladj": ep.get("voladj"),
                   "max_down4": ep.get("max_down4"), "adj_days": ep.get("adj_days"),
                   "adj_vr_mean": ep.get("adj_vr_mean"),
                   "features": feat}
            rows.append(row)
            if ep["pattern"]:
                pattern_eps.append(row)
            if ep.get("clean"):
                clean_eps.append(row)
            if ep.get("voladj"):
                voladj_eps.append(row)
            if ep["strict"]:
                strict_eps.append(row)
    weights, base = fit_weights(rows)
    for r in rows:
        r["score"], r["why"] = score_features(r["features"], weights)

    # 因子对比（目标组 vs 对照组）
    pats = [r for r in rows if r["pattern"]]
    ctrls = [r for r in rows if not r["pattern"]]
    factor_cmp = {}
    for f in NUMERIC_FEATURES + BOOL_FEATURES:
        pv = [r["features"].get(f, 0.0) for r in pats]
        cv = [r["features"].get(f, 0.0) for r in ctrls]
        if not pv or not cv:
            continue
        factor_cmp[f] = {
            "pattern_mean": round(statistics.mean(pv), 3),
            "control_mean": round(statistics.mean(cv), 3),
            "pattern_median": round(statistics.median(pv), 3),
            "control_median": round(statistics.median(cv), 3),
            "diff_mean": round(statistics.mean(pv) - statistics.mean(cv), 3),
        }
    # 打分验证
    def _rate(sub):
        return round(100.0 * sum(1 for r in sub if r["pattern"]) / len(sub), 1) if sub else 0.0

    score_buckets = []
    for lo, hi in ((80, 101), (60, 80), (40, 60), (0, 40)):
        sub = [r for r in rows if lo <= r["score"] < hi]
        score_buckets.append({"bucket": "%d-%d" % (lo, hi if hi <= 100 else 100),
                              "n": len(sub), "pattern_n": sum(1 for r in sub if r["pattern"]),
                              "pattern_rate": _rate(sub)})
    pat_scores = sorted((r["score"] for r in rows), reverse=True)
    top_n = max(1, int(len(rows) * 0.1))
    top10 = [r for r in rows if r["score"] >= (pat_scores[top_n - 1] if pat_scores else 0)]
    # 前后半段稳定性（按目标窗口内交易日切分）
    win_dates = [d for d in all_dates if start <= d <= end]
    mid = len(win_dates) // 2
    half_date = win_dates[mid] if win_dates else end

    def _half_stats(lo_d, hi_d):
        sub = [r for r in rows if lo_d <= r["first_date"] <= hi_d]
        p = [r for r in sub if r["pattern"]]
        return {"n": len(sub), "pattern_n": len(p),
                "pattern_rate": _rate(sub),
                "avg_score_pattern": round(statistics.mean([r["score"] for r in p]), 1) if p else 0.0,
                "avg_score_control": round(statistics.mean([r["score"] for r in sub if not r["pattern"]]), 1) if sub and len(p) < len(sub) else 0.0}

    # 目标形态 vs 对照：首次涨停后前向（从 T-5 收盘买入到 T+10/T+20 收盘，含首次涨停）
    fwd = {"pattern": {}, "control": {}}
    for label, grp in (("pattern", pats), ("control", ctrls)):
        vals10, vals20 = [], []
        for r in grp:
            snaps = [s for s in ((store.get(r["code"]) or {}).get("snaps") or [])
                     if _f(s.get("close")) > 0]
            idx = next((k for k, s in enumerate(snaps) if str(s.get("date") or "") == r["first_date"]), None)
            if idx is None or idx - 5 < 0:
                continue
            base_c = _f(snaps[idx - 5].get("close"))
            if base_c <= 0:
                continue
            if idx + 10 < len(snaps):
                vals10.append((_f(snaps[idx + 10].get("close")) / base_c - 1.0) * 100.0)
            if idx + 20 < len(snaps):
                vals20.append((_f(snaps[idx + 20].get("close")) / base_c - 1.0) * 100.0)
        fwd[label] = {
            "n10": len(vals10), "mean10": round(statistics.mean(vals10), 2) if vals10 else 0.0,
            "win10": round(100.0 * sum(1 for x in vals10 if x > 0) / len(vals10), 1) if vals10 else 0.0,
            "n20": len(vals20), "mean20": round(statistics.mean(vals20), 2) if vals20 else 0.0,
            "win20": round(100.0 * sum(1 for x in vals20 if x > 0) / len(vals20), 1) if vals20 else 0.0,
        }

    doc = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window": {"start": start, "end": end, "months": a.months},
        "universe": len(codes),
        "episodes_total": len(rows),
        "pattern_episodes": len(pattern_eps),
        "pattern_stocks": len({r["code"] for r in pattern_eps}),
        "clean_episodes": len(clean_eps),
        "voladj_episodes": len(voladj_eps),
        "strict_episodes": len(strict_eps),
        "base_rate": round(base * 100.0, 1),
        "factor_cmp": factor_cmp,
        "weights": weights,
        "score_buckets": score_buckets,
        "top10pct": {"n": len(top10), "pattern_rate": _rate(top10),
                     "score_cut": pat_scores[top_n - 1] if pat_scores else 0},
        "halves": {"first": _half_stats(start, half_date), "second": _half_stats(half_date, end)},
        "forward_from_T_minus_5": fwd,
        "pattern_list": [{"code": r["code"], "name": r["name"], "first_date": r["first_date"],
                          "lu_dates": r["lu_dates"], "gaps": r["gaps"], "score": r["score"]}
                         for r in sorted(pats, key=lambda x: -x["score"])],
        "strict_list": [{"code": r["code"], "name": r["name"], "first_date": r["first_date"],
                         "lu_dates": r["lu_dates"], "gaps": r["gaps"], "score": r["score"]}
                        for r in strict_eps],
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.makedirs(os.path.dirname(WEIGHTS_OUT), exist_ok=True)
    with io.open(WEIGHTS_OUT, "w", encoding="utf-8") as f:
        json.dump({"ts": doc["ts"], "base_rate": doc["base_rate"],
                   "weights": weights}, f, ensure_ascii=False, indent=1)
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
    else:
        print("窗口 %s ~ %s｜宇宙 %d 只｜涨停簇 %d 个｜目标形态 %d 段 / %d 只"
              "（连涨节奏clean=%d 放量调整voladj=%d）｜基准命中率 %.1f%%"
              % (start, end, len(codes), len(rows), len(pattern_eps),
                 doc["pattern_stocks"], len(clean_eps), len(voladj_eps), doc["base_rate"]))
        print("--- 因子对比（目标 vs 对照）---")
        for f, st in sorted(factor_cmp.items(), key=lambda kv: -abs(kv[1]["diff_mean"])):
            print("  %-14s 目标均%8.3f 中位%8.3f | 对照均%8.3f 中位%8.3f | 差%+8.3f"
                  % (f, st["pattern_mean"], st["pattern_median"],
                     st["control_mean"], st["control_median"], st["diff_mean"]))
        print("--- 打分权重 ---")
        for w in weights:
            print("  %-14s %s %-8s rate=%5.1f%% n=%-4d lift=%+.1f%% pts=%.2f"
                  % (w["feature"], w["op"], w["threshold"], w["rate"] * 100, w["n"],
                     w["lift"] * 100, w["points"]))
        print("--- 评分分桶 ---")
        for b in score_buckets:
            print("  %-8s n=%-4d 命中%-3d 命中率%.1f%%"
                  % (b["bucket"], b["n"], b["pattern_n"], b["pattern_rate"]))
        print("Top10%%: n=%d 命中率 %.1f%%（cut=%.1f）｜前后半段 %s"
              % (len(top10), doc["top10pct"]["pattern_rate"], doc["top10pct"]["score_cut"],
                 json.dumps(doc["halves"], ensure_ascii=False)))
        print("T-5 买入到 T+10/T+20: %s" % json.dumps(fwd, ensure_ascii=False))
        print("目标股（按分数）：")
        for r in doc["pattern_list"][:20]:
            print("  %-8s %-6s 首板%s 分数%.1f 涨停%s gaps%s"
                  % (r["code"], r["name"], r["first_date"], r["score"], r["lu_dates"], r["gaps"]))
        print("落盘 %s ｜ %s" % (OUT, WEIGHTS_OUT))


if __name__ == "__main__":
    main()
