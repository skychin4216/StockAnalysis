# -*- coding: utf-8 -*-
"""首板 → 放量/震荡调整（洗盘）→ 连板/强势四日：洗盘段特征分析（2026-12-22 用户新口径）。

口径：
  · 首次涨停（信号日 i0，窗口内）→ 调整段（i0+1 .. a-1，连续非涨停日，1~8 天）
  · a = 调整后首个涨停；两类目标形态（满足其一）：
      P1 连续两个交易日涨停：a、a+1 均涨停；
      P2 4 个交易日至多一次回撤/低涨幅：a..a+3 中「日收益 < 2%」天数 ≤1，且窗口内涨停≥2 次；
  · 对照：同样的首板+调整结构，但后续既非 P1 也非 P2；
  · 特征聚焦「调整（放量）/震荡洗盘」这段：天数、量比（vs 信号前5日均量/信号日量）、
    振幅、调整跌幅/回撤、上下影、均线位置(MA5/10/20)、收在区间位置、缩量节奏等。

用法：python smalltools/leader/limit_adjust_pattern.py
产物：data/stats_archive/limit_adjust_pattern.json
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
OUT = os.path.join(ROOT, "data", "stats_archive", "limit_adjust_pattern.json")
WEIGHTS_OUT = os.path.join(ROOT, "data", "leader", "limit_adjust_weights.json")


def _f(x):
    try:
        return float(x or 0)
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


def wash_features(snaps, i0, a, code="", name=""):
    """调整段 i0+1..a-1 特征；只用截至清洗完毕的数据。"""
    cl = [_f(s.get("close")) for s in snaps]
    op = [_f(s.get("open")) or _f(s.get("close")) for s in snaps]
    hi = [_f(s.get("high")) or _f(s.get("close")) for s in snaps]
    lo = [_f(s.get("low")) or _f(s.get("close")) for s in snaps]
    vol = [_f(s.get("volume")) for s in snaps]
    w = list(range(i0 + 1, a))
    if not w or i0 < 5:
        return None
    prev5 = vol[max(0, i0 - 5):i0] or vol[:i0] or [1.0]
    v_prev = sum(prev5) / len(prev5) if prev5 else 0.0
    v_sig = vol[i0] if vol[i0] > 0 else v_prev
    wv = [vol[k] for k in w if vol[k] > 0]
    v_wash = sum(wv) / len(wv) if wv else 0.0
    amps = []
    rets = []
    for k in w:
        if k > 0 and cl[k - 1] > 0:
            amps.append((hi[k] - lo[k]) / cl[k - 1] * 100.0)
            rets.append((cl[k] / cl[k - 1] - 1.0) * 100.0)
    c_end = cl[a - 1]
    c_sig = cl[i0]
    hi_w = max(hi[k] for k in w)
    lo_w = min(lo[k] for k in w)
    ma5 = sum(cl[a - 5:a]) / 5.0 if a >= 5 else c_end
    ma10 = sum(cl[a - 10:a]) / 10.0 if a >= 10 else c_end
    ma20 = sum(cl[a - 20:a]) / 20.0 if a >= 20 else c_end
    return {
        "wash_days": len(w),
        "wash_vr_prev5": round(v_wash / v_prev, 2) if v_prev > 0 else 0.0,
        "wash_vr_signal": round(v_wash / v_sig, 2) if v_sig > 0 else 0.0,
        "wash_amp": round(statistics.median(amps), 2) if amps else 0.0,
        "wash_ret": round((c_end / c_sig - 1.0) * 100.0, 2) if c_sig > 0 else 0.0,
        "wash_low_ret": round((lo_w / c_sig - 1.0) * 100.0, 2) if c_sig > 0 else 0.0,
        "wash_range_pos": round((c_end - lo_w) / (hi_w - lo_w), 3) if hi_w > lo_w else 0.5,
        "wash_down_days": sum(1 for r in rets if r < 0),
        "wash_up_days": sum(1 for r in rets if r > 0),
        "wash_shrink": round((wv[-1] / max(wv)) if wv and max(wv) > 0 else 0.0, 2),
        "dist_ma5_w": round((c_end / ma5 - 1.0) * 100.0, 2) if ma5 > 0 else 0.0,
        "dist_ma10_w": round((c_end / ma10 - 1.0) * 100.0, 2) if ma10 > 0 else 0.0,
        "dist_ma20_w": round((c_end / ma20 - 1.0) * 100.0, 2) if ma20 > 0 else 0.0,
        "above_ma10_w": 1 if c_end > ma10 else 0,
        "above_ma20_w": 1 if c_end > ma20 else 0,
        "sig_vol_ratio": round(v_sig / v_prev, 2) if v_prev > 0 else 0.0,
        "sig_big_yang": round((cl[i0] / cl[i0 - 1] - 1.0) * 100.0, 2) if cl[i0 - 1] > 0 else 0.0,
    }


def find_cases(snaps, code, name, start, end):
    """返回首板→调整→续板/强势 cases。"""
    cl = [_f(s.get("close")) for s in snaps]
    dt = [str(s.get("date") or "") for s in snaps]
    thr = limit_thr(code, name)
    lu = set()
    for i in range(1, len(cl)):
        if start <= dt[i] <= end and cl[i - 1] > 0 and \
                (cl[i] / cl[i - 1] - 1.0) * 100.0 >= thr:
            lu.add(i)
    out = []
    for i0 in sorted(lu):
        if not (start <= dt[i0] <= end) or i0 < 5:
            continue
        # 下一个涨停
        a = None
        for k in range(i0 + 1, min(len(cl), i0 + 10)):
            if k in lu:
                a = k
                break
        if a is None:
            continue
        wash_n = a - i0 - 1
        if wash_n < 1 or wash_n > 8:
            continue
        # P1 连续两日涨停
        p1 = (a + 1 in lu)
        # P2 4日窗口弱日<=1 且涨停>=2
        weak = 0
        lu_in = 0
        ok4 = a + 3 < len(cl)
        if ok4:
            for k in range(a, a + 4):
                if k in lu:
                    lu_in += 1
                pcl = cl[k - 1]
                r = (cl[k] / pcl - 1.0) * 100.0 if pcl > 0 else 0.0
                if r < 2.0:
                    weak += 1
            p2 = (weak <= 1 and lu_in >= 2)
        else:
            p2 = False
        if not p1 and not p2 and not ok4:
            continue
        feat = wash_features(snaps, i0, a, code, name)
        if not feat:
            continue
        target = bool(p1 or p2)
        out.append({
            "code": code, "name": name, "signal_date": dt[i0], "resume_date": dt[a],
            "wash_days": wash_n, "p1": p1, "p2": p2, "target": target,
            "gaps": [a - i0], "features": feat,
        })
    return out


def pre_board_features(snaps, i0):
    """首板前 T-5..T-1（不含涨停日）的蓄势/洗盘特征，仅用截至 T-1 数据。"""
    cl = [_f(s.get("close")) for s in snaps]
    op = [_f(s.get("open")) or _f(s.get("close")) for s in snaps]
    hi = [_f(s.get("high")) or _f(s.get("close")) for s in snaps]
    lo = [_f(s.get("low")) or _f(s.get("close")) for s in snaps]
    vol = [_f(s.get("volume")) for s in snaps]
    if i0 < 6 or i0 >= len(cl):
        return None
    w = list(range(max(0, i0 - 5), i0))
    prev_base = cl[i0 - 6]
    if prev_base <= 0:
        return None
    amps, rets = [], []
    for k in w:
        if k > 0 and cl[k - 1] > 0:
            amps.append((hi[k] - lo[k]) / cl[k - 1] * 100.0)
            rets.append((cl[k] / cl[k - 1] - 1.0) * 100.0)
    pvol = [vol[k] for k in w if vol[k] > 0]
    v_p5 = sum(pvol) / len(pvol) if pvol else 0.0
    b0 = max(0, i0 - 15)
    bvol = [vol[k] for k in range(b0, max(b0, i0 - 5)) if vol[k] > 0]
    v_p10 = sum(bvol) / len(bvol) if bvol else 0.0
    hi5 = max(hi[k] for k in w)
    lo5 = min(lo[k] for k in w)
    c_end = cl[i0 - 1]
    ma10 = sum(cl[i0 - 10:i0]) / 10.0 if i0 >= 10 else c_end
    ma20 = sum(cl[i0 - 20:i0]) / 20.0 if i0 >= 20 else c_end
    ma5 = sum(cl[i0 - 5:i0]) / 5.0
    consec_down = 0
    for r in reversed(rets):
        if r < 0:
            consec_down += 1
        else:
            break
    sig_v = vol[i0] if vol[i0] > 0 else 0.0
    return {
        "pre5_ret": round((c_end / prev_base - 1.0) * 100.0, 2),
        "pre5_amp": round(statistics.median(amps), 2) if amps else 0.0,
        "pre5_up_days": sum(1 for r in rets if r > 0),
        "pre5_down_days": sum(1 for r in rets if r < 0),
        "pre5_range_pos": round((c_end - lo5) / (hi5 - lo5), 3) if hi5 > lo5 else 0.5,
        "pre5_low_ret": round((lo5 / prev_base - 1.0) * 100.0, 2),
        "pre5_vr_prev10": round(v_p5 / v_p10, 2) if v_p10 > 0 else 0.0,
        "pre5_vol_trend": round(vol[i0 - 1] / v_p5, 2) if v_p5 > 0 else 0.0,
        "pre5_dist_ma10": round((c_end / ma10 - 1.0) * 100.0, 2) if ma10 > 0 else 0.0,
        "pre5_dist_ma20": round((c_end / ma20 - 1.0) * 100.0, 2) if ma20 > 0 else 0.0,
        "pre5_ma_spread": round((ma5 / ma20 - 1.0) * 100.0, 2) if ma20 > 0 else 0.0,
        "pre5_consec_down": consec_down,
        "sig_vol_ratio_pre": round(sig_v / v_p5, 2) if v_p5 > 0 else 0.0,
    }


PRE_NUMERIC = ["pre5_ret", "pre5_amp", "pre5_up_days", "pre5_down_days",
               "pre5_range_pos", "pre5_low_ret", "pre5_vr_prev10", "pre5_vol_trend",
               "pre5_dist_ma10", "pre5_dist_ma20", "pre5_ma_spread",
               "pre5_consec_down", "sig_vol_ratio_pre"]


def find_first_boards(snaps, code, name, start, end):
    """窗口内首板（前 5 日无涨停）+ T-1 前特征 + 首板后是否直接连板（>=2 连板）。"""
    cl = [_f(s.get("close")) for s in snaps]
    dt = [str(s.get("date") or "") for s in snaps]
    thr = limit_thr(code, name)
    lu = set()
    for i in range(1, len(cl)):
        if cl[i - 1] > 0 and (cl[i] / cl[i - 1] - 1.0) * 100.0 >= thr:
            lu.add(i)
    out = []
    for i0 in sorted(lu):
        if not (start <= dt[i0] <= end) or i0 < 6:
            continue
        if any(k in lu for k in range(max(0, i0 - 5), i0)):
            continue
        consec = 1
        k = i0
        while (k + 1) in lu:
            k += 1
            consec += 1
        feat = pre_board_features(snaps, i0)
        if not feat:
            continue
        out.append({
            "code": code, "name": name, "date": dt[i0], "consec": consec,
            "direct": bool(consec >= 2), "features": feat,
        })
    return out


NUMERIC = ["wash_days", "wash_vr_prev5", "wash_vr_signal", "wash_amp", "wash_ret",
           "wash_low_ret", "wash_range_pos", "wash_down_days", "wash_up_days",
           "wash_shrink", "dist_ma5_w", "dist_ma10_w", "dist_ma20_w",
           "sig_vol_ratio", "sig_big_yang"]
BOOLS = ["above_ma10_w", "above_ma20_w"]


def fit_pre_lift(rows, target_key="direct"):
    """首板前特征对「直接连板(>=2)」的单特征 lift 排名（简单分位切分）。"""
    base = sum(1 for r in rows if r.get(target_key)) / max(1, len(rows))
    out = []
    for f in PRE_NUMERIC:
        vals = sorted(r["features"].get(f, 0.0) for r in rows)
        if len(vals) < 10:
            continue
        best = None
        for qn, q in (("median", 0.5), ("p60", 0.6), ("p40", 0.4)):
            thr = vals[min(len(vals) - 1, int(len(vals) * q))]
            for op in (">=", "<"):
                sub = [r for r in rows if
                       ((r["features"].get(f, 0.0) >= thr) if op == ">=" else
                        (r["features"].get(f, 0.0) < thr))]
                if len(sub) < 5:
                    continue
                rate = sum(1 for r in sub if r.get(target_key)) / len(sub)
                lift = rate - base
                if best is None or lift > best["lift"]:
                    best = {"feature": f, "op": op, "threshold": round(thr, 4),
                            "q": qn, "rate": round(rate * 100, 1), "n": len(sub),
                            "lift": round(lift * 100, 2)}
        if best and best["lift"] > 0.2:
            out.append(best)
    out.sort(key=lambda x: -x["lift"])
    return out, base


def fit_weights(rows):
    base = sum(1 for r in rows if r["target"]) / max(1, len(rows))
    weights = []
    for f in NUMERIC:
        vals = sorted(r["features"].get(f, 0.0) for r in rows)
        if len(vals) < 10:
            continue
        best = None
        for qn, q in (("median", 0.5), ("p60", 0.6), ("p40", 0.4)):
            thr = vals[min(len(vals) - 1, int(len(vals) * q))]
            for op in (">=", "<"):
                sub = [r for r in rows if
                       ((r["features"].get(f, 0.0) >= thr) if op == ">=" else
                        (r["features"].get(f, 0.0) < thr))]
                if len(sub) < 5:
                    continue
                rate = sum(1 for r in sub if r["target"]) / len(sub)
                lift = rate - base
                if best is None or lift > best["lift"]:
                    best = {"feature": f, "op": op, "threshold": round(thr, 4),
                            "q": qn, "rate": round(rate * 100, 1), "n": len(sub),
                            "lift": round(lift * 100, 2)}
        if best and best["lift"] > 0.5:
            weights.append(best)
    for f in BOOLS:
        sub = [r for r in rows if r["features"].get(f) == 1]
        if len(sub) < 5:
            continue
        rate = sum(1 for r in sub if r["target"]) / len(sub)
        if (rate - base) * 100 > 0.5:
            weights.append({"feature": f, "op": "==", "threshold": 1, "q": "bool",
                            "rate": round(rate * 100, 1), "n": len(sub),
                            "lift": round((rate - base) * 100, 2)})
    if weights:
        mx = max(w["lift"] for w in weights) or 1.0
        for w in weights:
            w["points"] = round(10.0 * w["lift"] / mx, 2)
    weights.sort(key=lambda x: -x["lift"])
    return weights, base


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=10)
    a = ap.parse_args()
    from kline import kline_store as K
    store = K.load_store()
    all_dates = [str(s.get("date") or "") for s in (store.get("sh000001", {}).get("snaps") or []) if s.get("date")]
    end = all_dates[-1]
    ed = datetime.date.fromisoformat(end)
    start = (ed - datetime.timedelta(days=int(a.months * 30.5))).isoformat()
    codes = [c for c, e in store.items()
             if not str(c).startswith(("sh000", "sz399")) and not _is_etf(c)
             and len((e or {}).get("snaps") or []) >= 80]
    rows = []
    first_rows = []
    for code in codes:
        ent = store.get(code) or {}
        snaps = [s for s in (ent.get("snaps") or []) if _f(s.get("close")) > 0]
        name = ent.get("name") or code
        rows.extend(find_cases(snaps, code, name, start, end))
        first_rows.extend(find_first_boards(snaps, code, name, start, end))
    # 同一股票同信号日去重
    seen = set()
    uniq = []
    for r in rows:
        k = (r["code"], r["signal_date"], r["resume_date"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    rows = uniq
    # 首板去重（同码同日）
    seen_fb = set()
    fb = []
    for r in first_rows:
        k = (r["code"], r["date"])
        if k in seen_fb:
            continue
        seen_fb.add(k)
        fb.append(r)
    first_rows = fb
    # 首板归类：直接连板 / 首板→洗盘→目标 / 首板→洗盘→未达标 / 无后续
    wash_map = {(r["code"], r["signal_date"]): r for r in rows}
    cat = {"direct": [], "wash_target": [], "wash_other": [], "no_follow": []}
    for r in first_rows:
        if r["direct"]:
            cat["direct"].append(r)
            continue
        w = wash_map.get((r["code"], r["date"]))
        if w is not None:
            cat["wash_target" if w["target"] else "wash_other"].append(r)
        else:
            cat["no_follow"].append(r)
    n_fb = len(first_rows)
    n_direct = len(cat["direct"])
    n_ge3 = sum(1 for r in cat["direct"] if r["consec"] >= 3)
    n_ge4 = sum(1 for r in cat["direct"] if r["consec"] >= 4)
    consec_dist = {}
    for r in cat["direct"]:
        k = str(r["consec"]) if r["consec"] <= 4 else "5+"
        consec_dist[k] = consec_dist.get(k, 0) + 1
    # 首板前特征对比（直接连板 vs 洗盘达标 vs 其他）
    def _grp_cmp(g1, g2, g3):
        out = {}
        for f in PRE_NUMERIC:
            a = [r["features"].get(f, 0.0) for r in g1]
            b = [r["features"].get(f, 0.0) for r in g2]
            c = [r["features"].get(f, 0.0) for r in g3]
            if not a:
                continue
            out[f] = {
                "direct_mean": round(statistics.mean(a), 3) if a else None,
                "direct_median": round(statistics.median(a), 3) if a else None,
                "wash_target_mean": round(statistics.mean(b), 3) if b else None,
                "other_mean": round(statistics.mean(c), 3) if c else None,
                "diff_direct_wash_target": round(statistics.mean(a) - statistics.mean(b), 3)
                if (a and b) else None,
                "diff_direct_other": round(statistics.mean(a) - statistics.mean(c), 3)
                if (a and c) else None,
            }
        return out
    other_all = cat["wash_target"] + cat["wash_other"] + cat["no_follow"]
    pre_cmp = _grp_cmp(cat["direct"], cat["wash_target"], other_all)
    pre_lift, pre_base = fit_pre_lift(first_rows, "direct")
    first_board_doc = {
        "first_boards": n_fb,
        "direct_ge2": n_direct,
        "direct_ge2_rate": round(100.0 * n_direct / max(1, n_fb), 2),
        "direct_ge3": n_ge3,
        "direct_ge4": n_ge4,
        "consec_dist": consec_dist,
        "category_counts": {k: len(v) for k, v in cat.items()},
        "category_rates": {k: round(100.0 * len(v) / max(1, n_fb), 2)
                           for k, v in cat.items()},
        "pre_feature_cmp": pre_cmp,
        "pre_feature_lift": pre_lift,
        "direct_examples": [
            {"code": r["code"], "name": r["name"], "date": r["date"],
             "consec": r["consec"]}
            for r in sorted(cat["direct"], key=lambda x: (-x["consec"], x["date"]))[:40]],
    }
    weights, base = fit_weights(rows)
    pats = [r for r in rows if r["target"]]
    ctrl = [r for r in rows if not r["target"]]
    cmp = {}
    for f in NUMERIC + BOOLS:
        pv = [r["features"].get(f, 0.0) for r in pats]
        cv = [r["features"].get(f, 0.0) for r in ctrl]
        if not pv or not cv:
            continue
        cmp[f] = {"target_mean": round(statistics.mean(pv), 3),
                  "control_mean": round(statistics.mean(cv), 3),
                  "target_median": round(statistics.median(pv), 3),
                  "control_median": round(statistics.median(cv), 3),
                  "diff_mean": round(statistics.mean(pv) - statistics.mean(cv), 3)}
    # 前向收益（调整结束日收盘买入 → +5/+10 收盘）
    def fwd(group, n):
        vals = []
        for r in group:
            snaps = [s for s in ((store.get(r["code"]) or {}).get("snaps") or [])
                     if _f(s.get("close")) > 0]
            idx = next((k for k, s in enumerate(snaps) if str(s.get("date")) == r["resume_date"]), None)
            if idx is None or idx < 1 or idx - 1 + n >= len(snaps):
                continue
            base_c = _f(snaps[idx - 1].get("close"))
            if base_c <= 0:
                continue
            vals.append((_f(snaps[idx - 1 + n].get("close")) / base_c - 1.0) * 100.0)
        return ({"n": len(vals), "mean": round(statistics.mean(vals), 2) if vals else 0.0,
                 "win": round(100.0 * sum(1 for x in vals if x > 0) / len(vals), 1) if vals else 0.0})
    doc = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window": {"start": start, "end": end, "months": a.months},
        "universe": len(codes),
        "cases": len(rows),
        "target_cases": len(pats),
        "target_stocks": len({r["code"] for r in pats}),
        "p1_cases": sum(1 for r in rows if r["p1"]),
        "p2_cases": sum(1 for r in rows if r["p2"]),
        "base_rate": round(base * 100.0, 2),
        "feature_cmp": cmp,
        "weights": weights,
        "forward": {"target": {"5d": fwd(pats, 5), "10d": fwd(pats, 10)},
                    "control": {"5d": fwd(ctrl, 5), "10d": fwd(ctrl, 10)}},
        "first_board_continuation": first_board_doc,
        "target_list": [{"code": r["code"], "name": r["name"],
                         "signal": r["signal_date"], "resume": r["resume_date"],
                         "wash_days": r["wash_days"], "p1": r["p1"], "p2": r["p2"],
                         "features": r["features"]}
                        for r in sorted(pats, key=lambda x: x["signal_date"])[:120]],
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.makedirs(os.path.dirname(WEIGHTS_OUT), exist_ok=True)
    with io.open(WEIGHTS_OUT, "w", encoding="utf-8") as f:
        json.dump({"ts": doc["ts"], "base_rate": doc["base_rate"],
                   "weights": weights}, f, ensure_ascii=False, indent=1)
    print("窗口 %s~%s 宇宙%d｜首板+调整样本 %d｜目标 %d 段/%d只（P1连2板 %d / P2四日强 %d）基准 %.1f%%"
          % (start, end, len(codes), len(rows), len(pats), doc["target_stocks"],
             doc["p1_cases"], doc["p2_cases"], doc["base_rate"]))
    print("--- 洗盘段特征（目标 vs 对照）---")
    for f, v in sorted(cmp.items(), key=lambda kv: -abs(kv[1]["diff_mean"]))[:14]:
        print("  %-16s 目标均%8.3f 中位%7.3f | 对照均%8.3f 中位%7.3f | 差%+8.3f"
              % (f, v["target_mean"], v["target_median"], v["control_mean"],
                 v["control_median"], v["diff_mean"]))
    print("--- 洗盘段打分权重 ---")
    for w in weights:
        print("  %-16s %s %-7s rate=%5.1f%% n=%-4d lift=%+.1f pts=%.2f"
              % (w["feature"], w["op"], w["threshold"], w["rate"], w["n"],
                 w["lift"], w["points"]))
    print("前向（调整结束日收盘后）:", json.dumps(doc["forward"], ensure_ascii=False))
    print("--- 首板后直接连板 vs 洗盘后再板 ---")
    fb_doc = first_board_doc
    print("首板 %d 段｜直接连板(>=2) %d 段(%.1f%%)｜≥3连板 %d｜≥4连板 %d｜分布 %s"
          % (fb_doc["first_boards"], fb_doc["direct_ge2"], fb_doc["direct_ge2_rate"],
             fb_doc["direct_ge3"], fb_doc["direct_ge4"],
             json.dumps(fb_doc["consec_dist"], ensure_ascii=False)))
    print("归类:", json.dumps(fb_doc["category_counts"], ensure_ascii=False),
          "占比:", json.dumps(fb_doc["category_rates"], ensure_ascii=False))
    print("直接连板前特征 lift（基准 %.1f%%）:" % (pre_base * 100.0))
    for w in pre_lift[:8]:
        print("  %-18s %s %-7s rate=%5.1f%% n=%-4d lift=%+.1f"
              % (w["feature"], w["op"], w["threshold"], w["rate"], w["n"], w["lift"]))
    print("首板前特征（直接连板 vs 其他首板）:")
    for f, v in sorted(pre_cmp.items(),
                       key=lambda kv: -abs(kv[1]["diff_direct_other"] or 0))[:8]:
        print("  %-18s 直接均%8.3f | 洗盘达标%8.3f | 其他%8.3f | 差%+8.3f"
              % (f, v["direct_mean"], v["wash_target_mean"], v["other_mean"],
                 v["diff_direct_other"]))
    print("落盘", OUT)


if __name__ == "__main__":
    main()
