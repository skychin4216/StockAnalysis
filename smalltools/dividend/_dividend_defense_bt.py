# -*- coding: utf-8 -*-
"""银行 / 高股息（红利）到底是不是「避险仓」？—— 按大盘当日涨跌分桶实证（2026-10-30）。

背景（用户 2026-10-30 纠正）：坊间有两种说法
  说法 A：「科技一跌，整个市场都跌，所以要切银行/高股息/石油电力防守」；
  说法 B：「高股息只在下跌途中抗跌，反弹段一定跑输」。
本脚本用数据判断该按哪种口径操作。

做法（无未来函数，事件按当日收盘归桶，收益取次日及以后）：
  · 组合：BANK = 五大行等权；DIV = 煤炭/电力/石油/石化等高股息等权。
  · 按上证当日涨跌幅分 5 桶（≤-1.5 / -1.5~-0.5 / -0.5~+0.5 / +0.5~+1.5 / ≥+1.5）。
  · 每桶统计：D+0（同日，观察用）、D+1、D+5 的绝对收益，以及相对创业板（成长代理）的超额。
  · 追加「弱势期」口径：上证近 5 日累计 ≤ -4% 之后 5 日的表现（跌透 vs 当天抢）。

输出：data/_stats/dividend_defense.json
用法： python smalltools/dividend/_dividend_defense_bt.py
"""
import os
import sys
import json
from datetime import date

import numpy as np

# 2026-12-02：搬到 dividend/ 后产物仍落仓库根 data/_stats。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
OUT = os.path.join(ROOT, "data", "_stats", "dividend_defense.json")
TODAY = date.today().strftime("%Y%m%d")

BANK = ["sh601398", "sh601288", "sh600036", "sh601166", "sh601328"]
DIV = ["sh601088", "sh600900", "sh601857", "sh600028"]
GROWTH = "sz399006"      # 创业板（成长代理）
BENCH = "sh000001"       # 上证（分桶基准）


def load():
    sys.path.insert(0, HERE)
    from _kline_store import load_store
    store = load_store()
    out = {}
    for code in [BENCH, GROWTH] + BANK + DIV:
        rec = store.get(code) or {}
        snaps = sorted(rec.get("snaps") or [], key=lambda s: s.get("date", ""))
        d = {s["date"]: float(s["close"]) for s in snaps if s.get("close")}
        if len(d) > 200:
            out[code] = d
    return out


def combo(series, codes, cal):
    """等权组合：每个交易日取「当天有价」的成分股日收益平均。返回 {date: ret%}。"""
    rets = {}
    for i in range(1, len(cal)):
        d0, d1 = cal[i - 1], cal[i]
        rs = []
        for c in codes:
            m = series.get(c) or {}
            a, b = m.get(d0), m.get(d1)
            if a and b:
                r = b / a - 1
                # kline_store 含未复权/脏数据（实测有单日 -99% 的跳变），剔除 ±30% 以上极端值
                if -0.3 < r < 0.3:
                    rs.append(r)
        if rs:
            rets[d1] = float(np.mean(rs)) * 100
    return rets


def fwd(rets, cal, i, h):
    """cal[i] 之后 h 个交易日的累计收益%（用组合日收益连乘）。"""
    acc = 1.0
    n = 0
    for j in range(i + 1, min(i + 1 + h, len(cal))):
        r = rets.get(cal[j])
        if r is None:
            continue
        acc *= (1 + r / 100.0)
        n += 1
    return (acc - 1) * 100 if n else None


def stat(vals):
    v = [x for x in (vals or []) if x is not None]
    if not v:
        return dict(n=0, mean=None, win=None)
    a = np.asarray(v, float)
    return dict(n=int(len(a)), mean=round(float(a.mean()), 2),
                win=round(float(100.0 * (a > 0).mean()), 1))


def main():
    s = load()
    if BENCH not in s or GROWTH not in s:
        print("缺基准指数")
        return 1
    cal = sorted(s[BENCH])
    bank = combo(s, BANK, cal)
    div = combo(s, DIV, cal)
    growth = {d: (s[GROWTH][d] / s[GROWTH][px] - 1) * 100
              for px, d in ((cal[i - 1], cal[i]) for i in range(1, len(cal)))
              if px in s[GROWTH] and d in s[GROWTH]}
    bench = {d: (s[BENCH][d] / s[BENCH][px] - 1) * 100
             for px, d in ((cal[i - 1], cal[i]) for i in range(1, len(cal)))
             if px in s[BENCH] and d in s[BENCH]}
    print("可用：上证 %d 日，创业板 %d 日，银行成分 %d/%d，红利成分 %d/%d"
          % (len(cal), len(s[GROWTH]),
             sum(1 for c in BANK if c in s), len(BANK),
             sum(1 for c in DIV if c in s), len(DIV)))

    edges = [(-99, -1.5), (-1.5, -0.5), (-0.5, 0.5), (0.5, 1.5), (1.5, 99)]
    names = ["≤-1.5%", "-1.5~-0.5%", "-0.5~+0.5%", "+0.5~+1.5%", "≥+1.5%"]
    out = dict(ts=TODAY, name="银行/高股息 避险口径实证",
               cmd="python smalltools/dividend/_dividend_defense_bt.py",
               sample=dict(bench_days=len(cal), bank=BANK, div=DIV,
                           growth=GROWTH, bench=BENCH),
               buckets=[], weak_phase={}, conclusion=[])

    print("\n=== 按上证当日涨跌分桶（组合收益 %，D+0=同日观察，D+1/D+5=次日/5日后）")
    print("%-13s %5s | %7s %7s %8s %6s | %7s %8s | %8s %8s | %8s"
          % ("上证当日", "n", "银行D0", "银行D1", "银行D5", "胜率5",
             "成长D0", "成长D5", "红利D5", "银行-上证5", "银行-成长5"))
    for (lo, hi), nm in zip(edges, names):
        idxs = [i for i in range(1, len(cal))
                if cal[i] in bench and lo <= bench[cal[i]] < hi]
        if not idxs:
            continue
        b0 = [bank.get(cal[i]) for i in idxs]
        g0 = [growth.get(cal[i]) for i in idxs]
        b1 = [fwd(bank, cal, i, 1) for i in idxs]
        b5 = [fwd(bank, cal, i, 5) for i in idxs]
        d5 = [fwd(div, cal, i, 5) for i in idxs]
        g5 = [fwd(growth, cal, i, 5) for i in idxs]
        bb5 = [fwd(bench, cal, i, 5) for i in idxs]
        sb0, sg0 = stat(b0), stat(g0)
        sb1, sb5, sd5, sg5, sbb5 = stat(b1), stat(b5), stat(d5), stat(g5), stat(bb5)
        ex_g = (round(sb5["mean"] - sg5["mean"], 2)
                if sb5["mean"] is not None and sg5["mean"] is not None else None)
        ex_b = (round(sb5["mean"] - sbb5["mean"], 2)
                if sb5["mean"] is not None and sbb5["mean"] is not None else None)
        row = dict(bucket=nm, n=len(idxs),
                   bank_d0=sb0, growth_d0=sg0, bank_d1=sb1, bank_d5=sb5,
                   div_d5=sd5, growth_d5=sg5,
                   bank_minus_bench_d5=ex_b, bank_minus_growth_d5=ex_g)
        out["buckets"].append(row)
        print("%-13s %5d | %+7.2f %+7.2f %+8.2f %5.1f%% | %+7.2f %+8.2f | %+8.2f | %+8s | %+8s"
              % (nm, len(idxs), sb0["mean"] or 0, sb1["mean"] or 0, sb5["mean"] or 0,
                 sb5["win"] or 0, sg0["mean"] or 0, sg5["mean"] or 0, sd5["mean"] or 0,
                 ("%.2f" % ex_b) if ex_b is not None else "—",
                 ("%.2f" % ex_g) if ex_g is not None else "—"))

    # 弱势期：上证近 5 日累计 ≤ -4% 之后 5 日
    weak = []
    for i in range(5, len(cal)):
        seg = [bench.get(cal[j]) for j in range(i - 4, i + 1)]
        if any(v is None for v in seg):
            continue
        cum = (np.prod([1 + v / 100.0 for v in seg]) - 1) * 100
        if cum <= -4.0:
            weak.append(i)
    w_b5 = [fwd(bank, cal, i, 5) for i in weak]
    w_d5 = [fwd(div, cal, i, 5) for i in weak]
    w_g5 = [fwd(growth, cal, i, 5) for i in weak]
    out["weak_phase"] = dict(n=len(weak), bank_d5=stat(w_b5), div_d5=stat(w_d5),
                             growth_d5=stat(w_g5))
    print("\n=== 弱势期（上证近5日≤-4%）之后 5 日：n=" + str(len(weak)))
    print("  银行 %s | 红利 %s | 创业板 %s"
          % (out["weak_phase"]["bank_d5"], out["weak_phase"]["div_d5"],
             out["weak_phase"]["growth_d5"]))

    # 结论（按数据自动生成，避免手写漂移）
    cl = []
    down = [r for r in out["buckets"] if r["bucket"] in ("≤-1.5%", "-1.5~-0.5%")]
    up = [r for r in out["buckets"] if r["bucket"] in ("+0.5~+1.5%", "≥+1.5%")]
    if down:
        d0b = np.mean([r["bank_d0"]["mean"] for r in down if r["bank_d0"]["mean"] is not None])
        d0g = np.mean([r["growth_d0"]["mean"] for r in down if r["growth_d0"]["mean"] is not None])
        cl.append("下跌日当天（D+0）：银行 %+.2f%% vs 创业板 %+.2f%% → 差 %+.2fpp，"
                  "「下跌当天高股息抗跌」这个现象%s"
                  % (d0b, d0g, d0b - d0g, "成立" if d0b - d0g > 0.3 else "很弱/不成立"))
    if up:
        u0b = np.mean([r["bank_d0"]["mean"] for r in up if r["bank_d0"]["mean"] is not None])
        u0g = np.mean([r["growth_d0"]["mean"] for r in up if r["growth_d0"]["mean"] is not None])
        cl.append("上涨日当天（D+0）：银行 %+.2f%% vs 创业板 %+.2f%% → 反弹段%s"
                  % (u0b, u0g, "明显跑输（不该在这时候切过去）" if u0g - u0b > 0.5 else "差距不大"))
    if down and up:
        d_avg = np.mean([r["bank_minus_growth_d5"] for r in down
                         if r["bank_minus_growth_d5"] is not None])
        u_avg = np.mean([r["bank_minus_growth_d5"] for r in up
                         if r["bank_minus_growth_d5"] is not None])
        cl.append("看 5 日后：下跌日之后银行相对创业板 %+.2fpp，上涨日之后 %+.2fpp → %s"
                  % (d_avg, u_avg,
                     "下跌段相对占优、上涨段相对劣势（防守属性成立、进攻属性为零）"
                     if d_avg > u_avg else "没有体现出抗跌/跑输的对称性"))
    wp = out.get("weak_phase") or {}
    if wp.get("growth_d5", {}).get("mean") is not None:
        cl.append(
            "弱势期（上证近5日≤-4%%）之后 5 日：银行 %+.2f%%(胜%.0f%%) / 红利 %+.2f%%(胜%.0f%%) / "
            "创业板 %+.2f%%(胜%.0f%%) → 跌透后%s"
            % (wp["bank_d5"]["mean"], wp["bank_d5"]["win"] or 0,
               wp["div_d5"]["mean"], wp["div_d5"]["win"] or 0,
               wp["growth_d5"]["mean"], wp["growth_d5"]["win"] or 0,
               "成长反弹更强，此时躲高股息是错过修复" if wp["growth_d5"]["mean"] > wp["bank_d5"]["mean"]
               else "防守板块反而更稳"))
    cl.append("用法：高股息/银行 = 「下跌趋势已确认后的底仓缓冲」，不是「预判下跌就切过去」——"
              "在大盘下跌当天/初期切换，等于用科技的低点换防守的高点。")
    out["conclusion"] = cl
    print("\n".join("· " + c for c in cl))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n结论落盘: %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
