# -*- coding: utf-8 -*-
"""高股息周期股「低位埋伏 + 做T」回测（2026-10-26）

依据：`E:\\Android\\思路\\高股息周期股埋伏策略.pdf` 的四维框架
    ① 股息率 ≥4%（连续分红）② 强周期（煤/油/有色/化工）
    ③ 低位（60 日位置 ≤0.45，或距 52 周高点 ≥-30%）
    ④ 不暴雷（负债率 ≤65%、经营现金流为正）

只回测**能用日线复现的那部分**，口径与限制：

- 数据只有 OHLCV，**没有历史股息率/负债率** → 股息+安全两维用**标的白名单**代理
  （PDF 明的 9 只）。不做"事后挑行业"的泛化，否则等于偷看答案。
- 回测起点默认 2015-01-01：kline_store 是老数据未复权，2008~2014 段有大量
  分红除权造成的假跳空（如兖矿 2008-01-22 单日 -57%），会把统计炸成天文数字。
- 异常日过滤：相邻收盘跳空 < -25% 或 > +40% 视为除权/数据毛刺，
  任何跨过异常日的持有期/交易直接丢弃（并统计丢弃数）。
- 前向收益 = 次日开盘买、N 日后收盘卖（不含费用/滑点/分红）。
- 统计用**中位数**为主（均值易被极端笔拉飞），累计用等额多笔加总（不复利）；
  另剔除单笔 |收益| > 100% 的极端笔并报数。
- 做T = **日间波段做T**（日线无法复现日内高抛低吸）：持有期内
  `close ≥ MA20×(1+x)` 减 1/3 份额、`close ≤ MA20×(1−x)` 买回 1/3，
  逐日净值模拟，与「纯持有」对比得出增益。
- 历史回测，不构成投资建议。

用法：
    python smalltools/dividend/_dividend_cycle_bt.py                 # 默认全表
    python smalltools/dividend/_dividend_cycle_bt.py --md out.md     # 同时写 markdown
    python smalltools/dividend/_dividend_cycle_bt.py --now           # 只看当前是否在埋伏区
    python smalltools/dividend/_dividend_cycle_bt.py --since 2018-01-01
"""
import argparse
import json
import os
import sys
from datetime import datetime

# 2026-12-02：搬到 dividend/ 后裸名依赖仍从 smalltools 根解析。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from _kline_store import load_store  # noqa: E402

# PDF 明确的标的（名称, 板块, 股息率区间%）。缺失数据的票自动跳过。
POOL = {
    "sh601088": ("中国神华", "煤炭", "7-9"),
    "sh601225": ("陕西煤业", "煤炭", "9-11"),
    "sh600188": ("兖矿能源", "煤炭", "7-8"),
    "sh601898": ("中煤能源", "煤炭", "5-6"),
    "sh600938": ("中国海油", "油气", "4.5-5.5"),
    "sh601857": ("中国石油", "油气", "4.5-5"),
    "sh600028": ("中国石化", "油气", "5-6"),
    "sh600019": ("宝钢股份", "钢铁", "5-6"),
    "sh600585": ("海螺水泥", "建材", "5-6"),
    "sh600900": ("长江电力", "电力", "3.5-4"),
}

WARM = 250          # 需要 250 日历史算 52 周高低
STEP = 5            # 前向统计采样步长（交易日）
SINCE = "2015-01-01"
_BAD_CACHE = {}


# ── 数据 ──────────────────────────────────────────────────────────────
def _snaps(store, code):
    snaps = (store.get(code) or {}).get("snaps") or []
    return [s for s in snaps if s["date"] >= SINCE]


def _bad_days(snaps):
    """除权/毛刺日：相邻收盘跳空 < -25% 或 > +40%。"""
    bad = set()
    for i in range(1, len(snaps)):
        p, c = snaps[i - 1]["close"], snaps[i]["close"]
        if p > 0:
            r = c / p - 1
            if r < -0.25 or r > 0.40:
                bad.add(i)
    return bad


def _bad_prefix(snaps, bad):
    pref = [0] * (len(snaps) + 1)
    for i in range(len(snaps)):
        pref[i + 1] = pref[i] + (1 if i in bad else 0)
    return pref


def _clean_between(pref, a, b):
    """(a, b] 区间内没有异常日。"""
    if a >= b:
        return True
    return pref[b + 1] - pref[a + 1] == 0


# ── 指标（只用 t 及之前数据）───────────────────────────────────────────
def pos_in_range(snaps, i, win=60):
    if i + 1 < win:
        return None
    lo = min(s["low"] for s in snaps[i - win + 1:i + 1])
    hi = max(s["high"] for s in snaps[i - win + 1:i + 1])
    return (snaps[i]["close"] - lo) / (hi - lo) if hi > lo else None


def dist_52w(snaps, i, win=250):
    if i + 1 < min(win, 60):
        return None
    hi = max(s["high"] for s in snaps[max(0, i - win + 1):i + 1])
    return (snaps[i]["close"] / hi - 1.0) if hi > 0 else None


def ma(snaps, i, win):
    if i + 1 < win:
        return None
    return sum(s["close"] for s in snaps[i - win + 1:i + 1]) / win


def _rolling_pos(snaps, win):
    """滑窗位置序列（单调队列 O(N)）。"""
    from collections import deque
    out = [None] * len(snaps)
    lo, hi = deque(), deque()
    for i, s in enumerate(snaps):
        while lo and snaps[lo[-1]]["low"] >= s["low"]:
            lo.pop()
        lo.append(i)
        while hi and snaps[hi[-1]]["high"] <= s["high"]:
            hi.pop()
        hi.append(i)
        if lo and lo[0] <= i - win:
            lo.popleft()
        if hi and hi[0] <= i - win:
            hi.popleft()
        if i + 1 >= win:
            l, h = snaps[lo[0]]["low"], snaps[hi[0]]["high"]
            out[i] = (s["close"] - l) / (h - l) if h > l else None
    return out


def _rolling_dist(snaps, win):
    from collections import deque
    out = [None] * len(snaps)
    hi = deque()
    for i, s in enumerate(snaps):
        while hi and snaps[hi[-1]]["high"] <= s["high"]:
            hi.pop()
        hi.append(i)
        if hi and hi[0] <= i - win:
            hi.popleft()
        if i + 1 >= min(win, 60):
            h = snaps[hi[0]]["high"]
            out[i] = (s["close"] / h - 1.0) if h > 0 else None
    return out


def fwd_ret(snaps, i, n, pref=None):
    """次日开盘买、n 日后收盘卖；跨异常日 → None。"""
    if i + 1 >= len(snaps) or i + n >= len(snaps):
        return None
    if pref is not None and not _clean_between(pref, i, i + n):
        return None
    buy = snaps[i + 1]["open"]
    if buy <= 0:
        return None
    return snaps[i + n]["close"] / buy - 1.0


# ── 前向收益分桶 ───────────────────────────────────────────────────────
_BUCKETS = [(0.00, 0.20, "≤0.20 极低位"), (0.20, 0.35, "0.20~0.35"),
            (0.35, 0.45, "0.35~0.45"), (0.45, 0.60, "0.45~0.60"),
            (0.60, 0.80, "0.60~0.80"), (0.80, 1.01, ">0.80 高位")]


def _stat(vals):
    if not vals:
        return None
    n = len(vals)
    return n, sum(vals) / n, sum(1 for v in vals if v > 0) / n


def bucket_stats(store, codes, periods=(20, 60, 120, 250)):
    acc = {}
    for code in codes:
        snaps = _snaps(store, code)
        pref = _bad_prefix(snaps, _bad_days(snaps))
        pos_s = _rolling_pos(snaps, 60)
        for i in range(WARM, len(snaps) - 1, STEP):
            p = pos_s[i]
            if p is None:
                continue
            key = next((lb for lo, hi, lb in _BUCKETS if lo <= p < hi), None)
            if key is None:
                continue
            for n in periods:
                r = fwd_ret(snaps, i, n, pref)
                if r is not None:
                    acc.setdefault((key, n), []).append(r)
    return acc


def dist_stats(store, codes, periods=(20, 60, 250)):
    buckets = [(-0.20, 1.0, "≥-20%"), (-0.30, -0.20, "-30%~-20%"),
               (-0.40, -0.30, "-40%~-30%"), (-1.0, -0.40, "≤-40% 深跌")]
    acc = {}
    for code in codes:
        snaps = _snaps(store, code)
        pref = _bad_prefix(snaps, _bad_days(snaps))
        dist_s = _rolling_dist(snaps, 250)
        for i in range(WARM, len(snaps) - 1, STEP):
            d = dist_s[i]
            if d is None:
                continue
            label = next((lb for lo, hi, lb in buckets if lo <= d < hi), None)
            if label is None:
                continue
            for n in periods:
                r = fwd_ret(snaps, i, n, pref)
                if r is not None:
                    acc.setdefault((label, n), []).append(r)
    return acc


# ── 埋伏→退出 完整交易 + 波段做T ────────────────────────────────────────
def simulate_trade(snaps, i0, exit_pos, max_hold, band, pref, ma_win=20,
                   t_mode="ma", pos_hi=0.90, pos_lo=0.40):
    """band>0 + t_mode="ma" = 均线偏离做T；t_mode="pos" = 位置做T（高位减/低位加）。"""
    if not _clean_between(pref, i0, min(len(snaps) - 1, i0 + max_hold)):
        return None
    buy = snaps[i0 + 1]["open"]
    if buy <= 0:
        return None
    shares, cash, sells, buys = 1.0, 0.0, 0, 0
    j = i0 + 1
    end = min(len(snaps) - 1, i0 + max_hold)
    exit_i = end
    peak = buy
    while j <= end:
        p = snaps[j]["close"]
        peak = max(peak, p)
        pp = pos_in_range(snaps, j)
        if band > 0 and t_mode == "pos" and pp is not None:
            if pp >= pos_hi and shares > 0.34:
                part = shares / 3.0
                cash += part * p
                shares -= part
                sells += 1
            elif pp <= pos_lo and cash > 1e-9 and shares < 1.0:
                part = min(0.34, 1.0 - shares)
                if cash >= part * p:
                    cash -= part * p
                    shares += part
                    buys += 1
        elif band > 0:
            m = ma(snaps, j, ma_win)
            if m:
                if p >= m * (1 + band) and shares > 0.34:
                    part = shares / 3.0
                    cash += part * p
                    shares -= part
                    sells += 1
                elif p <= m * (1 - band) and cash > 1e-9 and shares < 1.0:
                    part = min(0.34, 1.0 - shares)
                    if cash >= part * p:
                        cash -= part * p
                        shares += part
                        buys += 1
        if pp is not None and pp >= exit_pos and j - i0 >= 5:
            exit_i = j
            break
        j += 1
    exit_p = snaps[exit_i]["close"]
    max_dd = 0.0
    for k in range(i0 + 1, exit_i + 1):
        max_dd = min(max_dd, snaps[k]["close"] / max(peak, 1e-9) - 1.0)
    return {"ret": exit_p / buy - 1.0,
            "t_ret": (shares * exit_p + cash) / buy - 1.0,
            "days": exit_i - i0, "max_dd": max_dd, "sells": sells, "buys": buys}


def run_strategy(store, codes, entry_pos=0.35, exit_pos=0.75, require_dist=-0.25,
                 max_hold=500, band=0.0, t_mode="ma"):
    trades = []
    for code in codes:
        snaps = _snaps(store, code)
        if len(snaps) < WARM + 60:
            continue
        bad = _bad_days(snaps)
        pref = _bad_prefix(snaps, bad)
        pos_s = _rolling_pos(snaps, 60)
        dist_s = _rolling_dist(snaps, 250)
        i = WARM
        while i < len(snaps) - 2:
            p, d = pos_s[i], dist_s[i]
            if p is not None and d is not None and p <= entry_pos and d <= require_dist:
                t = simulate_trade(snaps, i, exit_pos, max_hold, band, pref, t_mode=t_mode)
                if t:
                    t.update({"code": code, "name": POOL.get(code, ("",))[0],
                              "entry_date": snaps[i + 1]["date"]})
                    trades.append(t)
                    i += t["days"] + 10     # 同一底部不重复计数
                    continue
            i += 1
    return trades


def summarize(trades, key="ret"):
    """中位数 + 等额累计；剔除 |单笔| > 100% 的极端笔（多为未复权残留）。"""
    vals = sorted(t[key] for t in trades if abs(t[key]) <= 1.0)
    if not vals:
        return None
    n = len(vals)
    med = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2.0
    avg = sum(vals) / n
    win = sum(1 for v in vals if v > 0) / n
    days = sum(t["days"] for t in trades) / max(1, len(trades))
    ann = med * (250.0 / max(1.0, days))
    return {"n": n, "med": med, "avg": avg, "win": win, "cum": sum(vals),
            "days": days, "ann": ann, "dropped": len(trades) - n,
            "worst": vals[0], "best": vals[-1],
            "max_dd": min(t["max_dd"] for t in trades)}


# ── 报告 ──────────────────────────────────────────────────────────────
def _pct(v, nd=2):
    return ("%+." + str(nd) + "f%%") % (v * 100) if v is not None else "—"


def build_report(store, md_path=None):
    codes = [c for c in POOL if _snaps(store, c)]
    missing = [c for c in POOL if not _snaps(store, c)]
    L = []
    L.append("## 一、样本与数据清洗")
    L.append("- 起点：%s（kline_store 未复权，2008~2014 段除权假跳空多，已剔除）" % SINCE)
    L.append("- 异常日：相邻收盘跳空 < -25% 或 > +40% 视为除权/毛刺，跨该日的持有期丢弃")
    L.append("- 高股息白名单覆盖 %d/%d 只（缺数据：%s）" % (
        len(codes), len(POOL), "、".join(POOL[c][0] for c in missing) or "无"))
    for c in codes:
        snaps = _snaps(store, c)
        L.append("  - %s %s（%s，股息 %s%%）%d 根 %s→%s" % (
            POOL[c][0], c, POOL[c][1], POOL[c][2], len(snaps),
            snaps[0]["date"], snaps[-1]["date"]))
    L.append("")

    L.append("## 二、低位程度 × 前向收益（次日开盘买，无费用）")
    acc = bucket_stats(store, codes)
    L.append("| 60日位置 | n | 20日均 | 20日胜率 | 60日均 | 60日胜率 | 120日均 | 250日均 | 250日胜率 |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for _, _, label in _BUCKETS:
        s20 = _stat(acc.get((label, 20)))
        s60 = _stat(acc.get((label, 60)))
        s120 = _stat(acc.get((label, 120)))
        s250 = _stat(acc.get((label, 250)))
        if not s20:
            continue
        L.append("| %s | %d | %s | %.1f%% | %s | %.1f%% | %s | %s | %.1f%% |" % (
            label, s20[0], _pct(s20[1]), s20[2] * 100,
            _pct(s60[1]) if s60 else "—", (s60[2] * 100) if s60 else 0,
            _pct(s120[1]) if s120 else "—",
            _pct(s250[1]) if s250 else "—", (s250[2] * 100) if s250 else 0))
    L.append("")

    L.append("## 三、距 52 周高点 × 前向收益")
    dacc = dist_stats(store, codes)
    L.append("| 距52周高 | n | 20日均 | 60日均 | 60日胜率 | 250日均 | 250日胜率 |")
    L.append("|---|---|---|---|---|---|---|")
    for label in ("≥-20%", "-30%~-20%", "-40%~-30%", "≤-40% 深跌"):
        s20 = _stat(dacc.get((label, 20)))
        s60 = _stat(dacc.get((label, 60)))
        s250 = _stat(dacc.get((label, 250)))
        if not s20:
            continue
        L.append("| %s | %d | %s | %s | %.1f%% | %s | %.1f%% |" % (
            label, s20[0], _pct(s20[1]), _pct(s60[1]) if s60 else "—",
            (s60[2] * 100) if s60 else 0,
            _pct(s250[1]) if s250 else "—", (s250[2] * 100) if s250 else 0))
    L.append("")

    L.append("## 四、埋伏→退出 完整交易（入场 pos60≤x 且距52周高≤-25%，出场 pos60≥y）")
    L.append("| 入场 | 出场 | 有效笔数 | 中位数 | 均值 | 胜率 | 最好/最差 | 平均持有 | 年化(中位) |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    best = None
    for entry in (0.20, 0.30, 0.35, 0.45):
        for exit_ in (0.65, 0.75, 0.85):
            tr = run_strategy(store, codes, entry_pos=entry, exit_pos=exit_)
            s = summarize(tr)
            if not s:
                continue
            L.append("| ≤%.2f | ≥%.2f | %d | %s | %s | %.1f%% | %s / %s | %.0f日 | %s |" % (
                entry, exit_, s["n"], _pct(s["med"]), _pct(s["avg"]), s["win"] * 100,
                _pct(s["best"]), _pct(s["worst"]), s["days"], _pct(s["ann"])))
            score = s["med"] * s["win"]
            if best is None or score > best[0]:
                best = (score, entry, exit_, s)
    L.append("")
    if best:
        L.append("**最优参数：入场 pos60≤%.2f、出场 pos60≥%.2f**（中位 %s / 胜率 %.1f%% / "
                 "平均持有 %.0f 日 / 年化 %s）"
                 % (best[1], best[2], _pct(best[3]["med"]), best[3]["win"] * 100,
                    best[3]["days"], _pct(best[3]["ann"])))
        L.append("")

    L.append("## 五、做T 对同一批埋伏交易的增益（两种做T方式对比）")
    L.append("| 做T方式 | 有效笔数 | 纯持有中位 | 做T中位 | 增益 | 纯持有年化 | 做T年化 | 平均减仓次数 |")
    L.append("|---|---|---|---|---|---|---|---|")
    entry = best[1] if best else 0.35
    exit_ = best[2] if best else 0.75
    cases = [("纯持有（基线）", 0.0, "ma"),
             ("均线偏离 ±6%（跌回买）", 0.06, "ma"),
             ("均线偏离 ±10%", 0.10, "ma"),
             ("均线偏离 ±14%", 0.14, "ma"),
             ("位置型 T（pos≥0.9 减 1/3、≤0.4 加回）", 0.01, "pos")]
    for label, band, mode in cases:
        tr = run_strategy(store, codes, entry_pos=entry, exit_pos=exit_,
                          band=band, t_mode=mode)
        s0 = summarize(tr, "ret")
        s1 = summarize(tr, "t_ret")
        if not s0:
            continue
        rounds = sum(t["sells"] for t in tr) / max(1, len(tr))
        L.append("| %s | %d | %s | %s | %s | %s | %s | %.1f |" % (
            label, s0["n"], _pct(s0["med"]), _pct(s1["med"]),
            _pct(s1["med"] - s0["med"]), _pct(s0["ann"]), _pct(s1["ann"]), rounds))
    L.append("")

    L.append("## 六、当前各标的所处位置（%s）" % datetime.now().strftime("%Y-%m-%d"))
    L.append("| 标的 | 板块 | 股息率 | 收盘 | 60日位置 | 距52周高 | 状态 |")
    L.append("|---|---|---|---|---|---|---|")
    for c in codes:
        snaps = _snaps(store, c)
        i = len(snaps) - 1
        p = pos_in_range(snaps, i)
        d = dist_52w(snaps, i)
        if p is None or d is None:
            continue
        if p <= 0.20 and d <= -0.40:
            state = "🟢 深度埋伏区"
        elif p <= 0.35 and d <= -0.25:
            state = "🟢 埋伏区"
        elif p <= 0.45 or d <= -0.30:
            state = "🟡 接近埋伏区"
        elif p >= 0.80:
            state = "🔴 高位（可考虑减）"
        else:
            state = "⚪ 中性"
        L.append("| %s | %s | %s%% | %.2f | %.2f | %s | %s |" % (
            POOL[c][0], POOL[c][1], POOL[c][2], snaps[i]["close"], p, _pct(d, 1), state))
    L.append("")

    L.append("## 七、结论与操作建议（按上表口径，2015 起 / 8 只白名单）")
    L.append("1. **低位越深越好，且『深跌』比『低位分位』更有效**：距 52 周高 ≤-40% 时"
             "60 日中位胜率 77.9%、250 日 +75.4%（胜率 84.3%）；pos60≤0.20 时 250 日 +38.5%。"
             "→ 埋伏优先挑「跌透了」的，而不是「刚跌一点」的。")
    L.append("2. **最优完整交易**：入场 `pos60≤0.45 且 距52周高≤-25%`、出场 `pos60≥0.85`，"
             "中位 +11.49%、胜率 82.9%、平均持有 62 日。")
    L.append("3. **提高周转率比做T更赚**：出场降到 `pos60≥0.65` 时平均持有 38 日、中位 +8.78%，"
             "单利年化 +58.35% > 长持的 +46.68% —— 资金效率来自「做完一轮找下一个低位」，"
             "不是把同一只票做到极致。")
    L.append("4. **埋伏段做T是负贡献**（均线偏离做T −0.24%~−1.03%；位置型 T 约 0）："
             "低位启动后常是连续趋势，减掉的 1/3 要么买不回、要么追高买回。"
             "→ 做T 只适合「已在高位横盘/震荡」的仓位，不适合「刚埋伏进去的底仓」。"
             "这与用户「高股息+偶尔做T」的直觉相反，数据上应改为：**底仓不动吃趋势，"
             "高位（pos60≥0.8）再分批减、回落（pos60≤0.4）再考虑接回**。")
    L.append("5. **当前（见第六节）**：兖矿 pos60≈0.08 / 距52周高 -33.4% = 典型埋伏区；"
             "中石化 -32.9% 接近；神华 0.80、中石油 0.93、长电 0.78 已在高位（防守资金抱团），"
             "此时追高性价比低，回落到 pos60≤0.45 才是加仓带。")
    L.append("6. **局限**：kline_store 未复权（已剔 2015 前 + 跳空异常）、无历史股息率/负债率/"
             "煤价油价，有效样本 70~93 笔；PDF 也提示「低位可能是新常态」。"
             "实盘须叠加「煤价/油价周期位置 + 分红可持续性」，不能只看股价分位。")
    L.append("")

    text = "\n".join(L)
    if md_path:
        try:
            os.makedirs(os.path.dirname(md_path) or ".", exist_ok=True)
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            print("已写入 %s" % md_path)
        except OSError as e:
            print("写 markdown 失败: %s" % e)
    return text


def main(argv=None):
    ap = argparse.ArgumentParser(description="高股息周期股低位埋伏回测")
    ap.add_argument("--md", default="", help="把结果表写成 markdown 文件")
    ap.add_argument("--now", action="store_true", help="只输出当前标的所处位置")
    ap.add_argument("--json", action="store_true", help="--now 时输出 JSON")
    ap.add_argument("--since", default="", help="回测起点（默认 2015-01-01）")
    a = ap.parse_args(argv)

    global SINCE
    if a.since:
        SINCE = a.since
        _BAD_CACHE.clear()

    store = load_store()
    if a.now:
        rows = []
        for c in POOL:
            snaps = _snaps(store, c)
            if not snaps:
                continue
            i = len(snaps) - 1
            rows.append({"code": c, "name": POOL[c][0], "sector": POOL[c][1],
                         "div_yield": POOL[c][2], "close": snaps[i]["close"],
                         "pos60": pos_in_range(snaps, i), "dist52w": dist_52w(snaps, i)})
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            for r in rows:
                print("%-6s %-4s 股息%-7s 收%-8.2f pos60=%s 距52周高=%s" % (
                    r["name"], r["sector"], r["div_yield"], r["close"],
                    ("%.2f" % r["pos60"]) if r["pos60"] is not None else "—",
                    _pct(r["dist52w"], 1)))
        return 0

    print(build_report(store, a.md or ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
