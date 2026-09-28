#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AutoQuant × smalltools 同引擎选股（exe 侧最新交易日选股）。

核心思路：不重新实现选股逻辑，而是**直接桥接 smalltools 引擎**，
与拟合/回测使用完全相同的代码路径，做到逻辑零漂移：

  数据源   data/kline_store.json （与拟合同源）
  大盘状态 market_state()   （CRASH 检测 + 三指数 MA 排列 triple_vote）
  选股引擎 超短/短 BULLISH → trend_follow_scan()；其余 → analyze_snaps()（13项粘合）
  硬过滤   _pool_filters.extra_filter()（ST/主板/板块代理/粘合持续/短线关键项）
  卖出规则 sell_rule_for(period, state)（backtest_params.json 9 格矩阵）

用法：
  python screen_smalltools.py                 # 最新交易日选股
  python screen_smalltools.py --asof 2026-08-20   # 指定日期
  python screen_smalltools.py --period 短线   # 只看某周期
  python screen_smalltools.py --out data/screen_report.json

打包：frozen(PyInstaller) 时 smalltools 已随 walk_forward 收集进 _MEIPASS，
     走与 walk_forward.py 相同的桥接路径。
"""
import argparse
import json
import os
import sys
import traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

# ── 桥接 smalltools 引擎（与 walk_forward.py 相同模式）──────────────
if getattr(sys, "frozen", False):
    # PyInstaller 打包：smalltools 模块收集进 _MEIPASS 根
    SMALLTOOLS_DIR = HERE
else:
    SMALLTOOLS_DIR = os.path.normpath(os.path.join(HERE, "..", "smalltools"))
if SMALLTOOLS_DIR not in sys.path:
    sys.path.insert(0, SMALLTOOLS_DIR)

try:
    from _full_cycle_backtest import (
        load_cache, market_state, INDEXES, WINDOWS,
    )
    from _full_cycle_backtest import sell_rule_for
    from _profit_backtest import TREND_PERIODS
    from backtest_guangmo import analyze_snaps, PARAMS, parse_market_regime
    from _trend_proto import trend_follow_scan
    from _pool_filters import extra_filter, build_sector_ret_table
    _BRIDGE_OK = True
except Exception as _e:  # pragma: no cover - 打包降级
    _BRIDGE_OK = False
    _BRIDGE_ERR = str(_e)

# 周期展示顺序
PERIODS = ["超短", "短线", "中线", "长线"]
PERIOD_LABEL = {"超短": "超短线", "短线": "短线", "中线": "中线", "长线": "长线"}
STATE_CN = {"BULLISH": "牛市", "OSCILLATION": "震荡", "BEARISH": "熊市", "CRASH": "暴跌", "UNKNOWN": "未知"}


def all_trading_dates(cache):
    """取所有交易日（并集，排序）。"""
    dates = set()
    for ent in cache.values():
        for s in ent.get("snaps") or []:
            dates.add(s["date"])
    return sorted(dates)


def filter_asof(snaps, asof):
    return [s for s in snaps if s["date"] <= asof]


def analyze_one(period, code, ent, asof, all_dates, date_to_idx, idx_snaps, cache):
    """对单只股票按周期跑 smalltools 引擎，返回 (是否选中, 明细 dict) 或 None。"""
    name = ent.get("name") or code
    snaps = ent.get("snaps") or []
    sub = filter_asof(snaps, asof)
    if len(sub) < 20:
        return None
    sub = [dict(s) for s in sub]
    sub[-1]["name"] = name

    # 大盘状态（该 asof 只算一次，由外层传入）
    state = market_state(idx_snaps, asof, all_dates, date_to_idx)
    sel_trend = state if state in ("BULLISH", "BEARISH") else ("BEARISH" if state == "CRASH" else "OSCILLATION")

    detail = {
        "code": code, "name": name, "period": PERIOD_LABEL[period],
        "asof": asof, "market_state": state, "sel_trend": sel_trend,
    }
    try:
        # 趋势跟随分支（超短/短 BULLISH）与粘合分支（其余）
        if period in TREND_PERIODS and parse_market_regime(state) == "BULLISH":
            # trend_follow_scan 在 ST 过滤等路径返回 4 元组（passed, pc, [], {"filtered": ...}），需兼容
            out = trend_follow_scan(sub, state, TREND_PERIODS[period])
            if len(out) == 5:
                passed, pc, tc, res, extra = out
            else:
                passed, pc, tc, res, extra = out[0], out[1], out[2], {}, {"note": out[3]}
            detail.update({
                "engine": "trend_follow", "passed_count": pc, "total_checks": tc,
                "checks": res, "extra": extra,
            })
            if not passed:
                return None
        else:
            # 事件库注入：活跃宏观事件的强受益词进 analyze 放宽通道（macroSectorKeywords）
            try:
                from _event_kb import boost_keywords  # noqa: PLC0415
                PARAMS[period]["macroSectorKeywords"] = boost_keywords(asof)
            except Exception:
                PARAMS[period].pop("macroSectorKeywords", None)
            r = analyze_snaps(sub, PARAMS[period], sel_trend)
            if not bool(r.get("passed")):
                return None
            detail.update({
                "engine": "sticky", "passed_count": r.get("passCount", 0),
                "total_checks": r.get("totalChecks", 0),
                "checks": r.get("checks", {}), "extra": {},
            })
        # 硬过滤（ST/主板/板块代理/粘合持续/短线关键项）
        if not extra_filter(code, name, detail, period, cache, all_dates, date_to_idx, asof):
            return None
    except Exception as e:
        detail["error"] = str(e)
        traceback.print_exc()
        return None
    return detail


def screen_asof(cache, asof, periods=None):
    """对指定日期跑选股，返回 {period: [选股明细]} 与大盘状态计数。"""
    periods = periods or PERIODS
    all_dates = all_trading_dates(cache)
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}
    # 预计算板块近20日涨幅表（与 collect_signals 一致）
    build_sector_ret_table(cache)

    result = {}
    for period in periods:
        hits = []
        for code, ent in cache.items():
            if code.startswith("sh000") or code.startswith("sz399"):
                continue
            d = analyze_one(period, code, ent, asof, all_dates, date_to_idx, idx_snaps, cache)
            if d:
                hits.append(d)
        result[period] = hits
    return result, {}


# ---------------------------------------------------------------------------
# GUI 适配层：把 smalltools 引擎选股结果转成 period_selector.SelectionReport
# （复用其 dataclass，让 autoquant GUI 渲染层/position_planner 零改动即切换到
#  与 exe 完全相同的选股引擎）
# ---------------------------------------------------------------------------
_PERIOD_KEY_CN = {"ultra_short": "超短", "short": "短线", "mid": "中线", "long": "长线"}
_STATE_DIR = {"BULLISH": "BULLISH", "OSCILLATION": "OSCILLATION",
              "BEARISH": "BEARISH", "CRASH": "BEARISH", "UNKNOWN": "OSCILLATION"}
_STATE_STRENGTH = {"BULLISH": 75.0, "OSCILLATION": 50.0, "BEARISH": 30.0, "CRASH": 12.0}


def screen_as_reports(cache, asof, periods=None, top_n=None, names=None):
    """smalltools 引擎选股 → {period_key: SelectionReport}（GUI 兼容结构）。

    Args:
        cache: smalltools 的 data/kline_store.json 内容（load_cache()）。
        asof: 选股日期 YYYY-MM-DD。
        periods: GUI 周期 key 列表（ultra_short/short/mid/long），默认全部。
        top_n: 每周期最多取几只（默认全部）。
        names: {code: 名称} 补充映射（可选）。
    Returns:
        {period_key: SelectionReport}。period_selector 的 dataclass 仅在函数内
        导入，避免 CLI 模式额外加载 pandas 依赖。
    """
    from autoquant.period_selector import (  # noqa: PLC0415
        SelectionReport, SelectionResult, MarketState, AdaptiveProfile, PERIOD_NAMES,
    )
    periods = periods or ["ultra_short", "short", "mid", "long"]
    cn_periods = [_PERIOD_KEY_CN[p] for p in periods]
    result, _ = screen_asof(cache, asof, cn_periods)
    names = names or {}
    reports = {}
    for p in periods:
        cn = _PERIOD_KEY_CN[p]
        hits = result.get(cn, [])
        state = hits[0]["market_state"] if hits else "OSCILLATION"
        direction = _STATE_DIR.get(state, "OSCILLATION")
        strength = _STATE_STRENGTH.get(state, 50.0)
        rule = sell_rule_for(PERIOD_NAMES[p], state)
        profile = AdaptiveProfile(
            direction=direction, strength=strength, score_threshold=50.0,
            max_stock_count=top_n or len(hits),
            stop_loss=float(rule.get("sl", 5)) / 100.0,
            take_profit=float(rule.get("tp", 10)) / 100.0,
            lookback_mult=1.0, convergence_mult=1.0, drawdown_mult=1.0,
        )
        results = []
        ranked = sorted(hits, key=lambda x: -x["passed_count"])
        if top_n:
            ranked = ranked[:top_n]
        for i, d in enumerate(ranked):
            checks = d.get("checks") or {}
            passed_checks = [
                k for k, v in checks.items()
                if (isinstance(v, (list, tuple)) and v and v[0])
                or (isinstance(v, dict) and bool(v.get("ok", v.get("passed", False))))
            ]
            eng = "趋势跟随" if d["engine"] == "trend_follow" else "粘合"
            total = d.get("total_checks", 0)
            results.append(SelectionResult(
                symbol=d["code"], name=d.get("name") or names.get(d["code"], ""),
                period=p, passed=True, pass_count=d.get("passed_count", 0),
                total_checks=total,
                strength=(d.get("passed_count", 0) / total * 100.0) if total else 0.0,
                passed_checks=passed_checks, is_probe=False, is_top1=(i == 0),
                pre20=float("nan"),
                advice=f"{eng} {d.get('passed_count', 0)}/{total} "
                       f"[{STATE_CN.get(state, state)}]",
            ))
        reports[p] = SelectionReport(
            period=p, market=MarketState(direction=direction, strength=strength,
                                         available=True),
            profile=profile, results=results, blocked=False, reason="",
        )
    return reports


def fmt_checks(checks, passed_count=None):
    """格式化检查明细为可读字符串。"""
    if isinstance(checks, dict) and checks:
        items = []
        for k, v in checks.items():
            if isinstance(v, (list, tuple)) and v:
                ok = v[0]
                items.append(f"{k}{'✓' if ok else '✗'}")
            elif isinstance(v, dict):
                ok = v.get("ok", v.get("passed", False))
                items.append(f"{k}{'✓' if bool(ok) else '✗'}")
            else:
                items.append(f"{k}={v}")
        return " ".join(items)
    return ""


def print_report(result, asof, state_counter=None):
    """打印控制台报告 + 卖出规则。"""
    print("=" * 84)
    print(f"AutoQuant × smalltools 同引擎选股报告  截至 {asof}")
    print("=" * 84)
    for period in PERIODS:
        hits = result.get(period, [])
        print(f"\n【{PERIOD_LABEL[period]}】 选中 {len(hits)} 只")
        if not hits:
            print("    — 无选股信号 —")
            continue
        for d in sorted(hits, key=lambda x: -x["passed_count"]):
            eng = "趋势跟随" if d["engine"] == "trend_follow" else "粘合"
            st = STATE_CN.get(d["market_state"], d["market_state"])
            extra = d.get("extra") or {}
            ex = ""
            if "drawdown" in extra:
                ex = f"  回撤{extra['drawdown']:.1f}% 量比{extra['vr']:.2f} 涨{extra['chg']:.2f}%"
            print(f"    {d['name']}({d['code']}) {eng} {d['passed_count']}/{d['total_checks']}"
                  f" [{st}]{ex}")
            ck = fmt_checks(d.get("checks"))
            if ck:
                print(f"         {ck}")
        # 该周期×大盘状态卖出规则（9格矩阵）
        state = hits[0]["market_state"] if hits else "OSCILLATION"
        rule = sell_rule_for(PERIOD_LABEL[period], state)
        print(f"    → 卖出规则[{STATE_CN.get(state, state)}]: "
              f"style={rule.get('style')} maxHold={rule.get('maxHold')} "
              f"tp={rule.get('tp')}% sl={rule.get('sl')}% "
              f"streakDays={rule.get('streakDays')} maBreak={rule.get('maBreak')}")

    if state_counter:
        print("\n大盘状态分布:", dict(state_counter))
    print("\n" + "=" * 84)


def main():
    ap = argparse.ArgumentParser(description="AutoQuant × smalltools 同引擎选股")
    ap.add_argument("--asof", default=None, help="选股日期 YYYY-MM-DD（默认最新交易日）")
    ap.add_argument("--period", default=None, help="只看某周期：超短/短线/中线/长线")
    ap.add_argument("--out", default=None, help="结果 JSON 输出路径")
    args = ap.parse_args()

    if not _BRIDGE_OK:
        print(f"[错误] smalltools 引擎桥接失败: {_BRIDGE_ERR}", file=sys.stderr)
        return 2

    cache = load_cache()
    all_dates = all_trading_dates(cache)
    asof = args.asof or all_dates[-1]
    if asof not in all_dates:
        # 允许给定非交易日，取最近历史交易日
        prev = [d for d in all_dates if d <= asof]
        if not prev:
            print(f"[错误] asof={asof} 早于全部数据", file=sys.stderr)
            return 2
        asof = prev[-1]
        print(f"[提示] asof 取最近交易日 {asof}")

    periods = [args.period] if args.period else PERIODS
    result, state_counter = screen_asof(cache, asof, periods)
    print_report(result, asof, state_counter)

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"asof": asof, "result": result}, f, ensure_ascii=False, indent=2)
        print(f"\n[已写入 {args.out}]")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
