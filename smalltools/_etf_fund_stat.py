# -*- coding: utf-8 -*-
"""ETF 低吸 / 基金选股 准确率统计（2026-10-27）

背景（用户两条反馈）：
1. 「ETF 页每天可以低吸的太多了」→ 收紧观察档 + 加质量分 + 只输出 3 强/5 观察；
2. 「基金选股选到的太多，只留最好 3 只；已持 3 只不轻易换仓；动态买卖但别太频繁」
   → topN 5→3 + 持仓滞回换仓（新票分数要高出最弱 30% 才换、至少持 5 交易日）。

本脚本给这两处改动**量化依据**，两段独立统计：

A. ETF 低吸信号（dip_buy v0.3）准确率
   - 分档：强信号(score≥55) / 弱信号(<55) / 观察档(watch)
   - 分桶：score <40 / 40~55 / 55~70 / ≥70
   - 指标：fwd5/10/20 均值、胜率、盈亏比；以及「+2%/-6%/30 日」规则交易胜率
   - 大盘门控（沪深300 close>MA20>MA60）单独列一组对照

B. 基金选股策略对比（同一 ETF 池、同一五条件打分）
   - A: Top5 每 5 日全换（旧口径）
   - B: Top3 每 5 日全换（只改数量）
   - C: Top3 + 滞回换仓（新口径，新票 > 最弱×1.3 才换）
   指标：累计/年化/最大回撤/换手次数

输出：data/_etf_fund_stat.json + 控制台表格；--doc 追加到
docs/大盘环境与节日统计手册.md（该文件是统计结论的硬编码写入目标）。

用法：
    python smalltools/_etf_fund_stat.py                 # 跑两段
    python smalltools/_etf_fund_stat.py --only dip      # 只跑 A
    python smalltools/_etf_fund_stat.py --doc           # 跑完追加到统计手册
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

OUT = os.path.join(ROOT, "data", "_etf_fund_stat.json")
DOC = os.path.join(ROOT, "docs", "大盘环境与节日统计手册.md")

# 与生产同口径（etf_dip_pipeline.xml / _etf_buy.scan_live）
DIP_DD_LO, DIP_DD_HI, DIP_RSI = -25.0, -12.0, 30.0
WATCH_DD, WATCH_RSI = -15.0, 40.0
MIN_SCORE = 55.0
# 2026-10-27：生产出场已由 +2%/-6% 改为 +6%/-3%（见 exit_sweep 扫描结果）
TP, SL, HOLD = 0.06, -0.03, 30
BENCH = "sh000300"
ETFs = re.compile(r"^(sh5\d{5}|sz1[56]\d{4}|sh58\d{4})$")


def load():
    """kline_store（含 2 只 ETF）+ `_etf_buy` 的 ETF 生产池缓存（14 只，2015 起）。

    ETF 日线在 kline_store 里覆盖极少（只有 510050/512880），而低吸/基金策略
    跑的是 `_etf_buy.ETF_POOL`（上证50/300/500/创业板/红利/医药/消费/H股…），
    所以统计口径必须并入 `smalltools/_etf_cache.json`（`_etf_buy.py --fetch-only` 生成）。
    """
    from _kline_store import load_store
    from _etf_buy import sma, rsi, load_cache  # 复用生产指标口径
    store = load_store()
    try:
        for k, v in (load_cache() or {}).items():
            if k not in store and (v or {}).get("snaps"):
                store[k] = v
    except Exception as e:  # noqa: BLE001
        print("[warn] ETF 缓存不可用: %s" % e)
    return store, sma, rsi


def fetch_extra(store, beg="2018-01-01"):
    """把 `data/_etf_holdings.json` 里的 ETF（27 只行业/主题）日线并入统计池。

    ETF 低吸的真实生产池比 `_etf_buy.ETF_POOL`(14) 大得多，样本太小会让分档统计
    失去意义；这里按需联网拉一次并缓存到 `data/_etf_stat_pool.json`（--extra 才拉）。
    """
    p = os.path.join(ROOT, "data", "_etf_stat_pool.json")
    cache = {}
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                cache = json.load(f) or {}
        except (OSError, ValueError):
            cache = {}
    hold = os.path.join(ROOT, "data", "_etf_holdings.json")
    if not os.path.exists(hold):
        return store
    try:
        with open(hold, encoding="utf-8") as f:
            funds = (json.load(f) or {}).get("funds") or []
    except (OSError, ValueError):
        return store
    from _etf_buy import fetch_full_history
    added = 0
    for f0 in funds:
        bare = str(f0.get("code") or "").strip()
        if len(bare) != 6 or not bare.isdigit():
            continue
        full = ("sh" if bare[0] in "56" else "sz") + bare
        if full in store and len((store[full] or {}).get("snaps") or []) >= 900:
            continue
        ent = cache.get(full)
        if not ent or len((ent or {}).get("snaps") or []) < 300:
            try:
                name, snaps = fetch_full_history(full, beg=beg)
            except Exception as e:  # noqa: BLE001
                print("  [skip] %s 拉取失败: %s" % (full, e))
                continue
            if not snaps:
                continue
            ent = {"name": name or bare, "snaps": snaps}
            cache[full] = ent
            added += 1
        store[full] = ent
    if added:
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False)
            print("  已缓存 %d 只额外 ETF → %s" % (added, p))
        except OSError:
            pass
    else:
        print("  额外 ETF 池已命中缓存 %d 只" % len(cache))
    return store


def dip_score(r):
    """与 usecase_pipeline._etf_dip_score / APK dipScore 同口径。"""
    s = 0.0
    dd = r.get("dd60") or 0.0
    s += 30 if dd <= -20 else 24 if dd <= -16 else 18 if dd <= -12 else 8 if dd <= -8 else 0
    r6 = r.get("rsi6")
    r6 = 50.0 if r6 is None else r6
    s += 25 if r6 < 20 else 20 if r6 < 25 else 14 if r6 < 30 else 6 if r6 < 40 else 0
    if r.get("not_new5"):
        s += 15
    if r.get("up_close"):
        s += 10
    if r.get("rsi_turn"):
        s += 10
    return min(100.0, s)


def _maxwin(vals, i, win):
    lo = max(0, i - win + 1)
    return max(vals[lo:i + 1])


def _trade(closes, opens, highs, lows, i):
    """i 日收盘出信号 → i+1 开盘买；+2% 止盈 / -6% 止损 / 30 日到期按收盘。"""
    if i + 1 >= len(closes):
        return None
    entry = opens[i + 1] or closes[i + 1]
    if entry <= 0:
        return None
    for j in range(i + 1, min(len(closes), i + 1 + HOLD)):
        if highs[j] >= entry * (1 + TP):
            return TP * 100
        if lows[j] <= entry * (1 + SL):
            return SL * 100
    j = min(len(closes) - 1, i + HOLD)
    return (closes[j] / entry - 1.0) * 100


def _fwd(closes, i, n):
    j = i + n
    if j >= len(closes) or closes[i] <= 0:
        return None
    return (closes[j] / closes[i] - 1.0) * 100


class Bucket:
    def __init__(self, name):
        self.name = name
        self.f5, self.f10, self.f20, self.tr = [], [], [], []

    def add(self, f5, f10, f20, tr):
        for lst, v in ((self.f5, f5), (self.f10, f10), (self.f20, f20), (self.tr, tr)):
            if v is not None:
                lst.append(v)

    def stat(self):
        def s(lst):
            if not lst:
                return {"n": 0}
            n = len(lst)
            win = sum(1 for x in lst if x > 0)
            avg = sum(lst) / n
            pos = [x for x in lst if x > 0]
            neg = [x for x in lst if x <= 0]
            pf = (sum(pos) / abs(sum(neg))) if neg and sum(neg) != 0 else None
            return {"n": n, "mean": round(avg, 2), "win": round(win * 100.0 / n, 1),
                    "pf": None if pf is None else round(pf, 2)}
        return {"bucket": self.name, "fwd5": s(self.f5), "fwd10": s(self.f10),
                "fwd20": s(self.f20), "trade": s(self.tr)}


def run_dip(store, sma, rsi):
    from _etf_buy import sma as _s
    bench = (store.get(BENCH) or {}).get("snaps") or []
    if not bench:  # 兜底用上证做门控
        bench = (store.get("sh000001") or {}).get("snaps") or []
    bc = [s["close"] for s in bench]
    bm20, bm60 = _s(bc, 20), _s(bc, 60)
    gate_on = {}
    for i, s in enumerate(bench):
        v = bm20[i], bm60[i]
        gate_on[s["date"]] = bool(i >= 60 and bc[i] > v[0] > v[1])

    groups = {k: Bucket(k) for k in
              ("强信号 score≥55", "弱信号 score<55", "观察档 watch", "全信号(门控开)",
               "桶 <40", "桶 40~55", "桶 55~70", "桶 ≥70")}
    paths = []   # 强信号的价格路径（用于出场参数扫描）
    n_etf = 0
    for code, ent in store.items():
        if not ETFs.match(code) or code.startswith(("sh000", "sz399")):
            continue
        snaps = ent.get("snaps") or []
        if len(snaps) < 900:
            continue
        n_etf += 1
        closes = [s["close"] for s in snaps]
        opens = [s.get("open") or s["close"] for s in snaps]
        highs = [float(s.get("high") or s["close"]) for s in snaps]
        lows = [float(s.get("low") or s["close"]) for s in snaps]
        dates = [s["date"] for s in snaps]
        r6 = rsi(closes, 6)
        m250 = _s(closes, 250)
        for i in range(251, len(closes) - 1):
            c = closes[i]
            if not c or not m250[i]:
                continue
            dd60 = (c / _maxwin(closes, i, 60) - 1.0) * 100.0
            r6v = r6[i]
            if r6v != r6v:  # NaN
                continue
            r6p = r6[i - 1] if i >= 1 else r6v
            row = {
                "dd60": dd60, "rsi6": r6v,
                "above250": c > m250[i],
                "up_close": c > opens[i],
                "rsi_turn": r6v > r6p,
                "not_new5": c > min(closes[max(0, i - 5):i]),
            }
            dip_ok = (DIP_DD_LO <= dd60 <= DIP_DD_HI and r6v < DIP_RSI and row["above250"]
                      and (row["up_close"] or row["rsi_turn"]) and row["not_new5"])
            watch_ok = (not dip_ok) and dd60 <= WATCH_DD and r6v < WATCH_RSI and row["above250"]
            if not (dip_ok or watch_ok):
                continue
            if not gate_on.get(dates[i], False):
                continue
            sc = dip_score(row)
            f5, f10, f20 = _fwd(closes, i, 5), _fwd(closes, i, 10), _fwd(closes, i, 20)
            tr = _trade(closes, opens, highs, lows, i)
            if dip_ok:
                groups["强信号 score≥55" if sc >= MIN_SCORE else "弱信号 score<55"].add(f5, f10, f20, tr)
                b = "<40" if sc < 40 else "40~55" if sc < 55 else "55~70" if sc < 70 else "≥70"
                groups["桶 " + b].add(f5, f10, f20, tr)
                if sc >= MIN_SCORE and i + 1 < len(closes):
                    paths.append({
                        "entry": opens[i + 1] or closes[i + 1],
                        "highs": highs[i + 1:i + 1 + HOLD],
                        "lows": lows[i + 1:i + 1 + HOLD],
                        "closes": closes[i + 1:i + 1 + HOLD],
                    })
            else:
                groups["观察档 watch"].add(f5, f10, f20, tr)
            groups["全信号(门控开)"].add(f5, f10, f20, tr)
    return {"n_etf": n_etf, "gate": "沪深300 close>MA20>MA60",
            "buckets": [g.stat() for g in groups.values()],
            "n_strong": len(paths), "sweep": exit_sweep(paths)}


def exit_sweep(paths):
    """强信号出场参数扫描：tp∈{2,3,4,6}% × sl∈{-2,-3,-4,-6}%，30 日到期按收盘。

    为什么必须扫：现行 tp=+2%/sl=-6% 的赔率是 1:3 —— 即使胜率 68% 期望仍为负。
    """
    out = []
    for tp in (2, 3, 4, 6):
        for sl in (-2, -3, -4, -6):
            rets = []
            for p in paths:
                e = p["entry"]
                if not e or e <= 0 or not p["closes"]:
                    continue
                r = None
                for j in range(len(p["closes"])):
                    if p["highs"][j] >= e * (1 + tp / 100.0):
                        r = float(tp)
                        break
                    if p["lows"][j] <= e * (1 + sl / 100.0):
                        r = float(sl)
                        break
                if r is None:
                    r = (p["closes"][-1] / e - 1.0) * 100
                rets.append(r)
            if not rets:
                continue
            out.append({"tp": tp, "sl": sl, "n": len(rets),
                        "win": round(sum(1 for x in rets if x > 0) * 100.0 / len(rets), 1),
                        "mean": round(sum(rets) / len(rets), 2)})
    out.sort(key=lambda x: -x["mean"])
    return out


def _score_five(closes, opens, vols, r6, m250, i, bc, idx):
    """五条件近似分（RS/MACD/OBV/RSI/回撤），只用于排序，不追求与 production 逐位一致。"""
    c = closes[i]
    s = 0
    if i >= 20 and bc:
        k = min(i, len(bc) - 1)
        if k >= 20:
            rs_now = c / bc[k] if bc[k] else 0
            rs_prev = closes[i - 20] / bc[k - 20] if bc[k - 20] else 0
            if rs_now > rs_prev:
                s += 1
    if i >= 35:
        e12, e26 = _ema_at(closes, 12, i), _ema_at(closes, 26, i)
        if e12 > e26:
            s += 1
    if i >= 20:
        obv = _obv_at(closes, vols, i)
        if obv and obv[-1] > sum(obv[-20:]) / 20.0:
            s += 1
    if 30 <= r6[i] <= 55:
        s += 1
    dd = (c / _maxwin(closes, i, 250) - 1.0) if i >= 250 else 0.0
    if -0.65 <= dd <= -0.35:
        s += 1
    bonus = max(0.0, (55 - r6[i])) * 0.4 + s * 20
    return round(bonus, 2)


def _ema_at(xs, n, i):
    k = 2.0 / (n + 1)
    v = xs[max(0, i - 200)]
    for j in range(max(0, i - 200) + 1, i + 1):
        v = xs[j] * k + v * (1 - k)
    return v


def _obv_at(closes, vols, i, win=25):
    out = []
    for j in range(max(1, i - win + 1), i + 1):
        d = closes[j] - closes[j - 1]
        out.append(vols[j] if d > 0 else (-vols[j] if d < 0 else 0.0))
    if not out:
        return None
    acc, series = 0.0, []
    for v in out:
        acc += v
        series.append(acc)
    return series


def run_fund(store, rebal=5):
    """三种基金选股策略在同一 ETF 池上跑同一五条件打分。"""
    from _etf_buy import sma as _s
    bench = (store.get(BENCH) or {}).get("snaps") or []
    if not bench:
        return {"error": "无 %s 指数数据" % BENCH}
    dates = [s["date"] for s in bench]
    bc = [s["close"] for s in bench]
    px, axis = {}, []
    for code, ent in store.items():
        if not ETFs.match(code) or code.startswith(("sh000", "sz399")):
            continue
        snaps = ent.get("snaps") or []
        if len(snaps) < 900:
            continue
        m = {s["date"]: s for s in snaps}
        if all(d in m for d in dates[-40:]):   # 覆盖近端即可
            px[code] = m
            axis = snaps
    if not px:
        return {"error": "无可用 ETF 序列"}

    scores = {}   # date -> [(score, code)]
    for code, m in px.items():
        ds = sorted(m)
        closes = [m[d]["close"] for d in ds]
        opens = [m[d].get("open") or m[d]["close"] for d in ds]
        vols = [float(m[d].get("volume") or 0) for d in ds]
        r6 = _rsi_local(closes, 6)
        for i in range(260, len(ds) - 1):
            d = ds[i]
            if d not in dates:
                continue
            sc = _score_five(closes, opens, vols, r6, None, i, bc, 0)
            scores.setdefault(d, []).append((sc, code))

    def sim(topk, hysteresis):
        nav, holds, swaps = 1.0, {}, []   # code -> entry price
        navs, trades = [], 0
        for i, d in enumerate(dates):
            if i > 0:
                day = 0.0
                for cd, ent in holds.items():
                    m = px.get(cd)
                    p0 = m.get(dates[i - 1], {}).get("close") if m else None
                    p1 = m.get(d, {}).get("close") if m else None
                    if p0 and p1:
                        day += p1 / p0 - 1.0
                if holds:
                    nav *= (1.0 + day / len(holds))
            navs.append(nav)
            if i % rebal != 0:
                continue
            ranked = sorted(scores.get(d) or [], reverse=True)
            if not ranked:
                continue
            if not hysteresis:
                new = [c for _, c in ranked[:topk]]
                if set(new) != set(holds.keys()):
                    trades += 1
                holds = {c: None for c in new}
            else:
                new = [c for _, c in ranked[:topk]]
                for c in new:
                    if c in holds or len(holds) < topk:
                        holds.setdefault(c, None)
                # 满仓时仅当新票 > 持仓最弱 ×1.3 才换
                sc_map = {c: sc for sc, c in ranked}
                while len(holds) > topk:
                    weak = min(holds, key=lambda x: sc_map.get(x, 0))
                    holds.pop(weak, None)
                if len(holds) == topk and new:
                    weak = min(holds, key=lambda x: sc_map.get(x, 0))
                    best = new[0]
                    if sc_map.get(best, 0) > sc_map.get(weak, 0) * 1.3:
                        holds.pop(weak, None)
                        holds[best] = None
                        trades += 1
        n = len(navs)
        if n < 2:
            return {"topk": topk, "hysteresis": hysteresis, "error": "样本不足"}
        years = max(n / 244.0, 0.1)
        peak, mdd = 1.0, 0.0
        for v in navs:
            peak = max(peak, v)
            mdd = min(mdd, v / peak - 1.0)
        return {"topk": topk, "hysteresis": hysteresis,
                "total": round((navs[-1] - 1) * 100, 2),
                "annual": round(((navs[-1]) ** (1 / years) - 1) * 100, 2),
                "mdd": round(mdd * 100, 2), "swaps": trades, "days": n}

    return {"rebal": rebal, "n_etf": len(px),
            "policies": [sim(5, False), sim(3, False), sim(3, True)]}


def _rsi_local(xs, n=6):
    out = [float("nan")] * len(xs)
    if len(xs) <= n:
        return out
    gains = [0.0] + [max(0.0, xs[i] - xs[i - 1]) for i in range(1, len(xs))]
    losses = [0.0] + [max(0.0, xs[i - 1] - xs[i]) for i in range(1, len(xs))]
    ag = sum(gains[1:n + 1]) / n
    al = sum(losses[1:n + 1]) / n
    for i in range(n, len(xs)):
        if i > n:
            ag = (ag * (n - 1) + gains[i]) / n
            al = (al * (n - 1) + losses[i]) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)
    return out


def print_dip(rep):
    print("\n=== A. ETF 低吸信号准确率（%d 只 ETF，门控：%s）===" % (rep["n_etf"], rep["gate"]))
    hdr = "%-16s %6s %7s %6s %7s %6s %7s %6s %7s %6s" % (
        "分档", "n", "5日均", "5日胜", "10日均", "10日胜", "20日均", "20日胜", "规则胜", "规则均")
    print(hdr)
    print("-" * len(hdr))
    for b in rep["buckets"]:
        f5, f10, f20, tr = b["fwd5"], b["fwd10"], b["fwd20"], b["trade"]
        if not f5.get("n"):
            continue
        print("%-16s %6d %7s %6s %7s %6s %7s %6s %7s %6s" % (
            b["bucket"], f5["n"], f5["mean"], f5["win"], f10["mean"], f10["win"],
            f20["mean"], f20["win"], tr.get("win"), tr.get("mean")))
    sw = rep.get("sweep") or []
    if sw:
        print("\n-- 强信号(%d 笔)出场参数扫描：现行 tp2/sl-6 vs 最优 --" % rep.get("n_strong", 0))
        print("%-14s %5s %7s %8s" % ("tp/sl", "n", "胜率%", "均值%"))
        for x in sw[:6]:
            print("+%d%% / %d%%%s %5d %7s %8s" % (
                x["tp"], x["sl"], " (现行)" if (x["tp"] == 2 and x["sl"] == -6) else "      ",
                x["n"], x["win"], x["mean"]))


def print_fund(rep):
    if rep.get("error"):
        print("\n=== B. 基金策略对比 ===\n  %s" % rep["error"])
        return
    print("\n=== B. 基金选股策略对比（%d 只 ETF，每 %d 交易日调仓）==="
          % (rep["n_etf"], rep["rebal"]))
    names = {(5, False): "A Top5 全换(旧)", (3, False): "B Top3 全换",
             (3, True): "C Top3+滞回(新)"}
    hdr = "%-20s %9s %9s %9s %7s" % ("策略", "累计%", "年化%", "最大回撤%", "换仓次数")
    print(hdr)
    print("-" * len(hdr))
    for p in rep["policies"]:
        if p.get("error"):
            continue
        print("%-20s %9s %9s %9s %7d" % (
            names.get((p["topk"], p["hysteresis"]), "?"),
            p["total"], p["annual"], p["mdd"], p["swaps"]))


def write_doc(dip, fund):
    lines = ["", "## ETF 低吸 / 基金选股 准确率统计（%s）"
             % datetime.now().strftime("%Y-%m-%d %H:%M"), ""]
    if dip and not dip.get("error"):
        lines.append("### A. ETF 低吸信号分档（门控：%s，%d 只 ETF）"
                     % (dip["gate"], dip["n_etf"]))
        lines.append("")
        lines.append("| 分档 | n | 5日均% | 5日胜% | 10日均% | 10日胜% | 20日均% | 规则胜% |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for b in dip["buckets"]:
            f5, f10, f20, tr = b["fwd5"], b["fwd10"], b["fwd20"], b["trade"]
            if not f5.get("n"):
                continue
            lines.append("| %s | %d | %s | %s | %s | %s | %s | %s |" % (
                b["bucket"], f5["n"], f5["mean"], f5["win"], f10["mean"], f10["win"],
                f20["mean"], tr.get("win")))
        lines.append("")
    if fund and not fund.get("error"):
        lines.append("### B. 基金选股策略（Top5 全换 vs Top3 全换 vs Top3+滞回）")
        lines.append("")
        lines.append("| 策略 | 累计% | 年化% | 最大回撤% | 换仓次数 |")
        lines.append("|---|---|---|---|---|")
        names = {(5, False): "A Top5 全换(旧)", (3, False): "B Top3 全换",
                 (3, True): "C Top3+滞回(新)"}
        for p in fund["policies"]:
            if p.get("error"):
                continue
            lines.append("| %s | %s | %s | %s | %d |" % (
                names.get((p["topk"], p["hysteresis"]), "?"),
                p["total"], p["annual"], p["mdd"], p["swaps"]))
        lines.append("")
    lines.append("> 落地：`etf_dip_pipeline.xml` topApproach=3/topWatch=5/minScore=55、"
                 "watchDdMax=-15/watchRsiMax=40；`etf_pure_screen_pipeline.xml` topN=3；"
                 "`SimulatedPickEngine` 基金滞回换仓(≥5 交易日、新票>最弱×1.3、持有 20 日到期)。")
    lines.append("")
    try:
        with open(DOC, "a", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print("\n已追加统计结论 → %s" % DOC)
    except OSError as e:
        print("\n写文档失败: %s" % e)


def main():
    ap = argparse.ArgumentParser(description="ETF 低吸 / 基金选股 准确率统计")
    ap.add_argument("--only", default="", choices=["", "dip", "fund"])
    ap.add_argument("--rebal", type=int, default=5)
    ap.add_argument("--doc", action="store_true", help="追加到 docs/大盘环境与节日统计手册.md")
    ap.add_argument("--extra", action="store_true",
                    help="并入 data/_etf_holdings.json 的 ETF（27 只，首次需联网，之后走缓存）")
    a = ap.parse_args()
    store, sma, rsi = load()
    print("kline_store %d 只" % len(store))
    if a.extra:
        store = fetch_extra(store)
    dip = fund = None
    if a.only in ("", "dip"):
        dip = run_dip(store, sma, rsi)
        print_dip(dip)
    if a.only in ("", "fund"):
        fund = run_fund(store, rebal=a.rebal)
        print_fund(fund)
    payload = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "dip": dip, "fund": fund}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print("\n结果已落盘 %s" % OUT)
    if a.doc:
        write_doc(dip, fund)


if __name__ == "__main__":
    main()
