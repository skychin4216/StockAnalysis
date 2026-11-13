# -*- coding: utf-8 -*-
"""做T 买卖点台账 + XY 点状态图（2026-09-25 新增）

## 它解决什么问题
用户原话：「需要你记录每次的买点卖点和数量，后续做T有参考，并且可以画出
xy 轴 点状态」。

做T能不能赚钱，取决于**每一次**买在什么价、卖在什么价、多少量。这必须沉淀成
台账，否则永远是凭感觉。本模块负责：

1. `record()` 记一笔（买/卖、价格、数量、时点、备注）
2. `plot()`  画 XY 点状态图：X=交易日，Y=价格
     - ▲红 = 买点（点大小 ∝ 数量）
     - ▼绿 = 卖点
     - 虚线连 = 一轮做T的买→卖配对（线上标差价%）
     - 灰带 = 当日最高~最低（看买/卖点落在日内什么位置，这是复盘关键）
     - 蓝虚线 = T-1 预测的高低区间（来自 _t_range 落盘的计划）
3. 同时能把 APK 同步来的做T记录（data/apk_picks/t_trades.jsonl）一起画上

## 落点
  data/t_ledger/trades.jsonl   台账（人工/系统均可写）
  data/review_tables/t_chart_<code>_<ts>.png   图

## 用法
  python smalltools/_t_ledger.py record 601001 BUY 17.42 1000 --time 09:45 --note 低吸一档
  python smalltools/_t_ledger.py list 601001
  python smalltools/_t_ledger.py plot 601001 --days 40        # 画 XY 点状态
  python smalltools/_t_ledger.py plot 601001 --with-apk       # 并上 APK 做T记录
"""
import argparse
import json
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

REPO_ROOT = os.path.dirname(HERE)
LEDGER_DIR = os.path.join(REPO_ROOT, "data", "t_ledger")
LEDGER = os.path.join(LEDGER_DIR, "trades.jsonl")
APK_T_TRADES = os.path.join(REPO_ROOT, "data", "apk_picks", "t_trades.jsonl")
CHART_DIR = os.path.join(REPO_ROOT, "data", "review_tables")

BUY_SIDES = {"BUY", "T_BUY", "RT_BUY"}
SELL_SIDES = {"SELL", "T_SELL", "RT_SELL"}


def full_code(code):
    c = (code or "").strip()
    if c.startswith(("sh", "sz", "bj")):
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "56" else ("bj" if c[0] in "48" else "sz")) + c
    return c


# ────────────────────────── 台账读写 ──────────────────────────

def record(code, side, price, qty, date=None, time_="", note="", src="manual"):
    """记一笔买卖点，返回写入的 dict。"""
    os.makedirs(LEDGER_DIR, exist_ok=True)
    side = (side or "").upper()
    if side not in BUY_SIDES | SELL_SIDES:
        raise ValueError("side 须为 BUY/SELL/T_BUY/T_SELL/RT_BUY/RT_SELL，收到 %r" % side)
    row = {
        "code": full_code(code),
        "side": side,
        "price": float(price),
        "qty": int(qty),
        "date": date or datetime.now().strftime("%Y-%m-%d"),
        "time": time_ or "",
        "note": note or "",
        "src": src,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def load(code=None, src=None):
    """读台账（可按 code / src 过滤）。"""
    if not os.path.exists(LEDGER):
        return []
    out = []
    with open(LEDGER, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if code and r.get("code") != full_code(code):
                continue
            if src and r.get("src") != src:
                continue
            out.append(r)
    return out


def apk_trades(code=None):
    """APK 同步来的做T记录（t_trade_records 归档），字段适配为台账口径。"""
    if not os.path.exists(APK_T_TRADES):
        return []
    out = []
    with open(APK_T_TRADES, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            c = full_code(r.get("stockCode") or r.get("stock_code") or "")
            if code and c != full_code(code):
                continue
            out.append({
                "code": c,
                "side": (r.get("tradeType") or r.get("trade_type") or "").upper(),
                "price": float(r.get("price") or 0),
                "qty": int(r.get("quantity") or 0),
                "date": str(r.get("tradeDate") or r.get("trade_date") or "")[:10],
                "time": "",
                "note": "APK " + (r.get("status") or ""),
                "src": "apk",
                "paired_price": float(r.get("pairedPrice") or 0),
            })
    return out


def pairs(rows):
    """按时间序把 买→卖 配成一轮轮做T（反T 为 RT_SELL→RT_BUY）。

    返回 [(buy_row, sell_row, diff_pct)]；未配对的留 None。
    """
    rows = sorted(rows, key=lambda r: (str(r.get("date") or ""), str(r.get("time") or "")))
    out = []
    pend = None
    for r in rows:
        s = (r.get("side") or "").upper()
        is_buy = s in BUY_SIDES
        # 正T：T_BUY→T_SELL；反T：RT_SELL→RT_BUY。方向一致的连续同向单不配对
        if pend is None:
            pend = r
            continue
        ps = (pend.get("side") or "").upper()
        if (ps in ("T_BUY", "BUY") and s in ("T_SELL", "SELL")) or \
           (ps == "RT_SELL" and s == "RT_BUY"):
            bp = float(pend.get("price") or 0)
            sp = float(r.get("price") or 0)
            diff = ((sp - bp) / bp * 100) if (bp and sp) else None
            out.append((pend, r, diff))
            pend = None
        else:
            pend = r
    if pend is not None:
        out.append((pend, None, None))
    return out


# ────────────────────────── XY 点状态图 ──────────────────────────

def stat_all(with_apk=False):
    """做T/反T 分开统计：正T(先买后卖, diff>0 盈) / 反T(先卖后买, 买回更低=盈)。"""
    rows = load()
    if with_apk:
        rows = rows + apk_trades()
    pr = [p for p in pairs(rows) if p[1] is not None and p[2] is not None]
    t_n = t_w = rt_n = rt_w = 0
    t_sum = rt_sum = 0.0
    for b, s, d in pr:
        side0 = (b.get("side") or "").upper()
        if side0 in ("T_BUY", "BUY"):
            profit = d; t_n += 1; t_sum += profit
            if profit > 0: t_w += 1
        elif side0 == "RT_SELL":
            profit = -d; rt_n += 1; rt_sum += profit   # 反T：卖高买低 → diff 为负=盈利
            if profit > 0: rt_w += 1
    def _blk(n, w, sm):
        return {"n": n, "win": w, "rate": round(w * 100.0 / n, 1) if n else 0.0,
                "sum_pct": round(sm, 2), "avg_pct": round(sm / n, 2) if n else 0.0}
    return {"正T": _blk(t_n, t_w, t_sum), "反T": _blk(rt_n, rt_w, rt_sum)}


def plot(code, days=60, out=None, with_apk=False, show_plan=True):
    """画 XY 点状态图：X=交易日，Y=价格。

    返回 png 路径；缺数据/无买卖点返回 None。
    """
    code = full_code(code)
    rows = load(code)
    if with_apk:
        rows = rows + apk_trades(code)
    if not rows:
        return None

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.lines import Line2D
        plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "Arial Unicode MS"]
        plt.rcParams["axes.unicode_minus"] = False
    except Exception as e:  # noqa: BLE001
        print("matplotlib 不可用: %r" % e, file=sys.stderr)
        return None

    try:
        from _review_tools import _Bars
        snaps = _Bars().snaps(code) or []
    except Exception:  # noqa: BLE001
        snaps = []
    if not snaps:
        return None
    snaps = snaps[-days:]

    dates = [str(s.get("date")) for s in snaps]
    idx = {d: i for i, d in enumerate(dates)}
    close = [float(s.get("close") or 0) for s in snaps]
    high = [float(s.get("high") or s.get("close") or 0) for s in snaps]
    low = [float(s.get("low") or s.get("close") or 0) for s in snaps]
    xs = list(range(len(snaps)))

    fig, ax = plt.subplots(figsize=(max(9, len(snaps) * 0.16), 5.2))
    # 当日最高~最低灰带（买/卖点落在日内什么位置，全靠它判断）
    ax.fill_between(xs, low, high, color="#9E9E9E", alpha=0.18,
                    label="当日最高~最低", linewidth=0)
    ax.plot(xs, close, color="#37474F", lw=1.2, label="收盘价")

    # T-1 预测区间（来自 _t_range 落盘计划）
    if show_plan:
        try:
            from _t_range import list_plans
            for d in sorted(set(dates[-5:])):
                pl = (list_plans(d) or {}).get(code)
                if not pl:
                    continue
                if d in idx:
                    i = idx[d]
                    ax.hlines([pl.get("pred_low"), pl.get("pred_high")], i - 0.45, i + 0.45,
                              colors="#1565C0", linestyles="--", lw=1.0,
                              label="T-1预测区间" if i == idx[dates[-5]] else None)
        except Exception:  # noqa: BLE001
            pass

    # 买卖点 + 配对连线
    qty_max = max([float(r.get("qty") or 0) for r in rows] or [1])
    for buy, sell, diff in pairs(rows):
        bi = idx.get(str(buy.get("date")))
        if bi is None:
            continue
        bs = 60 + 340 * (float(buy.get("qty") or 0) / qty_max if qty_max else 0)
        ax.scatter([bi], [float(buy["price"])], marker="^", s=bs, color="#C62828",
                   zorder=5, edgecolors="white", linewidths=0.6)
        if sell is not None:
            si = idx.get(str(sell.get("date")))
            if si is None:
                continue
            ss = 60 + 340 * (float(sell.get("qty") or 0) / qty_max if qty_max else 0)
            ax.scatter([si], [float(sell["price"])], marker="v", s=ss, color="#1B7A3D",
                       zorder=5, edgecolors="white", linewidths=0.6)
            ax.plot([bi, si], [float(buy["price"]), float(sell["price"])],
                    color="#F9A825", ls="--", lw=1.0, alpha=0.85, zorder=4)
            if diff is not None:
                ax.annotate("%+.2f%%" % diff,
                            xy=((bi + si) / 2.0, (float(buy["price"]) + float(sell["price"])) / 2.0),
                            fontsize=8, color="#F9A825", ha="center",
                            xytext=(0, 4), textcoords="offset points")

    step = max(1, len(snaps) // 18)
    ax.set_xticks(xs[::step])
    ax.set_xticklabels([dates[i][5:] for i in xs[::step]], rotation=45, fontsize=8)
    ax.set_xlabel("交易日")
    ax.set_ylabel("价格")
    ax.set_title("%s  做T 买卖点 XY 状态（▲买 ▼卖，点大小∝数量，虚线=配对）" % code)
    ax.grid(alpha=0.25, ls=":")
    handles, labels = ax.get_legend_handles_labels()
    handles += [Line2D([], [], marker="^", color="w", markerfacecolor="#C62828",
                       markersize=9, label="买点"),
                Line2D([], [], marker="v", color="w", markerfacecolor="#1B7A3D",
                       markersize=9, label="卖点")]
    labels += ["买点", "卖点"]
    ax.legend(handles, labels, fontsize=8, loc="best")
    fig.tight_layout()

    os.makedirs(CHART_DIR, exist_ok=True)
    out = out or os.path.join(CHART_DIR, "t_chart_%s_%s.png"
                              % (code, datetime.now().strftime("%Y%m%d_%H%M%S")))
    fig.savefig(out, dpi=110)
    plt.close(fig)
    return out


def main():
    ap = argparse.ArgumentParser(description="做T 买卖点台账 + XY 图")
    ap.add_argument("cmd", choices=["record", "list", "plot", "pairs", "stat"])
    ap.add_argument("code", nargs="?", default="")
    ap.add_argument("side", nargs="?", default="")
    ap.add_argument("price", nargs="?", type=float, default=0.0)
    ap.add_argument("qty", nargs="?", type=int, default=0)
    ap.add_argument("--date", default="")
    ap.add_argument("--time", default="")
    ap.add_argument("--note", default="")
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--with-apk", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    if args.cmd == "record":
        if not (args.code and args.side and args.price and args.qty):
            ap.error("record 需要 code side price qty")
        print(json.dumps(record(args.code, args.side, args.price, args.qty,
                                args.date or None, args.time, args.note),
                         ensure_ascii=False))
        return

    if args.cmd == "list":
        for r in load(args.code or None):
            print("%s %-8s %-6s %8.2f × %-6d %s %s" % (
                r.get("date"), r.get("side"), r.get("code"), r.get("price") or 0,
                r.get("qty") or 0, r.get("time") or "", r.get("note") or ""))
        return

    if args.cmd == "pairs":
        rows = load(args.code or None)
        if args.with_apk:
            rows += apk_trades(args.code or None)
        tot = 0.0
        n = 0
        for b, s, d in pairs(rows):
            if s is None:
                print("%s %-8s %.2f × %d  (未配对)" % (b.get("date"), b.get("side"),
                                                       b.get("price") or 0, b.get("qty") or 0))
                continue
            print("%s %-8s %.2f → %s %-8s %.2f  %+.2f%%" % (
                b.get("date"), b.get("side"), b.get("price") or 0,
                s.get("date"), s.get("side"), s.get("price") or 0, d or 0))
            tot += d or 0
            n += 1
        if n:
            print("\n配对 %d 轮，累计 %+.2f%%，均值 %+.2f%%" % (n, tot, tot / n))
        return

    if args.cmd == "plot":
        p = plot(args.code, args.days, args.out or None, args.with_apk)
        print(p or "(无数据/无买卖点，未出图)")

    if args.cmd == "stat":
        out = stat_all(args.with_apk)
        t, rt = out["正T"], out["反T"]
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print("\n正T: %d 轮 胜率 %.1f%% 累计盈亏 %+.2f%% 均值 %+.2f%%" %
              (t["n"], t["rate"], t["sum_pct"], t["avg_pct"]))
        print("反T: %d 轮 胜率 %.1f%% 累计盈亏 %+.2f%% 均值 %+.2f%%" %
              (rt["n"], rt["rate"], rt["sum_pct"], rt["avg_pct"]))
        return


if __name__ == "__main__":
    main()
