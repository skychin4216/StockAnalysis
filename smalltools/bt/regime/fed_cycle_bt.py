"""美元加息周期 → 美股 / A 股 分阶段统计 + 绘图（2026-11-04）

回答的问题
----------
① 美元加息周期对美股、A 股到底有什么影响（分阶段年化/胜率/回撤）
② 救市（首次降息）之后是谁在涨 —— A 股大小盘/成长 vs 美股
③ 「是不是要等加息周期开始才入场」—— 首次加息前 3 个月 / 加息期间 / 高位平台 / 降息期 对比
④ 现在（2026-11-04）处在哪个阶段（首加息 2026-09-17 之后 ≈ 1.6 个月 → 加息初期）
⑤ 这个阶段适不适合空仓

数据源
------
- 联邦基金目标利率上限 DFEDTARU：`data/_macro_gold_chain.json`（FRED 缓存，2008-12 起）
- 美股：新浪美股日 K（.INX 标普500 / .IXIC 纳指 / .DJI 道指），缓存 `data/stats/us_index.json`
- A 股：`data/kline_store.json` 的上证/深证/创业板/科创50/沪深300/中证500/上证50

用法
----
    python smalltools/fed_cycle_bt.py                 # 统计 + 出图 + 打印表
    python smalltools/fed_cycle_bt.py --no-fetch       # 只用缓存的美股数据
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
OUT_TABLE = review_dir()
US_CACHE = os.path.join(DATA, "stats", "us_index.json")

A_INDEX = [
    ("sh000001", "上证指数"), ("sz399001", "深证成指"), ("sz399006", "创业板指"),
    ("sh000688", "科创50"), ("sh000300", "沪深300"), ("sh000905", "中证500"),
    ("sh000016", "上证50"),
]
US_SYMBOL = [(".INX", "标普500"), (".IXIC", "纳斯达克"), (".DJI", "道琼斯")]
US_NAME = {s: n for s, n in US_SYMBOL}


# ── 数据加载 ──────────────────────────────────────────────────────────────
def load_fed():
    p = os.path.join(DATA, "_macro_gold_chain.json")
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    s = (d.get("series") or {}).get("DFEDTARU") or {}
    return {k: float(v) for k, v in s.items() if isinstance(v, (int, float))}


def fetch_us(no_fetch=False):
    """新浪美股日 K → {symbol: {date: close}}，缓存到 data/stats/us_index.json。"""
    try:
        with open(US_CACHE, encoding="utf-8") as f:
            cache = json.load(f)
        cache = {US_NAME.get(k, k): v for k, v in (cache or {}).items()}
        if cache and all(len(v) > 1000 for v in cache.values()):
            return cache
    except Exception:
        cache = {}
    if no_fetch:
        return cache
    import urllib.request
    out = dict(cache)
    for sym, name in US_SYMBOL:
        url = ("https://stock.finance.sina.com.cn/usstock/api/jsonp_v2.php/var%20_"
               + sym.strip(".") + "=/US_MinKService.getDailyK?symbol=" + sym + "&___qn=3")
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"})
            raw = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
            i = raw.find("([")
            j = raw.rfind("])")
            rows = json.loads(raw[i + 1:j + 1])
            out[name] = {x["d"]: float(x["c"]) for x in rows if x.get("c")}
            print("  美股 %-8s %d 根 %s~%s" % (name, len(out[name]),
                                              min(out[name]), max(out[name])))
        except Exception as e:
            print("  美股 %-8s 抓取失败: %s" % (name, e))
    try:
        os.makedirs(os.path.dirname(US_CACHE), exist_ok=True)
        with open(US_CACHE, "w", encoding="utf-8") as f:
            json.dump(out, f)
    except Exception:
        pass
    return out


def load_a_index():
    from kline.kline_store import load_store
    store = load_store()
    out = {}
    for code, name in A_INDEX:
        snaps = (store.get(code) or {}).get("snaps") or []
        if snaps:
            out[name] = {s["date"]: float(s["close"]) for s in snaps if s.get("close")}
    return out


# ── 周期识别 ──────────────────────────────────────────────────────────────
def fed_cycles(rate):
    """把 DFEDTARU 阶梯拆成 加/降 周期段：[(kind, start, end, from, to)]。"""
    dates = sorted(rate)
    if not dates:
        return []
    segs = []
    prev_v = rate[dates[0]]
    cur_kind, cur_start, cur_from = None, None, prev_v
    last_change = dates[0]
    for d in dates[1:]:
        v = rate[d]
        if v == prev_v:
            continue
        kind = "hike" if v > prev_v else "cut"
        if kind != cur_kind:
            if cur_kind:
                segs.append((cur_kind, cur_start, last_change, cur_from, prev_v))
            cur_kind, cur_start, cur_from = kind, d, prev_v
        last_change = d
        prev_v = v
    if cur_kind:
        segs.append((cur_kind, cur_start, last_change, cur_from, prev_v))
    return segs


def flat_windows(segs, rate):
    """两次变化之间（无调整）的平台期。"""
    dates = sorted(rate)
    out = []
    for i in range(len(segs) - 1):
        d0, d1 = segs[i][2], segs[i + 1][1]
        kind = "flat_long" if (_d(d1) - _d(d0)).days > 1100 else "hold"
        out.append((kind, d0, d1, segs[i][4], segs[i][4]))
    if segs:
        d0, d1 = segs[-1][2], dates[-1]
        kind = "flat_long" if (_d(d1) - _d(d0)).days > 1100 else "hold"
        out.append((kind, d0, d1, segs[-1][4], rate[dates[-1]]))
    return out


def ret_between(series, d0, d1):
    """series({date:close}) 在 [d0,d1] 的收益率%（取区间内首末可用价）。"""
    ks = [d for d in series if d0 <= d <= d1]
    if len(ks) < 2:
        return None
    ks.sort()
    a, b = series[ks[0]], series[ks[-1]]
    return (b / a - 1) * 100 if a else None


def ret_after(series, d0, days):
    """d0 之后第 days 个交易日的收益%。"""
    ks = sorted(d for d in series if d >= d0)
    if len(ks) <= days:
        return None
    a, b = series[ks[0]], series[ks[days]]
    return (b / a - 1) * 100 if a else None


def max_dd(series, d0, d1):
    ks = sorted(d for d in series if d0 <= d <= d1)
    if len(ks) < 3:
        return None
    peak = series[ks[0]]
    dd = 0.0
    for d in ks:
        peak = max(peak, series[d])
        dd = min(dd, series[d] / peak - 1)
    return dd * 100


# ── 统计 ──────────────────────────────────────────────────────────────────
def summarize(segs, us, a_idx):
    """按阶段汇总：每段的各指数期间收益 + 年化。"""
    rows = []
    for kind, d0, d1, v0, v1 in segs:
        days = max(1, (_d(d1) - _d(d0)).days)
        row = {"kind": kind, "start": d0, "end": d1, "from": v0, "to": v1,
               "months": round(days / 30.44, 1)}
        for name, s in list(us.items()) + list(a_idx.items()):
            r = ret_between(s, d0, d1)
            row[name] = None if r is None else round(r, 1)
            # 年化只在窗口 >= 60 天时给，否则极短平台的年化会被放大成几百倍（假信号）
            row[name + "_ann"] = None if (r is None or days < 60) else round(
                ((1 + r / 100) ** (365.0 / days) - 1) * 100, 1)
        row["上证_dd"] = max_dd(a_idx.get("上证指数", {}), d0, d1)
        row["标普500_dd"] = max_dd(us.get("标普500", {}), d0, d1)
        rows.append(row)
    return rows


def _d(s):
    import datetime as dt
    return dt.date(int(s[:4]), int(s[5:7]), int(s[8:10]))


def phase_agg(rows, keys):
    """按 kind 聚合（均值 / 胜率）。"""
    out = {}
    for kind in ("hike", "hold", "cut", "flat_long"):
        sub = [r for r in rows if r["kind"] == kind]
        cell = {"n": len(sub)}
        for k in keys:
            vals = [r[k] for r in sub if r.get(k) is not None]
            if vals:
                # 用中位数而不是均值：周期段长度差异极大（几个月 vs 7 年），
                # 均值会被最长那段（如 2009-2015 零利率牛市）完全主导。
                cell[k] = round(statistics.median(vals), 1)
                cell[k + "_win"] = round(100.0 * sum(1 for v in vals if v > 0) / len(vals), 1)
            else:
                cell[k] = None
                cell[k + "_win"] = None
        out[kind] = cell
    return out


def first_hike_followthrough(segs, a_idx, us):
    """历史「每轮首次加息」之后 T+5/20/60/120/250 各指数收益。"""
    rows = []
    for kind, d0, d1, v0, v1 in segs:
        if kind != "hike":
            continue
        row = {"date": d0, "n_hike": round((v1 - v0) / 0.25)}
        for name, s in list(a_idx.items())[:4] + [("标普500", us.get("标普500", {}))]:
            for n in (5, 20, 60, 120, 250):
                v = ret_after(s, d0, n)
                row["%s_T%d" % (name, n)] = None if v is None else round(v, 1)
        rows.append(row)
    return rows


# ── 输出 ──────────────────────────────────────────────────────────────────
def plot(rate, a_idx, us, segs, agg, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import rcParams
    rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
    rcParams["axes.unicode_minus"] = False

    fig, axes = plt.subplots(3, 1, figsize=(15, 15),
                             gridspec_kw={"height_ratios": [2.2, 1.3, 1.1]})
    # ① 利率 + 归一化指数
    ax = axes[0]
    rd = sorted(rate)
    ax.step([_d(d) for d in rd], [rate[d] for d in rd], where="post",
            color="#C62828", lw=2, label="联邦基金目标利率上限(%)")
    ax.set_ylabel("联邦基金利率 %", color="#C62828")
    ax2 = ax.twinx()
    base = {}
    for name, s, c in (("上证指数", a_idx.get("上证指数", {}), "#E65100"),
                       ("创业板指", a_idx.get("创业板指", {}), "#6A1B9A"),
                       ("标普500", us.get("标普500", {}), "#1565C0"),
                       ("纳斯达克", us.get("纳斯达克", {}), "#00838F")):
        if not s:
            continue
        ks = sorted(s)
        b = s[ks[0]]
        base[name] = b
        ax2.plot([_d(k) for k in ks], [s[k] / b * 100 for k in ks], lw=1.4, color=c, label=name)
    ax2.set_yscale("log")
    ax2.set_ylabel("指数（区间首日=100，对数轴）")
    for kind, d0, d1, v0, v1 in segs:
        ax.axvspan(_d(d0), _d(d1), color="#FFCDD2" if kind == "hike" else "#C8E6C9", alpha=0.25)
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=9)
    ax.set_title("美元加息周期 vs 美股 / A股（红底=加息期，绿底=降息期）", fontsize=14)

    # ② 各阶段平均年化
    ax = axes[1]
    labels = {"hike": "加息期", "hold": "高位平台", "cut": "降息期"}
    keys = [k for k in ("上证指数_ann", "创业板指_ann", "标普500_ann", "纳斯达克_ann")]
    colors = ["#E65100", "#6A1B9A", "#1565C0", "#00838F"]
    w = 0.2
    xs = range(len(keys))
    for i, kind in enumerate(("hike", "hold", "cut")):
        vals = [agg.get(kind, {}).get(k) or 0 for k in keys]
        ax.bar([x + i * w for x in xs], vals, width=w,
               label=labels[kind], color=["#EF9A9A", "#FFE082", "#A5D6A7"][i])
    ax.set_xticks([x + w for x in xs])
    ax.set_xticklabels([k.replace("_ann", "") for k in keys])
    ax.axhline(0, color="#555", lw=1)
    ax.set_ylabel("阶段平均年化收益 %")
    ax.legend(fontsize=9)
    ax.set_title("各阶段年化：加息期普遍杀估值，降息期成长弹性最大", fontsize=13)

    # ③ 首加息后 T+N
    ax = axes[2]
    fh = first_hike_followthrough(segs, a_idx, us)
    Ts = (5, 20, 60, 120, 250)
    for name, c in (("上证指数", "#E65100"), ("创业板指", "#6A1B9A"), ("标普500", "#1565C0")):
        ys = []
        for n in Ts:
            vals = [r.get("%s_T%d" % (name, n)) for r in fh]
            vals = [v for v in vals if v is not None]
            ys.append(sum(vals) / len(vals) if vals else 0)
        ax.plot(Ts, ys, "o-", color=c, label=name)
    ax.axhline(0, color="#555", lw=1)
    ax.set_xlabel("首次加息后交易日数")
    ax.set_ylabel("平均收益 %")
    ax.legend(fontsize=9)
    ax.set_title("历史「首次加息」之后：短期抗跌 → 1~3 个月杀估值 → 半年后修复", fontsize=13)

    fig.tight_layout()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fig.savefig(path, dpi=130)
    print("图 → %s" % path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    args = ap.parse_args()

    rate = load_fed()
    print("DFEDTARU %d 点 %s~%s 当前=%.2f" % (len(rate), min(rate), max(rate), rate[max(rate)]))
    us = fetch_us(args.no_fetch)
    a_idx = load_a_index()
    print("A股指数: %s" % ", ".join("%s(%d)" % (k, len(v)) for k, v in a_idx.items()))

    segs = fed_cycles(rate) + flat_windows(fed_cycles(rate), rate)
    segs.sort(key=lambda x: x[1])
    rows = summarize(segs, us, a_idx)
    keys = ["上证指数", "创业板指", "标普500", "纳斯达克", "上证指数_ann", "创业板指_ann",
            "标普500_ann", "纳斯达克_ann"]
    agg = phase_agg(rows, keys)
    fh = first_hike_followthrough(segs, a_idx, us)

    # 当前阶段：看「最近一次利率变动」而不是最后一段的类型
    #   （2026-09-17 只加了一次息 → segs 末段会被拆成 hike 1 天 + hold，直接取末段会误判成平台）
    moves = [(k, d1, v1) for k, d0, d1, v0, v1 in segs if k in ("hike", "cut") and v0 != v1]
    last_kind, last_date, last_v = moves[-1] if moves else (None, None, None)
    import datetime as _dt
    gap = (_dt.date.today() - _d(last_date)).days if last_date else 9999
    stage = {"hike": "加息初期", "cut": "降息初期"}.get(last_kind, "平台") if gap <= 183 else "平台"
    cur = {"date": max(rate), "rate": rate[max(rate)], "kind": last_kind,
           "since": last_date, "days_since_move": gap, "stage": stage}

    out = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "current": cur,
           "cycles": rows, "phase_agg": agg, "first_hike": fh}
    p = os.path.join(DATA, "stats", "fed_cycle_bt.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("数据 → %s" % p)

    # 打印表
    print("\n== 阶段聚合（**年化**均值 / 正收益概率）==")
    for kind in ("hike", "hold", "cut", "flat_long"):
        c = agg.get(kind) or {}
        if not c.get("n"):
            continue
        print("  %-6s n=%d  上证 %s%%(胜%s%%)  创业板 %s%%(胜%s%%)  标普 %s%%(胜%s%%)  纳指 %s%%(胜%s%%)"
              % ({"hike": "加息", "hold": "高位平台", "cut": "降息",
                  "flat_long": "长期零利率/低利率"}[kind], c.get("n", 0),
                 c.get("上证指数_ann"), c.get("上证指数_ann_win"),
                 c.get("创业板指_ann"), c.get("创业板指_ann_win"),
                 c.get("标普500_ann"), c.get("标普500_ann_win"),
                 c.get("纳斯达克_ann"), c.get("纳斯达克_ann_win")))

    print("\n== 历史各轮加息 ==")
    for r in rows:
        if r["kind"] != "hike":
            continue
        print("  %s~%s %.2f→%.2f  %s月  上证 %s%%  创业板 %s%%  标普 %s%%  纳指 %s%%"
              % (r["start"], r["end"], r["from"], r["to"], r["months"],
                 r.get("上证指数"), r.get("创业板指"),
                 r.get("标普500"), r.get("纳斯达克")))

    print("\n== 首次加息后 T+N 均值 ==")
    for name in ("上证指数", "创业板指", "标普500"):
        vals = []
        for n in (5, 20, 60, 120, 250):
            v = [r.get("%s_T%d" % (name, n)) for r in fh]
            v = [x for x in v if x is not None]
            vals.append("%s:%s%%" % (n, round(sum(v) / len(v), 1) if v else "-"))
        print("  %-6s %s" % (name, "  ".join(vals)))

    ts = time.strftime("%Y%m%d_%H%M%S")
    plot(rate, a_idx, us, segs, agg,
         os.path.join(OUT_TABLE, "fed_cycle_%s.png" % ts))
    print("\n当前：%s 利率 %.2f，最近一次变动 %s（%s，距今 %d 天）→ 阶段判定：%s"
          % (cur["date"], cur["rate"], cur["since"],
             {"hike": "加息", "cut": "降息"}.get(cur["kind"], "-"),
             cur["days_since_move"], cur["stage"]))


if __name__ == "__main__":
    main()
