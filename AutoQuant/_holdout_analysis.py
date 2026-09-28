# -*- coding: utf-8 -*-
"""中长线「延长持有 / 坚持不换股」实证分析。

对 XML 长线/中线每笔买入（4 窗口：2015-18 / 2019-23 / 2023-24 / 2025-26）：
  1) 现状卖出规则的实际收益（JSON ret，含止盈/止损/maxHold）
  2) 若买入后纯持有 K 个交易日不卖（K=40/60/90/120/150/180/250/300）的收益
  3) 持有期内最深浮亏 / 最大浮盈（高抛做T的空间）
  4) 曾回正比例 / 首回正耗时 / 「持有 300 日仍亏」的不可救比例
分 全体 / 银行 / 黄金 三组输出，直接回答：
  「如果没有那么早抛，跌了坚持做T，会不会涨回来？能不能每只都挣？」
"""
import bisect
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "smalltools"))
from _full_cycle_backtest import load_cache  # noqa: E402

JSONS = ["wf_H_1518.json", "wf_M_1923.json", "wf_R1_2324.json", "wf_R2_2526.json"]
HORIZONS = [40, 60, 90, 120, 150, 180, 250, 300]
MAXK = 400  # 最长追踪交易日（约 19 个月）
BANK_KW = ("银行",)
GOLD_KW = ("黄金",)


def bucket(name):
    nm = name or ""
    if any(k in nm for k in BANK_KW):
        return "银行"
    if any(k in nm for k in GOLD_KW):
        return "黄金"
    return "其他"


def analyze(code, name, buy, entry):
    """返回持有期曲线与统计。entry 为买入价(开盘价)。"""
    ent = cache.get(code)
    if not ent:
        return None
    snaps = ent.get("snaps") or []
    if not snaps:
        return None
    dates = [s["date"] for s in snaps]
    closes = [s["close"] for s in snaps]
    i = bisect.bisect_left(dates, buy)
    if i >= len(dates) or dates[i] != buy:
        # 买入日停牌等极端情况：找其后第一个交易日
        if i >= len(dates):
            return None
    if closes[i] <= 0 or entry <= 0:
        return None
    seq = [(dates[j], closes[j]) for j in range(i + 1, min(i + 1 + MAXK, len(dates)))]
    if not seq:
        return None
    rets = {}
    for k in range(1, len(seq) + 1):
        rets[k] = (seq[k - 1][1] / entry - 1) * 100
    max_dd = min(rets.values())
    peak = max(rets.values())
    first_pos = next((k for k, r in rets.items() if r > 0), None)
    horizon = {h: rets.get(h) for h in HORIZONS}
    return dict(bucket=bucket(name), horizon=horizon, max_dd=max_dd, peak=peak,
                first_pos=first_pos, n_seq=len(seq))


def pct(xs):
    xs = [x for x in xs if x is not None]
    return xs


def fmt_wr(rows):
    n = len(rows)
    if not n:
        return "无样本"
    parts = []
    for h in HORIZONS:
        rs = pct(r["horizon"][h] for r in rows)
        if not rs:
            parts.append("  %3dd:--" % h)
            continue
        wr = sum(1 for r in rs if r > 0) / len(rs) * 100
        parts.append("  %3dd:%4.1f%%" % (h, wr))
    return "".join(parts)


def main():
    global cache
    cache = load_cache()
    print("cache %d 只" % len(cache))
    out_all = {}
    for jf in JSONS:
        p = os.path.join(HERE, jf)
        if not os.path.exists(p):
            continue
        d = json.load(open(p, encoding="utf-8"))
        tr = (d.get("trades") or {}).get("xml") or {}
        print("\n" + "#" * 78)
        print("# %s  window=%s ~ %s" % (jf, d["window"][0], d["window"][1]))
        print("#" * 78)
        res = {}
        for pk, plabel in (("mid", "中线"), ("long", "长线")):
            trades = tr.get(pk) or []
            rows = []
            skipped = 0
            for t in trades:
                r = analyze(t.get("code"), t.get("name") or cache.get(t.get("code"), {}).get("name", ""),
                            t.get("buy"), t.get("entry"))
                if r is None:
                    skipped += 1
                    continue
                r["_ret_now"] = t.get("ret")
                r["_buy"] = t.get("buy")
                rows.append(r)
            res[pk] = rows
            print("\n◆ XML %s  n=%d（跳过 %d）" % (plabel, len(rows), skipped))
            for gname, sel in (("全体", rows), ("银行", [r for r in rows if r["bucket"] == "银行"]),
                               ("黄金", [r for r in rows if r["bucket"] == "黄金"])):
                if not sel:
                    continue
                now = pct(r["_ret_now"] for r in sel)
                cur_wr = sum(1 for r in now if r > 0) / len(now) * 100 if now else 0
                cur_avg = sum(now) / len(now) if now else 0
                # 持有期胜率曲线（纯买持，无止损）
                hline = fmt_wr(sel)
                # 曾回正（400 交易日内任意时点浮盈>0）
                ever_pos = sum(1 for r in sel if r["first_pos"] is not None) / len(sel) * 100
                # 最深浮亏分位
                dds = sorted(r["max_dd"] for r in sel)
                dd_mid = dds[len(dds) // 2]
                # 300 交易日仍亏且从未回正（不可救）
                hopeless = [r for r in sel if r["first_pos"] is None]
                # 持满 horizon 的最终收益中位
                rs300 = pct(r["horizon"][300] for r in sel)
                m300 = sorted(rs300)[len(rs300) // 2] if rs300 else 0
                print("  %-4s 现状(规则卖): n=%3d 胜率%5.1f%% 均%+6.2f%%" % (gname, len(now), cur_wr, cur_avg))
                print("       纯买持胜率:" + hline)
                print("       曾回正率 %4.1f%% | 最深浮亏中位 %5.1f%% | 持300日收益中位 %+5.1f%% | 从未回正 n=%d" %
                      (ever_pos, dd_mid, m300, len(hopeless)))
        out_all[jf] = res
    with open(os.path.join(HERE, "_holdout_result.json"), "w", encoding="utf-8") as f:
        json.dump(out_all, f, ensure_ascii=False, indent=1, default=str)
    print("\n[已写入 _holdout_result.json]")


if __name__ == "__main__":
    main()
