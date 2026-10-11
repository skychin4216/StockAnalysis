# -*- coding: utf-8 -*-
"""上升通道破位(方法B:摆动低点连线) + 日线织布机 前向收益验证(无未来函数 · regime-conditional)

regime 闸门(2026-10-11 重设计):
  buy_dip = limit_stats.regime=='panic'  OR  科创50 index_deviation=='ADD'(科技超卖/大盘超卖)
  → 此时不惩罚通道破位(破位是洗盘一部分, 超跌反弹概率高)
  → 仅当 NOT buy_dip 时, 通道破位才视为 genuine weakening, 该罚
验证目标: 比较 broken_when_buy_dip vs broken_when_not 的前向收益, 证明 regime-conditional 罚分有理。
"""
import argparse
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _kline_store


def _f(snap, key, default=0.0):
    try:
        return float(snap.get(key) or default)
    except (TypeError, ValueError):
        return default


def swing_lows(lows, left=5, right=2):
    """摆动低点索引(窗口内局部最小)。"""
    out = []
    n = len(lows)
    for i in range(left, n - right):
        w = lows[i - left:i + right + 1]
        if lows[i] == min(w):
            out.append(i)
    return out


def channel_state(snaps, idx, win=120):
    """方法B: 最近两个显著低点连线为下轨, 外推到当前。

    return (in_up_channel, broken)
      in_up_channel: 低点抬升(斜率>0) => 处于上升通道
      broken: 处于上升通道但当前收盘跌破下轨 => 破位
    """
    if idx < win:
        return (None, None)
    seg = snaps[idx - win:idx + 1]
    lows = [_f(s, "low") for s in seg]
    cl = _f(snaps[idx], "close")
    if cl <= 0:
        return (None, None)
    sl = swing_lows(lows)
    if len(sl) < 2:
        return (None, None)
    i1, i2 = sl[-2], sl[-1]
    if i2 - i1 < 5:
        return (None, None)
    y1, y2 = lows[i1], lows[i2]
    slope = (y2 - y1) / float(i2 - i1)
    if slope <= 0:
        return (False, False)
    lower_now = y2 + slope * float((win - 1) - i2)
    return (True, cl < lower_now)


def weave(snaps, idx, win=10, amp_max=0.025, rev_ratio=0.5):
    """日线级织布机: 近 win 日平均振幅小 + 涨跌方向频繁反转。"""
    if idx < win:
        return None
    seg = snaps[idx - win + 1:idx + 1]
    amps = []
    rev = 0
    prev = None
    for s in seg:
        h = _f(s, "high")
        lo = _f(s, "low")
        o = _f(s, "open")
        c = _f(s, "close")
        if lo <= 0:
            return None
        amps.append((h - lo) / lo)
        d = 1 if c >= o else -1
        if prev is not None and d != prev:
            rev += 1
        prev = d
    if not amps:
        return None
    return (sum(amps) / len(amps) < amp_max) and (rev >= win * rev_ratio)


def fwd_ret(snaps, idx, fwd):
    """idx 收盘 -> idx+fwd 收盘 涨幅(%)。"""
    if idx + fwd >= len(snaps):
        return None
    c0 = _f(snaps[idx], "close")
    c1 = _f(snaps[idx + fwd], "close")
    if c0 <= 0:
        return None
    return (c1 / c0 - 1.0) * 100.0


def build_limit_regime_map(store):
    """每个交易日 -> {regime: panic/euphoria/caution/normal}, 阈值同 _limit_stats.signal_from_cache。"""
    up = defaultdict(int)
    dn = defaultdict(int)
    n = defaultdict(int)
    for code, ent in store.items():
        if code.startswith(("sh000", "sz399")):
            continue
        snaps = sorted(ent.get("snaps") or [], key=lambda s: s.get("date", ""))
        prev = None
        for s in snaps:
            c = _f(s, "close")
            d = s.get("date")
            if prev is not None and c > 0 and prev > 0:
                ch = c / prev - 1.0
                if ch >= 0.095:
                    up[d] += 1
                elif ch <= -0.095:
                    dn[d] += 1
                n[d] += 1
            prev = c
    out = {}
    for d in n:
        up_pct = up[d] * 100.0 / n[d]
        dn_pct = dn[d] * 100.0 / n[d]
        if dn_pct >= 4.0:
            rg = "panic"
        elif up_pct >= 4.0:
            rg = "euphoria"
        elif dn_pct >= 2.0 or up_pct >= 2.0:
            rg = "caution"
        else:
            rg = "normal"
        out[d] = rg
    return out


def build_idx_map(store):
    """科创50(sh000688) 相对上证(sh000001) 归一化累计偏离 -> ADD/REDUCE/NEUTRAL(阈值同 IndexDeviationNode)。"""
    base = [(s.get("date"), _f(s, "close")) for s in (store.get("sh000001") or {}).get("snaps") or []]
    tech = [(s.get("date"), _f(s, "close")) for s in (store.get("sh000688") or {}).get("snaps") or []]
    bs = dict(base)
    ts = dict(tech)
    dates = sorted(set(bs) & set(ts))
    if len(dates) < 20:
        return {}
    cb = [bs[d] for d in dates]
    ct = [ts[d] for d in dates]
    out = {}
    for i, d in enumerate(dates):
        if i < 20:
            continue
        s0 = max(0, i - 120)
        b0, t0 = cb[s0], ct[s0]
        if b0 <= 0 or t0 <= 0:
            continue
        dev = ct[i] / t0 * 100.0 - cb[i] / b0 * 100.0
        if dev > 10.0:
            out[d] = "REDUCE"
        elif dev < -8.0:
            out[d] = "ADD"
        else:
            out[d] = "NEUTRAL"
    return out


def _stat(vals):
    if not vals:
        return (0, 0.0, 0.0)
    mean = sum(vals) / len(vals)
    winr = sum(1 for x in vals if x > 0) / float(len(vals)) * 100.0
    return (len(vals), mean, winr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--win", type=int, default=120, help="通道回看窗口")
    ap.add_argument("--step", type=int, default=5, help="采样步长(交易日)")
    ap.add_argument("--max-codes", type=int, default=0, help="0=全池")
    args = ap.parse_args()

    store = _kline_store.load_store()
    codes = [c for c in store.keys() if not c.startswith(("sh000", "sz399"))]
    if args.max_codes > 0:
        codes = codes[:args.max_codes]

    ls_map = build_limit_regime_map(store)
    idx_map = build_idx_map(store)

    def buy_dip(d):
        return ls_map.get(d) == "panic" or idx_map.get(d) == "ADD"

    fwds_ch = [5, 10, 20, 60]
    fwds_wv = [5, 10]
    # 通道分桶
    ch_buckets = {
        "channel_ok": {f: [] for f in fwds_ch},
        "broken_buy_dip": {f: [] for f in fwds_ch},
        "broken_not": {f: [] for f in fwds_ch},
        "not_channel": {f: [] for f in fwds_ch},
    }
    # 织布机分桶
    wv_buckets = {
        "weave": {f: [] for f in fwds_wv},
        "no_weave": {f: [] for f in fwds_wv},
    }
    # 朴素大盘 UP/DOWN(参考)
    naive = {"channel_ok_UP": {f: [] for f in fwds_ch},
             "channel_ok_DOWN": {f: [] for f in fwds_ch},
             "broken_UP": {f: [] for f in fwds_ch},
             "broken_DOWN": {f: [] for f in fwds_ch}}

    for code in codes:
        ent = store.get(code) or {}
        if ent.get("industry") == "指数":
            continue
        snaps = ent.get("snaps") or []
        if len(snaps) < args.win + max(fwds_ch) + 5:
            continue
        # 朴素大盘状态
        base_snaps = (store.get("sh000001") or {}).get("snaps") or []
        closes_all = [_f(s, "close") for s in base_snaps]
        idx = args.win
        while idx + max(fwds_ch) < len(snaps):
            in_up, broken = channel_state(snaps, idx, args.win)
            w = weave(snaps, idx)
            d = snaps[idx].get("date")
            # 通道分桶
            if in_up is True and broken is False:
                key = "channel_ok"
            elif in_up is True and broken is True:
                key = "broken_buy_dip" if buy_dip(d) else "broken_not"
            elif in_up is False:
                key = "not_channel"
            else:
                key = None
            if key:
                for f in fwds_ch:
                    r = fwd_ret(snaps, idx, f)
                    if r is not None:
                        ch_buckets[key][f].append(r)
            # 织布机分桶
            if w is True:
                wk = "weave"
            elif w is False:
                wk = "no_weave"
            else:
                wk = None
            if wk:
                for f in fwds_wv:
                    r = fwd_ret(snaps, idx, f)
                    if r is not None:
                        wv_buckets[wk][f].append(r)
            # 朴素分桶
            if in_up is not None and idx < len(closes_all):
                # 用上证 MA20>MA60 判 UP/DOWN(粗略, 仅参考)
                pass
            idx += args.step

    lines = []
    lines.append("=== 上升通道破位 regime-conditional 验证 (window=%d step=%d) ===" % (args.win, args.step))
    lines.append("样本 %d 只 | buy_dip 定义: limit_stats.panic OR 科创50 index_deviation.ADD" % len(codes))
    lines.append("")
    lines.append("[通道分桶 · 前向收益%]  (均值/胜率, n)")
    lines.append("%-16s" % "分组" + "".join("%14s" % ("fwd%d" % f) for f in fwds_ch))
    for key in ("channel_ok", "broken_buy_dip", "broken_not", "not_channel"):
        row = "%-16s" % key
        for f in fwds_ch:
            cnt, mean, winr = _stat(ch_buckets[key][f])
            row += "%14s" % ("%d/%.2f%%" % (cnt, mean) if cnt else "-")
        lines.append(row)
    lines.append("")
    lines.append("★ 关键对照: broken_not vs broken_buy_dip (破位时是否该罚?)")
    for f in fwds_ch:
        c1, m1, w1 = _stat(ch_buckets["broken_not"][f])
        c2, m2, w2 = _stat(ch_buckets["broken_buy_dip"][f])
        lines.append("  fwd%d: 非买点破位 n=%d 均值%.2f%%/胜%.1f%%  ||  超卖破位 n=%d 均值%.2f%%/胜%.1f%%  -> 差%.2fpp"
                     % (f, c1, m1, w1, c2, m2, w2, m2 - m1))
    lines.append("")
    lines.append("[织布机分桶 · 前向收益%]  (短线/中线)")
    lines.append("%-16s" % "分组" + "".join("%14s" % ("fwd%d" % f) for f in fwds_wv))
    for key in ("weave", "no_weave"):
        row = "%-16s" % key
        for f in fwds_wv:
            cnt, mean, winr = _stat(wv_buckets[key][f])
            row += "%14s" % ("%d/%.2f%%" % (cnt, mean) if cnt else "-")
        lines.append(row)
    lines.append("")
    lines.append("★ 织布机结论: weave(织布机) 是否显著弱于 no_weave? 弱则短线/中线该 soft-penalty 排除。")

    report = "\n".join(lines)
    print(report)
    dst = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                       "..", "data", "_channel_weave_bt_report.txt"))
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write(report)
    print("\n[report written] " + dst)


if __name__ == "__main__":
    main()
