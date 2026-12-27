# -*- coding: utf-8 -*-
"""588170 反T 73 笔「超时/卖飞」逐笔归因审计（2026-12-27）。

基准口径与 t_time_opt_588170.py / t_micro_588170.json 完全一致：
  step=0.01, lot=20000, 锚=09:30 开盘, 高抛=锚+0.005, 近价买回=卖价-0.005,
  MAX_CHASE=0（绝不高于卖价追回）, TIMEOUT_MIN=90, CUTOFF_HM=1440。

逐笔回答：
  1) 当天大盘（上证/科创50）涨跌与背离，是否符合「尾盘加回」；
  2) 卖出点是不是当天高点，高点之后有没有下跌；
  3) 下跌了为什么没买回（幅度不足 / 跌得太晚 / 禁止追高）；
  4) 现行 qmt_order_monitor 的「+0.5% 认错买回 / 截止市价买回」能挽回多少。

产物：data/stats_archive/t_588170_expired_audit.json
用法：python smalltools/bt/t_588170_expired_audit.py
"""
from __future__ import print_function

import collections
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for p in (TOOLS, ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from bt import t_time_opt_588170 as BASE   # noqa: E402
from kline import kline_store as K         # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_expired_audit.json")
STEP, LOT, DELTA = 0.01, 20000, 0.005
STOP_UP_PCT = 0.5                           # 生产强次日/满仓滚动认错阈值


def _wall_min(hm):
    return (hm // 100) * 60 + (hm % 100)


def _hm_str(hm):
    return "%02d:%02d" % (hm // 100, hm % 100)


def _index_chg():
    st = K.load_store()
    out = {}
    for code, key in (("sh000001", "sh"), ("sh000688", "kc")):
        sn = [(str(s.get("date"))[:10], float(s["close"]))
              for s in ((st.get(code) or {}).get("snaps") or []) if s.get("close")]
        out[key] = {sn[i][0]: round((sn[i][1] / sn[i - 1][1] - 1) * 100, 2)
                    for i in range(1, len(sn))}
    return out


def load_sh_minute():
    """上证指数分钟 DAT（存在则按日缓存，仅近 22 日）。"""
    import datetime
    import struct
    p = os.path.join(os.environ.get("QMT_HOME", r"D:/QMT"), "datadir", "SH", "60", "000001.DAT")
    if not os.path.isfile(p):
        return {}
    data = open(p, "rb").read()
    n = (len(data) - 8) // 64
    ep = datetime.datetime(1970, 1, 1)
    by = collections.defaultdict(dict)
    for i in range(n):
        t, o, h, l, c = struct.unpack_from("<5i", data, 8 + i * 64)
        dt = ep + datetime.timedelta(seconds=t + 8 * 3600)
        hm = dt.hour * 100 + dt.minute
        if hm < 930 or hm > 1500:
            continue
        by[dt.strftime("%Y-%m-%d")][hm] = c / 1000.0
    return by


def _regime(sh, kc):
    if sh > 0.3 and kc > 0.3:
        return "齐涨(上证>+0.3% 科创>+0.3%)"
    if sh < -0.3 and kc < -0.3:
        return "齐跌(上证<-0.3% 科创<-0.3%)"
    if kc > 0.3 and sh <= 0.3:
        return "科创强/上证弱(结构分化)"
    if sh > 0.3 and kc <= 0.3:
        return "上证强/科创弱"
    return "窄幅震荡"


def main():
    days = BASE.load_minute_days()
    idx = _index_chg()
    sh_min = load_sh_minute()
    rows = []
    for day, bars in days:
        tr, _ = BASE.sim_day(bars, 0, STEP, LOT)
        hi = max(b["h"] for b in bars)
        hi_i = max(range(len(bars)), key=lambda i: bars[i]["h"])
        hi_hm = bars[hi_i]["hm"]
        day_o, day_c = bars[0]["o"], bars[-1]["c"]
        sh, kc = idx["sh"].get(day, 0.0), idx["kc"].get(day, 0.0)
        smin = sh_min.get(day) or {}
        sh_tail = round((smin[max(k for k in smin if k >= 1400)] /
                         smin[min(k for k in smin if k >= 1400)] - 1) * 100, 2) if (
            smin and any(k >= 1400 for k in smin) and any(k <= 1400 for k in smin)) else None
        for x in tr:
            if not x["expired"]:
                continue
            sell_i = next(i for i, b in enumerate(bars) if b["hm"] == x["sell_hm"])
            aft = bars[sell_i + 1:]
            rb = round(x["sell_px"] - DELTA, 3)
            aft_lo = min((b["l"] for b in aft), default=x["sell_px"])
            aft_hi = max((b["h"] for b in aft), default=x["sell_px"])
            hit_rb = next((b["hm"] for b in aft if b["l"] <= rb), None)
            hit_stop = next((b["hm"] for b in aft
                             if b["h"] >= round(x["sell_px"] * (1 + STOP_UP_PCT / 100), 3)), None)
            mins_held = _wall_min(x["buy_hm"]) - _wall_min(x["sell_hm"])
            reason = ("90分钟超时未回落至买回价" if mins_held >= 90 and x["buy_hm"] < 1440
                      else "14:40截止未买回" if x["buy_hm"] >= 1440 else "其它")
            # 现行生产规则模拟：+0.5% 认错买回 / 超时或14:40 按市价买回
            stop_px = round(x["sell_px"] * (1 + STOP_UP_PCT / 100), 3)
            cur_px = x["buy_px"]
            fee = x["fee"]
            if hit_stop is not None:
                prod_px = max(stop_px, round(x["sell_px"] * 1.002, 3))
                prod_rule = "+0.5%%认错买回@%s" % _hm_str(hit_stop)
                prod_pnl = (x["sell_px"] - prod_px) * LOT - fee
            else:
                prod_px = round(cur_px * 1.003, 3)
                prod_rule = "截止/超时市价买回"
                prod_pnl = (x["sell_px"] - prod_px) * LOT - fee
            rows.append({
                "date": day, "sell_hm": _hm_str(x["sell_hm"]), "sell_px": x["sell_px"],
                "rb_px": rb, "cut_hm": _hm_str(x["buy_hm"]), "cut_px": x["buy_px"],
                "mins_held": mins_held, "pnl": x["pnl"], "fee": fee,
                "sh_chg": sh, "kc_chg": kc, "regime": _regime(sh, kc), "sh_tail_1400_pct": sh_tail,
                "day_high": hi, "day_high_hm": _hm_str(hi_hm),
                "sell_is_day_high_within_1tick": abs(x["sell_px"] - hi) <= 0.001,
                "day_high_after_sell": hi_hm > x["sell_hm"],
                "sell_to_dayhigh_pct": round((hi / x["sell_px"] - 1) * 100, 3),
                "after_low": aft_lo, "after_high": aft_hi,
                "after_fell_below_sell": aft_lo < x["sell_px"],
                "after_hit_rb": hit_rb is not None,
                "after_hit_rb_hm": _hm_str(hit_rb) if hit_rb is not None else None,
                "rb_late_min": (_wall_min(hit_rb) - 90) if (
                    hit_rb is not None and (_wall_min(hit_rb) - _wall_min(x["sell_hm"])) > 90) else None,
                "after_hit_stop_up05": hit_stop is not None,
                "close_vs_sell_pct": round((day_c / x["sell_px"] - 1) * 100, 3),
                "no_buyback_reason": reason,
                "prod_rule": prod_rule, "prod_pnl": round(prod_pnl, 2),
                "prod_vs_base": round(prod_pnl - x["pnl"], 2),
            })

    neg = [r for r in rows if r["pnl"] <= 0]
    pos = [r for r in rows if r["pnl"] > 0]
    by_regime = {}
    for r in rows:
        g = by_regime.setdefault(r["regime"], {"n": 0, "pnl": 0.0, "prod_pnl": 0.0,
                                               "tail_1400_n": 0, "tail_1400_up": 0})
        g["n"] += 1
        g["pnl"] += r["pnl"]
        g["prod_pnl"] += r["prod_pnl"]
        if r["sh_tail_1400_pct"] is not None:
            g["tail_1400_n"] += 1
            g["tail_1400_up"] += r["sh_tail_1400_pct"] > 0
    for g in by_regime.values():
        g["pnl"] = round(g["pnl"], 2)
        g["prod_pnl"] = round(g["prod_pnl"], 2)
    summary = {
        "window": [days[0][0], days[-1][0]], "step": STEP, "lot": LOT, "delta": DELTA,
        "expired_n": len(rows), "neg_n": len(neg), "pos_n": len(pos),
        "expired_profit": round(sum(r["pnl"] for r in rows), 2),
        "neg_profit": round(sum(r["pnl"] for r in neg), 2),
        "pos_profit": round(sum(r["pnl"] for r in pos), 2),
        "sell_is_day_high_n": sum(1 for r in rows if r["sell_is_day_high_within_1tick"]),
        "day_high_after_sell_n": sum(1 for r in rows if r["day_high_after_sell"]),
        "after_fell_below_sell_n": sum(1 for r in rows if r["after_fell_below_sell"]),
        "after_hit_rb_n": sum(1 for r in rows if r["after_hit_rb"]),
        "after_hit_rb_but_late_n": sum(1 for r in rows if r["rb_late_min"] is not None),
        "after_hit_stop_up05_n": sum(1 for r in rows if r["after_hit_stop_up05"]),
        "timeout90_n": sum(1 for r in rows if r["no_buyback_reason"].startswith("90")),
        "cutoff1440_n": sum(1 for r in rows if r["no_buyback_reason"].startswith("14:40")),
        "prod_rule_profit": round(sum(r["prod_pnl"] for r in rows), 2),
        "prod_rule_gain": round(sum(r["prod_vs_base"] for r in rows), 2),
        "prod_rule_avg_pnl": round(statistics.mean(r["prod_pnl"] for r in rows), 2),
        "prod_rule_worst": min(r["prod_pnl"] for r in rows),
        "by_regime": by_regime,
        "sh_minute_days": len(sh_min),
    }
    doc = {"generated": time_str(), "summary": summary, "rows": rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print("\n报告 ->", OUT)


def time_str():
    import time
    return time.strftime("%Y-%m-%d %H:%M:%S")


if __name__ == "__main__":
    main()
