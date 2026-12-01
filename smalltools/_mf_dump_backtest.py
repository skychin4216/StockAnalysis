# -*- coding: utf-8 -*-
"""## DUMP（主力出货）信号回测 —— 回答「见 DUMP 该不该全抛」

背景（2026-09-25 用户需求 B）：`main_force_stage` / `_main_force.detect()` 把主力行为分成
BUILD→PULL→WASH→DUMP 四阶段，其中 **DUMP 一票否决**（APK 侧 `main_force_score` 给 -100 直接剔除，
做T侧遇到 DUMP 是否「全抛」还没有数据支撑）。本工具用 kline_store 全池历史回答三件事：

  1. DUMP 出现后 T+1/3/5/10/20 的**期望收益**是多少？是继续跌（该抛）还是反弹（误杀）？
  2. DUMP 里哪些子集是真出货（高位放量滞涨）、哪些只是回调洗盘（低位缩量下跌）？
     → 按 chg20（20日涨幅）分桶对比，给出「全抛 / 减仓 / 不动」的判据。
  3. 结论在**分年份**下是否稳健（避免单一行情段得出的结论）。

方法（无未来函数）：每个采样日 t 只用 **t 及之前**的 K 线跑 `detect()`，
收益一律用 t 之后的收盘价计算（fwd_k = close[t+k]/close[t]-1）。

数据坑规避：
  - store 为前复权序列，**跨期比率在除权日附近失真**；凡前向窗口内出现单日 |涨跌幅|>11%
    的样本整条丢弃（大概率除权/复权断裂），不做跨期长周期比率。

用法：
  python smalltools/_mf_dump_backtest.py                 # 默认近5年、步长2个交易日
  python smalltools/_mf_dump_backtest.py --years 10 --step 3
  python smalltools/_mf_dump_backtest.py --stage DUMP --by-year
输出：控制台分组表 + JSON 落 data/_mf_dump_bt.json
"""
import os
import sys
import json
import argparse
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _main_force as mf            # noqa: E402
from _kline_store import load_store  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_JSON = os.path.join(ROOT, "data", "_mf_dump_bt.json")
FWDS = (1, 3, 5, 10, 20)
# 除权/复权断裂阈值：单日涨跌超过它，前向窗口判为不可信
JUMP_PCT = 11.0
MIN_BARS = 60            # detect 需要 25 根，留足 MA60/RSI 稳定


def _fwd(snaps, i, k):
    """t=i 之后 k 个交易日的收益%；窗口内含异常跳空 → None。"""
    if i + k >= len(snaps):
        return None
    c0 = float(snaps[i]["close"])
    if c0 <= 0:
        return None
    prev = c0
    for j in range(i + 1, i + k + 1):
        c = float(snaps[j]["close"])
        if c <= 0:
            return None
        if abs(c / prev - 1) * 100 > JUMP_PCT:
            return None          # 疑似除权/复权断裂，丢弃
        prev = c
    return (prev / c0 - 1) * 100


def collect(years=None, step=2, stages=None):
    """→ rows: [{code,name,date,stage,conf,chg5,chg20,rsi,vol_ratio,fwd1..fwd20}]"""
    store = load_store()
    rows = []
    for code, item in store.items():
        snaps = (item or {}).get("snaps") or []
        if len(snaps) < MIN_BARS + 25:
            continue
        if years:
            # 按日期截断（snaps 升序）
            cut = snaps[-1]["date"][:4]
            try:
                y0 = int(cut) - years
            except ValueError:
                y0 = 0
            snaps = [s for s in snaps if s["date"][:4] >= str(y0)]
            if len(snaps) < MIN_BARS + 25:
                continue
        name = (item or {}).get("name") or code
        for i in range(MIN_BARS, len(snaps) - 1, step):
            r = mf.detect(snaps[:i + 1])
            st = r["stage"]
            if stages and st not in stages:
                continue
            fw = {k: _fwd(snaps, i, k) for k in FWDS}
            if fw[1] is None:
                continue
            rows.append({
                "code": code, "name": name, "date": snaps[i]["date"],
                "stage": st, "conf": r["conf"], "chg5": r["chg5"], "chg20": r["chg20"],
                "rsi": r["rsi"], "vol_ratio": r["vol_ratio"], "ma_bull": r["ma_bull"],
                **{"fwd%d" % k: fw[k] for k in FWDS},
            })
    return rows


def stats(vals):
    """→ (n, 下跌占比%, 均值%, 中位%)"""
    vs = [v for v in vals if v is not None]
    if not vs:
        return 0, None, None, None
    vs_sorted = sorted(vs)
    n = len(vs)
    med = vs_sorted[n // 2] if n % 2 else (vs_sorted[n // 2 - 1] + vs_sorted[n // 2]) / 2
    return n, sum(1 for v in vs if v < 0) * 100.0 / n, sum(vs) / n, med


def group_table(rows, key_fn, title, min_n=30):
    buckets = defaultdict(list)
    for r in rows:
        buckets[key_fn(r)].append(r)
    print("\n%s" % title)
    print("  %-16s %7s %8s %9s %9s %9s %9s" %
          ("分组", "样本", "跌占比%", "fwd1%", "fwd3%", "fwd5%", "fwd10%"))
    out = {}
    for k in sorted(buckets, key=lambda x: str(x)):
        rs = buckets[k]
        if len(rs) < min_n:
            continue
        cells, vals = [], {}
        for f in FWDS:
            n, wr, mean, med = stats([r.get("fwd%d" % f) for r in rs])
            vals["fwd%d" % f] = {"n": n, "down_rate": wr, "mean": mean, "median": med}
        n5 = vals["fwd5"]["n"]
        for f in (1, 3, 5, 10):
            v = vals["fwd%d" % f]
            cells.append("%+.2f" % v["mean"] if v["mean"] is not None else "  -  ")
        print("  %-16s %7d %8.1f %9s %9s %9s %9s" %
              (str(k)[:16], n5, vals["fwd5"]["down_rate"] or 0, *cells))
        out[str(k)] = vals
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, default=5, help="回溯年数（默认5；0=全历史）")
    ap.add_argument("--step", type=int, default=2, help="采样步长（交易日）")
    ap.add_argument("--stage", default="", help="只跑某个阶段，如 DUMP")
    ap.add_argument("--by-year", action="store_true", help="输出 DUMP 组的分年稳健性")
    a = ap.parse_args()

    stages = [a.stage] if a.stage else None
    print("=" * 78)
    print("DUMP 信号回测  样本=%s  步长=%d日  前向=%s" %
          ("近%d年" % a.years if a.years else "全历史", a.step, FWDS))
    print("=" * 78)
    rows = collect(years=a.years or None, step=a.step, stages=stages)
    print("总采样点: %d" % len(rows))

    res = {}
    res["by_stage"] = group_table(
        rows, lambda r: r["stage"], "【1】按主力阶段分组（跌占比=前向5日下跌概率）")

    dump = [r for r in rows if r["stage"] == "DUMP"]
    base5 = stats([r.get("fwd5") for r in rows])
    print("\n  基线（全样本，不分阶段）: n=%d 跌占比%.1f%% fwd5均值%+.2f%% 中位%+.2f%%"
          % (base5[0], base5[1] or 0, base5[2] or 0, base5[3] or 0))
    d5 = stats([r.get("fwd5") for r in dump])
    if d5[0]:
        print("  DUMP 组                 : n=%d 跌占比%.1f%% fwd5均值%+.2f%% 中位%+.2f%%"
              % (d5[0], d5[1], d5[2], d5[3]))
        print("  → DUMP 相对基线的**超额**: %+.2f%%（负=持有比平均更差=该抛）"
              % ((d5[2] or 0) - (base5[2] or 0)))
    res["dump_vs_base"] = {"dump": d5, "base": base5}

    # 【2】DUMP 按 20日涨幅分桶：高位放量滞涨(真出货) vs 低位下跌(可能只是回调)
    def bucket_chg20(r):
        c = r["chg20"]
        if c < -10:
            return "1 chg20<-10"
        if c < 0:
            return "2 -10~0"
        if c < 10:
            return "3 0~10"
        if c < 30:
            return "4 10~30"
        return "5 >=30"

    res["dump_by_chg20"] = group_table(
        dump, bucket_chg20, "【2】DUMP 内部按 20日涨幅分桶（看是真出货还是回调洗盘）", min_n=20)

    # 【3】DUMP 按置信度 / 均线多头 分桶
    res["dump_by_conf"] = group_table(
        dump, lambda r: "conf>=0.8(放量滞涨)" if r["conf"] >= 0.8 else "conf<0.8(缓跌/放量跌)",
        "【3】DUMP 按信号子类型分桶", min_n=20)
    res["dump_by_mabull"] = group_table(
        dump, lambda r: "均线多头(拉升中出货)" if r["ma_bull"] else "均线非多头(弱势出货)",
        "【3b】DUMP 按均线是否多头分桶", min_n=20)

    # 【5】DUMP × 信号类型 × 位置：直接给「全抛/减仓/不动」的判据
    def cross(r):
        hi = r["chg20"] >= 20
        climax = r["conf"] >= 0.8
        pos = "高位chg20>=20" if hi else ("低位chg20<=0" if r["chg20"] <= 0 else "中位0~20")
        kind = "放量滞涨" if climax else "缓跌/放量下跌"
        return "%s|%s" % (pos, kind)

    res["dump_cross"] = group_table(
        dump, cross, "【5】DUMP × 位置 × 信号类型（判据交叉表）", min_n=20)

    if a.by_year or True:
        res["dump_by_year"] = group_table(
            dump, lambda r: r["date"][:4], "【4】DUMP 组分年稳健性", min_n=20)

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("\nJSON 已落盘: %s" % os.path.relpath(OUT_JSON, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
