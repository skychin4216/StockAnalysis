# -*- coding: utf-8 -*-
"""做T「低开 / 平开 / 高开」三情景区间与概率预测（2026-12-28 §276）。

用户口径：
  前一交易日 开盘/收盘/成交量/量能/成交额 + 大盘走势 + 最近走势(MA5/MA10)
  → 同时给低开/平开/高开三个方向的日内区间与概率；
  9:25 看竞价、9:30 看开盘走势逐级优化。

口径纪律：
  · 纯本地历史统计，无未来函数；T-1 收盘视角只用截至 T-1 的日线。
  · 分片取数 load_store_for，绝不静默回退 400MB 全量 kline_store。
  · 概率 = 历史同类型缺口频率(Dirichlet 平滑) × T-1 量价/均线/大盘倾斜。
  · 三情景区间 = 情景缺口锚点 × (近20日中位振幅 × 量能/大盘/趋势修正)，
    上下分配用「该缺口档历史开盘上方占比」up_share，而非简单对称。
  · 输出落 data/t_scenarios_latest.json（按 6 位代码索引），供计划书与 APK 推送消费。
"""
import argparse
import io
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from t import t_range as TR  # noqa: E402

OUT_PATH = os.path.join(ROOT, "data", "t_scenarios_latest.json")
KEYS = ("低开", "平开", "高开")
HIST_DAYS = 180
PSEUDO = 12.0
PRIOR = {"低开": 0.30, "平开": 0.40, "高开": 0.30}


def _med(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return 0.0
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else 0.0


def _clamp(x, a, b):
    return max(a, min(b, x))


def _load(p, default=None):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _dump(p, obj):
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with io.open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def _bars(code, days=HIST_DAYS + 30):
    """按票分片取日线（不回退全量）。"""
    full = TR.full_code(code)
    try:
        from kline.kline_store import load_store_for
        st = load_store_for([full], bars=days) or {}
        return (st.get(full) or {}).get("snaps") or []
    except Exception:  # noqa: BLE001
        return []


def _ma(cl, n):
    return _mean(cl[-n:]) if len(cl) >= n else 0.0


def _features(snaps, bench):
    """T-1 单票 + 大盘特征（全部无未来函数）。"""
    last = snaps[-1]
    prev = snaps[-2]
    c = float(last.get("close") or 0)
    o = float(last.get("open") or 0)
    h = float(last.get("high") or 0)
    l = float(last.get("low") or 0)
    v = float(last.get("volume") or last.get("vol") or 0)
    amt = float(last.get("amount") or 0)
    amt_est = False
    if amt <= 0 and v > 0 and c > 0:
        amt = v * c     # kline_store 部分 ETF 无 amount 字段 → 用成交量×收盘估算
        amt_est = True
    pc = float(prev.get("close") or 0)
    if not (c and o and h and l and pc):
        return None
    cl = [float(x.get("close") or 0) for x in snaps if float(x.get("close") or 0) > 0]
    vols = [float(x.get("volume") or x.get("vol") or 0) for x in snaps[-21:]]
    amts = []
    for _x in snaps[-21:]:
        _v, _a, _c = (float(_x.get("volume") or _x.get("vol") or 0),
                      float(_x.get("amount") or 0), float(_x.get("close") or 0))
        amts.append(_a if _a > 0 else (_v * _c if (_v > 0 and _c > 0) else 0))
    v20 = _med([x for x in vols[:-1] if x > 0])
    a20 = _med([x for x in amts[:-1] if x > 0])
    ma5, ma10, ma20 = _ma(cl, 5), _ma(cl, 10), _ma(cl, 20)
    ma5_prev = _ma(cl[:-5], 5)
    ma10_prev = _ma(cl[:-10], 10)
    amps20 = []
    for i in range(len(snaps) - 20, len(snaps)):
        _pc = float(snaps[i - 1].get("close") or 0)
        _hi, _lo = float(snaps[i].get("high") or 0), float(snaps[i].get("low") or 0)
        if _pc > 0 and _hi > _lo:
            amps20.append((_hi - _lo) / _pc * 100)
    # 大盘 T-1 / 5日 / 20日 走势 + 均线方向
    bcl = [float(x.get("close") or 0) for x in (bench or []) if float(x.get("close") or 0) > 0]
    b_chg1 = (bcl[-1] / bcl[-2] - 1) * 100 if len(bcl) >= 2 and bcl[-2] > 0 else 0.0
    b_chg5 = (bcl[-1] / bcl[-6] - 1) * 100 if len(bcl) >= 6 and bcl[-6] > 0 else 0.0
    b_ma5, b_ma10 = _ma(bcl, 5), _ma(bcl, 10)
    b_trend = "上行" if b_ma5 > b_ma10 and bcl[-1] > b_ma5 else (
        "下行" if b_ma5 < b_ma10 and bcl[-1] < b_ma5 else "震荡")
    return {
        "asof": str(last.get("date") or ""),
        "prev_close": round(c, 3), "prev_open": round(o, 3),
        "prev_high": round(h, 3), "prev_low": round(l, 3),
        "prev_chg_pct": round((c / pc - 1) * 100, 2),
        "prev_body_pct": round((c / o - 1) * 100, 2),
        "prev_amp_pct": round((h - l) / pc * 100, 2),
        "amp20": round(_med(amps20), 2),
        "vol": round(v, 0), "amount": round(amt, 0), "amount_est": amt_est,
        "vol_ratio20": round(v / v20, 2) if v20 > 0 else 1.0,
        "amt_ratio20": round(amt / a20, 2) if (amt > 0 and a20 > 0) else 1.0,
        "ma5": round(ma5, 3), "ma10": round(ma10, 3), "ma20": round(ma20, 3),
        "ma5_slope_pct": round((ma5 / ma5_prev - 1) * 100, 2) if ma5_prev else 0.0,
        "ma10_slope_pct": round((ma10 / ma10_prev - 1) * 100, 2) if ma10_prev else 0.0,
        "close_vs_ma5_pct": round((c / ma5 - 1) * 100, 2) if ma5 else 0.0,
        "close_vs_ma10_pct": round((c / ma10 - 1) * 100, 2) if ma10 else 0.0,
        "ma_align": ("多头" if ma5 > ma10 > ma20 else ("空头" if ma5 < ma10 < ma20 else "纠缠")),
        "bench_chg1_pct": round(b_chg1, 2), "bench_chg5_pct": round(b_chg5, 2),
        "bench_trend": b_trend,
    }


def _gap_key(gap, thr):
    """把开盘缺口%离散成三档：低开(<=-thr) / 平开 / 高开(>=thr)。"""
    return "低开" if gap <= -thr else ("高开" if gap >= thr else "平开")


def _gap_threshold(close):
    """平开判定阈值%：取 0.30% 与 1.5 个最小报价单位(tick)的较大者。

    低价 ETF(close<1) tick=0.001、高价股 tick=0.01，避免把 1~2 个 tick 的噪声
    误判成「低开/高开」，导致三情景概率被无意义地翻转。
    """
    tick = 0.001 if close < 1 else 0.01
    return max(0.30, 1.5 * tick / max(close, 0.01) * 100)


def _tilt(f):
    """T-1 特征 → 次日高开倾向（-1 低开 .. +1 高开）。"""
    t = 0.0
    t += 0.55 * _clamp(f["bench_chg1_pct"] / 2.0, -1, 1)
    t += 0.25 * _clamp(f["bench_chg5_pct"] / 4.0, -1, 1)
    t += 0.35 * _clamp(f["prev_body_pct"] / 2.0, -1, 1)
    t += 0.30 * _clamp(f["close_vs_ma5_pct"] / 2.0, -1, 1)
    t += 0.25 * _clamp(f["close_vs_ma10_pct"] / 3.0, -1, 1)
    # 放量上涨偏高开、放量下跌偏低开
    vr_sig = _clamp(f["vol_ratio20"] - 1.0, -1.0, 1.5)
    t += 0.25 * vr_sig * (1 if f["prev_body_pct"] >= 0 else -1)
    t += 0.15 * _clamp(f["ma5_slope_pct"] / 1.5, -1, 1)
    return round(_clamp(t, -1.2, 1.2), 3)


def _hist_gap_stats(snaps, thr):
    """历史缺口样本（仅截至 T-1）：按低开/平开/高开分桶统计频率、典型缺口、振幅、上影占比。"""
    hist = snaps[-(HIST_DAYS + 1):]
    buckets = {k: {"gap": [], "amp": [], "up": []} for k in KEYS}
    for i in range(1, len(hist)):
        pc = float(hist[i - 1].get("close") or 0)
        o = float(hist[i].get("open") or 0)
        h = float(hist[i].get("high") or 0)
        l = float(hist[i].get("low") or 0)
        if not (pc > 0 and o > 0 and h > l):
            continue
        gap = (o / pc - 1) * 100
        k = _gap_key(gap, thr)
        buckets[k]["gap"].append(gap)
        buckets[k]["amp"].append((h - l) / pc * 100)
        buckets[k]["up"].append((h - o) / (h - l))
    return buckets


def _one_scenario(key, base, amp, up, gap_pct, prob, why):
    """由「缺口锚点 + 历史振幅 + 上影占比」拼出单档情景区间与买卖分档。

    anchor = 昨收 × (1 + 典型缺口%)，区间不对称分配：
      pred_low  = anchor × (1 - amp × (1 - up))   下影方向
      pred_high = anchor × (1 + amp × up)         上影方向
    其中 up=(high-open)/(high-low) 来自该档历史均值，比对称 ±amp/2 更贴合真实走势；
    小数位按价格自动取 3 位(<1元 ETF)或 2 位，并复用 t_range.tiers 生成低吸/高抛档。
    """
    anchor = base * (1 + gap_pct / 100.0)
    lo = anchor * (1 - amp * (1 - up) / 100.0)
    hi = anchor * (1 + amp * up / 100.0)
    nd = 3 if base < 1 else 2
    return {
        "key": key,
        "gap_pct": round(gap_pct, 2),
        "prob": round(prob * 100, 1),
        "anchor": round(anchor, nd),
        "pred_low": round(lo, nd),
        "pred_high": round(hi, nd),
        "amp_pct": round(amp, 2),
        "up_share": round(up, 3),
        "buy_tiers": TR.tiers({"pred_low": lo, "pred_high": hi})["buy_tiers"],
        "sell_tiers": TR.tiers({"pred_low": lo, "pred_high": hi})["sell_tiers"],
        "why": why,
    }


def predict(code, stage="T-1收盘", save=False):
    """T-1 收盘生成低开/平开/高开三情景；返回 dict（K线不足返回 {'error': ...}）。"""
    snaps = _bars(code)
    # 盘中当日日线未收完（量/价是实时的）→ T-1 视角剔除未完成 bar，防量比失真
    dropped = False
    if snaps and str(snaps[-1].get("date") or "") == time.strftime("%Y-%m-%d") \
            and time.strftime("%H:%M") < "15:05" and len(snaps) > 30:
        snaps = snaps[:-1]
        dropped = True
    if len(snaps) < 30:
        return {"error": "K线不足（需≥30日，当前 %d）" % len(snaps), "code": TR.full_code(code)}
    c6 = str(code or "")[-6:]
    if c6.isdigit():
        c6 = TR.full_code(c6)[-8:]
    try:
        from screen.bench_gate import bench_of
        bcode = bench_of(TR.full_code(code))
    except Exception:  # noqa: BLE001
        bcode = "sh000001"
    bench = _bars(bcode, days=60) if bcode != TR.full_code(code) else []
    if not bench:
        bench = _bars("sh000001", days=60)
    f = _features(snaps, bench)
    if not f:
        return {"error": "末根日线字段不足", "code": TR.full_code(code)}
    # 2026-12-28 §277：叠加「个股量能相对大盘」日线特征（软倾斜，不做硬闸）
    try:
        from t import t_rel_volume as RV
        rv = RV.relative_volume(code) or {}
    except Exception:  # noqa: BLE001
        rv = {}
    base = f["prev_close"]
    thr = _gap_threshold(base)
    hist = _hist_gap_stats(snaps, thr)
    tilt = _clamp(_tilt(f) + _clamp(float(rv.get("rel_vol") or 0) / 80.0, -0.2, 0.2), -1.2, 1.2)
    # 频率先验（Dirichlet 平滑）
    raw = {k: PSEUDO * PRIOR[k] + len(hist[k]["gap"]) for k in KEYS}
    # 特征倾斜（低开 × exp(-tilt)，高开 × exp(+tilt)）
    for k, sgn in (("低开", -1.0), ("平开", 0.0), ("高开", 1.0)):
        raw[k] *= pow(2.718281828, 0.65 * tilt * sgn)
    tot = sum(raw.values()) or 1.0
    probs = {k: raw[k] / tot for k in KEYS}
    # 量能 / 大盘波动 / 均线排列 → 振幅修正
    vr = f["vol_ratio20"]
    vol_k = _clamp(0.85 + 0.15 * vr, 0.85, 1.25)
    if rv:
        # 相对大盘放量 → 振幅略放大；缩量 → 略收敛（幅度控制 ±12%，仅软修正）
        vol_k *= _clamp(1 + 0.12 * _clamp(float(rv["rel_vol"]) / 30.0, -1.0, 1.0), 0.88, 1.12)
    bench_amp = _med([(float(b.get("high") or 0) - float(b.get("low") or 0))
                      / max(float(b.get("close") or 1), 0.01) * 100
                      for b in (bench or [])[-20:] if float(b.get("high") or 0) > 0])
    bench_k = _clamp(bench_amp / 1.5, 0.90, 1.15) if bench_amp > 0 else 1.0
    ma_k = 1.05 if f["ma_align"] == "多头" else (0.98 if f["ma_align"] == "空头" else 1.0)
    amp_global = f["amp20"] * vol_k * bench_k * ma_k
    up_global = _mean([(float(x.get("high") or 0) - float(x.get("open") or 0))
                       / max((float(x.get("high") or 0) - float(x.get("low") or 0)), 1e-9)
                       for x in snaps[-20:] if float(x.get("high") or 0) > float(x.get("low") or 0)])
    up_global = _clamp(up_global, 0.2, 0.8)
    scenarios = []
    for k in KEYS:
        hg = hist[k]
        gap_typ = _med(hg["gap"])
        if not gap_typ:
            gap_typ = {"低开": -thr - 0.25, "平开": 0.0, "高开": thr + 0.25}[k]
        gap_typ += 0.20 * tilt
        if k == "平开":
            gap_typ = _clamp(gap_typ, -thr * 0.8, thr * 0.8)
        elif k == "低开":
            gap_typ = _clamp(gap_typ, -6.0, -thr)
        else:
            gap_typ = _clamp(gap_typ, thr, 6.0)
        amp_k = _med(hg["amp"]) if len(hg["amp"]) >= 8 else amp_global
        amp = (0.45 * amp_k + 0.55 * amp_global) * _clamp(0.90 + 0.10 * probs[k] / 0.30, 0.90, 1.15)
        up_k = _mean(hg["up"]) if len(hg["up"]) >= 8 else up_global
        up = _clamp(0.55 * up_k + 0.45 * up_global, 0.15, 0.85)
        why = ("历史同档 n=%d，典型缺口%+.2f%%｜量比%.2f×振幅%.2f%%｜上证%+.2f%%/MA%s"
               % (len(hg["gap"]), gap_typ, vr, amp, f["bench_chg1_pct"], f["ma_align"]))
        scenarios.append(_one_scenario(k, base, amp, up, gap_typ, probs[k], why))
    doc = {
        "code": c6, "full_code": TR.full_code(code), "asof": f["asof"],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "stage": stage,
        "base": base, "gap_threshold_pct": round(thr, 2),
        "dropped_incomplete_bar": dropped, "pred_for_date": "下一交易日",
        "features": f, "tilt": tilt, "bench_code": bcode,
        "rel_vol": rv,
        "scenarios": scenarios,
        "summary": " ｜ ".join("%s %.1f%% %.3f~%.3f" % (
            s["key"], s["prob"], s["pred_low"], s["pred_high"]) for s in scenarios),
    }
    if save:
        save_scenario(doc)
    return doc


def save_scenario(doc):
    data = _load(OUT_PATH, {}) or {}
    data[str(doc.get("code") or "")] = doc
    data["_updated"] = doc.get("ts")
    _dump(OUT_PATH, data)
    return OUT_PATH


def _rebuild(doc, stage, probs, anchors, amps=None, ups=None, note=""):
    """按更新后的概率/锚点/振幅重算三情景区间（保持低开<平开<高开单调）。"""
    base = float(doc["base"])
    thr = float(doc.get("gap_threshold_pct") or 0.30)
    keys = [s["key"] for s in doc["scenarios"]]
    old = {s["key"]: s for s in doc["scenarios"]}
    tot = sum(max(probs.get(k, 0.01), 0.01) for k in keys) or 1.0
    out = []
    for k in keys:
        s = old[k]
        g = float(anchors.get(k, s["gap_pct"]))
        amp = float((amps or {}).get(k, s["amp_pct"]))
        up = float((ups or {}).get(k, s["up_share"]))
        row = _one_scenario(k, base, amp, up, g, max(probs.get(k, 0.01), 0.01) / tot,
                            (s.get("why") or "") + ("｜" + note if note else ""))
        out.append(row)
    # 单调护栏：锚点与上下沿不得倒挂
    for i in range(1, len(out)):
        if out[i]["anchor"] <= out[i - 1]["anchor"]:
            out[i]["anchor"] = round(out[i - 1]["anchor"] + max(thr / 100 * base, 0.001), 3)
            out[i]["gap_pct"] = round((out[i]["anchor"] / base - 1) * 100, 2)
            out[i]["pred_low"] = round(out[i]["anchor"] * (1 - out[i]["amp_pct"] * (1 - out[i]["up_share"]) / 100), 3)
            out[i]["pred_high"] = round(out[i]["anchor"] * (1 + out[i]["amp_pct"] * out[i]["up_share"] / 100), 3)
    doc["scenarios"] = out
    doc["stage"] = stage
    doc["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
    doc["summary"] = " ｜ ".join("%s %.1f%% %.3f~%.3f" % (
        s["key"], s["prob"], s["pred_low"], s["pred_high"]) for s in out)
    return doc


def refine_auction(doc, auction_price, auction_vr=None, bench_gap_pct=None, save=False):
    """9:25 竞价优化：按竞价缺口提升对应情景概率，并把三档锚点向竞价价靠拢。"""
    if not doc or doc.get("error") or not auction_price or float(auction_price) <= 0:
        return doc
    base = float(doc["base"])
    thr = float(doc.get("gap_threshold_pct") or 0.30)
    gap = (float(auction_price) / base - 1) * 100
    bk = _gap_key(gap, thr)
    strength = _clamp(abs(gap) / max(thr, 0.1), 0.0, 3.0)
    probs = {}
    anchors = {}
    amps = {}
    for s in doc["scenarios"]:
        k = s["key"]
        probs[k] = s["prob"] * (1.0 + (1.8 * strength if k == bk else (-0.15 * strength if k != bk and bk != "平开" else 0.0)))
        anchors[k] = s["gap_pct"] + 0.35 * (gap - s["gap_pct"])
        vr_k = _clamp(0.85 + 0.15 * float(auction_vr or 1.0), 0.85, 1.30)
        amps[k] = s["amp_pct"] * vr_k
    if bench_gap_pct is not None:
        _bg = _clamp(float(bench_gap_pct), -4.0, 4.0)
        for k in probs:
            sgn = -1 if k == "低开" else (1 if k == "高开" else 0)
            probs[k] *= pow(2.718281828, 0.30 * _bg / 2.0 * sgn)
    doc = _rebuild(doc, "9:25竞价优化", probs, anchors, amps,
                   note="9:25竞价 %.3f(%+.2f%%)→%s概率上调%s"
                   % (float(auction_price), gap, bk,
                      ("·量比%.2f" % float(auction_vr)) if auction_vr else ""))
    doc["auction"] = {"price": round(float(auction_price), 3), "gap_pct": round(gap, 2),
                      "vr": auction_vr, "bucket": bk, "bench_gap_pct": bench_gap_pct}
    if save:
        save_scenario(doc)
    return doc


def refine_open(doc, open_px, first_high=None, first_low=None, first_close=None,
                bench_gap_pct=None, save=False):
    """9:30 开盘走势优化：以真实开盘价作共同锚点，按首根K线方向与大盘缺口更新概率。"""
    if not doc or doc.get("error") or not open_px or float(open_px) <= 0:
        return doc
    op = float(open_px)
    fc = float(first_close or op)
    fx = float(first_high or max(op, fc))
    fl = float(first_low or min(op, fc))
    move = (fc / op - 1) * 100
    realized = (fx - fl) / op * 100 if fx > fl else 0.0
    thr = float(doc.get("gap_threshold_pct") or 0.30)
    gap = (op / float(doc["base"]) - 1) * 100
    bk = _gap_key(gap, thr)
    probs, anchors, amps, ups = {}, {}, {}, {}
    for s in doc["scenarios"]:
        k = s["key"]
        sgn = -1 if k == "低开" else (1 if k == "高开" else 0)
        w = 0.45 if k == bk else 0.15
        probs[k] = (s["prob"] / 100.0) * (1.0 + w + 0.65 * _clamp(move / 0.4, -1.2, 1.2) * sgn)
        if bench_gap_pct is not None:
            probs[k] *= pow(2.718281828, 0.35 * _clamp(float(bench_gap_pct), -3, 3) / 2.0 * sgn)
        # 9:30 后三档变成「开盘后下探 / 震荡 / 拉升」的区间：
        # 共同以真实开盘为起点，按方向给不同重心与振幅
        shift_pct = {"低开": -0.35, "平开": 0.02, "高开": 0.35}[k]
        anchors[k] = gap + shift_pct * s["amp_pct"]
        amp0 = 0.70 * s["amp_pct"] + 0.30 * realized if realized > 0 else s["amp_pct"]
        amps[k] = amp0 * (1.05 if k != "平开" else 0.85)
        ups[k] = _clamp(s["up_share"] + (0.08 * sgn), 0.15, 0.85)
    doc = _rebuild(doc, "9:30开盘优化", probs, anchors, amps, ups,
                   note="9:30开盘 %.3f(%+.2f%%)，首段%+.2f%%/振幅%.2f%%→下探·震荡·拉升"
                   % (op, gap, move, realized))
    doc["open_refine"] = {"open": op, "gap_pct": round(gap, 2), "first_close": fc,
                          "first_move_pct": round(move, 2), "first_amp_pct": round(realized, 2),
                          "bench_gap_pct": bench_gap_pct, "open_bucket": bk}
    if save:
        save_scenario(doc)
    return doc


def to_text(doc):
    """把三情景 dict 渲染成 exe 操作参数窗/命令行可读的多行中文卡片。"""
    if not doc or doc.get("error"):
        return "三情景预测不可用：%s" % ((doc or {}).get("error") or "无数据")
    f = doc["features"]
    lines = ["【%s %s 三情景预测】%s｜基准 %s 收 %.3f（%+.2f%%）"
             % (doc["code"], doc.get("stage"), doc["asof"], doc["asof"],
                doc["base"], f["prev_chg_pct"])]
    lines.append("  量能：量比 %.2f / 额比 %.2f / 20日振幅 %.2f%%｜MA5 %.3f MA10 %.3f(%s)｜上证 %+.2f%%(%s)"
                 % (f["vol_ratio20"], f["amt_ratio20"], f["amp20"], f["ma5"], f["ma10"],
                    f["ma_align"], f["bench_chg1_pct"], f["bench_trend"]))
    for s in doc["scenarios"]:
        lines.append("  %s 概率 %4.1f%%｜缺口 %+.2f%%｜区间 %.3f ~ %.3f（振幅 %.2f%%）｜买 %s / 卖 %s"
                     % (s["key"], s["prob"], s["gap_pct"], s["pred_low"], s["pred_high"],
                        s["amp_pct"], "/".join("%.3f" % x for x in s["buy_tiers"]),
                        "/".join("%.3f" % x for x in s["sell_tiers"])))
    if doc.get("auction"):
        a = doc["auction"]
        lines.append("  9:25竞价修正：%.3f(%+.2f%%) → %s" % (a["price"], a["gap_pct"], a["bucket"]))
    if doc.get("open_refine"):
        o = doc["open_refine"]
        lines.append("  9:30开盘修正：%.3f(%+.2f%%)，首段%+.2f%%" %
                     (o["open"], o["gap_pct"], o["first_move_pct"]))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="做T三情景(低开/平开/高开)区间与概率预测")
    ap.add_argument("code", nargs="?", default="588170")
    ap.add_argument("--auction", type=float, default=0.0, help="9:25 竞价价")
    ap.add_argument("--auction-vr", type=float, default=0.0, help="9:25 竞价量比")
    ap.add_argument("--open", type=float, default=0.0, help="9:30 实际开盘价")
    ap.add_argument("--first-high", type=float, default=0.0)
    ap.add_argument("--first-low", type=float, default=0.0)
    ap.add_argument("--first-close", type=float, default=0.0)
    ap.add_argument("--bench-gap", type=float, default=None, help="大盘开盘缺口%%")
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    doc = predict(a.code, save=False)
    if a.auction > 0:
        doc = refine_auction(doc, a.auction, a.auction_vr or None, a.bench_gap)
    if a.open > 0:
        doc = refine_open(doc, a.open, a.first_high or None, a.first_low or None,
                          a.first_close or None, a.bench_gap)
    if a.save and not doc.get("error"):
        save_scenario(doc)
    print(json.dumps(doc, ensure_ascii=False, indent=1) if a.json else to_text(doc))


if __name__ == "__main__":
    main()
