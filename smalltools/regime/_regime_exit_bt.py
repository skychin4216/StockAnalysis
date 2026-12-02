# -*- coding: utf-8 -*-
"""大盘环境感知出场回测（2026-09-29）。

思路：选股每一层都应考虑大盘环境。本工具隔离「出场」这一层，验证把大盘变盘信号
用于【提前止损/了结】是否能提高盈亏比。

大盘信号（全部只用当日及之前数据，无未来函数）：
  · _market_env.divergence()  A/D 背离：TOP(顶背离/诱多) / BOTTOM(底背离/吸筹)
  · _market_env.regime()      MA20/MA60：BULL / BEAR / CHOP
  · index_deviation 口径      科创50/创业板 相对上证 累计偏离 + 20日斜率（起点归一化）
  · _limit_stats 口径         涨停/跌停密度：panic(跌停密集→未来反弹) / euphoria(涨停密集→动量延续)

对照（同一批入场、多套出场策略，样本完全一致 → 干净隔离出场规则贡献）：
  base             ：持有 maxHold 日 + 固定止损/止盈（不看大盘环境）
  regime_all       ：变盘信号出现即当日收盘了结（不论盈亏）
  regime_lose      ：仅当持仓已亏损时才了结（真正的「提前止损」，赢家让利润奔跑）
  regime_tr_lose   ：信号「刚出现」那一刻（转折点，非持续状态）+ 仅亏损时了结
  regime_tr_lose_ph：同上 + 恐慌(panic)日不砍（panic→未来反弹概率高，避免砍在地板上）

用法：
  python smalltools/regime/_regime_exit_bt.py --start 2020-01-01
  python smalltools/regime/_regime_exit_bt.py --start 2020-01-01 --hold 5 --sl -12 --tp 20 \
      --use-devslope 6 --use-chop
"""
import argparse
import bisect
import os
import sys
import time

# 2026-12-02：搬到 regime/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

from _kline_store import load_store  # noqa: E402
import _market_env as ME  # noqa: E402

INDEX_PREFIX = ("sh000", "sz399")
STOP_WORDS = ("ST", "退", "PT")


def stats(rets):
    if not rets:
        return dict(n=0, win=0.0, exp=0.0, pf=0.0)
    n = len(rets)
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    win = len(wins) / n * 100
    exp = sum(rets) / n * 100
    aw = sum(wins) / len(wins) if wins else 0.0
    al = sum(losses) / len(losses) if losses else 0.0
    pf = (aw / -al) if al < 0 else (float("inf") if aw > 0 else 0.0)
    return dict(n=n, win=round(win, 1), exp=round(exp, 2), pf=round(pf, 2))


def build_regime_series(store, start, slope_days=20):
    """逐日大盘环境序列（只用当日及之前数据）。返回 {date: {...}}。"""
    sh = sorted(store.get("sh000001", {}).get("snaps", []), key=lambda s: s["date"])
    lo = bisect.bisect_left([s["date"] for s in sh], start)

    series, prev_d = {}, None
    t0 = time.time()
    for t in range(lo, len(sh)):
        d = sh[t]["date"]
        sub = sh[:t + 1]
        series[d] = {
            "div": ME.divergence(sub, 20),
            "rgm": ME.regime(sub),
            "dev_kc": None, "dev_cyb": None, "dev_slope": 0.0, "limit": "normal",
            "prev_div": series[prev_d]["div"] if prev_d else None,
            "prev_rgm": series[prev_d]["rgm"] if prev_d else None,
        }
        prev_d = d

    # 指数偏离（科创50/创业板 vs 上证，起点归一化）
    dmaps = {}
    for cid in ("sh000001", "sh000688", "sz399006"):
        sn = store.get(cid, {}).get("snaps") or []
        if sn:
            dmaps[cid] = {s["date"]: s["close"] for s in sn if s.get("close")}
    if all(c in dmaps for c in ("sh000001", "sh000688", "sz399006")):
        common = set(dmaps["sh000001"]) & set(dmaps["sh000688"]) & set(dmaps["sz399006"])
        cds = sorted(d for d in common if d >= start)
        if cds:
            b0, k0, y0 = (dmaps["sh000001"][cds[0]], dmaps["sh000688"][cds[0]],
                          dmaps["sz399006"][cds[0]])
            for i, d in enumerate(cds):
                nsh = dmaps["sh000001"][d] / b0 * 100.0
                dev_kc = dmaps["sh000688"][d] / k0 * 100.0 - nsh
                dev_cyb = dmaps["sz399006"][d] / y0 * 100.0 - nsh
                sl = 0.0
                if i >= slope_days:
                    pd = cds[i - slope_days]
                    sl = dev_kc - (dmaps["sh000688"][pd] / k0 * 100.0
                                   - dmaps["sh000001"][pd] / b0 * 100.0)
                r = series.get(d)
                if r is not None:
                    r["dev_kc"] = round(dev_kc, 2)
                    r["dev_cyb"] = round(dev_cyb, 2)
                    r["dev_slope"] = round(sl, 2)

    # 涨跌停密度（单遍扫描，O(总bar)）
    try:
        from _limit_stats import limit_of
        up_c, dn_c, tot_c = {}, {}, {}
        for cid, ent in store.items():
            if cid in ("sh000001", "sz399001", "sz399006", "sh000300"):
                continue
            lim = limit_of(cid)
            for s in ent.get("snaps", []):
                if s["date"] < start:
                    continue
                chg = s.get("changePct")
                if chg is None:
                    continue
                dt = s["date"]
                tot_c[dt] = tot_c.get(dt, 0) + 1
                if chg >= lim * 98.0:
                    up_c[dt] = up_c.get(dt, 0) + 1
                elif chg <= -lim * 98.0:
                    dn_c[dt] = dn_c.get(dt, 0) + 1
        for dt, n in tot_c.items():
            if not n:
                continue
            up = up_c.get(dt, 0) * 100.0 / n
            dn = dn_c.get(dt, 0) * 100.0 / n
            rg = ("panic" if dn >= 4.0 else "euphoria" if up >= 4.0
                  else "caution" if (dn >= 2.0 or up >= 2.0) else "normal")
            r = series.get(dt)
            if r is not None:
                r["limit"] = rg
    except Exception as e:  # noqa: BLE001
        print("  (涨跌停密度不可用，跳过：%s)" % e)
    print("大盘环境序列: %d 日（%.1fs）" % (len(series), time.time() - t0))
    return series


def main():
    ap = argparse.ArgumentParser(description="大盘环境感知出场回测（提前止损 vs 基线）")
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--end", default="2026-09-27")
    ap.add_argument("--step", type=int, default=5, help="每 N 个交易日取一次入场")
    ap.add_argument("--hold", type=int, default=5, help="最长持有交易日")
    ap.add_argument("--sl", type=float, default=-12.0, help="止损%%（负）")
    ap.add_argument("--tp", type=float, default=20.0, help="止盈%%（正）")
    ap.add_argument("--min-price", type=float, default=3.0)
    ap.add_argument("--min-bars", type=int, default=60)
    ap.add_argument("--use-topdiv", action="store_true", default=True, help="顶背离→触发")
    ap.add_argument("--use-bear", action="store_true", default=True, help="大盘 BEAR→触发")
    ap.add_argument("--use-chop", action="store_true", default=False, help="大盘 CHOP→触发")
    ap.add_argument("--use-devslope", type=float, default=0.0,
                    help="科创50相对上证偏离 slopeDays 日斜率 <= -N → 触发（0=关闭）")
    ap.add_argument("--slope-days", type=int, default=20)
    args = ap.parse_args()

    store = load_store()
    series = build_regime_series(store, args.start, args.slope_days)

    pool = {}
    for cid, ent in store.items():
        if cid.startswith(INDEX_PREFIX):
            continue
        name = ent.get("name") or ""
        if any(w in name for w in STOP_WORDS):
            continue
        snaps = sorted(ent.get("snaps", []), key=lambda s: s["date"])
        if len(snaps) < args.min_bars:
            continue
        if float(snaps[-1].get("close") or 0) < args.min_price:
            continue
        pool[cid] = (snaps, [s["date"] for s in snaps])
    print("合格候选池: %d 只" % len(pool))

    sh = sorted(store.get("sh000001", {}).get("snaps", []), key=lambda s: s["date"])
    all_dates = [s["date"] for s in sh if args.start <= s["date"] <= args.end]
    asofs = all_dates[::args.step]
    print("入场网格: %d 个（step=%d，hold=%d，sl=%s，tp=%s）"
          % (len(asofs), args.step, args.hold, args.sl, args.tp))

    def make_turn_fn(on_transition, panic_hold):
        def f(dt):
            sig = series.get(dt) or {}
            if panic_hold and sig.get("limit") == "panic":
                return False                      # 恐慌日不砍在地板上
            if args.use_topdiv:
                if on_transition:
                    if sig.get("div") == "TOP" and sig.get("prev_div") != "TOP":
                        return True
                elif sig.get("div") == "TOP":
                    return True
            if args.use_bear:
                if on_transition:
                    if sig.get("rgm") == "BEAR" and sig.get("prev_rgm") != "BEAR":
                        return True
                elif sig.get("rgm") == "BEAR":
                    return True
            if args.use_chop and sig.get("rgm") == "CHOP":
                return True
            if args.use_devslope and sig.get("dev_slope", 0.0) <= -args.use_devslope:
                return True
            return False
        return f

    def simulate(turn_fn, only_losing):
        """同一批入场，按给定出场策略跑一遍。返回 (rets, early_n)。"""
        rets, early = [], 0
        for asof in asofs:
            for cid, (snaps, ds) in pool.items():
                i = bisect.bisect_right(ds, asof) - 1
                if i < args.min_bars - 1:
                    continue
                ei = i + 1
                if ei >= len(snaps):
                    continue
                entry = snaps[ei].get("open") or snaps[ei].get("close")
                if not entry or entry <= 0:
                    continue
                sl_p = entry * (1 + args.sl / 100.0) if args.sl < 0 else None
                tp_p = entry * (1 + args.tp / 100.0) if args.tp > 0 else None
                end = min(ei + args.hold, len(snaps))
                r = None
                for j in range(ei, end):
                    d = snaps[j]
                    o = d.get("open") or entry
                    lo = d.get("low") or o
                    hi = d.get("high") or o
                    cl = d.get("close") or o
                    last = (j == end - 1)
                    if sl_p is not None:
                        if o <= sl_p:
                            r = o / entry - 1.0
                            break
                        if lo <= sl_p:
                            r = sl_p / entry - 1.0
                            break
                    if tp_p is not None and hi >= tp_p:
                        r = tp_p / entry - 1.0
                        break
                    if (not last) and turn_fn and turn_fn(d["date"]):
                        if only_losing and cl >= entry:
                            pass                  # 赢家不砍，让利润奔跑
                        else:
                            r = cl / entry - 1.0
                            early += 1
                            break
                    if last:
                        r = cl / entry - 1.0
                        break
                if r is not None:
                    rets.append(r)
        return rets, early

    variants = [
        ("base(基线·不看大盘)", None, False),
        ("regime_all(变盘就砍)", make_turn_fn(False, False), False),
        ("regime_lose(仅亏损时砍)", make_turn_fn(False, False), True),
        ("regime_tr_lose(转折点+仅亏损)", make_turn_fn(True, False), True),
        ("regime_tr_lose_ph(+恐慌不砍)", make_turn_fn(True, True), True),
    ]
    print()
    rows, sb = [], None
    for name, fn, ol in variants:
        t0 = time.time()
        rets, early = simulate(fn, ol)
        s = stats(rets)
        rows.append((name, s, early))
        if sb is None:
            sb = s
        print("  ...%-26s 完成 (%.1fs)" % (name, time.time() - t0))

    print("\n===== 大盘环境感知出场回测（%s ~ %s）=====" % (args.start, args.end))
    print("触发条件：顶背离=%s 大盘BEAR=%s 大盘CHOP=%s 偏离斜率<=-%s"
          % (args.use_topdiv, args.use_bear, args.use_chop, args.use_devslope))
    print("模式                        | 样本   | 胜率%% | 期望%% | 盈亏比 | 提前了结%%")
    for name, s, early in rows:
        print("%-27s | n=%d | %s | %s | %s | %s"
              % (name, s["n"], s["win"], s["exp"], s["pf"],
                 round(early * 100.0 / max(1, s["n"]), 1)))
    print("\n>>> 相对基线(base 盈亏比 %s / 胜率 %s)：" % (sb["pf"], sb["win"]))
    for name, s, early in rows[1:]:
        print("    %-27s 盈亏比 %s→%s (%s)，胜率 %s→%s，期望 %s→%s"
              % (name, sb["pf"], s["pf"], "提升 ✅" if s["pf"] > sb["pf"] else "未提升",
                 sb["win"], s["win"], sb["exp"], s["exp"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
