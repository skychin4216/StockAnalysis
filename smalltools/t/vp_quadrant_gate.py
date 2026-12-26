# -*- coding: utf-8 -*-
"""分时量价四象限软闸（2026-12-24；统计证据见 data/stats_archive/intraday_vp_quadrant.json）。

全池 159 天 / 35605 个 30 分钟窗统计（东吴 PV_corr + 海通量价相关 + 位置优先）：
  · 放量拉升·高位  n=1228  后30m -0.429% 胜18.8%（强弩之末 → 高抛）
  · 放量下跌·高位  n=131   后30m -0.924% 胜8.8% （高位逃命 → 禁低吸）
  · 放量下跌·低位  n=464   后30m +0.264% 胜59.4%（恐慌换手 → 可低吸）
  · 缩量拉升·低位  n=965   后30m +0.458% 胜62.3%（动能延续 → 缓高抛）
  · 缩量下跌·低位  n=1757  后30m +0.326% 胜68.7%（抛压减轻 → 可回补）

用途：① `quadrant(code)` 给做T计划加只读象限标注；② `check_buyback(code)` 在
`data/qmt_order_monitor.json::vp_quadrant_gate=true` 时阻止「高位/中位放量下跌」时
低吸买回（防接飞刀）。分钟线不新鲜（>5 分钟）一律返回 None 不拦单。
"""
from __future__ import print_function

import datetime
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MIN_DIR = os.path.join(ROOT, "data", "minute_history")
EXPORT = os.path.join(ROOT, "data", "qmt_bridge", "minute_export.json")
WIN_MIN = 30
FRESH_SEC = 300


def load_bars(code):
    day = time.strftime("%Y%m%d")
    fp = os.path.join(MIN_DIR, day + ".json")
    src = None
    raw = None
    if os.path.isfile(fp):
        try:
            raw = (json.load(open(fp, encoding="utf-8")).get("bars") or {}).get(code)
            src = "minute_history"
        except Exception:  # noqa: BLE001
            raw = None
    if not raw and os.path.isfile(EXPORT):
        try:
            doc = json.load(open(EXPORT, encoding="utf-8"))
            eday = time.strftime("%Y%m%d", time.localtime(float(doc.get("ts") or time.time())))
            if eday == day:
                raw = (doc.get("bars") or {}).get(code)
                src = "minute_export"
        except Exception:  # noqa: BLE001
            raw = None
    rows = []
    for b in raw or []:
        st = str(b.get("t") or "")
        digits = "".join(ch for ch in st if ch.isdigit())
        if len(digits) < 12:
            continue
        c, v = float(b.get("c") or 0), float(b.get("v") or 0)
        if c <= 0 or v <= 0:
            continue
        try:
            ts = datetime.datetime.strptime(digits[:14], "%Y%m%d%H%M%S").timestamp()
        except ValueError:
            continue
        rows.append({"t": digits[:12], "hhmm": int(digits[8:12]), "c": c,
                     "o": float(b.get("o") or c), "h": float(b.get("h") or c),
                     "l": float(b.get("l") or c), "v": v, "ts": ts})
    return sorted(rows, key=lambda x: x["t"]), src


def quadrant(code):
    """返回 {label, bucket, vr, chg, pos, source}；数据不足/不新鲜返回 None。"""
    code = str(code or "")
    if "." not in code and len(code) == 6:
        code = code + (".SH" if code[0] in "569" else ".SZ")
    bars, src = load_bars(code)
    if len(bars) < 60:
        return None
    last_ts = bars[-1]["ts"]
    if not (0 <= time.time() - last_ts <= FRESH_SEC):
        return None
    # 取最近约 30 分钟的窗口（兼容 1m / 5m 数据源）
    diffs = [bars[i]["ts"] - bars[i - 1]["ts"] for i in range(max(1, len(bars) - 30), len(bars))]
    step_sec = sorted(diffs)[len(diffs) // 2] if diffs else 60
    n_win = max(6, min(30, int(WIN_MIN * 60 / max(60, step_sec))))
    win = bars[-n_win:]
    day_avg_v = sum(b["v"] for b in bars) / len(bars)
    if day_avg_v <= 0:
        return None
    vr = (sum(b["v"] for b in win) / len(win)) / day_avg_v
    chg = (win[-1]["c"] - win[0]["c"]) / win[0]["c"] * 100.0
    hi = max(b["h"] for b in bars)
    lo = min(b["l"] for b in bars)
    pos = (win[-1]["c"] - lo) / (hi - lo) if hi > lo else 0.5
    if vr >= 1.5 and chg > 0.15:
        label = "放量拉升"
    elif vr >= 1.5 and chg < -0.15:
        label = "放量下跌"
    elif vr <= 0.8 and chg > 0.15:
        label = "缩量拉升"
    elif vr <= 0.8 and chg < -0.15:
        label = "缩量下跌"
    else:
        label = "平量/震荡"
    bucket = "高位" if pos >= 0.7 else ("低位" if pos <= 0.3 else "中位")
    return {"label": label, "bucket": bucket, "vr": round(vr, 3),
            "chg": round(chg, 3), "pos": round(pos, 3), "source": src}


def check_buyback(code):
    """默认只返回标注；软闸在调用侧 cfg['vp_quadrant_gate']=true 时生效。"""
    q = quadrant(code)
    if not q:
        return None
    block = (q["label"] == "放量下跌" and q["bucket"] != "低位")
    return {"block": block, "quadrant": q,
            "reason": "%s·%s(量比%.2f 价变%+.2f%%)" % (
                q["bucket"], q["label"], q["vr"], q["chg"])}
