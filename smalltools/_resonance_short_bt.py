# -*- coding: utf-8 -*-
"""共振短线选股回测（2026-11-17 用户需求）——「只用共振信号买卖」能否盈利。

用户口径：
1. 候选票**必须从股池页签获取**：龙头/行业/概念（data/hot_stock_pool.json + candidate_universe.json.leaders）
   和备选池（data/_watchlist.json + APK 云镜像 user_watchlist）。不是全池乱扫。
2. 趋势优先：回测对比 none / MA10 / MA20 / MA30 / MA60（已按用户口径去掉 MA5——
   要求太高、对下跌趋势选股不友好）。
3. 只用共振信号买卖（2026-11-18 可执行算法 _resonance_trade）：
   买共振≥3 → T+1 开盘买入（涨停买不到则跳过）；卖共振≥3 → 次日开盘卖（站MA20可延后1日）；
   无卖共振则最多持有 max_hold 日强制平仓。全部无未来函数。
4. 逐信号入账（同日多票各算一笔），统计胜率/均值/盈亏比/累计净值，落盘 data/_stats/resonance_short_bt.json。

用法：
  python smalltools/_resonance_short_bt.py                    # 默认跑 2019 起全样本
  python smalltools/_resonance_short_bt.py --start 2022-01-01
  python smalltools/_resonance_short_bt.py --max-hold 10 --min-strong 3
"""
from __future__ import print_function
import argparse
import datetime as dt
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (HERE, ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from _kline_store import load_store, sanitize_snaps   # noqa: E402  2026-11-18：消费端消毒假跳变
from _watch_resonance_buy import _signal_points        # noqa: E402
import _trend_gate                                     # noqa: E402
import _resonance_trade as _rt                         # noqa: E402  2026-11-18 可执行交易算法

STATS_DIR = os.path.join(ROOT, "data", "_stats")
OUT = os.path.join(STATS_DIR, "resonance_short_bt.json")
MIN_BARS = 60


def _load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def _full_code(c):
    c = "".join(ch for ch in str(c or "") if ch.isdigit())[-6:]
    if len(c) < 6:
        return ""
    if c[0] in ("6", "9"):
        return "sh" + c
    if c[0] in ("0", "3"):
        return "sz" + c
    if c[0] in ("4", "8"):
        return "bj" + c
    return "sh" + c


def pool_codes():
    """股池四页候选：龙头/行业/概念热门 + 备选池。返回 {full_code: source}。"""
    out = {}
    # 龙头/行业/概念热门（PC 聚合的股池总表）
    hp = _load(os.path.join(ROOT, "data", "hot_stock_pool.json")) or {}
    for c in (hp.get("stocks") or {}):
        out[_full_code(c)] = "股池热门"
    cu = _load(os.path.join(ROOT, "data", "candidate_universe.json")) or {}
    for g in cu.get("leaders") or []:
        for c in g.get("codes") or []:
            out.setdefault(_full_code(c), "龙头")
    for c in cu.get("etf_top10") or []:
        out.setdefault(_full_code(c if isinstance(c, str) else c.get("code", "")), "行业/概念")
    # 备选池（PC 手工观察池 + APK 云镜像 user_watchlist）
    wl = _load(os.path.join(ROOT, "data", "_watchlist.json")) or []
    if isinstance(wl, dict):
        wl = list(wl.values())
    for r in wl if isinstance(wl, list) else []:
        if isinstance(r, dict):
            out.setdefault(_full_code(r.get("code") or r.get("stock_code")), "备选池")
    for d in sorted(glob.glob(os.path.join(HERE, "_records", "cloud", "phone_*", "data.json")))[-3:]:
        ph = _load(d) or {}
        for r in ph.get("user_watchlist") or []:
            if isinstance(r, dict):
                out.setdefault(_full_code(r.get("stock_code")), "备选池(APK)")
    out.pop("", None)
    return out


def ma_ok(snaps, upto, period):
    """截至 upto（含）的均线必要条件：收盘站上 MA(period) 且 MA 走平向上。"""
    if period <= 0:
        return True
    if upto + 1 < period + 5:
        return False
    c = [float(s["close"]) for s in snaps[:upto + 1]]

    def ma(end, n):
        seg = c[end - n:end]
        return sum(seg) / n if len(seg) == n else float("nan")

    m = ma(len(c), period)
    prev = ma(len(c) - 5, period)
    if m != m or prev != prev or m <= 0:
        return False
    return c[-1] > m and m > prev * 1.0005


def run(store, codes, start, max_hold, min_strong):
    """按锚点（每隔 20 交易日）回测；每锚点对每票：买共振→T+1开盘买→卖共振/到期卖。"""
    results = {}
    # 2026-11-18：按用户口径去掉 MA5（要求太高、对下跌趋势选股不友好），保留 MA10/20/30/60
    modes = [("none", 0), ("MA10", 10), ("MA20", 20), ("MA30", 30), ("MA60", 60)]
    for mode, period in modes:
        trades = []
        for code, src in sorted(codes.items()):
            item = store.get(code) or {}
            snaps = [s for s in (item.get("snaps") or []) if s.get("close") and s.get("date", "") >= start]
            # 需要足够预热：用全序列算信号，但只在 start 之后产生交易
            full = [s for s in (item.get("snaps") or []) if s.get("close")]
            if len(full) < MIN_BARS + 5:
                continue
            sig = _signal_points(full)
            buy = {}
            sell = {}
            for name, (bs, ss) in sig.items():
                for i in bs:
                    buy[i] = buy.get(i, 0) + 1
                for i in ss:
                    sell[i] = sell.get(i, 0) + 1
            sell_idx = sorted(i for i, v in sell.items() if v >= min_strong)
            n = len(full)
            i = MIN_BARS
            while i < n - 2:
                d = full[i]["date"]
                if d < start:
                    i += 1
                    continue
                if buy.get(i, 0) < min_strong:
                    i += 1
                    continue
                if not ma_ok(full, i, period):
                    i += 1
                    continue
                # 2026-11-18 用统一算法：T+1开盘买 + 涨停买不到过滤（可执行、无未来函数）
                ok, entry, reason_entry = _rt.plan_entry(full, i, code)
                if not ok or entry <= 0:
                    i += 1
                    continue
                exit_i = next((j for j in sell_idx if i < j <= i + max_hold), None)
                if exit_i is not None:
                    exit_px, reason, real_exit = _rt.plan_exit(full, i, exit_i, code, use_trailing=True)
                    if not exit_px:
                        i += 1
                        continue
                    exit_i = real_exit if real_exit is not None else exit_i + 1
                    exit_d = full[min(exit_i, n - 1)]["date"]
                else:
                    exit_i = min(i + max_hold, n - 1)
                    exit_px = float(full[exit_i]["close"])
                    exit_d = full[exit_i]["date"]
                    reason = "到期"
                ret = (exit_px - entry) / entry * 100.0
                trades.append({
                    "code": code, "src": src, "buy_date": d, "sell_date": exit_d,
                    "entry": round(entry, 3), "exit": round(exit_px, 3),
                    "ret": round(ret, 3), "reason": reason, "res": buy.get(i, 0),
                })
                i = max(exit_i + 1, i + 2)   # 平仓后跳过，避免重叠持仓
        if not trades:
            results[mode] = {"n": 0}
            continue
        rets = [t["ret"] for t in trades]
        wins = [r for r in rets if r > 0]
        losses = [r for r in rets if r < 0]      # 2026-11-18 审查修：0 收益不算亏损（旧版 r<=0 压低均亏抬高盈亏比）
        flat = [r for r in rets if r == 0]
        avg_win = sum(wins) / len(wins) if wins else 0.0
        avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
        # 2026-11-18 审查修：分位数 winsorize 5%/95%（旧版 +10/-5 非对称抬高均值；
        # 固定±10% 又会系统性截断盈利长尾使稳健均转负，都不能反映真实分布）。
        if len(rets) >= 20:
            sr = sorted(rets)
            lo_q, hi_q = sr[int(len(sr) * 0.05)], sr[min(len(sr) - 1, int(len(sr) * 0.95))]
            clipped = [max(lo_q, min(hi_q, r)) for r in rets]
            clip_rule = "winsorize 5%%/95%% (%.2f~%.2f)" % (lo_q, hi_q)
        else:
            clipped = list(rets)
            clip_rule = "样本<20 不裁剪"
        results[mode] = {
            "n": len(trades),
            "win_rate": round(len(wins) * 100.0 / len(trades), 2),
            "flat_n": len(flat),
            "avg_ret": round(sum(rets) / len(trades), 3),
            "median_ret": round(sorted(rets)[len(rets) // 2], 3),
            "pl_ratio": round(avg_win / avg_loss, 2) if avg_loss > 0 else None,
            "avg_ret_clipped": round(sum(clipped) / len(clipped), 3),
            "clip_rule": clip_rule,
            # 2026-11-18 审查修：删除无意义 nav —— trades 是跨股票并行的逐信号列表，
            # 逐笔复利隐含"同一笔资金 sequential 满仓 N 次"，nav 会虚高到 2e30，无经济含义。
            "by_src": _by_src(trades),
            "samples": trades[:12],
        }
    return results


def _by_src(trades):
    d = {}
    for t in trades:
        s = d.setdefault(t["src"], [])
        s.append(t["ret"])
    return {k: {"n": len(v), "avg": round(sum(v) / len(v), 3),
                "win": round(len([x for x in v if x > 0]) * 100.0 / len(v), 1)} for k, v in d.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--max-hold", type=int, default=10)
    ap.add_argument("--min-strong", type=int, default=3)
    a = ap.parse_args()

    store = load_store()
    # 2026-11-18 审查修 #5：消费端消毒——125 只票存在 ±21% 复权拼接假跳变，
    # 不消毒会产生 +796% 假收益污染胜率/均值（_kline_store.sanitize_snaps，不改源文件）。
    store = {c: (dict(it, snaps=sanitize_snaps(it.get("snaps") or []))
                 if isinstance(it, dict) else it) for c, it in store.items()}
    codes = pool_codes()
    print("候选池 %d 只（股池四页来源）" % len(codes))
    res = run(store, codes, a.start, a.max_hold, a.min_strong)
    out = {
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "共振短线选股回测（股池选题·趋势优先·只用共振买卖）",
        "cmd": "python smalltools/_resonance_short_bt.py --start %s --max-hold %d --min-strong %d"
               % (a.start, a.max_hold, a.min_strong),
        "start": a.start, "max_hold": a.max_hold, "min_strong": a.min_strong,
        "n_pool": len(codes),
        "conclusion": "",
        "rows": res,
    }
    # 结论：比较各均线档 avg_ret_clipped，给出最优档
    ranked = sorted(((k, v.get("avg_ret_clipped", -99), v.get("n", 0))
                     for k, v in res.items() if v.get("n", 0) >= 5), key=lambda x: -x[1])
    if ranked:
        best = ranked[0]
        # 2026-11-18 审查修：最优档就是 none 时，旧版输出"最优=none；不如无均线档"自相矛盾。
        if best[0] == "none":
            out["conclusion"] = "无均线闸档最优（稳健均收益 %+.2f%%，n=%d）：均线闸未带来增益" % (best[1], best[2])
        else:
            out["conclusion"] = "最优均线档=%s（稳健均收益 %+.2f%%，n=%d）；%s" % (
                best[0], best[1], best[2],
                "优于无均线档" if best[1] > res.get("none", {}).get("avg_ret_clipped", 0) else "不如无均线档")
        # 2026-11-18：幸存者偏差/股池快照 caveat（审查发现）- 本回测用当前股池快照回测历史，
        # 存在 survivorship bias，结论仅作方向性参考，不可当点估计。
        out["caveat"] = "用当前股池快照回测历史，存在幸存者/选择偏差；逐信号独立，非资金曲线；结论仅方向性参考。"
    try:
        os.makedirs(STATS_DIR, exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    except Exception as e:  # noqa: BLE001
        print("落盘失败:", e)
    print("=" * 60)
    print("%-8s %6s %8s %9s %8s %9s" % ("档位", "笔数", "胜率%", "均收益%", "盈亏比", "稳健均%"))
    for mode, _ in [("none", 0), ("MA10", 10), ("MA20", 20), ("MA30", 30), ("MA60", 60)]:
        v = res.get(mode, {})
        if not v.get("n"):
            print("%-8s %6d" % (mode, 0))
            continue
        print("%-8s %6d %8.1f %+9.2f %8s %+9.2f" % (
            mode, v["n"], v["win_rate"], v["avg_ret"],
            ("%.2f" % v["pl_ratio"]) if v.get("pl_ratio") else "—", v["avg_ret_clipped"]))
    print(out["conclusion"])
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
