# -*- coding: utf-8 -*-
"""抄底「右侧确认」对照回测（任务10 第2条，2026-11-14）。

背景：PC 端 `usecase_pipeline.dip_stock_signal` 已有硬编码右侧确认
      （`right_side = 收盘 > MA5 且 当日涨幅 > 0`，左侧一律剔除），
      但 APK `DipStockSignalNode` 完全没有这条判定（纯左侧）。改不改、怎么改，先跑数据。

口径（无未来函数）：
  · 超跌事件 = 当日为「连跌 ≥4 天」且「近 8 日跌幅 ≤ -10%」（与 _dip_rebound_pick 同源放宽版）；
  · 入场 = 事件日收盘价；前向 5/10/20 日为「第 N 日收盘/入场 -1」；
  · 破低 = 未来 5 日内最低收盘 < 入场价（衡量是不是在接飞刀）；
  · 分组：
      L        左侧（不满足右侧确认）
      R_MA5    收盘 > MA5 且 当日涨幅 > 0        ← PC 现行口径
      R_MA10   收盘 > MA10 且 当日涨幅 > 0
      R_VOL    收盘 > MA5 且 当日涨幅 > 0 且 量比 ≥1.05（放量阳线）
      R_不新低  收盘 > MA5 且 当日涨幅 > 0 且 收盘 > 近 5 日最低收盘（PC notNew5）

用法： python smalltools/_dip_right_side_bt.py [--start 2018-01-01]
输出： 控制台表格 + data/_stats/dip_right_side_bt.json
"""
import argparse
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data", "_stats", "dip_right_side_bt.json")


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2018-01-01")
    ap.add_argument("--step", type=int, default=1)
    args = ap.parse_args()

    import _kline_store
    store = _kline_store.load_store()
    groups = {k: [] for k in ("L", "R_任意阳", "R_MA5", "R_MA10", "R_VOL", "R_不新低")}
    brk = {k: [] for k in groups}
    codes = 0
    events = 0

    for code, e in store.items():
        if not isinstance(e, dict):
            continue
        snaps = e.get("snaps") or []
        if len(snaps) < 80:
            continue
        dates = [s.get("date", "") for s in snaps]
        closes = [float(s.get("close") or 0) for s in snaps]
        vols = [float(s.get("volume") or 0) for s in snaps]
        if closes[0] <= 0:
            continue
        codes += 1
        for i in range(70, len(closes) - 20, args.step):
            if dates[i] < args.start:
                continue
            c = closes[i]
            if c <= 0:
                continue
            # 连跌天数（截至**昨日**：今日是否翻红才是「右侧确认」要检验的东西，
            # 若把今日也算进连跌，则 chg>0 与 连跌 互斥 → 右侧永远为假，这正是 PC 现网 0 候选的根因）
            dn = 0
            j = i - 1
            while j > 0 and closes[j] < closes[j - 1] and dn < 12:
                dn += 1
                j -= 1
            if dn < 4:
                continue
            base_i = i - 1 - dn
            if base_i < 0 or closes[base_i] <= 0:
                continue
            seg = (closes[i - 1] / closes[base_i] - 1.0) * 100.0
            if seg > -10.0:
                continue
            events += 1
            prev = closes[i - 1]
            chg = (c / prev - 1.0) * 100.0 if prev > 0 else 0.0
            ma5 = _mean(closes[i - 4:i + 1])
            ma10 = _mean(closes[i - 9:i + 1])
            v5 = _mean(vols[i - 5:i]) if i >= 5 else 0.0
            vr = (vols[i] / v5) if v5 > 0 else 0.0
            min5 = min(closes[i - 4:i + 1])

            r_ma5 = c > ma5 and chg > 0
            r_ma10 = c > ma10 and chg > 0
            r_vol = r_ma5 and vr >= 1.05
            r_notnew = r_ma5 and c > min5

            f5 = (closes[i + 5] / c - 1.0) * 100.0
            f10 = (closes[i + 10] / c - 1.0) * 100.0
            f20 = (closes[i + 20] / c - 1.0) * 100.0
            low5 = min(closes[i + 1:i + 6])
            broke = low5 < c

            def add(k):
                groups[k].append((f5, f10, f20))
                brk[k].append(1 if broke else 0)

            r_up = chg > 0
            if not r_ma5:
                add("L")
            if r_up:
                add("R_任意阳")
            add("R_MA5") if r_ma5 else None
            if r_ma10:
                add("R_MA10")
            if r_vol:
                add("R_VOL")
            if r_notnew:
                add("R_不新低")

    rows = []
    for k, v in groups.items():
        if not v:
            continue
        f5 = [x[0] for x in v]
        f10 = [x[1] for x in v]
        f20 = [x[2] for x in v]
        rows.append({
            "group": k,
            "n": len(v),
            "f5_mean": round(_mean(f5), 2), "f5_win": round(_win(f5), 1), "f5_pl": round(_pl(f5), 2),
            "f10_mean": round(_mean(f10), 2), "f10_win": round(_win(f10), 1),
            "f20_mean": round(_mean(f20), 2), "f20_win": round(_win(f20), 1),
            "broke5": round(sum(brk[k]) * 100.0 / len(brk[k]), 1) if brk[k] else 0.0,
        })

    payload = {"meta": {"codes": codes, "events": events, "start": args.start, "step": args.step},
               "rows": rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False, indent=1))

    print("股票 %d 只 | 超跌事件 %d 个 | %s 起" % (codes, events, args.start))
    print("%-10s %8s %9s %8s %7s %9s %8s %9s %8s %7s" %
          ("分组", "n", "5日均值", "5日胜", "盈亏比", "10日均值", "10胜", "20日均值", "20胜", "5日破低"))
    for r in rows:
        print("%-10s %8d %8.2f%% %7.1f%% %7.2f %8.2f%% %7.1f%% %8.2f%% %7.1f%% %6.1f%%" % (
            r["group"], r["n"], r["f5_mean"], r["f5_win"], r["f5_pl"],
            r["f10_mean"], r["f10_win"], r["f20_mean"], r["f20_win"], r["broke5"]))
    print("落盘 " + OUT)


if __name__ == "__main__":
    main()
