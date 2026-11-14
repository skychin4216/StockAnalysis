# -*- coding: utf-8 -*-
"""「K 线走平/破位 → 该降多少仓」与「大盘按板块选基准指数」回测（2026-11-14）。

用户口径（2026-11-14）：
  「做T 也要看 K 线和 大盘（上证/科创50/创业板，按它属于哪个板块参考）。
    K 线上升开始平缓，可能准备到顶，应该降仓位；如果出现（破位），应该降更多，只保留 1~2 层。」

所以本脚本只回答两个可量化问题：
  Q1 `MA20 斜率`分档 → 前向 5/10 日收益与「未来 5 日最大回撤(MAE)」：
     加速上涨 / 上涨但斜率衰减(走平前兆) / 走平 / 下行 / 破位(收盘<MA20 且 MA20 下行)
     —— 用来定「降仓档位」，口径与 `_t_position.advice` 的 sell_pct 对齐。
  Q2 基准指数按**所属板块**选（688→科创50 / 300,301→创业板 / 其他→上证）：
     个股所属指数三态（上行/走平/下行）× 个股斜率档 → 前向 5 日，看「大盘要按板块看」是否成立。

口径：全池 kline_store，逐 3 个交易日采样，2018 起，剔除负价与 |日涨跌|>21% 坏点。
产出：data/_stats/slope_position_bt.json
用法：python smalltools/_slope_position_bt.py [--start 2018-01-01] [--step 3]
"""
import argparse
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data", "_stats", "slope_position_bt.json")

IDX = {"sh000001": "上证", "sh000688": "科创50", "sz399006": "创业板"}


def _ma(xs, i, n):
    if i + 1 < n:
        return None
    w = xs[i + 1 - n:i + 1]
    if any(v <= 0 for v in w):
        return None
    return sum(w) / float(n)


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _win(xs):
    return (sum(1 for x in xs if x > 0) * 100.0 / len(xs)) if xs else 0.0


def _pl(xs):
    ups = [x for x in xs if x > 0]
    dns = [x for x in xs if x < 0]
    if not ups or not dns:
        return 0.0
    return _mean(ups) / abs(_mean(dns))


def _pack(label, rows):
    if not rows:
        return None
    f5 = [r[0] for r in rows]
    f10 = [r[1] for r in rows]
    mae = [r[2] for r in rows]
    return {
        "label": label, "n": len(rows),
        "f5_mean": round(_mean(f5), 2), "f5_win": round(_win(f5), 1), "f5_pl": round(_pl(f5), 2),
        "f10_mean": round(_mean(f10), 2), "f10_win": round(_win(f10), 1),
        "mae5": round(_mean(mae), 2),
        "big_drop5": round(sum(1 for x in mae if x <= -5) * 100.0 / len(mae), 1),
    }


def idx_state(store, step, start):
    """按板块基准指数算「日线三态」序列：{date: '上行'/'走平'/'下行'}。"""
    out = {}
    for code, name in IDX.items():
        e = store.get(code)
        if not isinstance(e, dict):
            continue
        snaps = e.get("snaps") or []
        closes = [float(s.get("close") or 0) for s in snaps]
        dates = [s.get("date", "") for s in snaps]
        for i in range(30, len(closes)):
            if dates[i] < start:
                continue
            ma20 = _ma(closes, i, 20)
            ma20p = _ma(closes, i - 5, 20)
            if not ma20 or not ma20p:
                continue
            sl = (ma20 / ma20p - 1.0) * 100.0
            st = "上行" if sl > 0.3 else ("下行" if sl < -0.3 else "走平")
            out.setdefault(name, {})[dates[i]] = st
    return out


def bucket_of(closes, i):
    """个股 MA20 斜率档（返回 (档名, 斜率, pos60)）。"""
    ma20 = _ma(closes, i, 20)
    ma20p = _ma(closes, i - 5, 20)
    ma20pp = _ma(closes, i - 10, 20)
    ma60 = _ma(closes, i, 60)
    if not ma20 or not ma20p or not ma20pp:
        return None
    c = closes[i]
    sl = (ma20 / ma20p - 1.0) * 100.0          # 近 5 日 MA20 斜率(%)
    sl_prev = (ma20p / ma20pp - 1.0) * 100.0   # 再前 5 日斜率(%)
    w60 = closes[max(0, i - 59):i + 1]
    hi, lo = max(w60), min(w60)
    pos60 = ((c - lo) / (hi - lo)) if hi > lo else 0.5
    if c < ma20 and sl < 0:
        name = "破位(收<MA20且MA20下行)"
    elif sl > 0.3:
        name = "上涨加速" if sl >= sl_prev * 0.8 else "上涨但斜率衰减(走平前兆)"
    elif sl < -0.3:
        name = "下行"
    else:
        name = "走平"
    # 破MA60 单独看（趋势级破位）
    if ma60 and c < ma60 * 0.98 and name != "破位(收<MA20且MA20下行)":
        name = name + "·破MA60"
    return name, sl, pos60


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2018-01-01")
    ap.add_argument("--step", type=int, default=3)
    args = ap.parse_args()

    import _kline_store
    store = _kline_store.load_store()
    states = idx_state(store, args.step, args.start)

    groups = {}
    cross = {}   # (指数, 个股档) -> rows
    danger = {}  # (MA60, 大盘, 量能) -> rows
    codes = 0
    for code, e in store.items():
        if not isinstance(e, dict) or code in IDX:
            continue
        snaps = e.get("snaps") or []
        if len(snaps) < 90:
            continue
        dates = [s.get("date", "") for s in snaps]
        closes = [float(s.get("close") or 0) for s in snaps]
        if closes[0] <= 0:
            continue
        codes += 1
        if code.startswith("688") or code.startswith("sh688"):
            idx_name = "科创50"
        elif code[2:5] in ("300", "301") or code[:3] in ("300", "301"):
            idx_name = "创业板"
        else:
            idx_name = "上证"
        for i in range(70, len(closes) - 11, args.step):
            if dates[i] < args.start or closes[i] <= 0:
                continue
            b = bucket_of(closes, i)
            if not b:
                continue
            name, sl, pos = b
            f5 = (closes[i + 5] / closes[i] - 1.0) * 100.0
            f10 = (closes[i + 10] / closes[i] - 1.0) * 100.0
            low5 = min(closes[i + 1:i + 6])
            mae = (low5 / closes[i] - 1.0) * 100.0
            rec = (f5, f10, mae)
            groups.setdefault(name, []).append(rec)
            st = (states.get(idx_name) or {}).get(dates[i]) or "未知"
            cross.setdefault((idx_name, st, name), []).append(rec)
            # 危险组合（验证「破位放量该只留 1~2 成」是否成立）
            ma60 = _ma(closes, i, 60)
            vols = [float(s.get("volume") or 0) for s in snaps]
            v5 = [v for v in vols[i - 5:i] if v > 0]
            vr = (vols[i] / (sum(v5) / len(v5))) if v5 and vols[i] > 0 else 0.0
            below60 = bool(ma60 and closes[i] < ma60 * 0.98)
            heavy = vr >= 1.5
            danger.setdefault(
                ("破MA60" if below60 else "在MA60上方",
                 st if st != "未知" else "大盘未知",
                 "放量≥1.5" if heavy else "未放量"), []).append(rec)

    rows = [x for x in (_pack(k, v) for k, v in sorted(groups.items())) if x]
    rows.sort(key=lambda r: -r["f5_mean"])
    cross_rows = [x for x in (_pack("%s|%s|%s" % k, v) for k, v in sorted(cross.items())) if x]
    cross_rows.sort(key=lambda r: -r["f5_mean"])

    danger_rows = [x for x in (_pack("%s|%s|%s" % k, v) for k, v in sorted(danger.items())) if x]
    danger_rows.sort(key=lambda r: r["f5_mean"])
    payload = {"meta": {"codes": codes, "start": args.start, "step": args.step},
               "slope": rows, "index_x_slope": cross_rows, "danger": danger_rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False, indent=1))

    print("股票 %d 只 | %s 起 | 每 %d 日采样" % (codes, args.start, args.step))
    print("%-26s %8s %8s %7s %7s %8s %8s %7s" %
          ("MA20斜率档", "n", "5日均值", "5日胜", "盈亏比", "10日均值", "5日MAE", "跌≥5%"))
    for r in rows:
        print("%-26s %8d %7.2f%% %6.1f%% %7.2f %7.2f%% %7.2f%% %6.1f%%" % (
            r["label"], r["n"], r["f5_mean"], r["f5_win"], r["f5_pl"],
            r["f10_mean"], r["mae5"], r["big_drop5"]))
    print("\n大盘(按板块基准) × 个股斜率 —— 5日均值 Top/Bottom：")
    for r in cross_rows[:6] + cross_rows[-4:]:
        print("  %-34s n=%-6d 5日 %+.2f%%  胜 %.1f%%" % (
            r["label"], r["n"], r["f5_mean"], r["f5_win"]))
    print("\n危险组合（破MA60 × 大盘 × 放量）—— 5日均值升序：")
    for r in danger_rows:
        print("  %-32s n=%-6d 5日 %+.2f%% 胜 %5.1f%% MAE %+.2f%% 跌≥5%% %4.1f%%" % (
            r["label"], r["n"], r["f5_mean"], r["f5_win"], r["mae5"], r["big_drop5"]))
    print("落盘 " + OUT)


if __name__ == "__main__":
    main()
