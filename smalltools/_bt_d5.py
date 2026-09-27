# -*- coding: utf-8 -*-
"""D+5 正增长短线交易体系 —— 全覆盖 walk-forward 回测（2020 → 今）。

口径严格对齐 `E:\\Android\\选股思路\\D5正增长短线交易体系.md`：
  · 成功 = D+5 收盘**净收益 > +1%**（扣 0.2% 摩擦，文档 §1.1）
  · 分层：大盘闸 → 板块(前10取前3) → 个股(趋势+缩量回调) → 买点(止跌K+次日放量阳) → D+5 纪律卖出
  · 大盘闸不合格当日**不新开仓**（文档 §4.1 空仓触发）

用法：
  python smalltools/_bt_d5.py                      # 周度锚点，2020→今
  python smalltools/_bt_d5.py --anchor monthly
  python smalltools/_bt_d5.py --set maxPullbackRatio=0.4 --set breadthMin=0.45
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
from _kline_store import load_store                      # noqa: E402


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
    """从交易日历里挑锚点：weekly=每周首个交易日，monthly=每月首个交易日。"""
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


def run(args):
    p = dict(d5.DEF)
    for kv in args.set or []:
        if "=" in kv:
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

    cache = load_store()
    idx_snaps = (cache.get(d5.IDX_CODE) or {}).get("snaps") or []
    if not idx_snaps:
        print("指数数据缺失，无法回测")
        return
    dates = [s["date"] for s in idx_snaps]
    dates = [d for d in dates if args.start <= d <= args.end]
    anchors = _anchors(dates, args.anchor)

    code2sec, sec2codes = _load_sector_maps()
    pool = [c for c in cache if _is_stock(c)]
    # 预取每个代码的日期序列，便于二分定位锚点下标
    cdates = {c: [s["date"] for s in (cache[c].get("snaps") or [])] for c in pool}

    trades, skipped_days = [], 0
    for a in anchors:
        ok, _ = d5.market_env(cache, a, breadth_codes=pool, p=p)
        if not ok:
            skipped_days += 1
            continue
        ranked = d5.sector_rank(cache, a, sec2codes, p=p) if sec2codes else []
        hot = set()
        for sec, _m in ranked[:p["maxSectors"]]:
            hot.update(d5.norm(c) for c in sec2codes.get(sec, []))

        # 20日涨幅分位阈值（全池）
        gains = []
        for c in pool:
            dts = cdates[c]
            i = _bisect_right(dts, a) - 1
            if i < 25:
                continue
            sn = cache[c]["snaps"][:i + 1]
            g = d5.gain20(sn)
            if g is not None:
                gains.append(g)
        if len(gains) < 20:
            continue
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
            if g is None or g < thr or g > p["maxGain20"]:
                continue
            # 流动性：成交额 = close × volume(手) × 100
            if d5._c(upto[-1]) * d5._v(upto[-1]) * 100 < p["minAmount"]:
                continue
            if not d5.trend_ok(upto, p=p):
                continue
            if not d5.pullback_ok(upto, p=p):
                continue
            # ④ 止跌K线（锚点日 T）
            if not d5.is_stop_fall_kline(sn[i - 1], sn[i]):
                continue
            mode = p.get("entryMode", "t1_close")
            if mode == "t_close":
                # 止跌K线日尾盘低吸（买在回调低点，不追确认阳线）
                entry_idx, entry = i, d5._c(sn[i])
            elif mode == "t1_open":
                # 次日不高开就买（§6 简化版）：开盘价买入，仅要求高开 ≤ maxGapUp
                nxt = sn[i + 1]
                if d5._c(sn[i]) > 0 and d5._o(nxt) > d5._c(sn[i]) * (1 + p["maxGapUp"] / 100.0):
                    continue
                entry_idx, entry = i + 1, d5._o(nxt)
            else:
                # 次日放量阳线确认 → 收盘买入（§4.4）
                if not d5.confirm_day(sn[i], sn[i + 1], p=p):
                    continue
                entry_idx, entry = i + 1, d5._c(sn[i + 1])
            if entry <= 0:
                continue
            r = d5.simulate_d5(sn, entry_idx, entry, p=p)
            trades.append(dict(code=c, name=cache[c].get("name") or c,
                               sig=a, buy=dts[entry_idx], entry=entry,
                               ret=r["ret"], days=r["days"], reason=r["reason"]))

    n = len(trades)
    if n == 0:
        print("无信号（大盘闸跳过 %d 个锚点 / 共 %d 锚点）" % (skipped_days, len(anchors)))
        return
    wins = [t for t in trades if t["ret"] > 1.0]           # 文档口径：净收益 > +1%
    wr = len(wins) / n * 100
    avg = sum(t["ret"] for t in trades) / n
    aw = sum(t["ret"] for t in wins) / len(wins) if wins else 0.0
    loss = [t for t in trades if t["ret"] <= 1.0]
    al = abs(sum(t["ret"] for t in loss) / len(loss)) if loss else 0.0
    pf = aw / al if al else float("inf")
    hold = sum(t["days"] for t in trades) / n
    reasons = {}
    for t in trades:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1

    res = dict(anchors=len(anchors), skipped=skipped_days, n=n, win_rate=round(wr, 1),
               avg=round(avg, 2), avg_win=round(aw, 2), avg_loss=round(-al, 2),
               pf=round(pf, 2), hold_days=round(hold, 1), reasons=reasons, params=p)
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
        return
    print("=" * 78)
    print("D+5 短线体系回测  %s → %s  锚点=%s" % (args.start, args.end, args.anchor))
    print("=" * 78)
    print("大盘闸跳过锚点   %d / %d" % (skipped_days, len(anchors)))
    print("交易笔数         %d" % n)
    print("胜率(净>+1%%)     %.1f%%   ← 目标 ≥60%%" % wr)
    print("平均净收益       %+.2f%%" % avg)
    print("平均盈利/亏损    %+.2f%% / %.2f%%" % (aw, -al))
    print("盈亏比           %.2f" % pf)
    print("平均持仓天数     %.1f" % hold)
    print("离场原因分布     %s" % json.dumps(reasons, ensure_ascii=False))
    print("-" * 78)
    for k in ("breadthMin", "maxSectors", "gainPercentile", "maxGain20",
              "maxPullbackRatio", "volShrink", "stopLoss", "tp1", "tp2", "maxGapUp"):
        print("  %-18s %s" % (k, p[k]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--anchor", default="weekly", choices=["weekly", "monthly"])
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--end", default="2026-09-27")
    ap.add_argument("--set", action="append", help="覆盖参数，如 --set maxPullbackRatio=0.4")
    ap.add_argument("--json", action="store_true")
    run(ap.parse_args())


if __name__ == "__main__":
    main()
