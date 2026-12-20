# -*- coding: utf-8 -*-
"""四相链 vs 三态链 前向收益对比（2026-11-01）。

同一个锚点、同一份 cache（切成 date<=asof，**无未来函数**），分别跑：

  · 四相链  phase_{period}_{stake}     stake = 大盘三态（强势/中线/跌透）
  · 三态链 {period}_term_{state}_pipeline   state = market_state 方向

取各自订单的 top-k，算前向 5 / 10 / 20 交易日收盘涨幅与胜率，做配对对比。
用途：`_phase_core` 把三态验证节点搬进 C 相之后，确认「换架构不掉收益」。

用法：
  python smalltools/phase/phase_chain_bt.py --period short --recent 12
  python smalltools/phase/phase_chain_bt.py --period mid --recent 8 --k 1,2,3,5
  python smalltools/phase/phase_chain_bt.py --period long --recent 8 --fwd 20,60

输出：控制台对照表 + data/_phase_chain_bt_{period}.json
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
from datetime import date

ROOT = os.path.dirname(HERE)
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ── 回测离线口径（2026-11-01）────────────────────────────────────────────
# generate_orders 里的 LLM agent 打分（_agent_score_layer.enrich_candidates）会联网，
# 历史锚点上没有缓存时会**长时间阻塞**（实测单锚点 20 分钟不返回）。
# 回测目标是比较「链结构 + 规则节点」，不是比较 LLM 文本打分，所以默认全关；
# 需要评估 LLM 增量时显式 --with-llm 打开。
_LLM_ENV = ("AGENT_ORDER_SCORE", "SCORE_LAYER")
if "--with-llm" not in sys.argv:
    for _k in _LLM_ENV:
        os.environ[_k] = "off"
os.environ.setdefault("AGENT_ORDER_MODE", "fused")

from bt.regime.full_cycle_backtest import load_cache, market_state  # noqa: E402
from usecase_pipeline import UseCaseRunner  # noqa: E402

# 大盘方向 -> 四相 stake
_STAKE_OF = {"BULLISH": "bullish", "OSCILLATION": "oscillation",
             "BEARISH": "bearish", "CRASH": "bearish", "CRSH": "bearish"}

_IDX = ("sh000001", "sz399001", "sz399006")

# 2026-11-30：外部注入「四相链 usecase」的工厂钩子（供 A/B 脚本跑旧链基线用）。
# PHASE_USECASE_FACTORY(period, stake) -> usecase dict 或 None。
# 存在时，四相链用返回的 dict 跑（**不改任何 XML 文件**），
# 用于「同一份生产 usecase、只换 C/D 相引用」的基线对比。
# 见 smalltools/term/long_chain_ab.py（v1 曾临时改写生产 XML，会污染守护进程，已废弃）。
PHASE_USECASE_FACTORY = None


def build_asof_cache(cache, asof):
    """全量库切成 date<=asof 的子库（与 _bt_2020 同口径，保证无未来函数）。"""
    out = {}
    for code, ent in cache.items():
        snaps = ent.get("snaps") or []
        sub = [s for s in snaps if s["date"] <= asof]
        if len(sub) >= 20:
            out[code] = {"name": ent.get("name") or code, "snaps": sub}
    return out


def cache_key(cache, code):
    """代码归一化到 cache 的键（四相 orders 给 sh600000，三态可能给裸码 600000）。

    2026-11-01 修：不归一化会导致 (a) 两链重合率恒 0%（set 交集为空），
    (b) 三态前向收益大量取不到 → 样本量对不上、结论不可比。
    """
    c = str(code or "").strip()
    if not c:
        return None
    if c in cache:
        return c
    bare = c[-6:]
    for pref in ("sh", "sz", "bj"):
        k = pref + bare
        if k in cache:
            return k
    return bare if bare in cache else None


def fwd_ret(cache, code, asof, n):
    """asof 起第 n 个交易日收盘相对 asof 收盘的涨幅（%）。数据不足返回 None。

    2026-11-29 数据卫生：kline_store 有 53 只高分红票的「前复权」实为加法复权，
    2016 年前出现近零/负收盘（如 sh601288 2013 收 0.004），会产生 +528% 假收益。
    按 docs 手册已确认口径过滤：close<=0 或单日 |涨跌|>21% 的坏点直接丢弃。
    """
    snaps = (cache.get(code) or {}).get("snaps") or []
    idx = None
    for i, s in enumerate(snaps):
        if s["date"] >= asof:
            idx = i
            break
    if idx is None or idx + n >= len(snaps):
        return None
    c0 = snaps[idx].get("close")
    c1 = snaps[idx + n].get("close")
    if not c0 or not c1 or float(c0) <= 0 or float(c1) <= 0:
        return None
    # 窗口内任一单日 |涨跌|>21% 视为复权坏点
    for j in range(idx + 1, idx + n + 1):
        p, c = snaps[j - 1].get("close"), snaps[j].get("close")
        if not p or not c or float(p) <= 0 or float(c) <= 0:
            return None
        if abs(float(c) / float(p) - 1.0) > 0.21:
            return None
    return (float(c1) / float(c0) - 1.0) * 100.0


def state3_usecase(period, state):
    """把三态链包成一个 usecase dict（绕过 *_period 薄壳，直接跑对应态）。

    ⚠ state 要传**三态 stake**（bullish/oscillation/bearish），不是原始 state：
    三态只有这三条 XML，传 CRASH 会去找不存在的 `*_term_crash_pipeline.xml`（2026-11-01 修）。

    ⚠ 2026-11-02 修：必须补跑 market_rotation_pipeline.xml（市场公共研判）。
    三态的板块精选池 `sector_stock_pool` 依赖 `n_sector_strength`（板块强弱），
    而后者由 market_rotation_pipeline 的 n_sector_strength 节点产出；不补跑则
    sector_stock_pool 拿不到板块 → 候选池退化为全量海选、三态 24 个月只开 1 次仓，
    基准严重失真（单样本 +73% 纯属噪声）。market_rotation 全节点离线可跑（kline_store
    + hot_sector_config），不联网、不阻塞。
    """
    st = str(state).lower()
    if st not in ("bullish", "oscillation", "bearish"):
        st = _STAKE_OF.get(str(state).upper(), "oscillation")
    ref = "usecases/%s_term_%s_pipeline.xml" % (period, st)
    return {
        "id": "state3_%s_%s" % (period, st),
        "name": "state3 %s %s" % (period, st),
        "steps": [
            ("usecases/market_rotation_pipeline.xml", "", "市场公共研判"),
            (ref, "", "state3 %s %s" % (period, st)),
        ],
        "config": {
            "orderType": "%sTermQuant" % period.capitalize(),
            "maxHoldings": "5", "maxStocksPerStrategy": "15",
            "holdingPeriod": period,
            "positionCap": "0.15", "stopLossPct": "-1.5", "takeProfitPct": "1.5",
        },
    }


def is_main_board(code):
    """薄包装：口径单一事实源 = `util.stock_filter.is_main_board`（2026-12-13 统一，
    与 APK `util/BoardUtils.isMainBoard` 同式；裸码 300/301 也会被排除）。"""
    from util.stock_filter import is_main_board as _f
    return _f(code)


def run_chain(uid, cache, asof, period, usecase=None, board="all",
              picks_from="orders", cand_node="n_smart", overrides=None):
    """跑一条链，返回 [(code, score)]（按分数降序）。失败返回 None。

    2026-11-29：picks_from="cand" 时改取 `cand_node` 的 stage 输出作为样本
    （中线 n_smart 每锚点稳定 ~5 只，终极 orders 仅 1/12 锚点出票、样本不足以
    做节点消融）。仅用于消融诊断，不代表生产实际下单口径。

    overrides: {module: {param: value}} 透传给 UseCaseRunner，用于参数网格 A/B。
    """
    try:
        runner = UseCaseRunner(uid, cache=cache, asof=asof, period=period,
                               overrides=overrides)
        res = runner.run(usecase=usecase, with_stages=(picks_from == "cand")) \
            if usecase else runner.run(with_stages=(picks_from == "cand"))
        out = []
        if picks_from == "cand":
            stages = res.get("stages") or {}
            cand = stages.get(cand_node) or []
            if cand and not isinstance(cand, (list, tuple)):
                cand = list(cand) if isinstance(cand, (set, dict)) else []
            for item in cand:
                if isinstance(item, (tuple, list)) and len(item) >= 2:
                    sid, sc = item[0], item[1]
                elif isinstance(item, dict):
                    sid = item.get("secid") or item.get("code") or item.get("symbol")
                    sc = item.get("score") or item.get("strength") or 0.0
                else:
                    continue
                if sid:
                    sid = cache_key(cache, sid) or sid
                    try:
                        out.append((sid, float(sc or 0.0)))
                    except (TypeError, ValueError):
                        out.append((sid, 0.0))
        else:
            for o in res.get("orders") or []:
                sid = o.get("secid") or o.get("code")
                if sid:
                    sid = cache_key(cache, sid) or sid
                    out.append((sid, float(o.get("score") or 0.0)))
        # 板块口径（2026-11-01）：APK 选股入口「仅主板」默认**开**，
        # 线上真实选股里双创/北交根本不进候选池 → 回测必须同口径，
        # 否则四相 top1 会被双创长期占据（实测 43/43 全双创，三态 26/26 全主板）。
        if board == "main":
            out = [x for x in out if is_main_board(x[0])]
        out.sort(key=lambda x: -x[1])
        return out
    except Exception as e:  # noqa: BLE001
        print("  ⚠ %s 失败: %s" % (uid, e))
        return None


def summarize(cache, picks, asof, ks, fwds):
    """top-k 前向均值/胜率。返回 {k: {n: (mean, winrate, cnt)}}。

    2026-11-29：同时把每笔前向收益存到 `raw` 字段（{k: {n: [ret, ...]}}），
    供消融/盈亏比(PF)计算消费；不改变原三元组结构，旧调用方不受影响。
    """
    out = {}
    raw = {}
    for k in ks:
        top = picks[:k]
        out[k] = {}
        raw[k] = {}
        for n in fwds:
            vals = [v for v in (fwd_ret(cache, c, asof, n) for c, _ in top) if v is not None]
            raw[k][n] = vals
            if vals:
                out[k][n] = (sum(vals) / len(vals),
                             sum(1 for v in vals if v > 0) * 100.0 / len(vals),
                             len(vals))
            else:
                out[k][n] = (None, None, 0)
    out["_raw"] = raw
    return out


def month_windows(start="2021-01-01", end=None, day=20):
    from datetime import date
    end = end or date.today().isoformat()
    y, m = int(start[:4]), int(start[5:7])
    cur = date(y, m, day)
    wins = []
    from datetime import date as _d
    while cur.isoformat() < end:
        ny = cur.year + (1 if cur.month == 12 else 0)
        nm = 1 if cur.month == 12 else cur.month + 1
        nxt = _d(ny, nm, day)
        wins.append((cur.isoformat(), nxt.isoformat()))
        cur = nxt
    return wins


def main():
    ap = argparse.ArgumentParser(description="四相链 vs 三态链 前向收益对比")
    ap.add_argument("--period", default="short", choices=["short", "mid", "long"])
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--end", default=None, help="截止日期（含），默认最新交易日；用于锁定回测窗口右端")
    ap.add_argument("--recent", type=int, default=12, help="只跑最近 N 个锚点（0=全部）")
    ap.add_argument("--step", type=int, default=1, help="锚点采样间隔（2=隔月取一个，用于消融提速）")
    ap.add_argument("--anchor", default="month", choices=["month", "week"],
                    help="锚点粒度：month=每月最后交易日（默认）/ week=每周最后交易日（样本×4）")
    ap.add_argument("--k", default="1,2,3,5")
    ap.add_argument("--fwd", default="5,10,20")
    ap.add_argument("--only", default="both", choices=["both", "phase", "state3", "legacy"],
                    help="只跑四相 / 只跑三态 / 两条都跑（三态含 AI 等慢节点，耗时更长）")
    ap.add_argument("--board", default="main", choices=["main", "all"],
                    help="选股板块口径：main=只选主板（对齐 APK「仅主板」默认开）/ all=全市场")
    ap.add_argument("--picks-from", default="orders", choices=["orders", "cand"],
                    help="样本来源：orders=最终订单（生产口径）/ cand=候选节点输出（消融诊断用）")
    ap.add_argument("--cand-node", default="n_smart",
                    help="--picks-from cand 时取哪个 stage 节点，默认 n_smart")
    ap.add_argument("--strict-override", default="",
                    help="strict_selection 参数网格覆盖，k=v;k=v，如 "
                         "convergenceThreshold=4;minDrawdownPct=15")
    ap.add_argument("--no-by-state", action="store_true",
                    help="不输出 牛/震荡/熊 分档表（默认输出，用户口径：必须分市场状态统计）")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    # 2026-11-01 用户口径：系统里「只选主板」开关默认**打开**，回测必须同口径。
    # ⚠ 必须显式写 env：`_phase_core.phase_screen` 现在默认继承 MAIN_BOARD_ONLY=1，
    #   只传 --board all 而不写 env 的话，四相内部仍会只选主板。
    os.environ["PHASE_BOARD_ONLY"] = "main" if args.board == "main" else "all"

    # 2026-11-04：对外统一叫「三态」，--only legacy 作为旧名别名保留。
    if args.only == "legacy":
        args.only = "state3"
    ks = [int(x) for x in args.k.split(",") if x.strip()]
    fwds = [int(x) for x in args.fwd.split(",") if x.strip()]
    overrides = None
    if args.strict_override:
        overrides = {"strict_selection": {}}
        for pair in args.strict_override.split(";"):
            if "=" in pair:
                kk, vv = pair.split("=", 1)
                overrides["strict_selection"][kk.strip()] = vv.strip()
        print("strict_selection 覆盖:", overrides)

    print("加载 K 线库 …")
    cache = load_cache()
    all_dates = sorted({s["date"] for e in cache.values()
                        for s in (e.get("snaps") or [])})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}

    if args.anchor == "week":
        # 周度锚点（2026-11-01）：月锚点单档只有 3~22 个样本，做不了「攻胜率」的验证。
        # 取每周最后一个交易日 → 样本 ×4。
        wk = {}
        for d in all_dates:
            if d < args.start:
                continue
            y, m, dd = int(d[:4]), int(d[5:7]), int(d[8:10])
            wk[date(y, m, dd).isocalendar()[:2]] = d
        anchors = sorted(wk.values())
    else:
        wins = month_windows(args.start)
        anchors = []
        for ws, we in wins:
            cands = [d for d in all_dates if ws <= d < we]
            if cands:
                anchors.append(cands[-1])
    if args.step > 1:
        anchors = anchors[::args.step]
    if args.end:
        anchors = [a for a in anchors if a <= args.end]
    if args.recent:
        anchors = anchors[-args.recent:]
    print("周期=%s 锚点 %d 个：%s ~ %s" % (args.period, len(anchors),
                                          anchors[0], anchors[-1]))

    rows = []
    t0 = time.time()
    for i, asof in enumerate(anchors, 1):
        idx_snaps = {s: (cache.get(s) or {}).get("snaps") or [] for s in _IDX}
        st = market_state(idx_snaps, asof, all_dates, date_to_idx)
        state = str(st if not isinstance(st, dict) else st.get("state") or "OSCILLATION").upper()
        stake = _STAKE_OF.get(state, "oscillation")
        ac = build_asof_cache(cache, asof)

        t1 = time.time()
        ph_uc = None
        if PHASE_USECASE_FACTORY is not None:
            try:
                ph_uc = PHASE_USECASE_FACTORY(args.period, stake)
            except Exception as e:  # noqa: BLE001
                print("  ⚠ PHASE_USECASE_FACTORY 失败: %s" % e)
                ph_uc = None
        ph = (run_chain("phase_%s_%s" % (args.period, stake), ac, asof, args.period,
                        usecase=ph_uc, board=args.board, picks_from=args.picks_from,
                        cand_node=args.cand_node)
              if args.only != "state3" else []) or []
        t2 = time.time()
        lg = (run_chain("state3_%s" % args.period, ac, asof, args.period,
                        usecase=state3_usecase(args.period, state), board=args.board,
                        picks_from=args.picks_from, cand_node=args.cand_node,
                        overrides=overrides)
              if args.only != "phase" else []) or []
        t3 = time.time()

        # 两链选出结果的重合率（以三态为基准：三态选出的票里有多少也被四相选中）
        overlap = {}
        for k in ks:
            a = {c for c, _ in ph[:k]}
            b = [c for c, _ in lg[:k]]
            overlap[k] = (sum(1 for c in b if c in a) * 100.0 / len(b)) if b else None

        ph_sum = summarize(cache, ph, asof, ks, fwds)
        lg_sum = summarize(cache, lg, asof, ks, fwds)
        row = {
            "asof": asof, "state": state, "stake": stake,
            "phase_n": len(ph), "state3_n": len(lg),
            "phase": ph_sum, "state3": lg_sum,
            "overlap": overlap,
            "phase_ms": int((t2 - t1) * 1000), "state3_ms": int((t3 - t2) * 1000),
            "phase_codes": [c for c, _ in ph[:max(ks)]],
            "state3_codes": [c for c, _ in lg[:max(ks)]],
            "phase_rets_raw": ph_sum.get("_raw"),
            "state3_rets_raw": lg_sum.get("_raw"),
        }
        rows.append(row)
        print("  [%d/%d] %s %-12s 四相 %d 只(%dms) / 三态 %d 只(%dms)"
              % (i, len(anchors), asof, state, len(ph), row["phase_ms"],
                 len(lg), row["state3_ms"]))
    print("总耗时 %.0fs" % (time.time() - t0))

    # ── 汇总（按锚点等权平均）──
    def agg(side, k, n):
        vals = [r[side][k][n][0] for r in rows if r[side][k][n][0] is not None]
        wins_ = [r[side][k][n][1] for r in rows if r[side][k][n][1] is not None]
        return (sum(vals) / len(vals) if vals else None,
                sum(wins_) / len(wins_) if wins_ else None,
                len(vals))

    def group_of(state):
        """市场状态归并（2026-11-01 用户口径：熊市/震荡市/牛市必须**分别**统计）。"""
        s = str(state).upper()
        if s == "BULLISH":
            return "牛市"
        if s == "OSCILLATION":
            return "震荡市"
        return "熊市"                     # BEARISH / CRASH

    def agg_state(side, k, n, grp):
        """同 agg，但只在某个市场状态档内聚合。返回 (均值, 胜率, 有样本数, 锚点数)。"""
        sub = [r for r in rows if group_of(r["state"]) == grp]
        vals = [r[side][k][n][0] for r in sub if r[side][k][n][0] is not None]
        win_ = [r[side][k][n][1] for r in sub if r[side][k][n][1] is not None]
        return (sum(vals) / len(vals) if vals else None,
                sum(win_) / len(win_) if win_ else None,
                len(vals), len(sub))

    print()
    print("=" * 92)
    print("四相链 vs 三态链（周期=%s，%d 锚点等权）" % (args.period, len(rows)))
    print("=" * 92)
    print("%-6s %-5s | %-24s | %-24s | %s"
          % ("top-k", "天数", "四相 均值/胜率/样本", "三态 均值/胜率/样本", "配对差(pp)"))
    print("-" * 92)
    summary = {}
    for k in ks:
        for n in fwds:
            a = agg("phase", k, n)
            b = agg("state3", k, n)
            diff = (a[0] - b[0]) if (a[0] is not None and b[0] is not None) else None
            fmt = lambda t: ("%+6.2f%% / %5.1f%% / %2d" % (t[0], t[1], t[2])
                             if t[0] is not None else "%s / %s / 0" % ("-", "-"))
            print("%-6d %-5d | %-24s | %-24s | %s"
                  % (k, n, fmt(a), fmt(b),
                     ("%+.2f" % diff) if diff is not None else "-"))
            summary["%s_k%d_fwd%d" % (args.period, k, n)] = {
                "phase_mean": a[0], "phase_win": a[1], "phase_n": a[2],
                "state3_mean": b[0], "state3_win": b[1], "state3_n": b[2],
                "diff": diff,
            }
    print("-" * 92)

    # ── 按市场状态分档（2026-11-01 用户口径：牛/震荡/熊 必须分别统计）──
    by_state = {}
    if not args.no_by_state:
        for grp in ("牛市", "震荡市", "熊市"):
            sub = [r for r in rows if group_of(r["state"]) == grp]
            if not sub:
                continue
            print()
            print("-" * 92)
            print("【%s】%d 锚点（%s）｜板块口径 %s"
                  % (grp, len(sub), "/".join(sorted({r["state"] for r in sub})), args.board))
            print("%-6s %-5s | %-24s | %-24s | %s"
                  % ("top-k", "天数", "四相 均值/胜率/样本", "三态 均值/胜率/样本", "配对差(pp)"))
            for k in ks:
                for n in fwds:
                    a = agg_state("phase", k, n, grp)
                    b = agg_state("state3", k, n, grp)
                    if a[0] is None and b[0] is None:
                        continue
                    diff = (a[0] - b[0]) if (a[0] is not None and b[0] is not None) else None
                    fmt2 = lambda t: ("%+6.2f%% / %5.1f%% / %2d" % (t[0], t[1], t[2])
                                      if t[0] is not None else "%s / %s / 0" % ("-", "-"))
                    print("%-6d %-5d | %-24s | %-24s | %s"
                          % (k, n, fmt2(a), fmt2(b),
                             ("%+.2f" % diff) if diff is not None else "-"))
                    by_state["%s_k%d_fwd%d" % (grp, k, n)] = {
                        "anchors": a[3],
                        "phase_mean": a[0], "phase_win": a[1], "phase_n": a[2],
                        "state3_mean": b[0], "state3_win": b[1], "state3_n": b[2],
                        "diff": diff,
                    }

    # 重合率（三态选出的票里，有多少也被四相选中）
    print()
    print("选出结果重合率（四相 ∩ 三态 / 三态）")
    ov_summary = {}
    for k in ks:
        vals = [r["overlap"][k] for r in rows if r.get("overlap", {}).get(k) is not None]
        if vals:
            m = sum(vals) / len(vals)
            ov_summary[k] = m
            print("  top-%-2d  平均重合 %5.1f%%（%d 个锚点有样本）" % (k, m, len(vals)))
        else:
            ov_summary[k] = None
            print("  top-%-2d  无样本（两链都空仓或只跑单链）" % k)

    over = [v for v in summary.values() if v["diff"] is not None]
    if over:
        pos = sum(1 for v in over if v["diff"] > 0)
        print()
        print("配对差为正：%d/%d；平均差 %+.2fpp"
              % (pos, len(over), sum(v["diff"] for v in over) / len(over)))

    suffix = "" if args.board == "all" else "_main"
    out = args.out or os.path.join(
        ROOT, "data", "_phase_chain_bt_%s%s.json" % (args.period, suffix))
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"period": args.period, "board": args.board, "anchors": anchors,
                   "summary": summary, "by_state": by_state, "rows": rows},
                  f, ensure_ascii=False, indent=1)
    print("已落盘 %s" % out)


if __name__ == "__main__":
    main()
