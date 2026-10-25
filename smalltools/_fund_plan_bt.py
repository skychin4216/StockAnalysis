# -*- coding: utf-8 -*-
"""
基金买卖实操方案（量化纪律版）回测拟合
====================================
数据：kline_store 长历史指数（离线、可复现），作为基金池各类资产的代理：
    沪深300ETF / 中证红利ETF(宽基/价值) -> 上证指数 sh000001
    中证500ETF(中盘)                  -> 深证成指 sz399001
    创业板ETF(成长)                   -> 创业板指 sz399006
    科创50(科技)                      -> 科创50   sh000688
    纳指ETF / 黄金ETF(海外/避险)       -> data/fund_klines.json 有数据则纳入低相关避险仓
    各真实 ETF（沪深300/红利/中证500/创业板ETF）-> data/fund_klines.json 有数据则逐只做定投对比
策略（对应 fund-investment-plan.md）：
    ① 智能定投（底仓层，MA偏离法 2.2）；多 ETF 逐只对比 + 多 ETF 动量优选定投
    ② 动量轮动（机动层，3.1 双指数 / 3.2 多资产质量评分）
    ③ 多因子择时（保险层，5.1 因子投票 -> 权益仓位上限）
注意：各指数起始日不同（上证2008/创业板2010/科创502019），所有跨资产比较均按【交易日对齐】。
输出：data/_fund_plan_bt.json + 控制台摘要。
"""
import json, os, sys, math, statistics, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _kline_store import load_store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "_fund_plan_bt.json")

POOL = {
    "broad":  ("sh000001", "上证指数(沪深300ETF代理)"),
    "mid":    ("sz399001", "深证成指(中证500ETF代理)"),
    "growth": ("sz399006", "创业板指(创业板ETF代理)"),
    "tech":   ("sh000688", "科创50(科技代理)"),
}
# 纳指/黄金 作为低相关避险仓：数据来自 data/fund_klines.json（_fund_klines.py 拉取并缓存）；
# 本环境若无该文件则自动跳过，不报错。
HEDGE = {
    "nasdaq": ("sh513100", "纳指ETF(低相关避险)"),
    "gold":   ("sh518880", "黄金ETF(低相关避险)"),
}
# 多 ETF 定投对比池（真实 ETF 日K 来自 data/fund_klines.json；无数据自动跳过）
ETF_POOL = {
    "etf300":   ("sh510300", "沪深300ETF"),
    "dividend": ("sh510880", "红利ETF"),
    "etf500":   ("sh510500", "中证500ETF"),
    "cyb_etf":  ("sz159915", "创业板ETF"),
}
# 外部宏观因子（通胀/PMI/利率/汇率）本环境无数据；False=仅用可获取的3个市场因子驱动仓位
EXTERNAL_FACTORS_PASS = False

_STORE = None
def get_store():
    global _STORE
    if _STORE is None:
        _STORE = load_store()
    return _STORE

_cache = {}
_FK = None
def _fund_klines_data():
    global _FK
    if _FK is None:
        try:
            from _fund_klines import load_fund_klines
            _FK = load_fund_klines()
        except Exception:
            _FK = {}
    return _FK

def load_close(key):
    """返回 (dates, closes, name)；该 key 无可用数据（如纳指/黄金/ETF 未拉取）时返回 None。"""
    if key in _cache:
        return _cache[key]
    if key in POOL:
        code, name = POOL[key]
        snaps = get_store()[code]["snaps"]
        d = [x["date"] for x in snaps]
        c = [float(x["close"]) for x in snaps]
        _cache[key] = (d, c, name)
        return _cache[key]
    if key in HEDGE or key in ETF_POOL:
        code, name = (HEDGE.get(key) or ETF_POOL.get(key))
        fk = _fund_klines_data().get(code)
        if not fk or not fk.get("dates"):
            _cache[key] = None
            return None
        d = list(fk["dates"]); c = [float(x) for x in fk["close"]]
        _cache[key] = (d, c, name)
        return _cache[key]
    _cache[key] = None
    return None

def have(key):
    return load_close(key) is not None

def sma(xs, n):
    out, w, s = [], [], 0.0
    for v in xs:
        w.append(v); s += v
        if len(w) > n:
            s -= w.pop(0)
        out.append(s / len(w))
    return out

def stdev(xs):
    return statistics.pstdev(xs) if len(xs) >= 2 else 0.0

def ols_r2(ys):
    n = len(ys)
    if n < 3:
        return 0.0
    xs = list(range(n)); mx = sum(xs) / n; my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs); syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    return (sxy * sxy) / (sxx * syy) if sxx > 0 and syy > 0 else 0.0

def max_dd(eq):
    pk, mdd = eq[0], 0.0
    for v in eq:
        if v > pk:
            pk = v
        if pk > 0:
            mdd = min(mdd, v / pk - 1)
    return mdd

def ann_from_eq(eq, dates):
    yrs = (datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[0])).days / 365.25
    return (eq[-1] / eq[0]) ** (1 / yrs) - 1 if yrs > 0 and eq[0] > 0 else float("nan")

def sharpe_from_rets(rets, periods):
    if len(rets) < 2:
        return float("nan")
    m = statistics.mean(rets); sd = statistics.pstdev(rets)
    if sd == 0:
        return float("nan")
    return (m * periods - 0.02) / (sd * math.sqrt(periods))

def month_ends(dates):
    mes, n = [], len(dates)
    for i in range(n):
        nxt = dates[i + 1] if i + 1 < n else None
        if nxt is None or nxt[:7] != dates[i][:7]:
            mes.append(i)
    return mes

def align(keys):
    """按交易日交集对齐多资产收盘价，返回 (common_dates, {key: closes})。"""
    data = {k: load_close(k) for k in keys}
    common = sorted(set.intersection(*[set(data[k][0]) for k in keys]))
    arr = {}
    for k in keys:
        m = {data[k][0][i]: data[k][1][i] for i in range(len(data[k][0]))}
        arr[k] = [m[dt] for dt in common]
    return common, arr

def trail(c, i):
    return float("nan") if i < 250 else c[i] / c[i - 250] - 1

def vol20(c, i):
    if i < 20:
        return 0.0
    return stdev([c[t] / c[t - 1] - 1 for t in range(i - 19, i + 1)]) * math.sqrt(252)

def pos_from_vol(vol):
    return min(1.0, 0.18 / vol) if vol > 0.18 else 1.0

# ── ① 智能定投（底仓层，MA偏离法 2.2）──
def strategy_dca(key="broad", base=1000):
    d, c, name = load_close(key)
    ma500 = sma(c, 500)
    mes = month_ends(d)
    shares, invested = 0.0, 0.0
    for i in mes:
        if i < 500:
            continue
        dev = c[i] / ma500[i] - 1
        if dev <= -0.15:   mult = 2.0
        elif dev <= -0.10: mult = 1.6
        elif dev <= -0.05: mult = 1.3
        elif dev < 0.05:   mult = 1.0
        elif dev < 0.10:   mult = 0.7
        else:              mult = 0.5
        contrib = base * mult
        shares += contrib / c[i]
        invested += contrib
    final = shares * c[-1]
    start = mes[0]
    yrs = (datetime.date.fromisoformat(d[-1]) - datetime.date.fromisoformat(d[start])).days / 365.25
    tot_ret = final / invested - 1 if invested > 0 else 0
    cagr = (final / invested) ** (1 / yrs) - 1 if invested > 0 and yrs > 0 else float("nan")
    lump = invested / c[start] * c[-1] if start < len(c) else 0
    return {"name": name, "total_invested": round(invested, 0), "final_value": round(final, 0),
            "total_return_pct": round(tot_ret * 100, 2), "cagr_pct": round(cagr * 100, 2),
            "lumpsum_final": round(lump, 0), "lumpsum_return_pct": round((lump / invested - 1) * 100, 2)}

# ── ① 智能定投·多 ETF 动量优选（每月投到 250 日动量最强的 ETF）──
def strategy_dca_smart(keys=None, base=1000):
    keys = keys or [k for k in ETF_POOL if have(k)]
    if not keys:
        return None
    if len(keys) == 1:
        return strategy_dca(keys[0], base)
    common, arr = align(keys)
    mes = month_ends(common)
    shares = {k: 0.0 for k in keys}
    invested = 0.0
    for i in mes:
        if i < 250:
            continue
        best = max(keys, key=lambda k: (arr[k][i] / arr[k][i - 250] - 1) if arr[k][i - 250] else -9)
        shares[best] += base / arr[best][i]
        invested += base
    final = sum(shares[k] * arr[k][-1] for k in keys)
    yrs = (datetime.date.fromisoformat(common[-1]) - datetime.date.fromisoformat(common[mes[0]])).days / 365.25
    tot = final / invested - 1 if invested > 0 else 0
    cagr = (final / invested) ** (1 / yrs) - 1 if invested > 0 and yrs > 0 else float("nan")
    return {"name": "智能定投·多ETF动量优选", "total_invested": round(invested, 0),
            "final_value": round(final, 0), "total_return_pct": round(tot * 100, 2),
            "cagr_pct": round(cagr * 100, 2)}

# ── ② 动量轮动（机动层）──
def strategy_momentum_dual():
    common, arr = align(["broad", "growth"])
    cb, cg = arr["broad"], arr["growth"]
    mes = month_ends(common)
    eq, rets = [1.0], []
    for k in range(len(mes) - 1):
        i, j = mes[k], mes[k + 1]
        if i < 250 or math.isnan(trail(cb, i)) or math.isnan(trail(cg, i)):
            eq.append(eq[-1]); continue
        rb, rg = trail(cb, i), trail(cg, i)
        if rg >= rb:
            ch, cr = cg, cg[j] / cg[i] - 1
        else:
            ch, cr = cb, cb[j] / cb[i] - 1
        pos = pos_from_vol(vol20(ch, i))
        eq.append(eq[-1] * (1 + pos * cr)); rets.append(pos * cr)
    return _summ(eq, common, rets, "动量轮动·双指数(创业板vs上证,月度)", 12)

def strategy_momentum_multi(keys=None):
    keys = keys or ["broad", "growth", "tech"]
    common, arr = align(keys)
    n = len(common)
    eq, rets = [1.0], []
    step = 5
    for t in range(250, n - step, step):
        scores = {}
        for k in arr:
            c = arr[k]
            win = c[max(0, t - 249):t + 1]
            if len(win) < 30 or math.isnan(win[-1]) or math.isnan(win[0]) or win[0] == 0:
                continue
            ann = (win[-1] / win[0]) ** (252 / len(win)) - 1
            scores[k] = ann * ols_r2(win)
        if len(scores) < 2:
            eq.append(eq[-1]); continue
        top = sorted(scores, key=scores.get, reverse=True)[:2]
        rts = [arr[k][t + step] / arr[k][t] - 1 for k in top]
        pretr = sum(rts) / len(rts)
        allr = []
        for k in top:
            c = arr[k]; allr += [c[x] / c[x - 1] - 1 for x in range(max(1, t - 19), t + 1)]
        pos = pos_from_vol(stdev(allr) * math.sqrt(252))
        eq.append(eq[-1] * (1 + pos * pretr)); rets.append(pos * pretr)
    return _summ(eq, common, rets, "动量轮动·多资产(上证/创业板/科创50,5日Top2)", 50)

def _summ(eq, dates, rets, label, periods):
    ann = ann_from_eq(eq, dates)
    mdd = max_dd(eq)
    shp = sharpe_from_rets(rets, periods)
    win = sum(1 for r in rets if r > 0) / len(rets) if rets else 0
    return {"label": label, "annualized_pct": round(ann * 100, 2), "max_drawdown_pct": round(mdd * 100, 2),
            "sharpe": round(shp, 2), "win_rate_pct": round(win * 100, 2), "periods": len(rets),
            "final_eq": round(eq[-1], 3)}

# ── ③ 多因子择时（保险层，5.1 因子投票 -> 仓位上限）──
# 可获取市场因子：①趋势动量(指数>250MA) ②估值偏离(距500MA不过高) ③波动率(<25%)
# 外部因子(通胀/PMI/利率/汇率)无数据；EXTERNAL_FACTORS_PASS=False 时仅用上述3因子驱动仓位。
def strategy_timing(key="broad"):
    d, c, name = load_close(key)
    n = len(c); ma250 = sma(c, 250); ma500 = sma(c, 500)
    eq, bh, caps = [1.0], [1.0], []
    for t in range(1, n):
        ret = c[t] / c[t - 1] - 1
        bh.append(bh[-1] * (1 + ret))
        cap = 1.0
        if t >= 500:
            votes = 0
            if c[t] > ma250[t]:
                votes += 1
            if c[t] / ma500[t] - 1 < 0.10:
                votes += 1
            if vol20(c, t) < 0.25:
                votes += 1
            if EXTERNAL_FACTORS_PASS:
                votes += 3
            cap = {6: 1.0, 5: 0.8, 4: 0.6, 3: 1.0, 2: 0.6, 1: 0.4, 0: 0.2}.get(votes, 0.4)
        caps.append(cap)
        eq.append(eq[-1] * (1 + cap * ret))
    yrs = (datetime.date.fromisoformat(d[-1]) - datetime.date.fromisoformat(d[0])).days / 365.25
    return {"label": f"多因子择时(仓位上限)·{name}",
            "timed_annualized_pct": round(((eq[-1]) ** (1 / yrs) - 1) * 100, 2),
            "buyhold_annualized_pct": round(((bh[-1]) ** (1 / yrs) - 1) * 100, 2),
            "timed_maxdd_pct": round(max_dd(eq) * 100, 2),
            "buyhold_maxdd_pct": round(max_dd(bh) * 100, 2),
            "avg_cap_pct": round(statistics.mean(caps) * 100, 1)}

def main():
    print("加载 kline_store 指数…")
    hedge_keys = [k for k in HEDGE if have(k)]
    if hedge_keys:
        print(f"已纳入低相关避险仓: {[HEDGE[k][1] for k in hedge_keys]}（数据来自 data/fund_klines.json）")
    else:
        print("纳指/黄金 暂无本地数据（运行 python smalltools/_fund_klines.py 拉取后重跑可纳入低相关避险仓）")
    out = {}
    out["dca"] = strategy_dca()
    for k in hedge_keys:
        out[f"dca_{k}"] = strategy_dca(k)
    print("① 智能定投:", out["dca"])
    # 多 ETF 定投对比（真实 ETF 数据；无 data/fund_klines.json 则跳过）
    etf_keys = [k for k in ETF_POOL if have(k)]
    if etf_keys:
        print(f"① 多ETF定投对比: {[ETF_POOL[k][1] for k in etf_keys]}")
        for k in etf_keys:
            out[f"dca_etf_{k}"] = strategy_dca(k)
            print(f"   智能定投·{ETF_POOL[k][1]}:", out[f"dca_etf_{k}"])
        smart = strategy_dca_smart(etf_keys)
        if smart:
            out["dca_smart"] = smart
            print("   智能定投·多ETF动量优选:", smart)
    else:
        print("① 多ETF定投对比: 无 data/fund_klines.json（先跑 python smalltools/_fund_klines.py 拉取）")
    out["mom_dual"] = strategy_momentum_dual()
    print("② 动量轮动(双指数):", out["mom_dual"])
    out["mom_multi"] = strategy_momentum_multi(["broad", "growth", "tech"] + hedge_keys)
    print("② 动量轮动(多资产):", out["mom_multi"])
    out["timing"] = strategy_timing()
    print("③ 多因子择时:", out["timing"])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\n结果已写 {OUT}")

if __name__ == "__main__":
    main()
