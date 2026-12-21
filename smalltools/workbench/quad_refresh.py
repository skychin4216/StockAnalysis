# -*- coding: utf-8 -*-
"""四周期刷新（exe 为主 · 2026-10-26 新增）

等价 APK「我的工作台 → 选股 → ⟳ 刷新」：用**生产同一份** XML usecase 跑
短线 / 中线 / 长线 / 基金 四条链，输出各自命中票，供 exe 的「⚡ 四周期刷新」页实时展示。

    python smalltools/workbench/quad_refresh.py                    # 全部四页
    python smalltools/workbench/quad_refresh.py --types 短线,中线   # 只跑部分
    python smalltools/workbench/quad_refresh.py --asof 2026-10-23  # 指定锚点（默认=最新交易日）
    python smalltools/workbench/quad_refresh.py --common           # 先跑 common 公共研判再播种（慢，但最贴生产）

输出：
  · 控制台实时进度（exe 用 QProcess 读）
  · `data/quad_refresh/<asof>.json`：{asof, state, engine_fp, types: {类型: [命中票]}}
"""
import argparse
import datetime
import io
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

ROOT = os.path.dirname(HERE)
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from usecase_period_map import period_param_of, resolve_usecase, stake_of  # noqa: E402

OUT_DIR = os.path.join(ROOT, "data", "quad_refresh")
INDEXES = ["sh000001", "sz399001", "sz399006", "sh000688"]

# (显示名, 周期 key) —— usecase id 一律由 usecase_period_map 解析，本文件不再自带映射。
# 2026-12-20：此前手抄映射导致与 usecase_screen 漂移（旧链/写死 oscillation），故抽成唯一事实源。
PERIODS = [
    ("短线", "short"),
    ("中线", "mid"),
    ("长线", "long"),
    ("基金", "fund"),
]


def dir_of(state):
    return "BEARISH" if state in ("CRASH", "CRSH", "BEARISH") else str(state)


def fund_picks(stages, signal="base"):
    """基金 usecase 没有 generate_orders 节点：取 n_pure_screen.rows 的 baseBuy（t=tBuy）。"""
    ps = (stages or {}).get("n_pure_screen") or {}
    rows = ps.get("rows") or []
    flag = "tBuy" if signal == "t" else "baseBuy"
    return [{"code": r.get("code"), "name": r.get("name")} for r in rows if r.get(flag)]


def order_row(o):
    code = o.get("secid") or o.get("code") or ""
    return {
        "code": code,
        "name": o.get("name") or "",
        "score": o.get("score"),
        "price": o.get("price"),
        "reason": o.get("reason") or "",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--types", default="", help="逗号子集，如 短线,中线,长线,基金")
    ap.add_argument("--asof", default=None, help="锚点交易日（默认=最新）")
    ap.add_argument("--common", action="store_true", help="先跑 common 公共研判再播种")
    ap.add_argument("--fund-signal", default="base", choices=["base", "t"])
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args()

    if not os.environ.get("AGENT_ORDER_SCORE"):
        os.environ["AGENT_ORDER_SCORE"] = "off"      # 回测/刷新不需要 LLM 排序，省时
    if not os.environ.get("AGENT_SCORE_LLM"):
        os.environ["AGENT_SCORE_LLM"] = "false"

    types = [t for t in (args.types.split(",") if args.types else []) if t]
    t_all = time.time()

    from kline.kline_store import load_store
    from bt.regime.full_cycle_backtest import market_state
    import usecase_pipeline as up
    from usecase_pipeline import UseCaseRunner

    cache = load_store()
    # 2026-12-21 用户规则3：持仓/观察池/热门池自动补进日线宇宙（缺线按需拉取），
    # 并把独立短线库并入，避免像兆威机电这类持仓票根本扫不到。
    try:
        from ingest import dynamic_kline as _DK
        _want = _DK.hot_holdings_codes()
        _est = _DK.ensure_codes(_want, end=None, budget_sec=12.0)
        print("日线宇宙补票：holdings/热门/自选=%d 已有=%d 拉取=%d 失败=%d"
              % (_est.get("want", 0), _est.get("have", 0),
                 _est.get("fetched", 0), _est.get("failed", 0)), flush=True)
        for _sc, _se in (_DK.load_short_store() or {}).items():
            if _sc not in cache:
                cache[_sc] = _se
    except Exception as _e:  # noqa: BLE001
        print("日线宇宙补票跳过：%s" % str(_e)[:120], flush=True)
    all_dates = sorted({s["date"] for e in cache.values() for s in e.get("snaps", [])})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    asof = args.asof or all_dates[-1]
    if asof not in date_to_idx:
        cands = [d for d in all_dates if d <= asof]
        asof = cands[-1] if cands else all_dates[-1]

    a_cache = {}
    for code, ent in cache.items():
        snaps = [s for s in (ent.get("snaps") or []) if s["date"] <= asof]
        if len(snaps) >= 20:
            a_cache[code] = {"name": ent.get("name") or code, "snaps": snaps}

    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}
    idx_snaps = {k: v for k, v in idx_snaps.items() if v}
    # 2026-12-21 规则4：涨停后缩量回踩不破10日线 + 趋势向上候选池（落盘 + APK资产）
    try:
        from first_limit import limit_trend_pool as _LTP
        _ltp_rows = _LTP.scan(a_cache, asof=asof)
        _LTP.save(_ltp_rows, asof=asof)
        print("涨停强趋势候选池 %d 只（买点 %d：回踩缩量%d/放量V反%d/放量回踩%d）→ data/limit_trend_pool.json"
              % (len(_ltp_rows), sum(1 for r in _ltp_rows if r.get("buy_signal")),
                 sum(1 for r in _ltp_rows if r.get("pullback_ok")),
                 sum(1 for r in _ltp_rows if r.get("vol_v_rebound")),
                 sum(1 for r in _ltp_rows if r.get("vol_pullback_ok"))), flush=True)
    except Exception as _e:  # noqa: BLE001
        print("涨停强趋势候选池跳过：%s" % str(_e)[:120], flush=True)
    state = market_state(idx_snaps, asof, all_dates, date_to_idx)
    fp = ""
    try:
        fp = up.engine_fingerprint()
    except Exception:  # noqa: BLE001
        pass

    print("四周期刷新 | 池=%d | 锚点=%s | 大盘=%s | 引擎=%s"
          % (len(a_cache), asof, state, fp), flush=True)

    seed = {"n_market_direction": {"direction": dir_of(state), "state": state}}
    # 2026-12-20 用户口径：大盘下跌/震荡转弱 → 中线/长线/ETF 清仓不选股，只保留短线
    try:
        from market import risk_regime as _RR
        _risk_off, _risk_why, _risk_detail = _RR.risk_off(cache, asof)
    except Exception:  # noqa: BLE001
        _risk_off, _risk_why, _risk_detail = False, "", {}
    if _risk_off:
        print("[风险闸] %s → 中线/长线/基金 清仓跳过，只保留短线选股" % _risk_why, flush=True)
    if args.common:
        print("[1/5] 公共研判 common …", flush=True)
        t0 = time.time()
        try:
            res = UseCaseRunner("common", cache=a_cache, asof=asof, period="short").run(
                with_stages=True)
            cs = {k: v for k, v in (res.get("stages") or {}).items() if v is not None}
            if cs:
                seed = cs
                seed.setdefault("n_market_direction",
                                {"direction": dir_of(state), "state": state})
            print("  common 完成 %.1fs（stage=%d）" % (time.time() - t0, len(cs)), flush=True)
        except Exception as e:  # noqa: BLE001
            print("  ⚠ common 失败，回退逐页完整流程: %s" % str(e)[:120], flush=True)

    out = {"asof": asof, "state": state, "engine_fp": fp,
           "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
           "types": {}}
    for i, (name, period) in enumerate(PERIODS, 1):
        if types and name not in types:
            continue
        if _risk_off and period in ("mid", "long", "fund"):
            print("[%d/4] %s ⛔ 风险闸：%s → 清仓不选股（只保留短线）" % (i, name, _risk_why), flush=True)
            out["types"][name] = []
            continue
        uc_actual = resolve_usecase(period, stake_of(state))
        print("[%d/4] %s（%s）执行中 …" % (i, name, uc_actual), flush=True)
        t0 = time.time()
        try:
            r = UseCaseRunner(uc_actual, cache=a_cache, asof=asof,
                              period=period_param_of(period),
                              seed_stage_outputs=seed).run(with_stages=(name == "基金"))
            if name == "基金":
                picks = fund_picks(r.get("stages") or {}, args.fund_signal)
            else:
                picks = [order_row(o) for o in (r.get("orders") or [])]
        except Exception as e:  # noqa: BLE001
            picks = []
            print("  ⚠ %s 失败: %s" % (name, str(e)[:150]), flush=True)
        out["types"][name] = picks
        dt = time.time() - t0
        if picks:
            print("  ✓ %s %.1fs → %d 只: %s" % (
                name, dt, len(picks),
                "、".join("%s %s" % (p.get("name") or "", p.get("code") or "") for p in picks[:8])),
                flush=True)
        else:
            print("  ○ %s %.1fs → 0 只（闸门全拦或无候选）" % (name, dt), flush=True)

    # 2026-12-21 规则8.1：涨停强趋势候选池达标行并入四周期短线展示（与生产推送同门槛）
    try:
        _sh_items = out.get("types", {}).get("短线") or []
        _sh_items, _ltp_added = _LTP.merge_items(_sh_items, _ltp_rows, asof=asof)
        if _ltp_added:
            out["types"]["短线"] = _sh_items
            print("涨停强趋势并入短线 %d 只: %s" % (
                len(_ltp_added), "、".join(_ltp_added)), flush=True)
    except Exception as _e:  # noqa: BLE001
        print("涨停强趋势并入跳过：%s" % str(_e)[:120], flush=True)
    total = time.time() - t_all
    out["elapsed_s"] = round(total, 1)
    print("全部完成 %.1fs" % total, flush=True)

    if not args.no_save:
        os.makedirs(OUT_DIR, exist_ok=True)
        path = os.path.join(OUT_DIR, "%s.json" % asof)
        with io.open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("已写 %s" % path, flush=True)


if __name__ == "__main__":
    main()
