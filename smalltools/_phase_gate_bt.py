# -*- coding: utf-8 -*-
"""四相「轮次闸门」回测：大盘 + 科创50 → 板块 → 个股（2026-11-01）。

## 要回答的问题

用户口径：**不是每天都买，看大盘趋势和科创50趋势 > 板块 > 个股**。
所以四相链缺的不是打分（C 相已有），而是**「这一轮该不该开仓」的顶层闸门**。
本脚本把三层拆开做分桶统计，找出真正能把胜率/盈亏比拉起来的最小规则集。

## 三层口径

  L1 大盘   上证 `_market_env.state3` → 跌透 / 中线 / 强势
  L2 科创50 sh000688 趋势 → 上（close>MA20>MA60）/ 平 / 下（close<MA20<MA60）
             + 20 日涨幅、60 日位置
  L3 板块   候选所属板块的 GSP relRank（`_gsp_diffusion`，与四相 A 相同源）
  L4 个股   四相 C 相技术分（`_phase_factor_bt.tech_score`）+ 板块系数
  L5 个股   周期因子打分的排序（40 日涨幅、振幅、量比等，按周期参数自适应）
    ★ 打分方式：先按周期因子打分排序，取 top-k；再用四相 D 相硬规则剔除：
      · 高位放量滞涨（chg20>=20 且 conf>=0.8 且量比>=1.2）
      · 下跌趋势（MA5<MA10<MA20 且 20 日 < -10%）
      · 贴新高追高（pos60>chasePos 且当日涨幅>chaseChg）
      · 恶性孤龙（板块恶性扩散且本人龙头）

前向收益：锚点次日开盘 → 第 5/10/20 个交易日收盘（与 `_phase_coef_bt` 一致）。

## 用法

  python smalltools/_phase_gate_bt.py --types 短线 --sample 1 --start 2021-01-01
  python smalltools/_phase_gate_bt.py --types 短线,中线 --sample 2
结果落 `data/_stats/phase_gate_bt.json`。
"""
import argparse
import json
import os
import sys
from statistics import mean

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _bt_2020 as BT               # noqa: E402
import _market_env as ME            # noqa: E402
import _gsp_diffusion as GSP        # noqa: E402
import _phase_core as PC            # noqa: E402
import _main_force as MF            # noqa: E402
from _phase_coef_bt import fwd_ret, board_stocks   # noqa: E402

OUT = os.path.join(os.path.dirname(HERE), "data", "_stats", "phase_gate_bt.json")
HORIZONS = (5, 10, 20)

# 本轮回测的「个股层」打分：与 `_phase_factor_bt.tech_score` 完全一致
W_MOM5, W_POS, W_AMP, W_VOLR = PC.W_MOM5, PC.W_POS, PC.W_AMP, PC.W_VOLR
W_BOARD, W_DIFF, P_HIGH = PC.W_BOARD, PC.W_DIFF, PC.P_HIGH


def tech_score(snaps, rel_rank, relay=None):
    cl = PC._closes(snaps)
    if len(cl) < 60:
        return None
    pos = PC._pos60(cl)
    amp = PC._amp20(snaps)
    vr = PC._volr(snaps)
    m5 = PC._chg(cl, 5)
    s = 50.0
    s += W_MOM5 * min(1.5, max(-1.0, m5 / 5.0))
    s += W_POS * (1.0 - abs(pos - 55.0) / 55.0)
    s += W_AMP * (1.0 if 2.0 <= amp <= 6.0 else (0.4 if amp < 2.0 else 0.55))
    s += W_VOLR * (1.0 if 1.0 <= vr <= 2.5 else (0.30 if vr < 1.0 else 0.20))
    s += W_BOARD * (rel_rank - 0.5) * 2.0
    if relay is not None:
        s += W_DIFF * (relay - 0.5) * 2.0
    s -= P_HIGH * max(0.0, pos - 90.0) / 10.0
    return s


def kc_trend(bars, ma_fast=20, ma_slow=60):
    """科创50 趋势三档：上（多头）/ 平 / 下（空头）。"""
    cl = [float(b.get("close") or 0) for b in bars]
    if len(cl) < ma_slow:
        return "平", 0.0, 0.0
    m20 = sum(cl[-ma_fast:]) / ma_fast
    m60 = sum(cl[-ma_slow:]) / ma_slow
    c = cl[-1]
    chg20 = (c / cl[-21] - 1) * 100 if len(cl) > 21 and cl[-21] > 0 else 0.0
    if c > m20 > m60:
        lab = "上"
    elif c < m20 < m60:
        lab = "下"
    else:
        lab = "平"
    return lab, round(chg20, 2), round(ME.state3(bars).get("pos60") or 50.0, 1)


def d_veto(snaps, pos, chg1, chase_pos=95.0, chase_chg=7.0):
    """四相 D 相硬规则（与 `_phase_core.phase_veto` 同口径）。返回剔除理由或 None。"""
    cl = PC._closes(snaps)
    if len(cl) < 60:
        return None
    ma5, ma10, ma20 = PC._ma(cl, 5), PC._ma(cl, 10), PC._ma(cl, 20)
    if ma5 and ma10 and ma20 and ma5 < ma10 < ma20 and PC._chg(cl, 20) < -10:
        return "downtrend"
    if pos > chase_pos and chg1 > chase_chg:
        return "chase_high"
    return None


def hard_dump(snaps):
    """高位放量滞涨（DUMP 里唯一前向显著为负的子集）。"""
    try:
        r = MF.detect(snaps)
    except Exception:   # noqa: BLE001
        return False
    return (r.get("stage") == "DUMP" and (r.get("chg20") or 0) >= 20
            and (r.get("conf") or 0) >= 0.8 and (r.get("vol_ratio") or 0) >= 1.2)


def stats(xs):
    if not xs:
        return dict(n=0, avg=None, win=None, pl=None, med=None)
    xs2 = sorted(xs)
    wins = [x for x in xs if x > 0]
    losses = [x for x in xs if x < 0]
    pl = (mean(wins) / abs(mean(losses))) if wins and losses else None
    return dict(n=len(xs), avg=round(mean(xs), 3),
                win=round(len(wins) / len(xs) * 100, 1),
                pl=round(pl, 2) if pl else None,
                med=round(xs2[len(xs2) // 2], 2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--types", default="短线")
    ap.add_argument("--sample", type=int, default=1)
    ap.add_argument("--k", default="1,2,3")
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--max-boards", type=int, default=12)
    ap.add_argument("--no-veto", action="store_true", help="关掉 D 相硬规则做对照")
    args = ap.parse_args()

    if args.start:
        BT._START = __import__("datetime").date.fromisoformat(args.start)
    if args.end:
        BT._END = __import__("datetime").date.fromisoformat(args.end)
    ks = [int(x) for x in args.k.split(",") if x.strip()]
    types = [t for t in args.types.split(",") if t in BT.ALL_TYPES]

    store = BT.load_cache()
    all_dates = sorted({d for e in store.values() for s in e.get("snaps", [])
                        for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: store.get(s, {}).get("snaps", []) for s in BT.INDEXES}
    idx_snaps = {k: v for k, v in idx_snaps.items() if v}
    bad = BT.bad_deny_set(BT.load_bad_counts(), 3)
    ind = PC._industry_ext()

    anchors = []
    for wi, (ws, we) in enumerate(BT.month_windows()):
        a = BT.anchor_of(all_dates, ws, we)
        if a and (wi % args.sample) == 0:
            anchors.append(a)

    # 分桶样本：bucket -> {h: [ret...]}
    buckets = {}
    # 逐锚点记录（用于「闸门规则」评估）
    rounds = []
    veto_stat = {}
    regime_dist = {}

    def bucket_of(d):
        return buckets.setdefault(d, {h: [] for h in HORIZONS})

    for asof in anchors:
        state = BT.market_state(idx_snaps, asof, all_dates, date_to_idx)
        a_cache = BT.build_asof_cache(store, asof)
        bench = (a_cache.get("sh000001") or a_cache.get("sh000300") or {}).get("snaps") or []
        if not bench:
            continue
        idx_st = ME.state3(bench)
        idx_label = idx_st.get("label") or "中线"
        kc_bars = (a_cache.get("sh000688") or {}).get("snaps") or []
        kc_lab, kc_chg20, kc_pos = kc_trend(kc_bars)
        regime_dist[idx_label] = regime_dist.get(idx_label, 0) + 1

        bi = date_to_idx.get(asof, -1) + 1
        buy_date = all_dates[bi] if bi < len(all_dates) else None
        if not buy_date:
            continue

        # ── 板块层：候选涉及板块的 relRank ──
        per_type, secs = {}, {}
        for t in types:
            try:
                per_type[t] = BT.collect_four(store, all_dates, date_to_idx, t, asof,
                                              idx_snaps, state, asof_cache=a_cache, bad=bad)
            except Exception as e:   # noqa: BLE001
                print("  ! %s %s 采集失败: %s" % (asof, t, e))
                per_type[t] = []
            for sig, _sc in per_type[t]:
                sec = ind.get(BT._norm(str(sig[0])), "")
                if sec:
                    secs[sec] = secs.get(sec, 0) + 1

        boards = {}
        dates_dummy = [s.get("date") for s in bench]
        for sec in sorted(secs, key=lambda x: -secs[x])[:args.max_boards]:
            stocks = board_stocks(a_cache, ind, sec)
            if len(stocks) < 5:
                continue
            try:
                r = GSP.board_features(sec, sec, stocks[:40], bench, dates_dummy)
            except Exception:   # noqa: BLE001
                r = None
            if r:
                boards[sec] = r
        if boards:
            order = sorted(boards.items(), key=lambda kv: -kv[1]["relScore"])
            n = len(order)
            for i, (_sec, r) in enumerate(order):
                r["relRank"] = 1.0 - (i / float(n - 1) if n > 1 else 0.5)

        for t in types:
            rows = []
            for sig, sc in per_type[t]:
                code = str(sig[0])
                snaps = BT._get_snaps(a_cache, code)
                if not snaps or len(snaps) < 60:
                    continue
                sec = ind.get(BT._norm(code), "")
                b = boards.get(sec)
                rel_rank = b["relRank"] if b else 0.5
                relay = None
                if b:
                    cmap = {c["code"]: c for c in b["candidates"]}
                    cand = cmap.get(code) or cmap.get(BT._norm(code))
                    if cand:
                        relay = cand.get("relayScore")
                s = tech_score(snaps, rel_rank, relay)
                if s is None:
                    continue
                cl = PC._closes(snaps)
                pos = PC._pos60(cl)
                chg1 = PC._chg(cl, 1)
                reason = None
                if not args.no_veto:
                    reason = d_veto(snaps, pos, chg1)
                    if reason is None and hard_dump(snaps):
                        reason = "high_dump_stall"
                if reason:
                    veto_stat[reason] = veto_stat.get(reason, 0) + 1
                    continue
                fwd = {h: fwd_ret(store, code, buy_date, h) for h in HORIZONS}
                rows.append(dict(code=code, score=round(s, 2), board=sec,
                                 relRank=round(rel_rank, 3), pos60=round(pos, 1),
                                 fwd=fwd))
            if not rows:
                rounds.append(dict(asof=asof, idx=idx_label, kc=kc_lab,
                                   kc_chg20=kc_chg20, kc_pos=kc_pos, picks=[]))
                continue
            rows.sort(key=lambda r: -r["score"])
            rounds.append(dict(asof=asof, idx=idx_label, kc=kc_lab,
                               kc_chg20=kc_chg20, kc_pos=kc_pos, picks=rows))

    # ── 分桶统计：(大盘, 科创) × top-k ──
    for k in ks:
        for r in rounds:
            picks = r["picks"][:k]
            if not picks:
                continue
            for h in HORIZONS:
                arr = [p["fwd"].get(h) for p in picks if p["fwd"].get(h) is not None]
                if not arr:
                    continue
                bucket_of(("ALL", r["idx"], r["kc"], "k%d" % k))[h].extend(arr)
                bucket_of(("双强" if (r["idx"] == "强势" and r["kc"] == "上") else
                           "双弱" if (r["idx"] == "跌透" and r["kc"] == "下") else
                           "混合", r["idx"], r["kc"], "k%d" % k))[h].extend(arr)

    # ── 闸门规则评估（顶层该不该开仓）──
    rules = {
        "G0_all": lambda r: True,
        "G1_idx_not_weak": lambda r: r["idx"] != "跌透",
        "G2_idx_not_weak+kc_not_down": lambda r: r["idx"] != "跌透" and r["kc"] != "下",
        "G3_idx_mid_or_strong+kc_up": lambda r: r["idx"] in ("中线", "强势") and r["kc"] == "上",
        "G4_double_strong": lambda r: r["idx"] == "强势" and r["kc"] == "上",
        "G5_G2+board_top": lambda r: (r["idx"] != "跌透" and r["kc"] != "下"
                                      and any(p["relRank"] >= 0.6 for p in r["picks"][:1])),
        "G6_kc_up_only": lambda r: r["kc"] == "上",
        "G7_kc_not_down": lambda r: r["kc"] != "下",
    }
    rule_res = {}
    for name, fn in rules.items():
        per_k = {}
        for k in ks:
            vals = {h: [] for h in HORIZONS}
            n_rounds = 0
            for r in rounds:
                if not fn(r):
                    continue
                picks = r["picks"][:k]
                picks = [p for p in picks if p["relRank"] >= 0.6] if name == "G5_G2+board_top" else picks
                if not picks:
                    continue
                n_rounds += 1
                for h in HORIZONS:
                    vals[h].extend([p["fwd"][h] for p in picks if p["fwd"].get(h) is not None])
            per_k["k%d" % k] = dict(rounds=n_rounds, **{("h%d" % h): stats(vals[h]) for h in HORIZONS})
        rule_res[name] = dict(rounds_total=len(rounds), **per_k)

    out = {
        "generated_at": "2026-11-01",
        "args": vars(args),
        "anchors": len(anchors),
        "regime_dist": regime_dist,
        "veto_stat": veto_stat,
        "buckets": {"|".join(k): {("h%d" % h): stats(v) for h, v in d.items()}
                    for k, d in buckets.items()},
        "rules": rule_res,
        "rounds": [dict(asof=r["asof"], idx=r["idx"], kc=r["kc"],
                        kc_chg20=r["kc_chg20"], kc_pos=r["kc_pos"],
                        picks=[dict(code=p["code"], score=p["score"], board=p["board"],
                                    relRank=p["relRank"], pos60=p["pos60"],
                                    fwd=p["fwd"]) for p in r["picks"][:max(ks)]])
                   for r in rounds],
    }

    # ── 打印 ──
    print("\n锚点 %d | 大盘三态 %s | 剔除 %s" % (len(anchors), regime_dist, veto_stat))
    print("=" * 112)
    print("%-6s %-6s %-4s %-3s %5s %8s %8s %6s %6s" % (
        "组", "大盘", "科创", "k", "笔数", "5日均", "20日均", "20胜%", "盈亏比"))
    print("-" * 112)
    for key in sorted(buckets.keys()):
        grp, idx, kc, kk = key
        row = out["buckets"]["|".join(key)]
        h5, h20 = row.get("h5"), row.get("h20")
        if not h20 or not h20["n"]:
            continue
        print("%-6s %-6s %-4s %-3s %5d %8s %8s %6s %6s" % (
            grp, idx, kc, kk, h20["n"],
            ("%+.2f%%" % h5["avg"]) if h5 and h5["avg"] is not None else "-",
            "%+.2f%%" % h20["avg"], "%.1f" % h20["win"],
            ("%.2f" % h20["pl"]) if h20["pl"] else "-"))
    print("=" * 112)
    print("%-34s %-3s %6s %8s %8s %6s %6s" % (
        "闸门规则", "k", "轮次", "5日均", "20日均", "20胜%", "盈亏比"))
    print("-" * 112)
    for name, rr in rule_res.items():
        for k in ks:
            d = rr["k%d" % k]
            h5, h20 = d["h5"], d["h20"]
            if not h20["n"]:
                continue
            print("%-34s %-3d %6d %8s %8s %6s %6s" % (
                name, k, d["rounds"],
                ("%+.2f%%" % h5["avg"]) if h5["avg"] is not None else "-",
                "%+.2f%%" % h20["avg"], "%.1f" % h20["win"],
                ("%.2f" % h20["pl"]) if h20["pl"] else "-"))
    print("=" * 112)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
