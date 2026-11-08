# -*- coding: utf-8 -*-
"""四相链 vs 三态链「逐节点归因」诊断（2026-11-01）。

回答三个问题：
  1) 四相选中的**亏损票**，是从哪一层（A/B/C/D/E）进来的？后面哪些本该拦它的节点没拦住？
  2) 三态选中的**盈利票**，在四相链的**哪一个节点**被丢掉（或压根没进池）？
  3) 同锚点、同数据、同口径下，两条链的**基金净值**（等权 top-k 复利）差多少。

机制（不改任何算法）：
  · 每个节点执行完都会写 `ctx.stage_outputs[node_id]`，因此一次 `with_stages=True`
    的运行就拿到**全链路每一层的候选名单**——归因就是比对名单的进出。
  · 节点执行顺序从 XML 解析（`parse_pipeline(...).order`），不是猜的：
    所以"下一个节点"就是真实的下游节点。

⚠️ 回测禁网（去未来函数）：`n_ff_sector / n_ff_screen / n_inst_buy / n_super` 读的是
   **当天**的实时数据（东财/新浪），历史锚点用它们等于偷看未来，且单锚点耗时 300s+。
   默认用 `PHASE_DROP` 整体跳过，输出透传。要评估这些节点请显式 --with-net。

⚠️ 生存者偏差：kline_store 是"今天还在的 708 只"回填历史，2008~2015 样本天然偏强。

用法：
  python smalltools/_phase_attr.py --period short --start 2008-01-01 --resume
  python smalltools/_phase_attr.py --period short --only phase --step 1
  python smalltools/_phase_attr.py --report            # 汇总已跑结果
输出：data/_phase_attr_{period}.jsonl（逐锚点，可续跑）+ 控制台/JSON 汇总
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
DATA = os.path.join(ROOT, "data")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ── 回测离线口径 ─────────────────────────────────────────────────────────
if "--with-llm" not in sys.argv:
    for _k in ("AGENT_ORDER_SCORE", "SCORE_LAYER"):
        os.environ[_k] = "off"
os.environ.setdefault("AGENT_ORDER_MODE", "fused")
if "--with-net" not in sys.argv:
    os.environ.setdefault("PHASE_DROP", "n_ff_sector,n_ff_screen,n_inst_buy,n_super")

from _full_cycle_backtest import load_cache, market_state  # noqa: E402
from usecase_pipeline import UseCaseRunner, parse_pipeline  # noqa: E402

PHASE_PL = ["phase_a_prior_pipeline.xml", "phase_b_screen_pipeline.xml",
            "phase_c_score_pipeline.xml", "phase_d_veto_pipeline.xml",
            "phase_e_exec_pipeline.xml"]
STATE3_HEAD = ["market_rotation_pipeline.xml", "stock_picking_common_pipeline.xml"]

_STAKE = {"BULLISH": "bullish", "OSCILLATION": "oscillation",
          "BEARISH": "bearish", "CRASH": "bearish"}
_STATE_OF_STAKE = {"bullish": "BULLISH", "oscillation": "OSCILLATION",
                   "bearish": "BEARISH"}

_IDX = ("sh000001", "sz399001", "sz399006")
INDEX_PREFIX = ("sh000", "sz399")


# ══════════════════════════════════════════════════════════════════════════
# 基础工具
# ══════════════════════════════════════════════════════════════════════════
def norm(code, cache):
    c = str(code or "").strip()
    if not c:
        return None
    if c in cache:
        return c
    bare = c[-6:]
    for pref in ("sh", "sz", "bj"):
        if pref + bare in cache:
            return pref + bare
    return bare if bare in cache else c


def fwd_ret(cache, code, asof, n):
    snaps = (cache.get(code) or {}).get("snaps") or []
    i0 = None
    for i, s in enumerate(snaps):
        if s["date"] >= asof:
            i0 = i
            break
    if i0 is None or i0 + n >= len(snaps):
        return None
    # 数据卫生（2026-11-02 实测）：kline_store 有 53 只高分红票的前复权价是「加法复权」，
    # 2016 年前会出现负数收盘（如 sh601398 工商银行 2010-09 收盘 -0.225），
    # 直接算收益率会得到 -300%/日 这种假数据。窗口内任何一天 close<=0 一律判无效。
    win = snaps[i0:i0 + n + 1]
    for s in win:
        try:
            if float(s.get("close") or 0) <= 0:
                return None
        except (TypeError, ValueError):
            return None
    c0, c1 = win[0].get("close"), win[-1].get("close")
    if not c0 or not c1:
        return None
    return (c1 / c0 - 1.0) * 100.0


def codes_of(v):
    """把节点输出规整成"代码有序列表"。无法判定的形状（透传 dict/None）返回 None。"""
    if v is None:
        return None
    if isinstance(v, dict):
        # 透传节点返回整个 stage_outputs 快照 —— 不是筛选结果，视为「未知/透明」
        return None
    if isinstance(v, (list, tuple)):
        out = []
        for it in v:
            if isinstance(it, (list, tuple)) and it:
                out.append(str(it[0]))
            elif isinstance(it, dict):
                c = it.get("secid") or it.get("code") or it.get("code6")
                if c:
                    out.append(str(c))
            elif isinstance(it, str):
                out.append(it)
        return out
    return None


def pipeline_order(names):
    order = []
    for nm in names:
        p = os.path.join(USECASES, nm)
        if not os.path.exists(p):
            continue
        try:
            pl = parse_pipeline(p)
        except Exception:  # noqa: BLE001
            continue
        order.extend(list(pl.order))
    return order


def build_asof_cache(cache, asof):
    out = {}
    for code, ent in cache.items():
        snaps = ent.get("snaps") or []
        sub = [s for s in snaps if s["date"] <= asof]
        if len(sub) >= 20:
            out[code] = {"name": ent.get("name") or code, "snaps": sub}
    return out


def regime_of(snaps):
    """牛/震荡/熊（2008 起长历史可用）：MA60 排列 + 60 日动量分档。

    与 state3（强势/中线/跌透）不同：state3 的「跌透」看近 5 日急跌，抓不到
    「慢慢阴跌的熊市」，而「跌透」又不是熊市的同义词。这里用趋势+动量，
    才符合用户要的「按牛熊震荡分」。
    """
    if not snaps or len(snaps) < 70:
        return "震荡"
    closes = [float(s.get("close") or 0) for s in snaps]
    if closes[-1] <= 0:
        return "震荡"
    c = closes[-1]
    ma60 = sum(closes[-60:]) / 60.0
    ma20 = sum(closes[-20:]) / 20.0
    chg60 = (c / closes[-61] - 1) * 100 if closes[-61] > 0 else 0.0
    if c > ma20 > ma60 and chg60 >= 5.0:
        return "牛"
    if c < ma20 < ma60 and chg60 <= -5.0:
        return "熊"
    return "震荡"


def state3_of(snaps):
    try:
        from _market_env import state3
        return state3(snaps)
    except Exception:  # noqa: BLE001
        return {"label": "中线"}


# ══════════════════════════════════════════════════════════════════════════
# 两条链的执行
# ══════════════════════════════════════════════════════════════════════════
def run_phase(period, stake, cache, asof):
    uid = "phase_%s_%s" % (period, stake)
    r = UseCaseRunner(uid, cache=cache, asof=asof, period=period)
    res = r.run(with_stages=True)
    return res, r.ctx.stage_outputs


def run_state3(period, state, cache, asof):
    st = str(state).lower()
    if st not in ("bullish", "oscillation", "bearish"):
        st = _STAKE.get(str(state).upper(), "oscillation")
    uc = {
        "id": "state3_%s_%s" % (period, st),
        "name": "state3",
        "steps": [(("usecases/" + STATE3_HEAD[0]), "", "market"),
                  (("usecases/" + STATE3_HEAD[1]), "", "common"),
                  (("usecases/%s_term_%s_pipeline.xml" % (period, st)), "", "term")],
        "config": {"orderType": "%sTermQuant" % period.capitalize(),
                   "maxHoldings": "5", "maxStocksPerStrategy": "15",
                   "holdingPeriod": period, "positionCap": "0.15",
                   "stopLossPct": "-1.5", "takeProfitPct": "1.5"},
    }
    r = UseCaseRunner(uc["id"], cache=cache, asof=asof, period=period)
    res = r.run(usecase=uc, with_stages=True)
    return res, r.ctx.stage_outputs


def orders_of(res, cache):
    out = []
    for o in res.get("orders") or []:
        sid = norm(o.get("secid") or o.get("code"), cache)
        if sid:
            out.append((sid, float(o.get("score") or 0.0), str(o.get("reason") or "")[:60]))
    out.sort(key=lambda x: -x[1])
    return out


def trace_of(stages, order):
    """{node_id: [codes] or None}（None=透传/失败/未产出，归因时视为透明）"""
    tr = {}
    for nid in order:
        tr[nid] = codes_of(stages.get(nid))
    return tr


def failed_nodes(notes):
    out = []
    for n in notes or []:
        if "执行失败" in n and n.startswith("["):
            out.append(n[1:n.find("]")])
    return out


# ══════════════════════════════════════════════════════════════════════════
# 归因
# ══════════════════════════════════════════════════════════════════════════
def attribute(order, tr, losers, winners, k):
    """返回 (漏杀表, 混入表)。

    漏杀（missed）：三态 top-k 里的盈利票 → 在四相链上第一次消失的节点。
    混入（admit）：四相 top-k 里的亏损票 → 进入的第一层 + 后续仍放行的节点。
    """
    kw = {}
    for c, fwd in winners:
        seen_idx = [i for i, nid in enumerate(order)
                    if tr.get(nid) is not None and c in tr[nid]]
        if not seen_idx:
            kw[c] = {"kill": "B相之前(未入池)", "fwd": fwd}
            continue
        last = seen_idx[-1]
        killer = None
        for i in range(last + 1, len(order)):
            if tr.get(order[i]) is not None:
                killer = order[i]
                break
        kw[c] = {"kill": killer or "END(未丢)", "fwd": fwd,
                 "last_node": order[last], "rank": None}
    ka = {}
    for c, fwd in losers:
        idxs = [i for i, nid in enumerate(order)
                if tr.get(nid) is not None and c in tr[nid]]
        if not idxs:
            ka[c] = {"entry": "A/B相(未在追踪节点)", "fwd": fwd, "passed": []}
            continue
        entry = order[idxs[0]]
        passed = [order[i] for i in idxs[1:]]
        ka[c] = {"entry": entry, "fwd": fwd, "passed": passed[-6:]}
    return kw, ka


# ══════════════════════════════════════════════════════════════════════════
# 单锚点
# ══════════════════════════════════════════════════════════════════════════
def do_anchor(cache, asof, period, only, k, fwds, orders_order, state3_order):
    idx_snaps = {s: [x for x in ((cache.get(s) or {}).get("snaps") or [])
                     if x["date"] <= asof] for s in _IDX}
    st3 = state3_of(idx_snaps.get("sh000001") or [])
    regime = regime_of(idx_snaps.get("sh000001") or [])
    stake = {"强势": "bullish", "跌透": "bearish"}.get(st3.get("label"), "oscillation")

    # 三态内部还有自己的 n_market_direction，用它选三态的三态分支（生产口径）
    all_dates = sorted({x["date"] for e in cache.values()
                        for x in (e.get("snaps") or []) if x["date"] <= asof})
    d2i = {d: i for i, d in enumerate(all_dates)}
    try:
        md = market_state(idx_snaps, asof, all_dates, d2i)
        lstate = str(md if not isinstance(md, dict) else md.get("state") or "OSCILLATION").upper()
    except Exception:  # noqa: BLE001
        lstate = _STATE_OF_STAKE.get(stake, "OSCILLATION")

    ac = build_asof_cache(cache, asof)
    rec = {"asof": asof, "period": period, "regime": regime,
           "state3": st3.get("label"), "stake": stake,
           "state3_state": lstate, "n_pool": len(ac)}

    t0 = time.time()
    ph_res = ph_tr = None
    if only != "state3":
        ph_res, ph_stages = run_phase(period, stake, ac, asof)
        ph_tr = trace_of(ph_stages, orders_order)
        rec["phase_ms"] = int((time.time() - t0) * 1000)
    t1 = time.time()
    lg_res = lg_tr = None
    if only != "phase":
        lg_res, lg_stages = run_state3(period, lstate, ac, asof)
        lg_tr = trace_of(lg_stages, state3_order)
        rec["state3_ms"] = int((time.time() - t1) * 1000)

    ph_orders = orders_of(ph_res, cache) if ph_res else []
    lg_orders = orders_of(lg_res, cache) if lg_res else []
    rec["phase_orders"] = [(c, s) for c, s, _r in ph_orders[:k]]
    rec["state3_orders"] = [(c, s) for c, s, _r in lg_orders[:k]]

    def fwd_map(orders):
        return {c: {n: fwd_ret(cache, c, asof, n) for n in fwds} for c, _s, _r in orders[:k]}

    fm = {"phase": fwd_map(ph_orders), "state3": fwd_map(lg_orders)}
    rec["fwd"] = fm

    # 归因
    main_n = 20 if 20 in fwds else fwds[-1]
    if ph_tr is not None and lg_tr is not None:
        lg_win = [(c, fm["state3"][c].get(main_n)) for c, _s, _r in lg_orders[:k]
                  if (fm["state3"].get(c) or {}).get(main_n) is not None
                  and fm["state3"][c][main_n] >= 3.0]
        ph_los = [(c, fm["phase"][c].get(main_n)) for c, _s, _r in ph_orders[:k]
                  if (fm["phase"].get(c) or {}).get(main_n) is not None
                  and fm["phase"][c][main_n] <= -3.0]
        kw, ka = attribute(orders_order, ph_tr, ph_los, lg_win, k)
        rec["missed"] = kw          # 三态赢家被四相哪个节点丢掉
        rec["admit"] = ka           # 四相亏货从哪层进来
        rec["state3_kill"] = None
        # 反向：四相赢家在三态被哪个节点丢掉（对称检查）
        ph_win = [(c, fm["phase"][c].get(main_n)) for c, _s, _r in ph_orders[:k]
                  if (fm["phase"].get(c) or {}).get(main_n) is not None
                  and fm["phase"][c][main_n] >= 3.0]
        kw2, _ = attribute(state3_order, lg_tr, [], ph_win, k)
        rec["state3_missed"] = kw2

    # 漏斗（每层剩余票数）
    def funnel(order, tr):
        f = {}
        for nid in order:
            v = tr.get(nid)
            if v is not None:
                f[nid] = len(v)
        return f

    if ph_tr is not None:
        rec["phase_funnel"] = funnel(orders_order, ph_tr)
        rec["phase_failed"] = failed_nodes(ph_res.get("notes"))
    if lg_tr is not None:
        rec["state3_funnel"] = funnel(state3_order, lg_tr)
        rec["state3_failed"] = failed_nodes(lg_res.get("notes"))
    return rec


# ══════════════════════════════════════════════════════════════════════════
# 锚点 / 主流程
# ══════════════════════════════════════════════════════════════════════════
def month_anchors(all_dates, start, end, step):
    from datetime import date
    end = end or date.today().isoformat()
    anchors, seen = [], set()
    for d in all_dates:
        if d < start or d > end:
            continue
        key = d[:7]
        if key in seen:
            anchors[-1] = d          # 取该月最后一个交易日
        else:
            seen.add(key)
            anchors.append(d)
    return anchors[::max(1, step)]


def out_path(period, tag=""):
    return os.path.join(DATA, "_phase_attr_%s%s.jsonl"
                        % (period, ("_" + tag) if tag else ""))


def main():
    ap = argparse.ArgumentParser(description="四相 vs 三态 逐节点归因")
    ap.add_argument("--period", default="short", choices=["short", "mid", "long"])
    ap.add_argument("--start", default="2008-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=1, help="锚点采样间隔（月）")
    ap.add_argument("--recent", type=int, default=0)
    ap.add_argument("--only", default="both", choices=["both", "phase", "state3"])
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--fwd", default="5,10,20,60")
    ap.add_argument("--resume", action="store_true", help="跳过 jsonl 里已有的锚点")
    ap.add_argument("--report", action="store_true", help="只汇总，不跑")
    ap.add_argument("--report-all", action="store_true", help="汇总三个周期")
    ap.add_argument("--tag", default="", help="输出文件后缀（消融实验分组用）")
    ap.add_argument("--compare", default=None,
                    help="配对比较两个 tag：--compare noscore（以 baseline 为基准）")
    ap.add_argument("--fund", action="store_true", help="只算基金净值（等权持仓逐日累计）")
    ap.add_argument("--hold", type=int, default=0, help="基金持有天数（0=按周期默认 5/20/60）")
    args = ap.parse_args()

    fwds = [int(x) for x in args.fwd.split(",") if x.strip()]
    periods = ["short", "mid", "long"] if args.report_all else [args.period]

    if args.compare is not None:
        compare_tags(args.period, "", args.compare)
        return 0

    if args.fund:
        hold = args.hold or {"short": 5, "mid": 20, "long": 60}.get(args.period, 20)
        fund_nav(args.period, hold, args.tag)
        return 0

    if not args.report and not args.report_all:
        period = args.period
        ph_pl = PHASE_PL
        lg_pl = STATE3_HEAD + ["%s_term_oscillation_pipeline.xml" % period]
        orders_order = pipeline_order(ph_pl)
        state3_order = pipeline_order(lg_pl)
        print("四相链节点序 %d 个：%s" % (len(orders_order), " → ".join(orders_order)))
        print("三态节点序 %d 个：%s" % (len(state3_order), " → ".join(state3_order)))
        print("加载 K 线库 …")
        cache = load_cache()
        all_dates = sorted({s["date"] for e in cache.values() for s in (e.get("snaps") or [])})
        anchors = month_anchors(all_dates, args.start, args.end, args.step)
        if args.recent:
            anchors = anchors[-args.recent:]
        done = set()
        path = out_path(period, args.tag)
        if args.resume and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                for ln in f:
                    try:
                        done.add(json.loads(ln)["asof"])
                    except Exception:  # noqa: BLE001
                        pass
        anchors = [a for a in anchors if a not in done]
        print("周期=%s 待跑锚点 %d 个（%s ~ %s），已跳过 %d"
              % (period, len(anchors), anchors[0] if anchors else "-",
                 anchors[-1] if anchors else "-", len(done)))
        t0 = time.time()
        with open(path, "a", encoding="utf-8") as f:
            for i, asof in enumerate(anchors, 1):
                try:
                    rec = do_anchor(cache, asof, period, args.only, args.k,
                                    fwds, orders_order, state3_order)
                except Exception as e:  # noqa: BLE001
                    print("  ⚠ %s 失败 %s: %s" % (asof, type(e).__name__, e))
                    continue
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                dt = time.time() - t0
                eta = dt / i * (len(anchors) - i) / 60.0
                print("  [%d/%d] %s %-4s 四相%d 三态%d  pms=%s lms=%s  已用%.0fs 剩%.0fmin"
                      % (i, len(anchors), asof, rec["regime"], len(rec["phase_orders"]),
                         len(rec["state3_orders"]), rec.get("phase_ms"), rec.get("state3_ms"),
                         dt, eta))
        print("已落盘 %s" % path)
        return 0

    # ── 汇总 ──
    bundle = {}
    for period in periods:
        report_one(period)
        bundle[period] = stats_of(_load_recs(period))
    if len(periods) > 1:
        outp = os.path.join(DATA, "_stats", "phase_attr_bt.json")
        os.makedirs(os.path.dirname(outp), exist_ok=True)
        with open(outp, "w", encoding="utf-8") as f:
            json.dump({"source": "smalltools/_phase_attr.py --report-all",
                       "window": "2008-01 ~ 2026-10 月度锚点, top-5, 前向20日收盘",
                       "note": "kline_store 生存者偏差 + 53 只复权坏票已按 |ret|<=60% 过滤",
                       "periods": bundle}, f, ensure_ascii=False, indent=1)
        print("已落盘 %s" % outp)
    return 0


def stats_of(recs):
    """把一批锚点记录压成可落盘的统计字典（供 data/_stats 沉淀）。"""
    seen, uni = set(), []
    for r in recs:
        if r["asof"] in seen:
            continue
        seen.add(r["asof"])
        uni.append(r)

    def clean(v):
        return v is not None and -60.0 <= v <= 60.0

    def gv(r, side, code, n):
        return (((r.get("fwd") or {}).get(side) or {}).get(code) or {}).get(str(n))

    def block(sub):
        out = {}
        for side in ("phase", "state3"):
            picks = []
            for r in sub:
                vals = [gv(r, side, c[0], 20) for c in (r.get(side + "_orders") or [])]
                vals = [v for v in vals if clean(v)]
                if vals:
                    picks.append(sum(vals) / len(vals))
            codes = [c[0] for r in sub for c in (r.get(side + "_orders") or [])]
            opens = sum(1 for r in sub if (r.get(side + "_orders") or []))
            naw = 1.0
            for v in picks:
                naw *= (1 + v / 100.0)
            allv = [gv(r, side, c[0], 20) for r in sub for c in (r.get(side + "_orders") or [])]
            allv = [v for v in allv if clean(v)]
            out[side] = {
                "rounds": len(sub), "open_rounds": opens,
                "open_rate": round(opens * 100.0 / len(sub), 1) if sub else None,
                "picks": len(codes), "unique_codes": len(set(codes)),
                "per_round": round(len(codes) / opens, 2) if opens else None,
                "mean20": round(sum(allv) / len(allv), 2) if allv else None,
                "win20": round(sum(1 for v in allv if v > 0) * 100.0 / len(allv), 1) if allv else None,
                "nav20": round(naw, 3),
            }
        return out

    res = {"anchors": len(uni), "range": [uni[0]["asof"], uni[-1]["asof"]] if uni else []}
    for g in ("牛", "震荡", "熊"):
        sub = [r for r in uni if (r.get("regime") or "震荡") == g]
        if sub:
            res[g] = block(sub)
    res["ALL"] = block(uni)
    res["kill"] = {}
    res["admit"] = {}
    for r in uni:
        for c, d in (r.get("missed") or {}).items():
            k = d.get("kill") or "?"
            e = res["kill"].setdefault(k, {"n": 0, "fwds": []})
            e["n"] += 1
            if clean(d.get("fwd")):
                e["fwds"].append(d["fwd"])
        for c, d in (r.get("admit") or {}).items():
            k = d.get("entry") or "?"
            res["admit"][k] = res["admit"].get(k, 0) + 1
    for k, e in res["kill"].items():
        e["mean_fwd"] = round(sum(e["fwds"]) / len(e["fwds"]), 2) if e["fwds"] else None
        e.pop("fwds", None)
    res["failed_nodes"] = {}
    for r in uni:
        for side in ("phase", "state3"):
            for nid in (r.get(side + "_failed") or []):
                key = "%s:%s" % (side, nid)
                res["failed_nodes"][key] = res["failed_nodes"].get(key, 0) + 1
    return res


def fund_nav(period, hold, tag=""):
    """真·基金净值：把每轮 top-k 当成等权持仓，从锚点持有 hold 个交易日，
    逐日累计（重叠窗口自然叠加，空仓日按现金 0%），再和上证同窗口买持对比。

    为什么不用「逐轮收益率连乘」：月度锚点 + 固定 20 日窗口会让窗口间**漏掉/重叠 1~2 日**，
    连乘出来的"净值"会被这些缝隙系统性污染（实测 224 个窗口连乘 1.31，而上证同期只有 0.82）。
    """
    recs = _load_recs(period, tag)
    if not recs:
        print("（%s 无数据）" % period)
        return
    seen, uni = set(), []
    for r in recs:
        if r["asof"] in seen:
            continue
        seen.add(r["asof"])
        uni.append(r)
    uni.sort(key=lambda r: r["asof"])

    cache = load_cache()
    idx_snaps = (cache.get("sh000001") or {}).get("snaps") or []
    dates = [s["date"] for s in idx_snaps]
    d2i = {d: i for i, d in enumerate(dates)}
    close = {}
    for code, ent in cache.items():
        seq = [None] * len(dates)
        for s in ent.get("snaps") or []:
            j = d2i.get(s["date"])
            if j is None:
                continue
            try:
                cv = float(s.get("close") or 0)
            except (TypeError, ValueError):
                cv = 0.0
            seq[j] = cv if cv > 0 else None
        close[code] = seq

    def hold_ret(seq, i0, n):
        """单票 [i0, i0+n] 的买入持有收益；含坏数据(|日涨跌|>21%)判无效。"""
        if not seq or i0 + n >= len(dates) + 0:
            return None
        for j in range(i0, min(i0 + n, len(dates) - 1)):
            a, b = seq[j], seq[j + 1]
            if a and b and abs(b / a - 1.0) > 0.21:
                return None
        a, b = seq[i0], seq[i0 + n]
        if not a or not b:
            return None
        return b / a - 1.0

    def nav_of(side, anchors):
        """逐轮**不重叠**模拟：买 top-k 等权 → 持有 hold 日 → 清仓，下一轮必须等空仓。

        不用「月初买的日频再平衡净值」：那会把高波动票的再平衡方差拖累算进去，
        把两条链的差异放大成"波动率差异"。这里每轮内部买入持有，轮间复利。
        """
        nav, held, busy, wins = 1.0, 0, -1, []
        for r in anchors:
            i0 = d2i.get(r["asof"])
            picks = [c[0] for c in (r.get(side + "_orders") or [])][:5]
            if i0 is None or not picks or i0 <= busy or i0 + hold >= len(dates):
                continue
            rets = [hold_ret(close.get(c), i0, hold) for c in picks]
            rets = [x for x in rets if x is not None]
            if not rets:
                continue
            nav *= (1 + sum(rets) / len(rets))
            held += 1
            busy = i0 + hold
            wins.append(i0)
        return nav, held, wins

    def bench_of(wins):
        """同一个窗口序列上「买上证持有同样天数」——同口径对照（含同样的空仓期）。"""
        nav = 1.0
        for i0 in wins:
            r = hold_ret(close["sh000001"], i0, hold)
            if r is not None:
                nav *= (1 + r)
        return nav

    print()
    print("=" * 84)
    print("基金净值 · 周期=%s · 每轮 top-5 等权 · 持有 %d 个交易日（空仓日按现金）" % (period, hold))
    print("=" * 84)
    print("%-6s %7s | %-10s | %-10s | %-10s | %s"
          % ("行情", "开仓轮", "四相净值", "三态净值", "上证买持", "四相/三态"))
    out = {}
    for g in ("牛", "震荡", "熊", "ALL"):
        sub = [r for r in uni if g == "ALL" or (r.get("regime") or "震荡") == g]
        if not sub:
            continue
        pn, ph, pw = nav_of("phase", sub)
        ln, lh, lw = nav_of("state3", sub)
        pb, lb = bench_of(pw), bench_of(lw)
        out[g] = {"phase": round(pn, 3), "state3": round(ln, 3),
                  "bench_phase": round(pb, 3), "bench_state3": round(lb, 3),
                  "phase_rounds": ph, "state3_rounds": lh, "anchors": len(sub)}
        print("%-6s %3d/%-3d | %7.3f(基准%6.3f) | %7.3f(基准%6.3f) | %+.0f%%"
              % (g, ph, lh, pn, pb, ln, lb, (pn / ln - 1) * 100 if ln else 0))
    p = os.path.join(DATA, "_stats", "phase_attr_fund.json")
    old = {}
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                old = json.load(f)
        except Exception:  # noqa: BLE001
            old = {}
    old["%s_fund_hold%d%s" % (period, hold, ("_" + tag) if tag else "")] = out
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(old, f, ensure_ascii=False, indent=1)
    print("已落盘 %s" % p)


def compare_tags(period, base_tag, tag):
    """配对比较：同一批锚点上，baseline 与消融组的 top-k 前向收益/开仓率差。

    用途：验证「某个节点是不是真的在丢赢家」——关掉它（PHASE_TUNE_* / PHASE_DROP）
    再跑一遍，配对看同一锚点的变化，避免样本差异污染结论。
    """
    a = {r["asof"]: r for r in _load_recs(period, base_tag)}
    b = {r["asof"]: r for r in _load_recs(period, tag)}
    common = sorted(set(a) & set(b))
    if not common:
        print("没有共同锚点：%s(%d) vs %s(%d)" % (base_tag or "baseline", len(a), tag, len(b)))
        return

    def win_ret(r, n):
        vals = []
        for c in (r.get("phase_orders") or []):
            v = ((r.get("fwd") or {}).get("phase") or {}).get(c[0]) or {}
            v = v.get(str(n))
            if v is not None and -60 <= v <= 60:
                vals.append(v)
        return (sum(vals) / len(vals)) if vals else None

    print()
    print("=" * 84)
    print("配对消融：baseline vs %s（%d 个共同锚点，仅四相侧）" % (tag, len(common)))
    print("=" * 84)
    print("%-6s | %-26s | %-26s | %s" % ("天数", "baseline 均值/胜率/开仓率",
                                         tag + " 均值/胜率/开仓率", "配对差"))
    for n in (5, 20, 60):
        def stat(src):
            vals, wins, opens = [], 0, 0
            for d in common:
                r = src[d]
                v = win_ret(r, n)
                if v is not None:
                    vals.append(v)
                    wins += 1 if v > 0 else 0
                if r.get("phase_orders"):
                    opens += 1
            if not vals:
                return None, None, 0
            return sum(vals) / len(vals), wins * 100.0 / len(vals), opens * 100.0 / len(common)
        ma, wa, oa = stat(a)
        mb, wb, ob = stat(b)
        if ma is None or mb is None:
            continue
        print("%-6d | %+6.2f%% %4.0f%% 开%3.0f%%      | %+6.2f%% %4.0f%% 开%3.0f%%      | %+.2fpp"
              % (n, ma, wa, oa, mb, wb, ob, mb - ma))
    print()


def _load_recs(period, tag=""):
    path = out_path(period, tag)
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for ln in f:
            try:
                out.append(json.loads(ln))
            except Exception:  # noqa: BLE001
                pass
    return out


def report_one(period):
    recs = _load_recs(period)
    if not recs:
        print("（%s 无数据）" % period)
        return
    print()
    print("=" * 96)
    print("归因诊断 · 周期=%s · %d 个锚点（%s ~ %s）"
          % (period, len(recs), recs[0]["asof"], recs[-1]["asof"]))
    print("=" * 96)

    def grp(r):
        return r.get("regime") or "震荡"

    def getv(r, side, code, n):
        """json 落盘后 dict 的 int 键变成 str，统一按 str 取。"""
        d = ((r.get("fwd") or {}).get(side) or {}).get(code) or {}
        return d.get(str(n))

    def clean(v):
        """数据卫生：A 股 20 日涨跌幅超过 ±60% 基本都是复权/拆股毛刺（见 fwd_ret 注释）。"""
        return v is not None and -60.0 <= v <= 60.0

    def window_ret(r, side, n):
        vals = []
        for c in (r.get(side + "_orders") or []):
            v = getv(r, side, c[0], n)
            if clean(v):
                vals.append(v)
        return (sum(vals) / len(vals)) if vals else None

    def window_med(r, side, n):
        vals = []
        for c in (r.get(side + "_orders") or []):
            v = getv(r, side, c[0], n)
            if clean(v):
                vals.append(v)
        if not vals:
            return None
        vals.sort()
        m = len(vals) // 2
        return vals[m] if len(vals) % 2 else (vals[m - 1] + vals[m]) / 2.0

    def win_rate(side, n):
        vals = []
        for r in recs_all:
            for c in (r.get(side + "_orders") or []):
                v = getv(r, side, c[0], n)
                if clean(v):
                    vals.append(v)
        return (sum(1 for v in vals if v > 0) * 100.0 / len(vals)) if vals else None

    recs_all = recs

    # 1) 分档收益 + 基金净值 + 开仓率
    print("\n【1】分档：开仓率 / 每轮只数 / 前向收益 / 基金净值（等权 top-k 复利，20日窗口）")
    print("%-4s %4s | %-18s | %-26s | %-26s | %-13s | %s"
          % ("行情", "锚", "开仓率 只数", "四相 5/20/60日", "三态 5/20/60日",
             "净值20日 四/旧", "胜率20日 四/旧"))
    print("-" * 120)
    for g in ("牛", "震荡", "熊", "ALL"):
        sub = recs if g == "ALL" else [r for r in recs if grp(r) == g]
        if not sub:
            continue
        # 去重（同 asof 只留一条）
        seen, uniq = set(), []
        for r in sub:
            if r["asof"] in seen:
                continue
            seen.add(r["asof"])
            uniq.append(r)
        sub = uniq

        def avg(side, n):
            vals = [window_ret(r, side, n) for r in sub]
            vals = [v for v in vals if v is not None]
            return (sum(vals) / len(vals)) if vals else None

        def med(side, n):
            vals = [window_med(r, side, n) for r in sub]
            vals = [v for v in vals if v is not None]
            if not vals:
                return None
            vals.sort()
            m = len(vals) // 2
            return vals[m] if len(vals) % 2 else (vals[m - 1] + vals[m]) / 2.0

        def wr(side, n):
            vals = []
            for r in sub:
                for c in (r.get(side + "_orders") or []):
                    v = getv(r, side, c[0], n)
                    if clean(v):
                        vals.append(v)
            return (sum(1 for v in vals if v > 0) * 100.0 / len(vals)) if vals else None

        def nav(side, n):
            x = 1.0
            for r in sub:
                v = window_ret(r, side, n)
                if v is not None:
                    x *= (1 + v / 100.0)
            return x

        def open_rate(side):
            return sum(1 for r in sub if (r.get(side + "_orders") or [])) * 100.0 / len(sub)

        def per_round(side):
            ns = [len(r.get(side + "_orders") or []) for r in sub if (r.get(side + "_orders") or [])]
            return (sum(ns) / len(ns)) if ns else 0.0

        def fmt(v):
            return ("%+6.2f" % v) if v is not None else "  -   "

        def fmt3(side):
            return "%s/%s/%s" % (fmt(avg(side, 5)), fmt(avg(side, 20)), fmt(avg(side, 60)))

        print("%-4s %4d | %4.0f%%/%4.0f%% %.1f/%.1f | %s | %s | %5.2f/%-6.2f | %s/%s"
              % (g, len(sub), open_rate("phase"), open_rate("state3"),
                 per_round("phase"), per_round("state3"),
                 fmt3("phase"), fmt3("state3"),
                 nav("phase", 20), nav("state3", 20),
                 ("%4.0f%%" % wr("phase", 20)) if wr("phase", 20) is not None else "  - ",
                 ("%4.0f%%" % wr("state3", 20)) if wr("state3", 20) is not None else "  - "))
        print("      中位 5日: 四相 %s / 三态 %s    中位20日: 四相 %s / 三态 %s"
              % (fmt(med("phase", 5)), fmt(med("state3", 5)),
                 fmt(med("phase", 20)), fmt(med("state3", 20))))

    # 1b) 同票重叠 & 亏损归责
    print("\n【1b】两链选股是否同一批（top-k 集合）与亏损归责")
    both = only_p = only_l = 0
    p_loss_shared = p_loss_solo = l_win_shared = 0
    for r in recs:
        pc = {c[0] for c in (r.get("phase_orders") or [])}
        lc = {c[0] for c in (r.get("state3_orders") or [])}
        both += len(pc & lc)
        only_p += len(pc - lc)
        only_l += len(lc - pc)
        for c in pc:
            v = getv(r, "phase", c, 20)
            if v is not None and v <= -3:
                if c in lc:
                    p_loss_shared += 1
                else:
                    p_loss_solo += 1
        for c in lc:
            v = getv(r, "state3", c, 20)
            if v is not None and v >= 3 and c in pc:
                l_win_shared += 1
    print("  共同选中 %d 票 · 仅四相 %d 票 · 仅三态 %d 票" % (both, only_p, only_l))
    print("  四相亏损票：与三态重合 %d 票（=市场问题，非链路问题）／四相独有 %d 票（=链路问题）"
          % (p_loss_shared, p_loss_solo))
    print("  三态盈利票：四相也选中 %d 票（说明四相不是选不到好票，而是仓位/只数/时机不同）"
          % l_win_shared)

    # 2) 漏杀：三态赢家被四相哪个节点丢掉
    print("\n【2】漏杀表：三态 top-k 盈利票(20日≥+3%) 在四相链上第一次消失的节点")
    print("%-22s %6s %8s %s" % ("节点", "次数", "平均20日涨幅", "说明"))
    print("-" * 96)
    kill = {}
    for r in recs:
        for c, d in (r.get("missed") or {}).items():
            k = d.get("kill") or "?"
            e = kill.setdefault(k, {"n": 0, "f": []})
            e["n"] += 1
            if clean(d.get("fwd")):
                e["f"].append(d["fwd"])
    for k, e in sorted(kill.items(), key=lambda kv: -kv[1]["n"]):
        m = sum(e["f"]) / len(e["f"]) if e["f"] else None
        print("%-22s %6d %8s" % (k, e["n"], ("%+.2f%%" % m) if m is not None else "-"))

    # 3) 混入：四相亏货从哪层进来、又是谁放行的
    print("\n【3】混入表：四相 top-k 亏损票(20日≤-3%) 的入口层 + 末段放行节点")
    print("%-22s %6s %s" % ("入口层", "次数", "末段仍放行的节点(前3)"))
    print("-" * 96)
    ent = {}
    for r in recs:
        for c, d in (r.get("admit") or {}).items():
            e = ent.setdefault(d.get("entry") or "?", {"n": 0, "p": {}})
            e["n"] += 1
            for p in (d.get("passed") or []):
                e["p"][p] = e["p"].get(p, 0) + 1
    for k, e in sorted(ent.items(), key=lambda kv: -kv[1]["n"]):
        top = sorted(e["p"].items(), key=lambda kv: -kv[1])[:3]
        print("%-22s %6d %s" % (k, e["n"], "、".join("%s×%d" % t for t in top) or "-"))

    # 4) 节点死亡率（全池视角：进入某节点后消失的比例）
    print("\n【4】各节点「通过率」中位数（输出/输入，只在有输出的节点上统计）")
    print("-" * 96)
    cols = {}
    for r in recs:
        for side in ("phase", "state3"):
            f = r.get(side + "_funnel") or {}
            ids = list(f.items())
            for i in range(1, len(ids)):
                prev, cur = ids[i - 1], ids[i]
                if prev[1] <= 0:
                    continue
                cols.setdefault((side, cur[0]), []).append(cur[1] * 100.0 / prev[1])
    for side in ("phase", "state3"):
        row = [(nid, sorted(v)[len(v) // 2], len(v)) for (s, nid), v in cols.items() if s == side]
        row.sort(key=lambda x: x[1])
        print("  %-6s 最严 6 个: %s" % (side, "、".join("%s %.0f%%" % (a, b) for a, b, _c in row[:6])))
    print()

    # 5) 执行失败节点（PC 端死节点）
    bad = {}
    for r in recs:
        for nid in (r.get("phase_failed") or []):
            bad[("phase", nid)] = bad.get(("phase", nid), 0) + 1
        for nid in (r.get("state3_failed") or []):
            bad[("state3", nid)] = bad.get(("state3", nid), 0) + 1
    if bad:
        print("【5】执行失败节点（抛异常 → 该层实际未生效）")
        for (side, nid), n in sorted(bad.items(), key=lambda kv: -kv[1]):
            print("  %-6s %-20s %d/%d 个锚点失败" % (side, nid, n, len(recs)))
        print()

    out = os.path.join(DATA, "_phase_attr_report_%s.json" % period)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"period": period, "n": len(recs),
                   "kill": {k: {"n": v["n"],
                                "mean_fwd": (sum(v["f"]) / len(v["f"])) if v["f"] else None}
                            for k, v in kill.items()},
                   "admit": {k: {"n": v["n"], "passed": v["p"]} for k, v in ent.items()},
                   "failed": {"%s:%s" % k: v for k, v in bad.items()}},
                  f, ensure_ascii=False, indent=1)
    print("已落盘 %s" % out)


if __name__ == "__main__":
    sys.exit(main())
