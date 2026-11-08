# -*- coding: utf-8 -*-
"""早期候选池差异诊断（四相 B 相 vs 三态最开始的入选名单）。

问题来源（2026-11-02 用户）：四相 C 相已经把候选压到 0~2 只，但更早的**召回层**是不是
就已经不一样了？如果三态赢家在 B 相/候选层就没进四相池，那 C 相的 minScore 再怎么调也没用。

做法：逐锚点把两链各自"最早出货的那一层"的**名单**落盘——
· 三态：n_pool(全池) → n_cand(候选) → n_merge(多周期信号合并，真正"最开始入选")
· 四相：n_screen(B 相召回) → n_score1(C1)
再对并集算前向 5/20 日收益，输出：
  ① 覆盖：三态 n_merge 的票有多少落在四相 n_screen 内（进不去 = 早期召回就丢了）
  ② 早期差集票的收益分布（能否在 B 相就筛掉/捞回）
  ③ "早期共振保留"对照：ph_screen ∩ lg_merge 的前向收益 vs 四相实际 top-k vs 三态 top-k

用法：
  python smalltools/_phase_early_attr.py --period short --step 4 --resume
  python smalltools/_phase_early_attr.py --period short --report
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _phase_attr as PA  # noqa: E402

DATA = os.path.join(ROOT, "data")


def out_path(period):
    return os.path.join(DATA, "_phase_early_%s.jsonl" % period)


def fwd(cache, code, asof, n):
    return PA.fwd_ret(cache, code, asof, n)


def do_one(cache, asof, period):
    idx_snaps = {s: [x for x in ((cache.get(s) or {}).get("snaps") or [])
                     if x["date"] <= asof] for s in PA._IDX}
    st3 = PA.state3_of(idx_snaps.get("sh000001") or [])
    regime = PA.regime_of(idx_snaps.get("sh000001") or [])
    stake = {"强势": "bullish", "跌透": "bearish"}.get(st3.get("label"), "oscillation")

    all_dates = sorted({x["date"] for e in cache.values()
                        for x in (e.get("snaps") or []) if x["date"] <= asof})
    d2i = {d: i for i, d in enumerate(all_dates)}
    try:
        md = PA.market_state(idx_snaps, asof, all_dates, d2i)
        lstate = str(md if not isinstance(md, dict) else md.get("state") or "OSCILLATION").upper()
    except Exception:  # noqa: BLE001
        lstate = PA._STATE_OF_STAKE.get(stake, "OSCILLATION")

    ac = PA.build_asof_cache(cache, asof)
    ph_res, ph_st = PA.run_phase(period, stake, ac, asof)
    lg_res, lg_st = PA.run_state3(period, lstate, ac, asof)

    def codes(nid):
        return sorted(PA.codes_of(ph_st.get(nid)) or []) if nid in ph_st else []

    ph_layers = {"n_screen": codes("n_screen"), "n_score1": codes("n_score1"),
                 "n_score2": codes("n_score2"), "n_orders": codes("n_veto")}
    lg_layers = {"n_pool": sorted(PA.codes_of(lg_st.get("n_pool")) or []),
                 "n_cand": sorted(PA.codes_of(lg_st.get("n_cand")) or []),
                 "n_merge": sorted(PA.codes_of(lg_st.get("n_merge")) or []),
                 "n_ai": sorted(PA.codes_of(lg_st.get("n_ai")) or [])}
    ph_orders = [c for c, _s, _r in PA.orders_of(ph_res, cache)][:5]
    lg_orders = [c for c, _s, _r in PA.orders_of(lg_res, cache)][:5]

    uni = sorted(set(sum(ph_layers.values(), [])) | set(sum(lg_layers.values(), [])))
    fm = {}
    for c in uni:
        fm[c] = {n: fwd(cache, c, asof, n) for n in (5, 20)}
    return {"asof": asof, "period": period, "regime": regime, "state3": st3.get("label"),
            "phase_layers": ph_layers, "state3_layers": lg_layers,
            "phase_orders": ph_orders, "state3_orders": lg_orders, "fwd": fm}


def run(period, step, start, end, resume):
    cache = PA.load_cache()
    all_dates = sorted({s["date"] for e in cache.values() for s in (e.get("snaps") or [])})
    anchors = PA.month_anchors(all_dates, start, end, step)
    path = out_path(period)
    done = set()
    if resume and os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            try:
                done.add(json.loads(line)["asof"])
            except Exception:  # noqa: BLE001
                pass
    print("锚点 %d 个（已完成 %d）→ %s" % (len(anchors), len(done), path))
    f = open(path, "a", encoding="utf-8")
    for i, asof in enumerate(anchors, 1):
        if asof in done:
            continue
        try:
            rec = do_one(cache, asof, period)
        except Exception as e:  # noqa: BLE001
            print("  [%d/%d] %s 失败 %s" % (i, len(anchors), asof, e))
            continue
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()
        print("  [%d/%d] %s %s screen=%d merge=%d"
              % (i, len(anchors), asof, rec["regime"],
                 len(rec["phase_layers"]["n_screen"]),
                 len(rec["state3_layers"]["n_merge"])))
    f.close()


def report(period):
    path = out_path(period)
    rs = [json.loads(l) for l in open(path, encoding="utf-8")]
    seen, u = set(), []
    for r in rs:
        if r["asof"] in seen:
            continue
        seen.add(r["asof"])
        u.append(r)
    u.sort(key=lambda r: r["asof"])
    print("\n锚点 %d 个（%s ~ %s）" % (len(u), u[0]["asof"], u[-1]["asof"]))

    def gv(r, c, n):
        v = (r["fwd"].get(c) or {}).get(str(n))
        return v if v is not None and -60 <= v <= 60 else None

    def stat(codes, n):
        vals = [gv(r, c, n) for r, c in codes]
        vals = [v for v in vals if v is not None]
        if not vals:
            return None, None, 0
        return sum(vals) / len(vals), sum(1 for v in vals if v > 0) * 100.0 / len(vals), len(vals)

    # ① 覆盖：三态 n_merge 有多少落在四相 n_screen
    cov, tot, only_lg, only_ph = 0, 0, [], []
    for r in u:
        ps = set(r["phase_layers"]["n_screen"])
        lm = set(r["state3_layers"]["n_merge"])
        cov += len(ps & lm)
        tot += len(lm)
        only_lg += [(r, c) for c in (lm - ps)]
        only_ph += [(r, c) for c in (ps - lm)]
    print("\n【1】早期召回覆盖：三态 n_merge 落在四相 n_screen 内的比例 = %d/%d = %.1f%%"
          % (cov, tot, cov * 100.0 / tot if tot else 0))

    # ② 差集收益
    print("\n【2】早期差集票的前向收益（同一批锚点）")
    print("%-26s %6s %10s %10s %10s" % ("集合", "n", "5日均值", "20日均值", "20日胜率"))
    sets = [
        ("三态 n_merge 全部", [(r, c) for r in u for c in r["state3_layers"]["n_merge"]]),
        ("  其中 四相也有", [(r, c) for r in u for c in r["state3_layers"]["n_merge"]
                        if c in set(r["phase_layers"]["n_screen"])]),
        ("  其中 四相没有", only_lg),
        ("四相 n_screen 全部", [(r, c) for r in u for c in r["phase_layers"]["n_screen"]]),
        ("  其中 三态 n_merge 没有", only_ph),
        ("四相 n_orders", [(r, c) for r in u for c in r["phase_layers"]["n_orders"]]),
        ("三态 n_ai", [(r, c) for r in u for c in r["state3_layers"]["n_ai"]]),
    ]
    for name, pairs in sets:
        m5, _w5, _n1 = stat(pairs, 5)
        m20, w20, n20 = stat(pairs, 20)
        print("%-26s %6d %10s %10s %10s"
              % (name, len(pairs),
                 ("%+.2f" % m5) if m5 is not None else "-",
                 ("%+.2f" % m20) if m20 is not None else "-",
                 ("%.0f%%" % w20) if w20 is not None else "-"))

    # ③ 早期共振保留实验：ph_screen ∩ lg_merge
    print("\n【3】「早期共振保留」对照（把 四相n_screen ∩ 三态n_merge 直接当候选）")
    keep = [(r, c) for r in u for c in set(r["phase_layers"]["n_screen"]) & set(r["state3_layers"]["n_merge"])]
    m5, w5, n5 = stat(keep, 5)
    m20, w20, n20 = stat(keep, 20)
    print("  候选 %d 只（每锚点中位 %.1f 只）  5日 %s  20日 %s 胜率 %s"
          % (len(keep), len(keep) / float(len(u)),
             ("%+.2f%%" % m5) if m5 is not None else "-",
             ("%+.2f%%" % m20) if m20 is not None else "-",
             ("%.0f%%" % w20) if w20 is not None else "-"))

    # ④ 差集票的特征（为什么没进四相池）
    print("\n【4】「三态有、四相无」票的分档分布（看是不是某类票被 B 相系统性漏掉）")
    from collections import Counter
    cc = Counter(r["regime"] for r, _c in only_lg)
    tot_g = Counter(r["regime"] for r in u)
    for g in ("牛", "震荡", "熊"):
        if not tot_g.get(g):
            continue
        print("  %-3s 锚 %3d 个，差集 %4d 只，平均每锚 %.2f 只"
              % (g, tot_g[g], cc.get(g, 0), cc.get(g, 0) / float(tot_g[g])))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", default="short")
    ap.add_argument("--step", type=int, default=4, help="每 N 个月取一个锚点")
    ap.add_argument("--start", default="2008-01-01")
    ap.add_argument("--end", default="2026-12-31")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    if a.report:
        report(a.period)
    else:
        run(a.period, a.step, a.start, a.end, a.resume)
    return 0


if __name__ == "__main__":
    sys.exit(main())
