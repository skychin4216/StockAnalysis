# -*- coding: utf-8 -*-
"""1~3 分钟做T时机评估：读分时图 + 5/10 分钟量能分桶（2026-12-28 §274）。

统计依据：data/stats_archive/t_588170_timing_5m_20261228.json（246 日 11512 个 5min 边界）
  · 5min 成交额占当日累计 / 历史同桶均值 amp>=1.3 → 后5min 振幅 0.690% / 后10min 0.984%
  · amp<=0.7（地量）                          → 后5min 振幅 0.349% / 后10min 0.516%
故：把 5/10min 量能放大桶作为「可做T时段」加分，地量桶观望；仍不做硬买卖闸。
2026-12-28 §277：叠加「个股量能相对大盘≥+10% / 5日放量≥1.3x」日线软信号（t_rel_volume），
仅作展示与振幅参考，不把放量做成硬闸（沿用 §272 实测结论）。
"""
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, "data", "t_timing_latest.json")


def _load(p, default=None):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _bucket_amp(bars, gran=5, code="588170"):
    """最近已走完一桶的成交额 / 当日累计成交额 ÷ 历史同桶均值 = amp。"""
    from t import t_volume_profile as VP
    doc = VP.profile(gran, code)
    ref = {r["bucket"]: float(r.get("vol_share_pct") or 0) for r in (doc.get("buckets") or [])}
    now = time.strftime("%H:%M")
    m = int(now[:2]) * 60 + int(now[3:5])
    step = int(gran)
    end = ((m - 570) // step) * step + 570
    if not (570 <= end <= m and end > 570):
        return {"bucket": None, "amp": 1.0, "share_pct": 0.0, "hist_pct": 0.0}
    bk = VP.bucket_of("%02d%02d" % (end // 60, end % 60), gran)
    start_min = end - step
    seq = [b for b in bars
           if start_min <= int(str(b.get("t") or "")[8:10]) * 60
           + int(str(b.get("t") or "")[10:12]) <= end]
    if not seq:
        return {"bucket": bk, "amp": 1.0, "share_pct": 0.0, "hist_pct": ref.get(bk, 0.0)}
    dsum = sum(float(b.get("v") or 0) * float(b.get("c") or 0) for b in bars)
    asum = sum(float(b.get("v") or 0) * float(b.get("c") or 0) for b in seq)
    share = 100.0 * asum / dsum if dsum > 0 else 0.0
    hist = ref.get(bk) or 0.0
    return {"bucket": bk, "amp": round(share / hist, 2) if hist > 0 else 1.0,
            "share_pct": round(share, 2), "hist_pct": hist}


def evaluate(code="588170", save=False):
    """返回 1 分钟一次的完整做T时机快照（只读分时图 + 本地统计，不写订单）。"""
    from t import t_common as TC
    from t import t_volume_profile as VP
    bars = VP.today_bars(code)
    if not bars:
        return {"code": str(code)[-6:], "verdict": "NO_DATA", "reason": "无当日分时"}
    last = bars[-1]
    px = float(last.get("c") or 0)
    cl = [float(b.get("c") or 0) for b in bars[-3:]]
    slope2 = round((cl[-1] / cl[0] - 1.0) * 100.0, 3) if len(cl) == 3 and cl[0] > 0 else 0.0
    vr = VP.intraday_vr(code, bars, n=int(TC.FWD_VR_WINDOW))
    b5 = _bucket_amp(bars, 5, code)
    b10 = _bucket_amp(bars, 10, code)
    amp = b5["amp"]
    hot, cold = float(TC.T_TIMING_HOT_AMP), float(TC.T_TIMING_COLD_AMP)
    if amp >= hot:
        verdict, base = "DO_T", "5min放量桶(%.2fx)后5min振幅0.69%%/10min0.98%%" % amp
    elif amp <= cold:
        verdict, base = "WAIT", "5min地量桶(%.2fx)后5min振幅仅0.35%%，不做" % amp
    else:
        verdict, base = "WATCH", "5min量能常态(%.2fx)" % amp
    _off, vnote = VP.adjust_offset(TC.FWD_BUY_OFFSET_TICKS, vr)
    # 2026-12-28 §277：叠加「个股量能相对大盘」日线特征（软信号，不改 verdict 硬结论）
    try:
        from t import t_rel_volume as RV
        rv = RV.relative_volume(code) or {}
    except Exception:  # noqa: BLE001
        rv = {}
    if rv:
        base += "｜相对量能%+.1f%%(%s,5日最大/20日中位%.2fx)" % (
            rv["rel_vol"], rv["label"], rv["spike"])
    doc = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "code": str(code)[-6:],
        "price": px, "bars_today": len(bars), "slope_2min_pct": slope2,
        "vr_1m": vr, "vol_note": vnote, "fwd_offset_ticks": _off,
        "bucket_5m": b5, "bucket_10m": b10, "rel_vol": rv,
        "verdict": verdict, "reason": base,
        "amount_yi": round(sum(float(b.get("v") or 0) * float(b.get("c") or 0)
                               for b in bars) / 1e8, 3),
    }
    if save:
        _d = _load(OUT, {}) or {}
        _d[str(code)[-6:]] = doc
        _d["updated"] = doc["ts"]
        with io.open(OUT + ".tmp", "w", encoding="utf-8") as f:
            json.dump(_d, f, ensure_ascii=False, indent=1)
        os.replace(OUT + ".tmp", OUT)
    return doc


def line(doc=None):
    d = doc or evaluate()
    if d.get("verdict") == "NO_DATA":
        return "[做T时机] %s 无当日分时" % d["code"]
    return ("[做T时机] %s %s ｜ 现价%.3f 2min斜率%+.2f%% 量比%.2f ｜ 5min桶%s amp%.2fx / 10min桶%s amp%.2fx ｜ %s"
            % (d["ts"][11:], d["verdict"], d["price"], d["slope_2min_pct"], d["vr_1m"],
               d["bucket_5m"]["bucket"], d["bucket_5m"]["amp"],
               d["bucket_10m"]["bucket"], d["bucket_10m"]["amp"], d["reason"]))


if __name__ == "__main__":
    print(line(evaluate(save=False)))
