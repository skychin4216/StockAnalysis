# -*- coding: utf-8 -*-
"""A+B 对照实验（离线，信号集复用 XML trades）

A = 黄金/防御资产双轨卖出：黄金股放宽 maxHold(120/180/250) + 放宽止盈/止损；其余维持现状 9 格。
B = 买点防追高：在现状规则之上按买入日特征过滤（bias250/vol20/mom60 门槛）。
A+B = 两者叠加。

模拟器：等价 _full_cycle_backtest.simulate_trade 的 hold 分支（做T模型同款），
但用 {date: snap} 字典 O(1) 查找；窗口数据不足时以最后一根可交易日收盘了结。
"""
import bisect
import json
import os
import statistics
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "smalltools"))
from _full_cycle_backtest import load_cache, sell_rule_for, sell_rule_auto, T_UP_PCT, T_DOWN_PCT  # noqa: E402

CACHE = load_cache()
_CP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "src", "main", "assets", "backtest_params.json")
# all_dates 与 _full_cycle_backtest 同口径：全部股票 snaps 日期并集
_dts = set()
for _c, _ent in CACHE.items():
    for _s in _ent.get("snaps") or []:
        _dts.add(_s["date"])
ALL_DATES = sorted(_dts)
DATE_IDX = {d: i for i, d in enumerate(ALL_DATES)}
# 每只股票 {date: snap}
STOCK = {c: {s["date"]: s for s in (e.get("snaps") or [])} for c, e in CACHE.items()}

GOLD_KW = ("黄金",)
DEF_KW = ("银行", "电力", "水务", "高速", "公路", "煤炭", "石油", "石化", "长电", "长江电力")
GOLD_CN = {"黄金", "金钼", "赤峰", "湖南黄金", "山东黄金", "中金黄金"}


def bucket(name):
    nm = name or ""
    if any(k in nm for k in GOLD_KW) or any(k in nm for k in GOLD_CN):
        return "gold"
    if any(k in nm for k in DEF_KW):
        return "def"
    return "other"


def buy_feats(code, buy):
    """买入前 250 日窗口特征（防追高门槛用）。与 _stop_profiling.feats 同源。"""
    days = STOCK.get(code)
    if not days:
        return None
    dates_sorted = sorted(days)
    j = bisect.bisect_left(dates_sorted, buy)
    if j <= 30:
        return None
    seg = [days[dates_sorted[k]] for k in range(max(0, j - 260), j)]
    if len(seg) < 30:
        return None
    closes = [s["close"] for s in seg]
    highs = [s["high"] for s in seg]
    c0 = closes[-1]
    if c0 <= 0:
        return None
    mom = lambda n: (c0 / closes[-1 - n] - 1) * 100 if len(closes) > n and closes[-1 - n] > 0 else 0
    v20 = [(b / a - 1) * 100 for a, b in zip(closes[-21:-1], closes[-20:])]
    return dict(bias250=(c0 / (sum(closes[-250:]) / 250) - 1) * 100 if len(closes) >= 250 else None,
                mom60=mom(60), mom20=mom(20),
                vol20=statistics.pstdev(v20) if len(v20) >= 4 else None,
                dist_high20=(c0 / max(highs[-20:]) - 1) * 100)


def sim(t, rule):
    """等价 simulate_trade hold 分支；rule 为 dict(style=hold,maxHold,tp,sl,tRatio)。
    窗口不足 → 最后一根可交易日收盘了结。返回 (ret, reason)。"""
    code = t["code"]
    bi = DATE_IDX.get(t["buy"])
    if bi is None or bi + 1 >= len(ALL_DATES):
        return None
    snaps_d = STOCK.get(code)
    if not snaps_d:
        return None
    buy_snap = snaps_d.get(t["buy"])
    if not buy_snap or buy_snap["open"] <= 0:
        return None
    entry = buy_snap["open"]
    qty = 1000
    t_qty = int(qty * rule["tRatio"])
    hold_qty = qty
    cash = 0.0
    cost = qty * entry
    exit_price = exit_date = reason = None
    last_day = None
    di = bi + 1
    di_end = min(bi + 1 + rule["maxHold"], len(ALL_DATES))
    while di < len(ALL_DATES):
        d = ALL_DATES[di]
        day = snaps_d.get(d)
        if day is None:
            di += 1
            continue
        last_day = (d, day)
        value = hold_qty * day["close"] + cash
        pnl_pct = (value - cost) / cost * 100
        if rule["tp"] and pnl_pct >= rule["tp"]:
            exit_price, exit_date, reason = day["close"], d, "止盈"
            break
        if rule["sl"] and pnl_pct <= rule["sl"]:
            exit_price, exit_date, reason = day["close"], d, "止损"
            break
        hi_pct = (day["high"] / entry - 1) * 100
        lo_pct = (day["low"] / entry - 1) * 100
        if hi_pct >= T_UP_PCT and hold_qty >= t_qty:
            cash += day["high"] * t_qty
            hold_qty -= t_qty
        if lo_pct <= T_DOWN_PCT and hold_qty < qty:
            bb = min(t_qty, qty - hold_qty)
            cash -= day["low"] * bb
            hold_qty += bb
        di += 1
        if di >= di_end:
            break
    if exit_price is None:
        if last_day is None:
            return None
        exit_price, exit_date, reason = last_day[1]["close"], last_day[0], "持有到期"
    value = hold_qty * exit_price + cash
    ret = (value / cost - 1) * 100
    return ret, reason


def rule_for(period, state):
    return dict(sell_rule_for(period, state))


def load_trades(jfs, pk):
    out = []
    for jf in jfs:
        p = os.path.join(HERE, jf)
        if not os.path.exists(p):
            continue
        d = json.load(open(p, encoding="utf-8"))
        for t in (d.get("trades") or {}).get("xml", {}).get(pk) or []:
            t["_win"] = jf[:3]
            out.append(t)
    return out


def agg(trades, rules_map, label):
    """rules_map: 返回某笔 t 使用的 rule（None=跳过该笔）"""
    rets, reasons = [], []
    n_skip = 0
    for t in trades:
        rule = rules_map(t)
        if rule is None:
            n_skip += 1
            continue
        r = sim(t, rule)
        if r is None:
            n_skip += 1
            continue
        rets.append(r[0])
        reasons.append(r[1])
    n = len(rets)
    if not n:
        print("  %-46s 无样本" % label)
        return
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    from collections import Counter
    rc = Counter(reasons)
    wr = len(wins) / n * 100
    avg = sum(rets) / n
    cum = sum(rets)
    pf = sum(wins) / abs(sum(losses)) if losses and sum(losses) != 0 else float("inf")
    slr = rc.get("止损", 0) / n * 100
    print("  %-46s n=%4d 胜率%5.1f%% 均%+6.2f%% 累计%+7.1f%% 盈亏比%5.2f | 止损率%4.1f%% 止盈%4.1f%% 到期%4.1f%%"
          % (label, n, wr, avg, cum, pf, slr, rc.get("止盈", 0) / n * 100, rc.get("持有到期", 0) / n * 100))


def main():
    pk = sys.argv[1] if len(sys.argv) > 1 else "long"
    win = sys.argv[2] if len(sys.argv) > 2 else "R1R2"   # R1R2 / M / H / ALL
    if win == "R1R2":
        jfs = ["wf_R1_2324.json", "wf_R2_2526.json"]
    elif win == "M":
        jfs = ["wf_M_1923.json"]
    elif win == "H":
        jfs = ["wf_H_1518.json"]
    else:
        jfs = ["wf_H_1518.json", "wf_M_1923.json", "wf_R1_2324.json", "wf_R2_2526.json"]
    trades = load_trades(jfs, pk)
    if not trades:
        print("无 trades")
        return
    # 预取特征
    for t in trades:
        t["_feat"] = buy_feats(t["code"], t["buy"])
        t["_bk"] = bucket(t.get("name") or CACHE.get(t["code"], {}).get("name", ""))
    print("信号 %d 笔 (pk=%s, win=%s)，桶分布: gold=%d def=%d other=%d" %
          (len(trades), pk, win,
           sum(1 for t in trades if t["_bk"] == "gold"),
           sum(1 for t in trades if t["_bk"] == "def"),
           sum(1 for t in trades if t["_bk"] == "other")))

    def base(t):
        return rule_for("长线" if pk == "long" else "中线", t.get("state"))

    # ---- 现状 sanity：对照 JSON 现有 reason 分布 ----
    print("\n[0] 现状 9 格规则（离线重放）")
    agg(trades, lambda t: base(t), "baseline 全量")

    def mk(fix):
        """fix(dict): 对某些桶覆盖 rule"""
        def m(t):
            r = base(t)
            fx = fix.get(t["_bk"])
            if fx:
                nr = dict(r)
                nr.update(fx)
                return nr
            return r
        return m

    # ---- A：资产双轨（黄金放宽持有）----
    print("\n[A] 资产双轨：仅黄金股放宽，其余 baseline")
    for label, fx in [
        ("gold maxHold120 tp50 sl-12", dict(gold=dict(maxHold=120))),
        ("gold maxHold180 tp50 sl-12", dict(gold=dict(maxHold=180))),
        ("gold maxHold180 tp无 sl-15", dict(gold=dict(maxHold=180, tp=0, sl=-15))),
        ("gold maxHold250 tp无 sl-15", dict(gold=dict(maxHold=250, tp=0, sl=-15))),
        ("gold maxHold250 tp80 sl-15", dict(gold=dict(maxHold=250, tp=80, sl=-15))),
    ]:
        agg(trades, mk(fx), "A " + label)

    # ---- B：买点防追高（全量过滤，规则不变）----
    print("\n[B] 买点防追高（过滤信号，规则 baseline）")
    for label, pred in [
        ("all", lambda f: True),
        ("bias250<=25 & vol20<3.5", lambda f: f and (f["bias250"] is None or f["bias250"] <= 25) and f["vol20"] < 3.5),
        ("bias250<=20 & vol20<3.2", lambda f: f and (f["bias250"] is None or f["bias250"] <= 20) and f["vol20"] < 3.2),
        ("bias250<=20 & vol20<3.2 & mom60<=40", lambda f: f and (f["bias250"] is None or f["bias250"] <= 20) and f["vol20"] < 3.2 and f["mom60"] <= 40),
        ("bias250<=15 & vol20<3.0", lambda f: f and (f["bias250"] is None or f["bias250"] <= 15) and f["vol20"] < 3.0),
        ("bias250<=15 & vol20<3.0 & dist_high20>-8", lambda f: f and (f["bias250"] is None or f["bias250"] <= 15) and f["vol20"] < 3.0 and f["dist_high20"] > -8),
    ]:
        def mm(t, pred=pred):
            return base(t) if pred(t["_feat"]) else None
        agg(trades, mm, "B " + label)

    # ---- A+B ----
    print("\n[A2] 防御资产扩展 + 低波动自动归类")
    def mm2(t, low_vol, buckets):
        r = base(t)
        if t["_bk"] in buckets or (low_vol and t["_feat"] and (t["_feat"]["vol20"] or 99) < low_vol):
            r = dict(r, maxHold=250, tp=0, sl=-15)
        return r
    agg(trades, lambda t: mm2(t, None, {"gold", "def"}), "A2 gold+def放宽250无tp/-15")
    agg(trades, lambda t: mm2(t, 2.4, set()), "A2 全量vol20<2.4放宽250无tp/-15")
    agg(trades, lambda t: mm2(t, 2.8, set()), "A2 全量vol20<2.8放宽250无tp/-15")

    print("\n[A+B] 黄金放宽(180/无tp/-15) + 防追高(bias250<=20&vol20<3.2)")

    def comb(t):
        if not (t["_feat"] and t["_feat"]["vol20"] < 3.2 and
                (t["_feat"]["bias250"] is None or t["_feat"]["bias250"] <= 20)):
            return None
        r = base(t)
        if t["_bk"] == "gold":
            r = dict(r, maxHold=180, tp=0, sl=-15)
        return r
    agg(trades, comb, "A+B")

    print("\n[黄金桶细分对照]")
    golds = [t for t in trades if t["_bk"] == "gold"]
    agg(golds, lambda t: base(t), "  gold baseline(现状40d)")
    agg(golds, lambda t: dict(base(t), maxHold=250, tp=0, sl=-15), "  gold 放宽250d无止盈")

    # ---- 官方落地验证：sell_rule_auto（backtest_params.json lowVol 档）----
    print("\n[官方落地] sell_rule_auto 低波动自动分档（回放路径一致）")
    n_lv = 0

    def official(t):
        nonlocal n_lv
        snaps_d = STOCK.get(t["code"])
        if not snaps_d:
            return base(t)
        sl = [snaps_d[d] for d in sorted(snaps_d)]
        r = sell_rule_auto("长线", t.get("state"), sl, t["buy"])
        if r.get("maxHold", 0) > 40:
            n_lv += 1
        return r
    agg(trades, official, "official auto 全量")
    print("  lowVol 档命中信号数: %d / %d (%.1f%%)" % (n_lv, len(trades), n_lv / len(trades) * 100))


if __name__ == "__main__":
    main()
