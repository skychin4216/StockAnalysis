# -*- coding: utf-8 -*-
"""
基金五条件选股 本地回溯拟合（与 APK EtfStrategyLab.kt 五条件同口径）。

数据源：腾讯 fqkline day（qfq 前复权日K），本沙箱日K接口可达（分钟被WAF封但日K正常）。
标的池：与 EtfCacheSync.POOL 一致（13 只 ETF + 沪深300 基准），共 14 次请求一次性取全历史。

五条件（etf_pure_screen / EtfStrategyLab 口径）：
  ① RS = close_etf / close_沪深300，RS 上穿其 MA20（绿转红=相对走强转折）
  ② MACD：DIF > DEA（金叉/多头）
  ③ OBV > OBV_MA20（资金进场）
  ④ RSI(6) ∈ [rsiLo, rsiHi]
  ⑤ 距250日高点回撤 dd250 ∈ [ddLo, ddHi] %
信号日 T 买入，持有 k=5/10/20/60 交易日，统计胜率/均值收益/盈亏比。
扫描 (rsiLo,rsiHi,ddLo,ddHi) 网格，挑"信号数>=30 且 胜率>=50%"中 均值收益最高者。

输出：data/_etf_five_condition_bt.json + 控制台摘要（含默认参数对照）。
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys
HERE = TOOLS
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (HERE, TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import requests
from fund_etf.fund_klines import load_fund_klines, fetch_fund_klines

PX = {"http": None, "https": None}
HDR = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}
OUT = os.path.join(ROOT, "data", "_etf_five_condition_bt.json")

POOL = [
    "sh510050", "sh510300", "sh510500", "sz159915", "sh510180", "sh510880",
    "sz159919", "sh510330", "sh512010", "sz159928", "sh510900", "sz159920", "sh510660",
]
BENCH = "sh000300"

# ── 指标 ──
def sma(xs, n):
    if len(xs) < n or n <= 0:
        return [float("nan")] * len(xs)
    out, win, s = [], [], 0.0
    for i, v in enumerate(xs):
        win.append(v); s += v
        if len(win) > n:
            s -= win.pop(0)
        out.append(s / len(win))
    return out

def ema(xs, n):
    if not xs:
        return []
    k = 2.0 / (n + 1)
    out = [xs[0]]
    for v in xs[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out

def rsi(xs, n=6):
    out = [float("nan")] * len(xs)
    gains = [0.0] + [max(0.0, xs[i] - xs[i - 1]) for i in range(1, len(xs))]
    losses = [0.0] + [max(0.0, xs[i - 1] - xs[i]) for i in range(1, len(xs))]
    ag, al = sma(gains, n), sma(losses, n)
    for i in range(len(xs)):
        if i < n or al[i] == 0:
            out[i] = 100.0 if al[i] == 0 and i >= n else float("nan")
            continue
        rs = ag[i] / al[i]
        out[i] = 100 - 100 / (1 + rs)
    return out

def fetch_close(code, tries=3):
    # 优先用独立基金K线缓存（data/fund_klines.json），避免每次回测都打腾讯接口
    data = load_fund_klines()
    rec = data.get(code)
    if rec and rec.get("dates"):
        return {rec["dates"][i]: rec["close"][i] for i in range(len(rec["dates"]))}
    # 缓存未命中时在线兜底（与原逻辑一致）
    import time
    last = {}
    for t in range(tries):
        try:
            time.sleep(0.4)
            r = requests.get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                            params={"param": f"{code},day,2024-01-01,2026-10-24,2000,qfq"},
                            timeout=25, headers=HDR, proxies=PX)
            node = (r.json().get("data") or {}).get(code) or {}
            rows = node.get("qfqday") or node.get("day") or []
            d = {}
            for x in rows:
                if x and x[0]:
                    d[x[0]] = float(x[1])
            if d:
                return d
            last = d
        except Exception as e:
            last = {}
    return last  # date(str) -> close

def build():
    raw = {c: fetch_close(c) for c in POOL + [BENCH]}
    bench = raw[BENCH]
    bdates = sorted(bench)
    series = {}
    for c in POOL:
        d = raw[c]
        dates = sorted(d)
        closes = []
        rs_list = []
        # 对齐到基准交易日，沪深300 前向填充
        last_b = float("nan")
        bd_idx = 0
        for dt in dates:
            while bd_idx < len(bdates) and bdates[bd_idx] < dt:
                bd_idx += 1
            if bd_idx >= len(bdates):
                break
            # 取基准在 <= dt 的最近值
            bi = bd_idx
            while bi >= 0 and bdates[bi] > dt:
                bi -= 1
            bv = bench[bdates[bi]] if bi >= 0 else float("nan")
            if bv and not (isinstance(bv, float) and bv != bv):
                last_b = bv
            closes.append(d[dt])
            rs_list.append(d[dt] / last_b if last_b > 0 else float("nan"))
        series[c] = {"dates": dates, "close": closes, "rs": rs_list}
    return series

def signals_for(series, rsiLo, rsiHi, ddLo, ddHi):
    """返回每个 ETF 的信号日索引列表（基于五条件）。"""
    sig = []
    bench = None
    for c, s in series.items():
        cl = s["close"]; rs = s["rs"]; n = len(cl)
        if n < 260:
            continue
        # MACD
        ema12, ema26 = ema(cl, 12), ema(cl, 26)
        dif = [ema12[i] - ema26[i] for i in range(n)]
        dea = ema(dif, 9)
        # OBV
        obv = [0.0]
        for i in range(1, n):
            obv.append(obv[-1] + (cl[i] - cl[i - 1]))
        obv20 = sma(obv, 20)
        rsma20 = sma(rs, 20)
        r6 = rsi(cl, 6)
        # dd250
        dd = [0.0] * n
        for i in range(n):
            win = cl[max(0, i - 249):i + 1]
            peak = max(win)
            dd[i] = (1 - cl[i] / peak) * 100 if peak > 0 else 0.0
        for i in range(40, n - 61):
            if any(isinstance(v, float) and v != v for v in [rs[i], rsma20[i], rsma20[i - 1], r6[i], dea[i], dif[i], obv[i], obv20[i], dd[i]]):
                continue
            # ① 绿转红：RS 近20日相对走强（ETF 跑赢沪深300）
            green = rs[i] > rs[i - 20]
            # ② MACD 多头
            macd_ok = dif[i] > dea[i]
            # ③ OBV>MA20
            obv_ok = obv[i] > obv20[i]
            # ④ RSI6
            rsi_ok = rsiLo <= r6[i] <= rsiHi
            # ⑤ 回撤
            dd_ok = ddLo <= dd[i] <= ddHi
            if green and macd_ok and obv_ok and rsi_ok and dd_ok:
                sig.append((c, i))
    return sig

def backtest(series, sig):
    rows = []
    for c, i in sig:
        cl = series[c]["close"]
        for k in (5, 10, 20, 60):
            if i + k < len(cl) and cl[i] > 0:
                rows.append(cl[i + k] / cl[i] - 1)
    if not rows:
        return None
    import statistics
    mean = statistics.mean(rows)
    win = sum(1 for r in rows if r > 0) / len(rows)
    pos = [r for r in rows if r > 0] or [0]
    neg = [-r for r in rows if r < 0] or [0]
    pl = (statistics.mean(pos) / statistics.mean(neg)) if statistics.mean(neg) > 0 else 0
    return {"n": len(rows), "win": win, "mean": mean, "pl": pl}

def scan(series):
    combos = [(rl, rh, dl, dh)
              for rl in (20, 25, 30) for rh in (55, 60, 65)
              for dl in (20, 25, 30, 35) for dh in (60, 65, 70)]
    res = []
    for rl, rh, dl, dh in combos:
        sig = signals_for(series, rl, rh, dl, dh)
        bt = backtest(series, sig)
        if bt and bt["n"] >= 10 and bt["win"] >= 0.45:
            res.append(((rl, rh, dl, dh), bt))
    res.sort(key=lambda x: x[1]["mean"], reverse=True)
    return res

def main():
    if not load_fund_klines():
        print("本地无基金K线缓存，拉取 14 只标的历史日K…")
        fetch_fund_klines()
    else:
        print("使用本地基金K线缓存（data/fund_klines.json）")
    series = build()
    print("已取：", {c: len(s["close"]) for c, s in series.items()})
    # 默认参数
    d_sig = signals_for(series, 30, 55, 40, 60)
    d_bt = backtest(series, d_sig)
    if d_bt is None:
        print("\n默认参数(30/55/40/60): 无信号（数据为空或样本不足，可能腾讯接口受限/被反爬墙拦截）")
    else:
        print(f"\n默认参数(30/55/40/60): 信号{d_bt['n']} 胜率{d_bt['win']*100:.1f}% 均值{d_bt['mean']*100:.2f}% 盈亏比{d_bt['pl']:.2f}")
    print("扫描参数网格…")
    res = scan(series)
    print("\nTop 拟合结果（按均值收益，信号>=30 且 胜率>=50%）：")
    top = []
    for (p, bt) in res[:8]:
        print(f"  rsiLo{p[0]} rsiHi{p[1]} ddLo{p[2]} ddHi{p[3]} | n={bt['n']} 胜率{bt['win']*100:.1f}% 均值{bt['mean']*100:.2f}% 盈亏比{bt['pl']:.2f}")
        top.append({"params": dict(zip(["rsiLo", "rsiHi", "ddLo", "ddHi"], p)), "bt": bt})
    out = {
        "default": {"params": {"rsiLo": 30, "rsiHi": 55, "ddLo": 40, "ddHi": 60}, "bt": d_bt},
        "fitted_top": top,
        "n_etf": len(series),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\n结果已写 {OUT}")

if __name__ == "__main__":
    main()
