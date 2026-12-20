# -*- coding: utf-8 -*-
"""持仓信号三合一 pipeline 节点库（PC / exe 端，2026-10-11）。

与 APK 的 SignalNodes.kt 同一套参数口径，参考 E:\\Android\\image\\选股 做T和解套.txt：
  - 选股(日线多因子)：MA20/60、量比、换手、ATR、主力净流入、BIAS、BOLL、筹码
  - 做T(分时+5/15分)：VWAP、量比、BOLL、MACD(6,13,5)、KDJ(5,3,3)、ATR
  - 解套(日线+周线+成本筹码)：成本线、筹码峰、MA20/60、主力净流入、周线MACD

三个 pipeline（signal_selection_pipeline / signal_ttrade_pipeline / signal_unwind_pipeline）
共享本模块节点；exe/apk 通过同一份 usecases/*.xml 接入。
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json
import math

ROOT = os.path.dirname(HERE)


# ───────────────────────── 指标 helper（自包含，避免跨模块依赖） ─────────────────────────
def _sma(s, n):
    if len(s) < n or n <= 0:
        return None
    return sum(s[-n:]) / n


def _atr(highs, lows, closes, n=14):
    if len(closes) < 2:
        return None
    trs = []
    for i in range(1, len(closes)):
        pc = closes[i - 1]
        hh = highs[i] if i < len(highs) else closes[i]
        ll = lows[i] if i < len(lows) else closes[i]
        trs.append(max(hh - ll, abs(hh - pc), abs(ll - pc)))
    if len(trs) < n:
        return sum(trs) / len(trs) if trs else None
    return sum(trs[-n:]) / n


def _bias(close, n=6):
    if len(close) < n:
        return None
    ma = _sma(close, n)
    if not ma or ma == 0:
        return None
    return (close[-1] - ma) / ma * 100.0


def _boll(close, n=20, k=2):
    if len(close) < n:
        return None, None, None
    mid = _sma(close, n)
    if mid is None:
        return None, None, None
    var = sum((x - mid) ** 2 for x in close[-n:]) / n
    sd = math.sqrt(var)
    return mid - k * sd, mid, mid + k * sd


def _macd(close, fast=12, slow=26, sig=9):
    if len(close) < slow + sig:
        return None, None, None
    def ema(seq, p):
        k = 2.0 / (p + 1)
        out = [seq[0]]
        for x in seq[1:]:
            out.append(out[-1] * (1 - k) + x * k)
        return out
    ef = ema(close, fast)
    es = ema(close, slow)
    dif = [ef[i] - es[i] for i in range(len(close))]
    dea = ema(dif, sig)
    hist = [(dif[i] - dea[i]) for i in range(len(close))]
    return dif[-1], dea[-1], hist[-1]


def _kdj(highs, lows, closes, n=9, m1=3, m2=3):
    if len(closes) < n:
        return None, None, None
    ks, ds = [], []
    for i in range(n - 1, len(closes)):
        win_h = max(highs[i - n + 1:i + 1]) if i < len(highs) else max(closes[i - n + 1:i + 1])
        win_l = min(lows[i - n + 1:i + 1]) if i < len(lows) else min(closes[i - n + 1:i + 1])
        rng = win_h - win_l
        rsv = (closes[i] - win_l) / rng * 100.0 if rng > 0 else 50.0
        ks.append(rsv)
    # 简化：对最近窗口滚动 K，再对 K 取 D
    k = ks[-1]
    prev_k = ks[-2] if len(ks) >= 2 else k
    d = (2.0 / 3) * prev_k + (1.0 / 3) * k
    j = 3 * k - 2 * d
    return k, d, j


def _full_code(code):
    """裸码(002281) → 带市场前缀(sz002281)，对齐 kline_store 键。"""
    c = str(code or "").strip()
    if not c:
        return c
    if c[:2] in ("sh", "sz", "bj"):
        return c
    if c.startswith("6"):
        return "sh" + c
    if c.startswith(("0", "3")):
        return "sz" + c
    if c.startswith(("8", "4")):
        return "bj" + c
    return c


def _load_holdings():
    """PC 端持仓股票（data/holdings.json，qty>0）。

    兼容两种顶层结构：① list（本仓实际格式，字段 code/name/qty/avg/secid）；
    ② {"holdings":[...]}（兼容旧格式，字段 stockCode/avgBuyPrice/quantity 等）。
    """
    path = os.path.join(ROOT, "data", "holdings.json")
    if not os.path.exists(path):
        return []
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception:
        return []
    raw = data if isinstance(data, list) else data.get("holdings", [])
    out = []
    for h in raw:
        if not isinstance(h, dict):
            continue
        qty = h.get("qty") or h.get("quantity") or h.get("holdings", 0)
        try:
            qty = float(qty)
        except (TypeError, ValueError):
            qty = 0
        if not qty or qty <= 0:
            continue
        out.append({
            "code": _full_code(h.get("stockCode") or h.get("code") or h.get("secid", "").split(".")[-1]),
            "name": h.get("stockName") or h.get("name", ""),
            "cost": float(h.get("avgBuyPrice") or h.get("avg") or h.get("cost") or 0),
            "price": float(h.get("currentPrice") or h.get("price") or 0),
            "period": h.get("periodType") or h.get("period") or "",
            "sector": h.get("sector") or "",
            # 2026-12-20：逐票操作方式，供做T/解套信号管线分流
            "mode": _mode_of_holding(h),
        })
    return out


def _mode_of_holding(h):
    """持仓 dict → tt/un/swing（与 t_range.mode_of_holding 同口径）。"""
    m = str((h or {}).get("mode") or "").strip().lower()
    if m in ("tt", "un", "swing"):
        return m
    return "un" if (h or {}).get("no_cut") else "tt"


def _snaps_of(code, n=120):
    """从 kline_store 取最近 n 根日线（close/high/low/open/volume）。

    load_store() 结构：dict[code] = {"name", "snaps":[bar...], "src"}，
    bar = {date, open, close, high, low, volume, changePct, turnover}。
    """
    try:
        from smalltools.kline.kline_store import load_store
        store = load_store()
        rec = store.get(code) or store.get(code.lower()) or store.get(code.upper())
        if not rec:
            return []
        arr = rec.get("snaps") if isinstance(rec, dict) else rec
        if not arr:
            return []
        arr = arr[-n:]
        out = []
        for r in arr:
            c = float(r.get("close") or r.get("c") or 0)
            h = float(r.get("high") or r.get("h") or c)
            l = float(r.get("low") or r.get("l") or c)
            o = float(r.get("open") or r.get("o") or c)
            v = float(r.get("volume") or r.get("v") or 0)
            out.append({"close": c, "high": h, "low": l, "open": o, "volume": v})
        return out
    except Exception:
        return []


def _mainflow_of(code):
    """主力净流入（元）：优先 _stock_fundflow 当日缓存，否则 None。"""
    try:
        import smalltools.stock.stock_fundflow as ff
        cache = ff.load_cache()
        return cache.get(code, {}).get("main_net_inflow")
    except Exception:
        return None


def _chip_avg_cost(code):
    """平均持仓成本（元）：优先 _chip_dist，否则 None。"""
    try:
        import smalltools.signals.chip_dist as cd
        snaps = _snaps_of(code, 120)
        if not snaps:
            return None
        res = cd.compute([s["close"] for s in snaps])
        return res.get("avg_cost")
    except Exception:
        return None


# ───────────────────────── 节点：载入 ─────────────────────────
def signal_load(ctx, node, inputs):
    holdings = _load_holdings()
    ctx.stage_outputs["signal_holdings"] = holdings
    return {"count": len(holdings)}


# ───────────────────────── 节点：选股(日线多因子) ─────────────────────────
def signal_sel_compute(ctx, node, inputs):
    holdings = ctx.stage_outputs.get("signal_holdings", [])
    rows = []
    for h in holdings:
        snaps = _snaps_of(h["code"], 60)
        if not snaps:
            rows.append((h, None, "无K线"))
            continue
        close = [s["close"] for s in snaps]
        high = [s["high"] for s in snaps]
        low = [s["low"] for s in snaps]
        vol = [s["volume"] for s in snaps]
        ma20 = _sma(close, 20)
        ma60 = _sma(close, 60)
        atr = _atr(high, low, close, 14)
        bias = _bias(close, 6)
        _, bmid, _ = _boll(close, 20, 2)
        vol5 = _sma(vol, 5) or 0
        vr = (vol[-1] / vol5) if vol5 > 0 else 1.0
        avg_cost = _chip_avg_cost(h["code"])
        main = _mainflow_of(h["code"])
        rows.append((h, {
            "ma20": ma20, "ma60": ma60, "atr": atr, "atrPct": (atr / close[-1] * 100) if atr and close[-1] else None,
            "bias": bias, "bollMid": bmid, "volRatio": vr, "chipAvgCost": avg_cost, "mainInflow": main,
            "price": close[-1],
        }, None))
    ctx.stage_outputs["signal_sel_rows"] = rows
    return {"rows": len(rows)}


def signal_sel_output(ctx, node, inputs):
    rows = ctx.stage_outputs.get("signal_sel_rows", [])
    lines = []
    for h, m, err in rows:
        if m is None:
            lines.append("⚠️ %s(%s)：%s" % (h["name"], h["code"], err or "无数据"))
            continue
        p = m["price"]
        # 低吸/可埋伏判定：价格在 MA20 上方或回踩不破 + BIAS 在 -5~5 + 主力净流入为正 + ATR 有空间
        trend_up = (m["ma20"] is not None and p >= m["ma20"] * 0.98) or (m["ma60"] is not None and p >= m["ma60"])
        low_absorb = (m["bias"] is not None and -5 <= m["bias"] <= 5)
        fund_in = (m["mainInflow"] is not None and m["mainInflow"] > 0)
        atr_ok = (m["atrPct"] is not None and 2 <= m["atrPct"] <= 5)
        flags = []
        if trend_up:
            flags.append("趋势向上")
        if low_absorb:
            flags.append("BIAS健康(-5~5)")
        if fund_in:
            flags.append("主力净流入+")
        if atr_ok:
            flags.append("ATR空间%.1f%%" % m["atrPct"])
        verdict = "✅ 低吸/可埋伏" if (trend_up and (low_absorb or fund_in)) else "➖ 观察"
        lines.append("%s(%s) 现%.2f MA20=%s MA60=%s BIAS=%s 量比%.2f 主力=%s | %s %s"
                     % (h["name"], h["code"], p,
                        "%.2f" % m["ma20"] if m["ma20"] else "-",
                        "%.2f" % m["ma60"] if m["ma60"] else "-",
                        "%.1f" % m["bias"] if m["bias"] is not None else "-",
                        m["volRatio"], _fmt_money(m["mainInflow"]),
                        verdict, " ".join(flags)))
    ctx.stage_outputs["signal_lines"] = lines
    return {"lines": len(lines)}


# ───────────────────────── 节点：做T(分时+5/15分) ─────────────────────────
def signal_tt_compute(ctx, node, inputs):
    holdings = ctx.stage_outputs.get("signal_holdings", [])
    # 2026-12-20：做T信号只跑 mode=tt（默认）；解套/波段走各自管线
    holdings = [h for h in holdings if h.get("mode", "tt") == "tt"]
    rows = []
    for h in holdings:
        snaps = _snaps_of(h["code"], 60)
        if not snaps:
            rows.append((h, None, "无K线"))
            continue
        close = [s["close"] for s in snaps]
        high = [s["high"] for s in snaps]
        low = [s["low"] for s in snaps]
        vol = [s["volume"] for s in snaps]
        # 日内 VWAP 近似：用当日 (H+L+C)/3 当锚（PC 无分时，APK 用实时）
        vwap = (high[-1] + low[-1] + close[-1]) / 3.0
        vr = (vol[-1] / (_sma(vol, 5) or 1))
        _, bmid, bup = _boll(close, 20, 2)
        dif, dea, hist = _macd(close, 6, 13, 5)
        k, d, j = _kdj(high, low, close, 5, 3, 3)
        atr = _atr(high, low, close, 14)
        rows.append((h, {
            "vwap": vwap, "price": close[-1], "volRatio": vr,
            "bollMid": bmid, "bollUp": bup, "macdHist": hist, "kdjJ": j,
            "atr": atr, "atrPct": (atr / close[-1] * 100) if atr and close[-1] else None,
        }, None))
    ctx.stage_outputs["signal_tt_rows"] = rows
    return {"rows": len(rows)}


def signal_tt_output(ctx, node, inputs):
    rows = ctx.stage_outputs.get("signal_tt_rows", [])
    lines = []
    for h, m, err in rows:
        if m is None:
            lines.append("⚠️ %s(%s)：%s" % (h["name"], h["code"], err or "无数据"))
            continue
        p = m["price"]
        above_vwap = p >= m["vwap"]
        # 正T：回踩VWAP/支撑 + 量比>1 + 5分KDJ金叉(J 上行) + MACD 绿柱缩短
        # 反T：冲高BOLL上轨 + 量比>1.5 + J>70 + MACD 红柱缩短
        pos_t = above_vwap and m["volRatio"] > 1.0 and (m["kdjJ"] is not None and m["kdjJ"] < 70)
        neg_t = (m["bollUp"] is not None and p >= m["bollUp"]) and m["volRatio"] > 1.5 and (m["kdjJ"] is not None and m["kdjJ"] > 70)
        verdict = "➡️ 正T(回踩VWAP低吸)" if pos_t else ("↩️ 反T(冲高上轨高抛)" if neg_t else "➖ 震荡")
        lines.append("%s(%s) 现%.2f VWAP≈%.2f 量比%.2f BOLL中%s/上%s MACD柱=%s KDJ_J=%s ATR%s%% | %s"
                     % (h["name"], h["code"], p, m["vwap"], m["volRatio"],
                        "%.2f" % m["bollMid"] if m["bollMid"] is not None else "-",
                        "%.2f" % m["bollUp"] if m["bollUp"] is not None else "-",
                        "%.2f" % m["macdHist"] if m["macdHist"] is not None else "-",
                        "%.1f" % m["kdjJ"] if m["kdjJ"] is not None else "-",
                        "%.1f" % m["atrPct"] if m["atrPct"] is not None else "-",
                        verdict))
    ctx.stage_outputs["signal_lines"] = lines
    return {"lines": len(lines)}


# ───────────────────────── 节点：解套(日线+周线+成本筹码) ─────────────────────────
def signal_un_compute(ctx, node, inputs):
    holdings = ctx.stage_outputs.get("signal_holdings", [])
    # 2026-12-20：解套信号只跑 mode=un
    holdings = [h for h in holdings if h.get("mode", "tt") == "un"]
    rows = []
    for h in holdings:
        if h["cost"] <= 0:
            continue
        snaps = _snaps_of(h["code"], 60)
        if not snaps:
            rows.append((h, None, "无K线"))
            continue
        close = [s["close"] for s in snaps]
        high = [s["high"] for s in snaps]
        low = [s["low"] for s in snaps]
        ma20 = _sma(close, 20)
        ma60 = _sma(close, 60)
        avg_cost = _chip_avg_cost(h["code"])
        main = _mainflow_of(h["code"])
        # 周线 MACD：用每 5 根合成一根周线
        wk = [_sma(close[i:i + 5], 5) for i in range(0, len(close) - 4, 5) if len(close[i:i + 5]) == 5]
        _, _, wk_hist = _macd(wk, 6, 13, 5) if len(wk) >= 28 else (None, None, None)
        rows.append((h, {
            "cost": h["cost"], "price": close[-1], "ma20": ma20, "ma60": ma60,
            "chipAvgCost": avg_cost, "mainInflow": main, "wkMacdHist": wk_hist,
        }, None))
    ctx.stage_outputs["signal_un_rows"] = rows
    return {"rows": len(rows)}


def signal_un_output(ctx, node, inputs):
    rows = ctx.stage_outputs.get("signal_un_rows", [])
    lines = []
    for h, m, err in rows:
        if m is None:
            lines.append("⚠️ %s(%s)：%s" % (h["name"], h["code"], err or "无数据"))
            continue
        loss = (m["cost"] - m["price"]) / m["cost"] * 100.0
        if loss <= 0:
            lines.append("%s(%s) 现%.2f 成本%.2f 未套牢（走做T/持有）" % (h["name"], h["code"], m["price"], m["cost"]))
            continue
        # 解套策略：上升趋势+价低于成本+缩量止跌→做T降成本；下降趋势+反弹到筹码峰/MA60压力+资金流出→减仓
        trend_up = (m["ma20"] is not None and m["price"] >= m["ma20"])
        fund_in = (m["mainInflow"] is not None and m["mainInflow"] > 0)
        wk_up = (m["wkMacdHist"] is not None and m["wkMacdHist"] > 0)
        if trend_up and fund_in:
            verdict = "✅ 做T降成本（趋势向上+资金流入）"
        elif not trend_up and not fund_in:
            verdict = "⚠️ 反弹减仓（趋势弱+资金流出）"
        elif wk_up:
            verdict = "🟡 周线改善·网格做T"
        else:
            verdict = "➖ 震荡·观望"
        lines.append("%s(%s) 成本%.2f 现%.2f 套%.1f%% MA20=%s MA60=%s 周MACD柱=%s 主力=%s | %s"
                     % (h["name"], h["code"], m["cost"], m["price"], loss,
                        "%.2f" % m["ma20"] if m["ma20"] else "-",
                        "%.2f" % m["ma60"] if m["ma60"] else "-",
                        "%.2f" % m["wkMacdHist"] if m["wkMacdHist"] is not None else "-",
                        _fmt_money(m["mainInflow"]), verdict))
    ctx.stage_outputs["signal_lines"] = lines
    return {"lines": len(lines)}


def _fmt_money(v):
    if v is None:
        return "-"
    if abs(v) >= 1e8:
        return "%.2f亿" % (v / 1e8)
    if abs(v) >= 1e4:
        return "%.1f万" % (v / 1e4)
    return "%.0f" % v


def register_signal_modules(up=None):
    """注册到 usecase_pipeline.NODE_IMPLS（被 usecases 加载时调用）。
    up 可传已 import 的 usecase_pipeline 模块；为 None 时自行兜底把 assets/usecases 加入 path 再 import。
    """
    if up is None:
        sp = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
        if sp not in sys.path:
            sys.path.insert(0, sp)
        import usecase_pipeline as up
    for name, fn in [
        ("signal_load", signal_load),
        ("signal_sel_compute", signal_sel_compute),
        ("signal_sel_output", signal_sel_output),
        ("signal_tt_compute", signal_tt_compute),
        ("signal_tt_output", signal_tt_output),
        ("signal_un_compute", signal_un_compute),
        ("signal_un_output", signal_un_output),
    ]:
        up.NODE_IMPLS[name] = fn


# 模块被导入即自注册（路径未就绪时静默跳过；守护启动 register_t_trade_modules 内会再用 up 正式注册）
try:
    register_signal_modules()
except Exception:
    pass
