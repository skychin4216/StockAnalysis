"""主题板块位置回溯 + 未来收益预测（2026-11-04）

用户问题
--------
「熊市还能买什么？消费 / 铝 / 光伏 / CPO / 黄金 这些板块现在有没有机会？」
—— 不看新闻、只看数据：把每个主题做成**等权指数**，然后回答两件事：

  ① 现在这个主题处在历史什么位置（pos60 / 距 250 日高 / MA20-MA60 排列）
  ② 历史上「同样位置」之后 5 / 20 / 60 个交易日涨了多少、胜率多少

数据：`data/kline_store.json`（各主题的成分股，等权日收益累乘成指数）。
口径：pos60 = (价 - 60日低) / (60日高 - 60日低)，分 5 档；
      分档统计用**同一主题自身 2008-2026 全历史**，避免跨板块混用。

用法
----
    python smalltools/sector_forecast.py
    python smalltools/sector_forecast.py --bear     # 只统计「熊市/弱势」窗口
    python smalltools/sector_forecast.py --plot     # 出图
"""

# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import argparse
import json
import os
import statistics
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

sys.path.insert(0, TOOLS)

ROOT = _ROOT
DATA = os.path.join(ROOT, "data")
from util.prod_paths import review_dir  # noqa: E402

THEMES = {
    "消费": ["sh600519", "sz000858", "sz000568", "sz000333", "sz000651", "sz002304"],
    "光伏": ["sh601012", "sh600438", "sz300274", "sz002459", "sz300118"],
    "铝": ["sh601600", "sz000807", "sh600219", "sz002532"],
    "CPO/光模块": ["sz300308", "sz300394", "sz002281", "sh600498", "sz300502", "sh603986"],
    "黄金": ["sh600547", "sh600489", "sh600988", "sz002155", "sh601899"],
    "煤炭": ["sh601001", "sh600188", "sh601088", "sh600985", "sz000983"],
    "银行": ["sh601398", "sh601288", "sh601166", "sh601328", "sh600036"],
    "红利公用": ["sh600900", "sh601088", "sh600028", "sh601398"],
}
BUCKETS = [(0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.01)]
FWD = (5, 20, 60)


def load():
    from kline.kline_store import load_store
    return load_store()


def index_of(store, codes):
    """等权指数：{date: 累积净值}；只保留至少 60% 成分有数据的日期。

    ⚠️ 必须按 **code 对齐** 算日收益（第一版用 list 下标对齐，成分上市时间
    不同会错位 → 收益累乘出 1e19% 的天文数字）。
    """
    by_date = {}
    for c in codes:
        for s in (store.get(c) or {}).get("snaps") or []:
            if s.get("close"):
                by_date.setdefault(s["date"], {})[c] = float(s["close"])
    dates = sorted(by_date)
    need = max(1, int(len(codes) * 0.6))
    nav, level, prev = {}, 1.0, {}
    for d in dates:
        cur = by_date[d]
        if len(cur) < need:
            continue
        if prev:
            rets = [cur[c] / prev[c] - 1 for c in cur if c in prev and prev[c]]
            # 剔除复权脏点（kline_store 里兖矿/神华等有 40%+ 的假跳变，
            # 不滤会把煤炭/银行指数放大成几百倍）
            rets = [r for r in rets if -0.21 <= r <= 0.21]
            if rets:
                level *= (1 + sum(rets) / len(rets))
        nav[d] = level
        prev = cur
    return nav


def pos60_at(seq, i):
    lo = max(0, i - 59)
    window = seq[lo:i + 1]
    hi, lw = max(window), min(window)
    if hi <= lw:
        return None
    return (seq[i] - lw) / (hi - lw)


def stats(nav):
    dates = sorted(nav)
    vals = [nav[d] for d in dates]
    rows = []
    for i in range(60, len(vals) - max(FWD)):
        p = pos60_at(vals, i)
        if p is None:
            continue
        rec = {"date": dates[i], "pos60": p}
        for n in FWD:
            rec["f%d" % n] = (vals[i + n] / vals[i] - 1) * 100
        rows.append(rec)
    return dates, vals, rows


def bucket_table(rows, bear_only=False, bench_dates=None, bench=None):
    out = []
    for lo, hi in BUCKETS:
        sub = [r for r in rows if lo <= r["pos60"] < hi]
        if bear_only and bench:
            sub = [r for r in sub if _is_bear(r["date"], bench_dates, bench)]
        cell = {"pos": "%.0f~%.0f%%" % (lo * 100, min(hi, 1) * 100), "n": len(sub)}
        for n in FWD:
            v = [r["f%d" % n] for r in sub]
            cell["f%d" % n] = round(statistics.mean(v), 2) if v else None
            cell["w%d" % n] = (round(100.0 * sum(1 for x in v if x > 0) / len(v), 1)
                               if v else None)
        out.append(cell)
    return out


def _is_bear(d, bench_dates, bench):
    """该日期是否处在弱势：上证 20 日 <= -5% 或 收盘 < MA60。"""
    try:
        i = bench_dates.index(d)
    except ValueError:
        return False
    if i < 60:
        return False
    cl = bench[:i + 1]
    ma60 = sum(cl[-60:]) / 60
    chg20 = (cl[-1] / cl[-21] - 1) * 100 if len(cl) > 21 else 0
    return cl[-1] < ma60 or chg20 <= -5


def current(nav):
    dates = sorted(nav)
    vals = [nav[d] for d in dates]
    i = len(vals) - 1
    p = pos60_at(vals, i)
    hi250 = max(vals[-250:]) if len(vals) >= 250 else max(vals)
    ma20 = sum(vals[-20:]) / 20
    ma60 = sum(vals[-60:]) / 60
    return {
        "date": dates[i], "pos60": round((p or 0) * 100, 1),
        "dist_hi250": round((vals[i] / hi250 - 1) * 100, 1),
        "chg5": round((vals[i] / vals[-6] - 1) * 100, 1) if len(vals) > 6 else None,
        "chg20": round((vals[i] / vals[-21] - 1) * 100, 1) if len(vals) > 21 else None,
        "chg60": round((vals[i] / vals[-61] - 1) * 100, 1) if len(vals) > 61 else None,
        "above_ma20": vals[i] > ma20, "above_ma60": vals[i] > ma60,
        "nav": round(vals[i], 3),
    }


def plot(series_all, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import rcParams
    rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
    rcParams["axes.unicode_minus"] = False
    fig, axes = plt.subplots(2, 1, figsize=(14, 9), gridspec_kw={"height_ratios": [2, 1]})
    ax = axes[0]
    for name, nav in series_all.items():
        dates = sorted(nav)
        base = nav[dates[0]]
        ax.plot([d for d in dates], [nav[d] / base * 100 for d in dates], lw=1.3, label=name)
    ax.set_yscale("log")
    ax.legend(ncol=4, fontsize=9)
    ax.set_title("主题等权指数（区间首日=100，对数轴）", fontsize=13)
    ax = axes[1]
    names = list(series_all)
    pos = [current(series_all[n])["pos60"] for n in names]
    colors = ["#C62828" if p >= 70 else "#EF6C00" if p >= 45 else "#2E7D32" for p in pos]
    ax.bar(names, pos, color=colors)
    ax.axhline(20, color="#2E7D32", ls="--", lw=1)
    ax.axhline(70, color="#C62828", ls="--", lw=1)
    ax.set_ylabel("pos60 %")
    ax.set_title("当前位置（绿<20%=超跌区 / 红>70%=高位区）", fontsize=12)
    fig.tight_layout()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fig.savefig(path, dpi=130)
    print("图 → %s" % path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bear", action="store_true")
    ap.add_argument("--plot", action="store_true")
    args = ap.parse_args()
    store = load()
    bench = index_of(store, ["sh000001", "sz399001"])
    bd = sorted(bench)
    bv = [bench[d] for d in bd]

    series_all, out = {}, {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "themes": {}}
    for name, codes in THEMES.items():
        nav = index_of(store, codes)
        if len(nav) < 200:
            print("  %-10s 数据不足（%d 天）" % (name, len(nav)))
            continue
        series_all[name] = nav
        dates, vals, rows = stats(nav)
        cur = current(nav)
        bt = bucket_table(rows, bear_only=args.bear, bench_dates=bd, bench=bv)
        out["themes"][name] = {"current": cur, "buckets": bt, "n": len(rows)}
        print("\n【%s】%s  pos60=%.0f%%  距250日高 %+.1f%%  5日 %s%% / 20日 %s%% / 60日 %s%%  %s%s"
              % (name, cur["date"], cur["pos60"], cur["dist_hi250"], cur["chg5"],
                 cur["chg20"], cur["chg60"],
                 "MA20上" if cur["above_ma20"] else "MA20下",
                 " / MA60上" if cur["above_ma60"] else " / MA60下"))
        print("   pos60档      n     5日(胜率)      20日(胜率)       60日(胜率)")
        for c in bt:
            if not c["n"]:
                continue
            print("   %-9s %5d  %+6s%%(%s%%)  %+7s%%(%s%%)  %+7s%%(%s%%)"
                  % (c["pos"], c["n"], c["f5"], c["w5"], c["f20"], c["w20"], c["f60"], c["w60"]))

    p = os.path.join(DATA, "stats", "sector_forecast.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("\n数据 → %s" % p)
    if args.plot:
        plot(series_all, review_dir(
            "sector_forecast_%s.png" % time.strftime("%Y%m%d_%H%M%S")))


if __name__ == "__main__":
    main()
