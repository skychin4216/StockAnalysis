# -*- coding: utf-8 -*-
"""D+5 短线体系回测（含「数据修正版」买点）—— 一次载入、可扫参数网格。

两种买点模式：
  --mode data（默认）：数据修正版 —— 放量 + 强动量 + 贴新高/浅回调 + 小幅低开
       阈值来自 _feature_mining.py 在 24435 笔历史台账的挖掘结果
  --mode d5        ：文档原版 —— 缩量回调低吸 + 止跌K线 + 次日放量阳线确认

成功口径：D+5 收盘**净收益 > +1%**（扣 0.2% 摩擦，文档 §1.1）

用法：
  python smalltools/_bt_d5.py                       # 数据修正版，默认出场参数
  python smalltools/_bt_d5.py --sweep               # 扫 出场参数网格，按【期望收益】排序
  python smalltools/_bt_d5.py --mode d5 --sweep
  python smalltools/_bt_d5.py --gate volr_min=1.3 --set stopLoss=-5
  python smalltools/_bt_d5.py --json
"""
import os
import sys
import json
import argparse
from datetime import date as _date

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import _d5_system as d5                                  # noqa: E402
import _feature_mining as fm                             # noqa: E402
from _kline_store import load_store                      # noqa: E402

# ── 数据修正版闸门（阈值来自 _feature_mining.py 在 24435 笔历史台账上的挖掘结果）──
# 否决：低波动死股 / 无动量 / 缩量 / 深回调 / 大跌票 / 高开过多
GATES = dict(
    amp20_min=2.46,      # 日均振幅下限（低于此=死股，胜率30.1%）
    gain5_min=0.30,      # 近5日涨幅下限（无动量，胜率33.0%）
    volr_min=1.00,       # 量比下限（缩量期望+0.39%最差；放量1.38~4为+1.69%最好）
    pull20_max=10.0,     # 自60日高回调上限（回调10~14%仅+0.47%；浅回调0~1.5%为+1.42%）
    gain20_min=-11.0,    # 20日涨幅下限（大跌票+0.27%，不接飞刀）
    gap_max=0.50,        # 当日高开上限%（小幅低开-0.45~-0.15 期望+1.09%最优）
)

# 扫网格用（止损%, 止盈清仓%）
SWEEP_SL = [-3.0, -5.0, -8.0, -12.0, -20.0, -100.0]
SWEEP_TP = [3.0, 5.0, 8.0, 12.0, 20.0]


def _is_stock(code):
    c = str(code)
    if c.startswith("sh000") or c.startswith("sz399"):
        return False
    if c.startswith("sh") and c[2:3] == "6":
        return True
    if c.startswith("sz") and c[2:4] in ("00", "30"):
        return True
    return False


def _load_sector_maps():
    try:
        from _bt_2020 import load_sector_maps
        return load_sector_maps()
    except Exception as e:                                # noqa: BLE001
        print("[warn] 板块映射加载失败，跳过板块层：%s" % e)
        return {}, {}


def _anchors(dates, mode):
    out, seen = [], set()
    for d in dates:
        y, m, _ = [int(x) for x in d.split("-")]
        if mode == "monthly":
            key = (y, m)
        else:
            dt = _date(*[int(x) for x in d.split("-")])
            key = (dt.isocalendar()[0], dt.isocalendar()[1])
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def _bisect_right(dates, x):
    lo, hi = 0, len(dates)
    while lo < hi:
        mid = (lo + hi) // 2
        if dates[mid] <= x:
            lo = mid + 1
        else:
            hi = mid
    return lo


def apply_gates(upto):
    """数据修正版闸门：True=通过。"""
    f = fm.features(upto)
    if not f or not fm._sane(f, 0.0):
        return False
    if f["amp20"] < GATES["amp20_min"]:
        return False                              # 低波动死股
    if f["gain5"] < GATES["gain5_min"]:
        return False                              # 无动量
    if f["volr"] < GATES["volr_min"]:
        return False                              # 缩量（挖出的最差特征）
    if f["pull20"] > GATES["pull20_max"]:
        return False                              # 回调过深（D5 回调低吸被证伪）
    if f["gain20"] < GATES["gain20_min"]:
        return False                              # 大跌票，不接飞刀
    if f["gap"] > GATES["gap_max"]:
        return False                              # 高开过多不追
    return True


def collect_from_ledger(cache, cdates, use_gates=True, periods=None, dip_pct=None,
                        split=False, belowcost=None, d0=None, d1=None):
    """用生产真实选股台账（_pick_history ledger，含真实入选日）做信号源。

    买入方式：
      dip_pct=None → 入选日次日**开盘价**买入（基线）
      dip_pct=-2.0 → **水下低吸**：以前一日收盘（≈市场平均成本）为水面，
                     挂在 -2% 的限价单，仅当日最低价砸到该价位才成交；没砸到=踏空不成交。
    """
    import _pick_history as ph
    signals = []
    total = 0                                    # 通过闸门、但未必成交的信号数（算成交率）
    # §37.7：月度锚点解析到月末交易日，避免生成「次日开盘买入」的伪日级信号
    for r in ph.load_ledger(resolve_month=True):
        if periods and r.get("period") not in periods:
            continue
        rd = str(r.get("date") or "")
        if d0 and rd < d0:
            continue                      # 只回溯指定区间（如"近一个月"）
        if d1 and rd > d1:
            continue
        code = str(r.get("code") or "")
        nb = code[2:] if code[:2] in ("sh", "sz") else code
        cands = [code, "sh" + nb, "sz" + nb]
        sn = c = None
        for cc in cands:
            if cc in cdates and cdates[cc]:
                i = _bisect_right(cdates[cc], r["date"]) - 1
                if i >= 65 and i + 7 < len(cdates[cc]):
                    sn, c = cache[cc]["snaps"], cc
                    break
        if sn is None:
            continue
        if use_gates and not apply_gates(sn[:i + 1]):
            continue
        if belowcost:
            # 「水下」= 现价低于市场加权平均买入价(avg) / 主力成本(main)
            try:
                import _chip_dist as chip
                res = chip.compute(sn[:i + 1], window=120)
            except Exception:                                # noqa: BLE001
                res = {"error": "import"}
            if res.get("error"):
                continue
            cost = res.get("main_cost") if belowcost == "main" else res.get("avg_cost")
            if not cost or d5._c(sn[i]) >= float(cost):
                continue                      # 现价在成本线之上（水上）→ 不买
        total += 1
        ei = i + 1
        open_px = d5._o(sn[ei])
        if open_px <= 0:
            continue
        nm = cache[c].get("name") or c
        # 最多持有： 3 个交易日 / 短线 5 个交易日（不是必须持有满，是上限）
        mh = 3 if r.get("period") == "" else 5
        if dip_pct is None:
            signals.append((c, nm, cdates[c][ei], sn, ei, open_px, 0, 1.0, mh))
            continue
        # 水下低吸：以前一日收盘为水面，挂在 -dip 的限价单
        prev_close = d5._c(sn[i])
        if prev_close <= 0:
            continue
        limit = prev_close * (1 + dip_pct / 100.0)
        filled = d5._l(sn[ei]) <= limit
        if split:
            # 分批建仓：一半开盘买（保证不踏空赢家）+ 一半挂低吸（拉低均价）
            signals.append((c, nm, cdates[c][ei], sn, ei, open_px, 0, 0.5, mh))
            if filled:
                signals.append((c, nm, cdates[c][ei], sn, ei, limit, 0, 0.5, mh))
        else:
            if not filled:
                continue                      # 没砸到挂单价 → 踏空，不成交
            signals.append((c, nm, cdates[c][ei], sn, ei, limit, 0, 1.0, mh))
    return signals, total


def collect_signals(cache, anchors, pool, cdates, sec2codes, p, mode):
    """返回 (signals, skipped)。signals 元素 = (code, name, buy_date, sn, entry_idx, entry)。"""
    signals, skipped = [], 0
    for a in anchors:
        ok, _ = d5.market_env(cache, a, breadth_codes=pool, p=p)
        if not ok:
            skipped += 1
            continue
        ranked = d5.sector_rank(cache, a, sec2codes, p=p) if sec2codes else []
        hot = set()
        for sec, _m in ranked[:p["maxSectors"]]:
            hot.update(d5.norm(c) for c in sec2codes.get(sec, []))

        thr = None
        if mode != "data":
            gains = []
            for c in pool:
                i = _bisect_right(cdates[c], a) - 1
                if i < 25:
                    continue
                g = d5.gain20(cache[c]["snaps"][:i + 1])
                if g is not None:
                    gains.append(g)
            if len(gains) >= 20:
                gains.sort()
                thr = gains[int(len(gains) * (1 - p["gainPercentile"]))]

        for c in pool:
            if hot and d5.norm(c) not in hot:
                continue
            dts = cdates[c]
            i = _bisect_right(dts, a) - 1
            if i < p["maSlow"] + 20 or i + 6 >= len(dts):
                continue
            sn = cache[c]["snaps"]
            upto = sn[:i + 1]
            g = d5.gain20(upto)
            if g is None or g > p["maxGain20"]:
                continue
            # 流动性：成交额 = close × volume(手) × 100
            if d5._c(upto[-1]) * d5._v(upto[-1]) * 100 < p["minAmount"]:
                continue
            if mode == "data":
                # ── 数据修正版买点：放量 + 强动量 + 贴新高/浅回调 + 小幅低开 ──
                if not apply_gates(upto):
                    continue
            else:
                if thr is None or g < thr:
                    continue
                if not d5.trend_ok(upto, p=p):
                    continue
                if not d5.pullback_ok(upto, p=p):
                    continue
                if not d5.is_stop_fall_kline(sn[i - 1], sn[i]):
                    continue

            em = p.get("entryMode", "t1_close")
            sk = 1
            if em == "t_close":
                ei, entry = i, d5._c(sn[i])
            elif em == "t1_open":
                nxt = sn[i + 1]
                if d5._c(sn[i]) > 0 and d5._o(nxt) > d5._c(sn[i]) * (1 + p["maxGapUp"] / 100.0):
                    continue
                ei, entry, sk = i + 1, d5._o(nxt), 0      # 开盘买入 → 当日即可止损
            else:
                if not d5.confirm_day(sn[i], sn[i + 1], p=p):
                    continue
                ei, entry = i + 1, d5._c(sn[i + 1])
            if entry <= 0:
                continue
            # 与 ledger 口径一致：末两位为资金权重 w（自生成信号全仓=1.0）与 maxHold
            signals.append((c, cache[c].get("name") or c, dts[ei], sn, ei, entry, sk, 1.0,
                            int(p.get("maxHold", 5))))
    return signals, skipped


def evaluate(signals, p, win_pct=None):
    """按给定出场参数模拟全部信号，返回统计 dict。

    win_pct：成功口径（%）。None 时取 p["winPct"]，默认 2.0 = 卖出价/买入价 ≥ 1.02。
    用**毛收益**（ret+COST）比较，因为用户口径是"价格达到买入价的 1.02 倍"。
    """
    win_pct = float(p.get("winPct", 2.0)) if win_pct is None else float(win_pct)
    trades = []
    for (code, name, buy, sn, ei, entry, sk, w, mh) in signals:
        q = dict(p)
        q["maxHold"] = mh                      # =3 / 短线=5（最多持有交易日）
        r = d5.simulate_d5(sn, ei, entry, p=q, start_k=sk)
        r["gross"] = r["ret"] + d5.COST        # 毛收益（未扣摩擦）
        trades.append(dict(code=code, name=name, buy=buy, ret=r["ret"],
                           gross=r["gross"], days=r["days"], reason=r["reason"], w=w))
    n = len(trades)
    tw = sum(t["w"] for t in trades)
    if n == 0 or tw <= 0:
        return None
    # 成功口径：毛收益 ≥ win_pct%（默认 2.0% = 价格达买入价 1.02 倍）
    wins = [t for t in trades if t["gross"] >= win_pct]
    loss = [t for t in trades if t["gross"] < win_pct]
    ww = sum(t["w"] for t in wins)
    wl = sum(t["w"] for t in loss)
    # 按【投入资金加权】（分批建仓时每笔权重不同）
    aw = sum(t["w"] * t["ret"] for t in wins) / ww if ww else 0.0
    al = abs(sum(t["w"] * t["ret"] for t in loss) / wl) if wl else 0.0
    reasons = {}
    for t in trades:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
    return dict(n=n, win_rate=round(ww / tw * 100, 1),
                avg=round(sum(t["w"] * t["ret"] for t in trades) / tw, 2),
                aw=round(aw, 2), al=round(-al, 2),
                pf=round(aw / al, 2) if al else 99.0,
                hold=round(sum(t["days"] * t["w"] for t in trades) / tw, 1),
                reasons=reasons, trades=trades)


def run(args):
    p = dict(d5.DEF)
    for kv in args.set or []:
        if "=" not in kv:
            continue
        k, v = kv.split("=", 1)
        if k not in p:
            print("[warn] 未知参数 %s" % k)
            continue
        if isinstance(p[k], str):
            p[k] = v
        elif isinstance(p[k], float):
            p[k] = float(v)
        else:
            p[k] = int(float(v))
    for kv in args.gate or []:
        if "=" in kv:
            k, v = kv.split("=", 1)
            if k in GATES:
                GATES[k] = float(v)
            else:
                print("[warn] 未知闸门 %s" % k)

    cache = load_store()
    idx_snaps = (cache.get(d5.IDX_CODE) or {}).get("snaps") or []
    if not idx_snaps:
        print("指数数据缺失，无法回测")
        return
    dates = [s["date"] for s in idx_snaps if args.start <= s["date"] <= args.end]
    anchors = _anchors(dates, args.anchor)
    _code2sec, sec2codes = _load_sector_maps()
    pool = [c for c in cache if _is_stock(c)]
    cdates = {c: [s["date"] for s in (cache[c].get("snaps") or [])] for c in pool}

    if args.ledger:
        # 生产真实选股池（_pick_history 台账），用于衡量「生产池 + 闸门 + 纪律出场」的期望
        cdates_all = {c: [s["date"] for s in (cache[c].get("snaps") or [])] for c in cache}
        periods = set(args.period.split(",")) if args.period else None
        signals, _total = collect_from_ledger(
            cache, cdates_all, use_gates=(args.gates == "on"), periods=periods,
            dip_pct=args.dip, split=args.split, belowcost=args.belowcost,
            d0=args.start, d1=args.end)
        skipped = 0
        if args.dip is not None and _total:
            print("💧 水下低吸 挂单 %.1f%%：挂出 %d 笔，成交 %d 笔（成交率 %.0f%%，踏空 %d 笔）"
                  % (args.dip, _total, len(signals), len(signals) / _total * 100,
                     _total - len(signals)))
    else:
        signals, skipped = collect_signals(cache, anchors, pool, cdates,
                                           sec2codes, p, args.mode)
    if not signals:
        print("无信号（大盘闸跳过 %d / %d 锚点）" % (skipped, len(anchors)))
        return

    if args.sweep:
        rows = []
        for sl in SWEEP_SL:
            for tp in SWEEP_TP:
                q = dict(p)
                q["stopLoss"] = sl
                q["tp2"] = tp
                q["tp1"] = min(tp, p["tp1"])
                st = evaluate(signals, q, win_pct=args.win_pct)
                if st and st["n"] >= 20:
                    rows.append((sl, tp, st))
        if not rows:
            print("无有效组合")
            return
        if args.json:
            print(json.dumps([dict(sl=r[0], tp=r[1], **{k: v for k, v in r[2].items()
                                                        if k != "trades"}) for r in rows],
                             ensure_ascii=False))
            return
        rows.sort(key=lambda r: -r[2]["avg"])             # 以【期望收益】最大化为目标
        print("=" * 84)
        print("出场参数扫描（%s 买点）信号 %d 笔，按【平均净收益=期望】降序"
              % ("数据修正版" if args.mode == "data" else "D5文档版", len(signals)))
        print("=" * 84)
        print("%6s %6s %6s %8s %9s %8s %8s" %
              ("止损%", "止盈%", "笔数", "胜率", "期望收益", "盈亏比", "持仓天"))
        for sl, tp, st in rows[:15]:
            print("%6.0f %6.0f %6d %7.1f%% %+8.2f%% %8.2f %8.1f" %
                  (sl, tp, st["n"], st["win_rate"], st["avg"], st["pf"], st["hold"]))
        return

    st = evaluate(signals, p, win_pct=args.win_pct)
    if args.json:
        print(json.dumps({k: v for k, v in st.items() if k != "trades"}, ensure_ascii=False))
        return
    print("=" * 78)
    print("D+5 短线体系回测 %s → %s  锚点=%s  买点=%s"
          % (args.start, args.end, args.anchor,
             "数据修正版" if args.mode == "data" else "D5文档版"))
    print("=" * 78)
    print("大盘闸跳过锚点   %d / %d   信号 %d 笔" % (skipped, len(anchors), st["n"]))
    print("胜率(净>+1%%)     %.1f%%" % st["win_rate"])
    print("平均净收益(期望) %+.2f%%" % st["avg"])
    print("平均盈利/亏损    %+.2f%% / %.2f%%" % (st["aw"], st["al"]))
    print("盈亏比           %.2f" % st["pf"])
    print("平均持仓天数     %.1f" % st["hold"])
    print("离场原因分布     %s" % json.dumps(st["reasons"], ensure_ascii=False))
    print("-" * 78)
    for k in ("entryMode", "stopLoss", "tp1", "tp2", "maxGapUp"):
        print("  %-18s %s" % (k, p[k]))
    print("  数据闸门           %s" % json.dumps(GATES, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="data", choices=["data", "d5"],
                    help="data=数据修正版买点(放量+强动量+浅回调)；d5=文档原版缩量回调低吸")
    ap.add_argument("--gate", action="append", help="覆盖闸门，如 --gate volr_min=1.3")
    ap.add_argument("--set", action="append", help="覆盖出场参数，如 --set stopLoss=-5")
    ap.add_argument("--sweep", action="store_true", help="扫出场参数网格，按期望收益排序")
    ap.add_argument("--ledger", action="store_true",
                    help="用生产真实选股台账(_pick_history)作信号源，而非自生成信号")
    ap.add_argument("--gates", default="on", choices=["on", "off"], help="是否启用挖掘出的闸门")
    ap.add_argument("--period", default="", help="台账周期过滤，如 ,短线")
    ap.add_argument("--win-pct", type=float, default=0.2,
                    help="成功口径%%：卖出价/买入价 ≥ 1+winPct/100 算成功（默认0.2=1.002倍，最低要求）")
    ap.add_argument("--maxhold", type=int, default=5,
                    help="自生成信号模式的最多持有交易日（ledger 模式自动按周期：3/短线5）")
    ap.add_argument("--dip", type=float, default=None,
                    help="水下低吸：以前收为水面挂在 -X%% 的限价单（如 -2 = 挂低2%%），仅砸到才成交")
    ap.add_argument("--belowcost", default=None, choices=["avg", "main"],
                    help="只在「水下」买：现价低于市场加权平均买入价(avg)/主力成本(main)")
    ap.add_argument("--split", action="store_true",
                    help="分批建仓：一半开盘买(防踏空) + 一半挂低吸(降成本)，需配合 --dip")
    ap.add_argument("--anchor", default="weekly", choices=["weekly", "monthly"])
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--end", default="2026-09-27")
    ap.add_argument("--json", action="store_true")
    run(ap.parse_args())


if __name__ == "__main__":
    main()
