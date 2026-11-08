#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选股参数 → 准确率 统计（2026-10-31）。

回答的问题：**选股当时保存的那些参数，到底哪些真的影响准确率？**
（把「感觉有用」换成「分桶后的胜率/盈亏比」）

数据源（本机已有，无需新埋点）：
  ① `data/apk_picks/orders.jsonl` —— APK 选股实盘记录（75 条），字段含
     `score_at_buy`、`reason`（如 "AI精选 rank=1 score=94 ↑上升趋势(83) 多头排列
     加分: 均线+20.0 动量+5.0 量价+8.0"）、`order_type`（周期）、`buy_price`、`trade_date`；
  ② `data/selection_records/engine_live/_pick_ledger.jsonl` —— PC 守护每轮选股台账
     （含三态 state / 拟合 rules / picks，用于看"参数版本"对结果的影响）。

统计口径：
  · 入场 = 记录里的 `buy_price`（真实成交价，不做事后假设）；
  · 前向 = 第 N 个交易日**收盘** / buy_price - 1（N=1/3/5/10）；
  · 分桶 = score 分档 × 周期；加分项 = 在 reason 里出现与否的胜率差（出现-未出现）。

用法：
  python smalltools/_param_stats.py            # 打表（全量）
  python smalltools/_param_stats.py --json     # 写 data/_stats/param_stats.json
  python smalltools/_param_stats.py --start 2026-08-07 --end 2026-11-07 --json \
      --out data/_stats/param_stats_recent3_20261107.json   # 窗口化统计
"""
import argparse
import io
import json
import os
import re
import sys
from statistics import mean, median

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

ORDERS = os.path.join(ROOT, "data", "apk_picks", "orders.jsonl")
PC_LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live", "_pick_ledger.jsonl")
OUT = os.path.join(ROOT, "data", "_stats", "param_stats.json")
HORIZONS = (1, 3, 5, 10)
WIN_T = 1.0
QUA_T = 0.1

# reason 里的加分项：中文/英文关键词 + 带符号数字
RE_FACTOR = re.compile(r"([\u4e00-\u9fa5A-Za-z_]{2,6})\s*([+-]\d+(?:\.\d+)?)")
SCORE_BUCKETS = [(90, 999, "≥90"), (80, 90, "80-89"), (70, 80, "70-79"),
                 (60, 70, "60-69"), (0, 60, "<60")]


def _load_jsonl(p):
    out = []
    if not os.path.exists(p):
        return out
    with io.open(p, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
    return out


def _store():
    import _kline_store as KS
    return KS.load_store()


def _snaps(store, code):
    c = str(code or "").lower()
    bare = re.sub(r"^(sh|sz|bj)", "", c)
    for k in (c, "sh" + bare, "sz" + bare, bare):
        e = store.get(k)
        if e and e.get("snaps"):
            return e["snaps"]
    return []


def _fwd_after(snaps, date, buy_price, n):
    """date 之后第 n 个交易日 收盘 / buy_price - 1（%）。"""
    if not snaps or not buy_price:
        return None
    dates = [s.get("date") for s in snaps]
    if date not in dates:
        later = [i for i, d in enumerate(dates) if d and d >= date]
        if not later:
            return None
        i = later[0]
    else:
        i = dates.index(date)
    j = min(i + n, len(snaps) - 1)
    exit_ = snaps[j].get("close")
    if not exit_ or exit_ <= 0:
        return None
    return (float(exit_) / float(buy_price) - 1) * 100


def _agg(xs):
    """聚合；先剔除 |收益|>120% 的除权/拆分毛刺（否则均值被 3000%+ 带飞）。"""
    raw = list(xs)
    xs = [x for x in raw if -120.0 <= x <= 120.0]
    dropped = len(raw) - len(xs)
    if not xs:
        return None
    gains = [x for x in xs if x >= WIN_T]
    losses = [x for x in xs if x < QUA_T]
    return {
        "n": len(xs),
        "dropped": dropped,
        "avg": round(mean(xs), 2),
        "median": round(median(xs), 2),
        "win%": round(len(gains) / len(xs) * 100, 1),
        "qual%": round(sum(1 for x in xs if x >= QUA_T) / len(xs) * 100, 1),
        "pl": round(mean(gains) / abs(mean(losses)), 2) if gains and losses else None,
    }


def parse_factors(reason):
    """从 reason 里抠出 {均线: +20.0, 动量: +5.0, 量价: +8.0}（同名取最后一次）。"""
    out = {}
    for name, val in RE_FACTOR.findall(reason or ""):
        try:
            out[name] = float(val)
        except ValueError:
            continue
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--start", default="", help="只统计 trade_date/asof >= 此日期（YYYY-MM-DD）")
    ap.add_argument("--end", default="", help="只统计 trade_date/asof <= 此日期（YYYY-MM-DD）")
    ap.add_argument("--out", default=OUT, help="--json 输出路径（默认 data/_stats/param_stats.json）")
    a = ap.parse_args()

    orders = _load_jsonl(ORDERS)
    pc = _load_jsonl(PC_LEDGER)
    if a.start:
        orders = [o for o in orders if (o.get("trade_date") or "")[:10] >= a.start]
        pc = [e for e in pc if str(e.get("asof") or "")[:10] >= a.start]
    if a.end:
        orders = [o for o in orders if (o.get("trade_date") or "")[:10] <= a.end]
        pc = [e for e in pc if str(e.get("asof") or "")[:10] <= a.end]
    store = _store()

    rows = []
    for o in orders:
        code = o.get("stock_code") or ""
        d = (o.get("trade_date") or "")[:10]
        bp = o.get("buy_price") or 0
        if not code or not d or not bp:
            continue
        snaps = _snaps(store, code)
        rets = {}
        for h in HORIZONS:
            v = _fwd_after(snaps, d, float(bp), h)
            if v is not None:
                rets[h] = v
        if not rets:
            continue
        rows.append({
            "code": code, "name": o.get("stock_name") or "",
            "date": d, "score": o.get("score_at_buy") or 0,
            "period": o.get("order_type") or "", "rets": rets,
            "factors": parse_factors(o.get("reason")),
        })

    out = {"generated_at": __import__("datetime").date.today().isoformat(),
           "window": {"start": a.start, "end": a.end},
           "orders": len(orders), "usable": len(rows), "th_win": WIN_T, "th_qual": QUA_T,
           "by_score": {}, "by_period": {}, "by_factor": {}, "pc_ledger": {}}

    # ① score 分档
    for lo, hi, label in SCORE_BUCKETS:
        sel = [r for r in rows if lo <= float(r["score"] or 0) < hi]
        d = {("d%d" % h): _agg([r["rets"][h] for r in sel if h in r["rets"]]) for h in HORIZONS}
        out["by_score"][label] = {"count": len(sel), "horizons": d}

    # ② 周期
    for per in sorted({r["period"] for r in rows}):
        sel = [r for r in rows if r["period"] == per]
        d = {("d%d" % h): _agg([r["rets"][h] for r in sel if h in r["rets"]]) for h in HORIZONS}
        out["by_period"][per] = {"count": len(sel), "horizons": d}

    # ③ 加分项：出现 vs 未出现（看 D+5 胜率差）
    names = sorted({k for r in rows for k in r["factors"].keys()})
    for nm in names:
        has = [r for r in rows if nm in r["factors"]]
        no = [r for r in rows if nm not in r["factors"]]
        d = {}
        for h in HORIZONS:
            hx = [r["rets"][h] for r in has if h in r["rets"]]
            nx = [r["rets"][h] for r in no if h in r["rets"]]
            d[("d%d" % h)] = {"has": _agg(hx), "hasNot": _agg(nx)}
        out["by_factor"][nm] = d

    # ④ PC 台账：三态 × 参数版本（引擎指纹）覆盖的轮次
    st = {}
    for e in pc:
        s = e.get("state") or "?"
        st[s] = st.get(s, 0) + 1
    out["pc_ledger"] = {"rounds": len(pc), "state_dist": st,
                        "has_params": sum(1 for e in pc if e.get("rules"))}

    # ── 打表 ──
    print("APK 选股记录 %d 条，其中可算前向 %d 条（%d 只票）  赚≥%.1f%% 合格≥%.1f%%"
          % (len(orders), len(rows), len({r["code"] for r in rows}), WIN_T, QUA_T))
    print("=" * 96)
    print("① 按评分分档（D+5）")
    print("%-8s %5s %9s %8s %8s %7s" % ("分档", "N", "均值%", "中位%", "赚率%", "盈亏比"))
    for label, v in out["by_score"].items():
        a5 = v["horizons"].get("d5")
        if a5:
            print("%-8s %5d %9.2f %8.2f %8.1f %7s" %
                  (label, a5["n"], a5["avg"], a5["median"], a5["win%"],
                   a5["pl"] if a5["pl"] is not None else "—"))
    print("-" * 96)
    print("② 按周期（D+5）")
    for per, v in out["by_period"].items():
        a5 = v["horizons"].get("d5")
        if a5:
            print("%-8s %5d %9.2f %8.2f %7.1f%% %7s" %
                  (per, a5["n"], a5["avg"], a5["median"], a5["win%"],
                   a5["pl"] if a5["pl"] is not None else "—"))
    print("-" * 96)
    print("③ 加分项影响（D+5 赚率：出现 vs 未出现）")
    for nm, d in out["by_factor"].items():
        a5 = d.get("d5") or {}
        has, no = a5.get("has"), a5.get("hasNot")
        if not has or not no:
            continue
        print("%-8s 出现 n=%-3d 赚率%5.1f%% 均值%+6.2f%% ｜ 未出现 n=%-3d 赚率%5.1f%% 均值%+6.2f%% ｜ 差 %+5.1fpp"
              % (nm, has["n"], has["win%"], has["avg"], no["n"], no["win%"], no["avg"],
                 has["win%"] - no["win%"]))
    print("-" * 96)
    print("④ PC 台账 %d 轮：三态分布 %s ｜ 带拟合参数 %d 轮"
          % (len(pc), st or "—", out["pc_ledger"]["has_params"]))
    if not rows:
        print("（提示：orders.jsonl 的日期均晚于本机 K 线末日 → 暂无可算前向；等 K 线更新后再跑）")

    if a.json:
        out_path = os.path.abspath(a.out or OUT)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("已写 %s" % out_path)
    return out


if __name__ == "__main__":
    main()
