# -*- coding: utf-8 -*-
"""分时量价四象限（放量拉升/放量下跌/缩量拉升/缩量下跌）统计验证（2026-12-24）。

参考公开算法：
  1. 东吴金工《高频价量相关性》PV_corr = corr(分钟收盘价, 分钟成交量)，
     放量上涨偏强弩之末、缩量上涨偏延续、放量下跌偏抛压释放反弹、缩量下跌反转弱；
  2. 海通《量与价的结合》：量价相关性分组，放量下跌贡献多头、放量上涨贡献空头；
  3. 经典位置优先框架：量比 <0.8 缩量 / >1.5 放量，位置(当日分位)决定高低位含义，
     三步验证（位置→配合→延续）。

口径：每票每日按 30 分钟窗口切 8 窗，量比 vr=窗均量/当日均量，价变 chg=窗首尾收盘涨跌%，
叠加位置 pos=窗末价在当日高低区间分位、PV_corr、CMF；统计后续 30m/60m 收益、
高后回撤≥0.5%/0.8% 与低后反弹≥0.5%/0.8%，按四象限与高低位交叉分桶。
输出 data/stats_archive/intraday_vp_quadrant.json；含 588170 逐日复盘。
"""
from __future__ import print_function

import glob
import json
import math
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MIN_DIR = os.path.join(ROOT, "data", "minute_history")
EXPORT = os.path.join(ROOT, "data", "qmt_bridge", "minute_export.json")
OUT = os.path.join(ROOT, "data", "stats_archive", "intraday_vp_quadrant.json")
FOCUS = "588170.SH"
WINDOWS = [(930, 1000), (1000, 1030), (1030, 1100), (1100, 1130),
           (1300, 1330), (1330, 1400), (1400, 1430), (1430, 1500)]


def corr(xs, ys):
    n = min(len(xs), len(ys))
    if n < 5:
        return 0.0
    mx = sum(xs[:n]) / n
    my = sum(ys[:n]) / n
    num = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    dx = math.sqrt(sum((xs[i] - mx) ** 2 for i in range(n)))
    dy = math.sqrt(sum((ys[i] - my) ** 2 for i in range(n)))
    return num / (dx * dy) if dx > 0 and dy > 0 else 0.0


def cmf_of(bars):
    mv, vv = 0.0, 0.0
    for b in bars:
        h, l, c, v = float(b.get("h") or 0), float(b.get("l") or 0), float(b.get("c") or 0), float(b.get("v") or 0)
        if h <= l or v <= 0:
            continue
        mv += ((c - l) - (h - c)) / (h - l) * v
        vv += v
    return mv / vv if vv > 0 else 0.0


def load_days():
    """返回 [(day, {code: bars})]；bars 按时间升序、仅 0930~1500 合法行。"""
    docs = {}
    for fp in sorted(glob.glob(os.path.join(MIN_DIR, "*.json"))):
        day = os.path.basename(fp)[:8]
        try:
            d = json.load(open(fp, encoding="utf-8"))
        except Exception:
            continue
        docs[day] = (d.get("bars") or {})
    if os.path.isfile(EXPORT):
        try:
            d = json.load(open(EXPORT, encoding="utf-8"))
            bars = d.get("bars") or {}
            # 2026-12-25 修：导出时间 ts 过零点后会把上一交易日分钟线误标成新交易日
            # → 按 bar.t 的实际日期归档并只补缺失分钟。
            by_day = {}
            for code, seq in bars.items():
                for b in seq or []:
                    digits = "".join(ch for ch in str(b.get("t") or "") if ch.isdigit())
                    if len(digits) >= 12:
                        by_day.setdefault(digits[:8], {}).setdefault(code, []).append(b)
            for day, day_bars in by_day.items():
                target = docs.setdefault(day, {})
                for code, seq in day_bars.items():
                    old = target.get(code) or []
                    seen = {str(x.get("t")) for x in old}
                    target[code] = sorted(old + [x for x in seq if str(x.get("t")) not in seen],
                                          key=lambda x: str(x.get("t")))
        except Exception:
            pass
    out = []
    for day in sorted(docs):
        clean = {}
        for code, seq in (docs[day] or {}).items():
            rows = []
            for b in seq or []:
                st = str(b.get("t") or "")
                digits = "".join(ch for ch in st if ch.isdigit())
                if len(digits) < 12:
                    continue
                hhmm = int(digits[8:12])
                c = float(b.get("c") or 0)
                v = float(b.get("v") or 0)
                if not (930 <= hhmm <= 1500) or c <= 0 or v <= 0:
                    continue
                rows.append({"t": digits[:12], "hhmm": hhmm, "c": c,
                             "o": float(b.get("o") or c), "h": float(b.get("h") or c),
                             "l": float(b.get("l") or c), "v": v})
            if len(rows) >= 120:
                clean[code] = sorted(rows, key=lambda x: x["t"])
        if clean:
            out.append((day, clean))
    return out


def classify(vr, chg):
    heavy = vr >= 1.5
    light = vr <= 0.8
    if heavy and chg > 0.15:
        return "放量拉升"
    if heavy and chg < -0.15:
        return "放量下跌"
    if light and chg > 0.15:
        return "缩量拉升"
    if light and chg < -0.15:
        return "缩量下跌"
    return "平量/震荡"


def analyze():
    rows = []
    focus_rows = []
    days = load_days()
    for day, bars_by_code in days:
        for code, bars in bars_by_code.items():
            day_avg_v = sum(b["v"] for b in bars) / len(bars)
            hi = max(b["h"] for b in bars)
            lo = min(b["l"] for b in bars)
            if hi <= lo or day_avg_v <= 0:
                continue
            win_bars = []
            for lo_hhmm, hi_hhmm in WINDOWS:
                wb = [b for b in bars if lo_hhmm <= b["hhmm"] < hi_hhmm] if hi_hhmm < 1500 \
                    else [b for b in bars if lo_hhmm <= b["hhmm"] <= 1500]
                if len(wb) < 20:
                    continue
                win_bars.append((lo_hhmm, wb))
            for i, (ws, wb) in enumerate(win_bars):
                vr = (sum(b["v"] for b in wb) / len(wb)) / day_avg_v
                chg = (wb[-1]["c"] - wb[0]["c"]) / wb[0]["c"] * 100.0
                label = classify(vr, chg)
                pos = (wb[-1]["c"] - lo) / (hi - lo)
                pvc = corr([b["c"] for b in wb], [b["v"] for b in wb])
                mfv = cmf_of(wb)
                # 后续 30m / 60m 收益
                fwd30 = fwd60 = None
                if i + 1 < len(win_bars):
                    fwd30 = (win_bars[i + 1][1][-1]["c"] - wb[-1]["c"]) / wb[-1]["c"] * 100.0
                if i + 2 < len(win_bars):
                    fwd60 = (win_bars[i + 2][1][-1]["c"] - wb[-1]["c"]) / wb[-1]["c"] * 100.0
                # 高后回撤 / 低后反弹（本窗之后至收盘）
                rest = [b for _, w in win_bars[i + 1:] for b in w]
                wh = max(b["h"] for b in wb)
                wl = min(b["l"] for b in wb)
                dd = (min(b["l"] for b in rest) - wh) / wh * 100.0 if rest else 0.0
                rb = (max(b["h"] for b in rest) - wl) / wl * 100.0 if rest else 0.0
                rec = {
                    "day": day, "code": code, "window": ws, "label": label,
                    "vr": round(vr, 3), "chg": round(chg, 3), "pos": round(pos, 3),
                    "pv_corr": round(pvc, 3), "cmf": round(mfv, 3),
                    "fwd30": round(fwd30, 3) if fwd30 is not None else None,
                    "fwd60": round(fwd60, 3) if fwd60 is not None else None,
                    "dd_after": round(dd, 3), "rb_after": round(rb, 3),
                    "bucket": "高位" if pos >= 0.7 else ("低位" if pos <= 0.3 else "中位"),
                }
                rows.append(rec)
                if code == FOCUS:
                    focus_rows.append(rec)
    # 分桶统计
    def stats(sub):
        n = len(sub)
        if not n:
            return {"n": 0}
        f30 = [x["fwd30"] for x in sub if x["fwd30"] is not None]
        f60 = [x["fwd60"] for x in sub if x["fwd60"] is not None]
        return {
            "n": n,
            "fwd30_avg": round(sum(f30) / len(f30), 3) if f30 else None,
            "fwd30_win": round(100.0 * sum(1 for x in f30 if x > 0) / len(f30), 1) if f30 else None,
            "fwd60_avg": round(sum(f60) / len(f60), 3) if f60 else None,
            "fwd60_win": round(100.0 * sum(1 for x in f60 if x > 0) / len(f60), 1) if f60 else None,
            "dd_ge_0_5": round(100.0 * sum(1 for x in sub if x["dd_after"] <= -0.5) / n, 1),
            "dd_ge_0_8": round(100.0 * sum(1 for x in sub if x["dd_after"] <= -0.8) / n, 1),
            "rb_ge_0_5": round(100.0 * sum(1 for x in sub if x["rb_after"] >= 0.5) / n, 1),
            "rb_ge_0_8": round(100.0 * sum(1 for x in sub if x["rb_after"] >= 0.8) / n, 1),
            "pv_corr_avg": round(sum(x["pv_corr"] for x in sub) / n, 3),
            "cmf_avg": round(sum(x["cmf"] for x in sub) / n, 3),
        }

    labels = ["放量拉升", "放量下跌", "缩量拉升", "缩量下跌", "平量/震荡"]
    by_label = {k: stats([r for r in rows if r["label"] == k]) for k in labels}
    by_label_pos = {}
    for k in labels:
        for p in ("高位", "低位", "中位"):
            by_label_pos["%s·%s" % (k, p)] = stats(
                [r for r in rows if r["label"] == k and r["bucket"] == p])
    focus_by_label = {k: stats([r for r in focus_rows if r["label"] == k]) for k in labels}
    doc = {
        "asof": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "data/minute_history/*.json + data/qmt_bridge/minute_export.json",
        "window_min": 30,
        "day_count": len(days),
        "code_count": len({r["code"] for r in rows}),
        "sample_count": len(rows),
        "focus_code": FOCUS,
        "focus_day_count": len({r["day"] for r in focus_rows}),
        "focus_sample_count": len(focus_rows),
        "by_label": by_label,
        "by_label_pos": by_label_pos,
        "focus_by_label": focus_by_label,
        "focus_days": sorted({r["day"] for r in focus_rows}),
        "references": [
            "东吴金工《技术分析拥抱选股因子(一)：高频价量相关性》PV_corr_avg/std",
            "海通《选股因子系列研究(十二)——“量”与“价”的结合》",
            "经典四象限量比分级(<0.8缩量/>1.5放量)+位置优先+三步验证",
        ],
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return doc


def main():
    doc = analyze()
    print("样本：%d 天 / %d 票 / %d 窗；588170：%d 天 / %d 窗" % (
        doc["day_count"], doc["code_count"], doc["sample_count"],
        doc["focus_day_count"], doc["focus_sample_count"]))
    for k, v in doc["by_label"].items():
        print("  %-8s n=%-5d 后30m=%s%%(胜%s%%) 后60m=%s%% 高后回撤≥0.8%%=%s%% 低后反弹≥0.8%%=%s%% PVcorr=%s CMF=%s" % (
            k, v["n"], v["fwd30_avg"], v["fwd30_win"], v["fwd60_avg"],
            v["dd_ge_0_8"], v["rb_ge_0_8"], v["pv_corr_avg"], v["cmf_avg"]))
    print("输出 →", OUT)


if __name__ == "__main__":
    main()
