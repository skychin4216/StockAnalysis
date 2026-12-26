# -*- coding: utf-8 -*-
"""QMT 委托（=策略信号）生成后股价涨跌效果统计（2026-12-18 新增）。

QMT 委托由策略信号产生（选股买入 auto_orders / 止损卖出 STEXIT 等，落
`data/qmt_bridge/orders.json`，归档 `orders_history.jsonl`）。本模块把每笔委托当作
一次「策略信号」，统计信号生成后股价涨跌，判断信号质量：

  · 样本：orders.json + orders_history.jsonl（按 id 去重，买卖委托都算）
  · 基准价：委托价（缺失时用信号日收盘）
  · 前向：信号日之后第 N 个交易日收盘相对基准价的涨跌（D+1/D+3/D+5/D+10）
  · 方向：买入信号 = 涨了是对的；卖出信号（止损/做T退出）= 卖了之后跌了是对的
    （方向收益 = 原始涨跌 × +1(买) / −1(卖)）；同时保留原始股价涨跌均值
  · 中性区间（参考常见「忽略微小波动」口径）：|方向收益| < NEUTRAL_PCT（默认 1.0%）
    记「平/忽略」，不计入涨跌判断：
      有效胜率 = 涨数 / (涨数+跌数)
      盈亏比   = 平均有利幅度 / |平均不利幅度|
      期望     = (涨数×均涨 + 跌数×均跌) / 总样本（平按 0 计）
      分桶：大涨≥+5% / 小涨+1~5% / 平±1% / 小跌-5~-1% / 大跌≤-5%
  · D+1~5 区间：有利最大波动（买入=最高、卖出=最低）/ 不利最大波动
  · 拆分：按方向（买入/卖出）× 周期；按执行主体（选股/止损卖出/做T/可转债T+0/远程命令）

用法：
  python smalltools/qmt/qmt_signal_eval.py          # 打印摘要 + 写 data/stats/qmt_signal_eval.json
  python smalltools/qmt/qmt_signal_eval.py --json   # 只输出 JSON
  python smalltools/qmt/qmt_signal_eval.py --neutral 2.0
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
from statistics import mean, median

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)


def _find_root():
    """定位仓库根（源码：smalltools/qmt/../..；冻结 exe：__file__ 在 _MEI 里不能直接用，
    改从 sys.executable=dist/AutoQuant-GUI.exe 上推，或 STOCKANALYSIS_ROOT / 常见路径兜底）。"""
    cands = [os.environ.get("STOCKANALYSIS_ROOT", ""),
             os.path.abspath(os.path.join(HERE, "..", ".."))]
    try:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        cands += [os.path.abspath(os.path.join(exe_dir, "..", "..")),
                  os.path.abspath(os.path.join(exe_dir, ".."))]
    except Exception:
        pass
    cands += [os.getcwd(), r"E:\Android\StockAnalysis", r"D:\StockAnalysis"]
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "data", "qmt_bridge")) \
                and os.path.isdir(os.path.join(c, "smalltools")):
            return c
    return os.path.abspath(os.path.join(HERE, "..", ".."))


ROOT = _find_root()
if SMALL not in sys.path:
    sys.path.insert(0, SMALL)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

BR = os.path.join(ROOT, "data", "qmt_bridge")
OUT_DIR = os.path.join(ROOT, "data", "stats")
OUT_PATH = os.path.join(OUT_DIR, "qmt_signal_eval.json")
KL_SRC = os.path.join(ROOT, "data", "kline_store.json")

NEUTRAL_PCT = 1.0
# 2026-12-23 用户口径：委托(操作)后必须覆盖 D+0 ~ D+5（保留 D+10 作长窗口参考）
HORIZONS = (0, 1, 2, 3, 4, 5, 10)
SPAN_N = 5
_MIN_CACHE = {}
BIG = 5.0


def _norm_code(raw):
    """'603668.SH' / 'sh603668' / '603668' → (sh|sz|bj) + 6 位。"""
    s = str(raw or "").strip().lower()
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) >= 6:
        d6 = digits[-6:]
        if s.endswith(".sh") or s.startswith("sh"):
            return "sh" + d6
        if s.endswith(".sz") or s.startswith("sz"):
            return "sz" + d6
        if s.endswith(".bj") or s.startswith("bj"):
            return "bj" + d6
        return ("sh" if d6[0] in "659" else "bj" if d6[0] == "8" else "sz") + d6
    return s


def _subject(o):
    tag = str((o or {}).get("tag") or "")
    oid = str((o or {}).get("id") or "")
    if tag.startswith("CB|") or oid.startswith("CB|"):
        return "可转债T+0"
    if tag.startswith("STEXIT") or "STOP" in tag.upper() or "止损" in tag:
        return "止损卖出"
    if "FORCE" in tag or oid.startswith("FORCE|"):
        return "远程命令"
    if "T_" in tag or "做T" in tag or oid.startswith("T|") or tag.startswith("T|"):
        return "做T"
    if oid.startswith("AUTO|") or tag in ("WBO_AUTO", "WBO主循环", "dag", "选股"):
        return "选股"
    return "未标注"


def _cycle(o):
    """从委托 tag/reason 推断选股周期（短线/中线/长线/ETF/基金），供策略效果按周期筛选。"""
    txt = "%s %s %s" % (o.get("tag") or "", o.get("reason") or "", o.get("id") or "")
    for kw, label in (("短线", "短线"), ("中线", "中线"), ("长线", "长线"),
                      ("基金", "基金"), ("ETF", "ETF"), ("etf", "ETF")):
        if kw in txt:
            return label
    return "未标注"


_BARS_CACHE = {}


def _bars(code):
    """按票分片取日线（避免整库加载）。"""
    key = _norm_code(code)
    if key in _BARS_CACHE:
        return _BARS_CACHE[key]
    bars = []
    try:
        from kline.kline_store import load_store_for
        store = load_store_for([key], bars=400, src=KL_SRC)
        item = store.get(key)
        if not item:
            for k, v in (store or {}).items():
                if str(k)[-6:] == key[-6:]:
                    item = v
                    break
        bars = (item or {}).get("snaps") or []
    except Exception:
        bars = []
    _BARS_CACHE[key] = bars
    return bars


def _parse_day(ts):
    s = str(ts or "").strip()
    if len(s) >= 10:
        try:
            dt.date.fromisoformat(s[:10])
            return s[:10]
        except Exception:
            pass
    return ""


def load_orders():
    """合并今日 orders.json + 归档 orders_history.jsonl，按 id 去重。"""
    merged = {}
    src_today = os.path.join(BR, "orders.json")
    src_hist = os.path.join(BR, "orders_history.jsonl")
    for path in (src_hist, src_today):
        if not os.path.isfile(path):
            continue
        try:
            if path.endswith(".jsonl"):
                with open(path, encoding="utf-8") as f:
                    for ln in f:
                        ln = ln.strip()
                        if not ln:
                            continue
                        try:
                            o = json.loads(ln)
                        except ValueError:
                            continue
                        if isinstance(o, dict):
                            merged[str(o.get("id") or "")] = o
            else:
                with open(path, encoding="utf-8") as f:
                    doc = json.load(f)
                rows = (doc.get("orders") if isinstance(doc, dict) else doc) or []
                for o in rows:
                    if isinstance(o, dict):
                        merged[str(o.get("id") or "")] = o
        except Exception:
            continue
    return [o for k, o in merged.items() if k]


def _d0_close(code, day, when, idx, bars):
    """D+0：委托时刻之后到当日收盘的价格（分钟末根优先，日线收盘兜底）。

    盘后委托（≥15:00）无当日可交易时段，返回 (None, None)，D+0 不计入样本。
    """
    if idx < 0 or idx >= len(bars) or str(bars[idx].get("date") or "")[:10] != day:
        return None, None
    hm = str(when or "")[11:16]
    hhmm = None
    if len(hm) >= 5 and hm[:2].isdigit() and hm[3:5].isdigit():
        hhmm = int(hm[:2]) * 100 + int(hm[3:5])
        if hhmm >= 1500:
            return None, None
    compact = day.replace("-", "")
    d6 = _norm_code(code)[-6:]
    if compact not in _MIN_CACHE:
        doc = {}
        for p in (os.path.join(ROOT, "data", "minute_history", compact + ".json"),
                  os.path.join(BR, "minute_export.json")):
            if not os.path.isfile(p):
                continue
            try:
                d = json.load(open(p, encoding="utf-8")) or {}
                for k, arr in (d.get("bars") or {}).items():
                    if compact not in k and compact not in str(arr[:1]):
                        continue
                    doc.setdefault(str(k)[-6:], []).extend(arr or [])
            except Exception:  # noqa: BLE001
                continue
        _MIN_CACHE[compact] = doc
    arr = _MIN_CACHE[compact].get(d6) or []
    ok = [r for r in arr if str(r.get("t") or "")[:8] == compact
          and (hhmm is None or int(str(r.get("t") or "")[8:12]) >= hhmm)
          and float(r.get("c") or 0) > 0]
    if ok:
        return float(ok[-1]["c"]), "minute"
    return float(bars[idx].get("close") or 0) or None, "daily"


def _entry_index(bars, day):
    """信号日（含）之前最后一根的下标；前向从它之后开始算。"""
    idx = -1
    for i, b in enumerate(bars):
        if str(b.get("date") or "")[:10] <= day:
            idx = i
        else:
            break
    return idx


def _agg(vals, neutral):
    vals = [v for v in vals if isinstance(v, (int, float))]
    n = len(vals)
    if not n:
        return None
    up = [x for x in vals if x >= neutral]
    dn = [x for x in vals if x <= -neutral]
    flat = [x for x in vals if -neutral < x < neutral]
    n_eff = len(up) + len(dn)
    avg_up = mean(up) if up else None
    avg_dn = mean(dn) if dn else None
    pl = (avg_up / abs(avg_dn)) if (avg_up is not None and avg_dn and abs(avg_dn) > 1e-9) else None
    expect = (((len(up) * avg_up) if avg_up is not None else 0.0)
              + ((len(dn) * avg_dn) if avg_dn is not None else 0.0)) / n
    return {
        "n": n,
        "up": len(up), "flat": len(flat), "down": len(dn),
        "up_pct": round(len(up) / n * 100, 1),
        "flat_pct": round(len(flat) / n * 100, 1),
        "down_pct": round(len(dn) / n * 100, 1),
        "win_eff_pct": round(len(up) / n_eff * 100, 1) if n_eff else None,
        "avg": round(mean(vals), 2),
        "median": round(median(vals), 2),
        "max": round(max(vals), 2),
        "min": round(min(vals), 2),
        "avg_up": round(avg_up, 2) if avg_up is not None else None,
        "avg_down": round(avg_dn, 2) if avg_dn is not None else None,
        "pl": round(pl, 2) if pl is not None else None,
        "expect": round(expect, 2),
    }


def _buckets(vals, neutral):
    if not vals:
        return None
    n = len(vals)
    raw = {
        "big_up_ge5": sum(1 for x in vals if x >= BIG),
        "small_up": sum(1 for x in vals if neutral <= x < BIG),
        "flat": sum(1 for x in vals if -neutral < x < neutral),
        "small_down": sum(1 for x in vals if -BIG < x <= -neutral),
        "big_down_le_m5": sum(1 for x in vals if x <= -BIG),
    }
    return {k: {"count": v, "pct": round(v / n * 100, 1)} for k, v in raw.items()}


def _per_stock_extra():
    """按票统计做T信号/成功率 + 选股入选次数/后续成功率（2026-12-18 用户追加）。"""
    out = {}
    def _slot(code):
        return out.setdefault(code, {"t_signal_n": 0, "t_win": 0, "pick_n": 0, "pick_win": 0})

    # 做T信号：data/apk_picks/t_recs.jsonl（APK 镜像），与 t_trades.jsonl 的 CLOSED 配对结果
    p = os.path.join(ROOT, "data", "apk_picks", "t_recs.jsonl")
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if not ln:
                        continue
                    try:
                        r = json.loads(ln)
                    except ValueError:
                        continue
                    code = str(r.get("stock_code") or "")[-6:]
                    if not code:
                        continue
                    d = _slot(code)
                    d["t_signal_n"] += 1
                    hit = r.get("target_hit")
                    if hit is True or str(hit).lower() in ("1", "true", "yes"):
                        d["t_win"] += 1
                    elif hit is None:
                        try:
                            if float(r.get("virtual_profit_pct") or 0) > 0:
                                d["t_win"] += 1
                        except (TypeError, ValueError):
                            pass
        except Exception:
            pass
    p2 = os.path.join(ROOT, "data", "apk_picks", "t_trades.jsonl")
    if os.path.isfile(p2):
        try:
            with open(p2, encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if not ln:
                        continue
                    try:
                        r = json.loads(ln)
                    except ValueError:
                        continue
                    if str(r.get("status") or "").upper() != "CLOSED":
                        continue
                    code = str(r.get("stock_code") or r.get("code") or "")[-6:]
                    if not code:
                        continue
                    d = _slot(code)
                    d["t_signal_n"] += 1
                    try:
                        if float(r.get("profit") or r.get("profit_pct") or 0) > 0:
                            d["t_win"] += 1
                    except (TypeError, ValueError):
                        pass
        except Exception:
            pass

    # 选股入选：engine_live/pick_ledger.jsonl；用分片日线算入选后 D+5 收盘（≥+1% 算成功）
    p3 = os.path.join(ROOT, "data", "selection_records", "engine_live", "pick_ledger.jsonl")
    if os.path.isfile(p3):
        try:
            entries = []
            with open(p3, encoding="utf-8") as f:
                for ln in f:
                    if not ln.strip():
                        continue
                    try:
                        entries.append(json.loads(ln))
                    except ValueError:
                        continue
            for e in entries[-20:]:
                day = str(e.get("asof") or "")[:10]
                for pk in (e.get("picks") or []):
                    code = str(pk.get("secid") or pk.get("code") or "")[-6:]
                    if not code or not day:
                        continue
                    d = _slot(code)
                    d["pick_n"] += 1
                    full = _norm_code(code)
                    bars = _bars(full)
                    idx = _entry_index(bars, day)
                    if idx < 0 or len(bars) <= idx + 5:
                        continue
                    base = float(pk.get("close") or 0) or float(bars[idx].get("close") or 0)
                    c5 = float(bars[idx + 5].get("close") or 0)
                    if base > 0 and c5 > 0 and (c5 / base - 1) * 100 >= 1.0:
                        d["pick_win"] += 1
        except Exception:
            pass
    return out


def evaluate(neutral=NEUTRAL_PCT):
    """计算策略信号（QMT 委托）生成后涨跌效果。返回可 JSON 序列化 dict。"""
    orders = load_orders()
    samples = []
    skipped = {"无代码": 0, "无日期": 0, "无基准价": 0, "无行情": 0}
    for o in orders:
        raw_side = str(o.get("side") or "buy").lower()
        is_buy = raw_side in ("buy", "b", "1", "")
        code = _norm_code(o.get("qmt_code") or o.get("code"))
        if len(code) < 8:
            skipped["无代码"] += 1
            continue
        when = o.get("ts") or o.get("archived_at")
        day = _parse_day(when)
        if not day:
            skipped["无日期"] += 1
            continue
        base = float(o.get("price") or 0)
        bars = _bars(code)
        if not bars:
            skipped["无行情"] += 1
            continue
        idx = _entry_index(bars, day)
        if base <= 0 and idx >= 0:
            base = float(bars[idx].get("close") or 0)
        if base <= 0:
            skipped["无基准价"] += 1
            continue
        fut = bars[idx + 1:] if idx >= 0 else bars
        sign = 1.0 if is_buy else -1.0
        rec = {"code": code, "day": day, "base": base, "side": "buy" if is_buy else "sell",
               "name": str(o.get("name") or ""), "subject": _subject(o), "cycle": _cycle(o),
               "raw": {}, "dir": {}, "fav": None, "adv": None}
        for h in HORIZONS:
            if h == 0:
                c0, _src = _d0_close(code, day, when, idx, bars)
                if c0 and c0 > 0:
                    r = (c0 / base - 1) * 100
                    rec["raw"][0] = r
                    rec["dir"][0] = r * sign
                continue
            if len(fut) >= h:
                c = float(fut[h - 1].get("close") or 0)
                if c > 0:
                    r = (c / base - 1) * 100
                    rec["raw"][h] = r
                    rec["dir"][h] = r * sign
        if fut[:SPAN_N]:
            hi = max(float(b.get("high") or 0) for b in fut[:SPAN_N])
            los = [float(b.get("low") or 0) for b in fut[:SPAN_N] if float(b.get("low") or 0) > 0]
            lo = min(los) if los else 0.0
            if hi > 0:
                hi_r = (hi / base - 1) * 100
                lo_r = (lo / base - 1) * 100 if lo > 0 else None
                if is_buy:
                    rec["fav"] = hi_r
                    rec["adv"] = lo_r
                else:
                    rec["fav"] = -lo_r if lo_r is not None else None
                    rec["adv"] = -hi_r
        samples.append(rec)

    horizons = {}
    for h in HORIZONS:
        vs = [r["dir"][h] for r in samples if h in r["dir"]]
        horizons["D+%d" % h] = _agg(vs, neutral)
        if vs:
            horizons["buckets_D+%d" % h] = _buckets(vs, neutral)

    by_side = {}
    for side, cn in (("buy", "买入信号"), ("sell", "卖出信号")):
        rs = [r for r in samples if r["side"] == side]
        d = {"n": len(rs)}
        for h in HORIZONS:
            d["D+%d" % h] = _agg([r["dir"][h] for r in rs if h in r["dir"]], neutral)
        by_side[cn] = d

    by_subject = {}
    for subj in sorted({r["subject"] for r in samples}):
        rs = [r for r in samples if r["subject"] == subj]
        d = {"n": len(rs)}
        for h in HORIZONS:
            d["D+%d" % h] = _agg([r["dir"][h] for r in rs if h in r["dir"]], neutral)
        by_subject[subj] = d

    # 逐票（同一策略对不同股票效果不同）统计：executable 给 UI 一张按代码明细表
    by_code = {}
    for code in sorted({r["code"] for r in samples}):
        rs = [r for r in samples if r["code"] == code]
        d = {"n": len(rs), "name": next((r["name"] for r in rs if r.get("name")), ""),
             "buy": sum(1 for r in rs if r["side"] == "buy"),
             "sell": sum(1 for r in rs if r["side"] == "sell"),
             "subject": sorted({r["subject"] for r in rs})}
        for h in HORIZONS:
            d["D+%d" % h] = _agg([r["dir"][h] for r in rs if h in r["dir"]], neutral)
        fav = [r["fav"] for r in rs if r.get("fav") is not None]
        d["fav_avg"] = round(mean(fav), 2) if fav else None
        by_code[code] = d

    # 合并逐票做T/选股统计
    extra = _per_stock_extra()
    for code, ex in extra.items():
        ex["t_success_rate"] = (round(ex["t_win"] / ex["t_signal_n"] * 100, 1)
                                if ex.get("t_signal_n") else None)
        ex["pick_success_rate"] = (round(ex["pick_win"] / ex["pick_n"] * 100, 1)
                                   if ex.get("pick_n") else None)
        key = next((k for k in by_code if k[-6:] == code), None)
        if key is None:
            key = code
            by_code[key] = {"n": 0, "name": "", "buy": 0, "sell": 0, "subject": [],
                            **{"D+%d" % h: None for h in HORIZONS}, "fav_avg": None}
        by_code[key].update(ex)

    favs = [r["fav"] for r in samples if r.get("fav") is not None]
    advs = [r["adv"] for r in samples if r.get("adv") is not None]
    span = None
    if favs:
        n = len(favs)
        span = {
            "n": n,
            "fav_avg": round(mean(favs), 2),
            "fav_ge3": round(sum(1 for x in favs if x >= 3.0) / n * 100, 1),
            "fav_ge5": round(sum(1 for x in favs if x >= 5.0) / n * 100, 1),
            "adv_avg": round(mean(advs), 2) if advs else None,
            "adv_le_m3": round(sum(1 for x in advs if x <= -3.0) / len(advs) * 100, 1) if advs else None,
            "adv_le_m5": round(sum(1 for x in advs if x <= -5.0) / len(advs) * 100, 1) if advs else None,
            "note": "D+1~5 区间有利/不利最大波动（买入：最高/最低；卖出：最低/最高）",
        }

    raw_avg = {}
    for h in HORIZONS:
        vs = [r["raw"][h] for r in samples if h in r["raw"]]
        raw_avg["D+%d" % h] = round(mean(vs), 2) if vs else None

    days = sorted({r["day"] for r in samples})
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "caliber": ("QMT 委托=策略信号；基准=委托价；D+0=委托时刻后至当日收盘（分钟末根优先、日线收盘兜底）；"
                    "D+1~D+5=后续第1~5交易日收盘；方向收益：买入=涨为正、卖出=跌为正；"
                    "中性区间 ±%.1f%% 忽略（平不计胜负）" % neutral),
        "neutral_pct": neutral,
        "orders_total": len(orders),
        "sample_n": len(samples),
        "side_counts": {"买入信号": sum(1 for r in samples if r["side"] == "buy"),
                        "卖出信号": sum(1 for r in samples if r["side"] == "sell")},
        "skipped": skipped,
        "window": {"first": days[0] if days else None, "last": days[-1] if days else None},
        "horizons": horizons,
        "raw_avg": raw_avg,
        "by_side": by_side,
        "by_subject": by_subject,
        "by_code": by_code,
        "span_d1_d5": span,
        "samples": [{"day": r["day"], "code": r["code"], "name": r["name"],
                     "side": r["side"], "subject": r["subject"], "cycle": r["cycle"]}
                    for r in samples],
    }


def main():
    ap = argparse.ArgumentParser(description="QMT 委托（策略信号）生成后涨跌效果统计")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--neutral", type=float, default=NEUTRAL_PCT)
    ap.add_argument("--out", default=OUT_PATH)
    a = ap.parse_args()
    res = evaluate(neutral=a.neutral)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    sc = res["side_counts"]
    print("样本 %d 笔（委托 %d 笔：买入 %d / 卖出 %d；中性区间 ±%.1f%% 忽略；窗口 %s ~ %s）"
          % (res["sample_n"], res["orders_total"], sc["买入信号"], sc["卖出信号"],
             res["neutral_pct"], res["window"]["first"], res["window"]["last"]))
    for h in HORIZONS:
        x = res["horizons"].get("D+%d" % h)
        if not x:
            print("D+%-2d  n=0" % h)
            continue
        print("D+%-2d n=%-3d 涨/平/跌=%d/%d/%d 有效胜率=%s 均涨=%s 均跌=%s 盈亏比=%s 均值=%+.2f%% 期望=%+.2f%%"
              % (h, x["n"], x["up"], x["flat"], x["down"],
                 ("%.1f%%" % x["win_eff_pct"]) if x["win_eff_pct"] is not None else "-",
                 x["avg_up"], x["avg_down"], x["pl"], x["avg"], x["expect"]))
    _bk_h = next((h for h in (5, 3, 10, 1) if res["horizons"].get("buckets_D+%d" % h)), None)
    b = res["horizons"].get("buckets_D+%d" % _bk_h) if _bk_h else None
    if b:
        print("（分桶取 D+%d）" % _bk_h)
        print("D+%d 分桶：大涨≥5%% %d(%.1f%%) | 小涨 %d(%.1f%%) | 平±%.0f%% %d(%.1f%%) | 小跌 %d(%.1f%%) | 大跌≤-5%% %d(%.1f%%)"
              % (_bk_h, b["big_up_ge5"]["count"], b["big_up_ge5"]["pct"],
                 b["small_up"]["count"], b["small_up"]["pct"], res["neutral_pct"],
                 b["flat"]["count"], b["flat"]["pct"],
                 b["small_down"]["count"], b["small_down"]["pct"],
                 b["big_down_le_m5"]["count"], b["big_down_le_m5"]["pct"]))
    for cn, y in res["by_side"].items():
        x = y.get("D+5")
        print("%s（n=%d）D+5：%s" % (cn, y["n"], x))
    print("原始股价涨跌均值：", res["raw_avg"])
    sp = res.get("span_d1_d5")
    if sp:
        print("D+1~5 区间 n=%d 有利均=%+.2f%% (≥3%%:%.1f%% ≥5%%:%.1f%%) 不利均=%s (≤-3%%:%s)"
              % (sp["n"], sp["fav_avg"], sp["fav_ge3"], sp["fav_ge5"], sp["adv_avg"], sp["adv_le_m3"]))
    print("写出", os.path.relpath(a.out, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
