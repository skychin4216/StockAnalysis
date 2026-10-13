# -*- coding: utf-8 -*-
"""大盘 regime 闸门 + 高PE降权（2026-10-11）。

用户需求：熊市杀估值中仍选了大量高PE票 —— 拦截或减分；弱市空仓/缩量，
只允许「超跌后的短线」（连跌 N 天后才考虑）。

通过 usecase_pipeline 的 REGIME_GATE 环境变量控制（不配=off，向后兼容）：
  off    = 不影响选股
  report = 只把会被拦截/降权的票写进 ctx.notes，不改输出（小范围验证用）
  on     = 真正拦截/降权

行为（无未来函数，全部用 cache 内已有 snaps）：
  · 弱市(BEAR 或 近 N 日指数急跌)：丢弃未超跌的候选（连跌日 < oversold_min），
    即弱市只留「超跌反弹」型短线；中长线若非超跌同样被清。
  · 高PE(PE静 > pe_high)：弱市对 ratio 降权；CRASH(近 N 日指数暴跌)直接拦截。
"""
import os
import glob
import json

EM_PERF_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "data"))


def _load_pe_map():
    """读 data/_em_perf_YYYYMMDD.json（PE静），返回 {secid: pe_ttm}。失败返回 {}。"""
    files = sorted(glob.glob(os.path.join(EM_PERF_DIR, "_em_perf_*.json")))
    if not files:
        return {}
    try:
        with open(files[-1], "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    items = raw.values() if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    for it in items:
        if not isinstance(it, dict):
            continue
        code = str(it.get("code") or it.get("secid") or "")
        if not code:
            continue
        pe = it.get("pe") or it.get("pe_ttm") or it.get("PE静")
        if pe in (None, "", "—", "-"):
            continue
        try:
            out[code] = float(pe)
        except (TypeError, ValueError):
            continue
    return out


def consecutive_down_days(snaps, win=14):
    """末端连续收盘下跌天数（数据不足返回 0）。"""
    if not snaps or len(snaps) < 2:
        return 0
    n = 0
    for i in range(len(snaps) - 1, 0, -1):
        c0 = (snaps[i - 1] or {}).get("close")
        c1 = (snaps[i] or {}).get("close")
        if c0 and c1 and c1 < c0:
            n += 1
        else:
            break
    return n


def _recent_drop(bench, n=5):
    """指数近 n 日累计涨跌%（无数据返回 0）。"""
    if not bench or len(bench) < n + 1:
        return 0.0
    c0 = (bench[-1 - n] or {}).get("close")
    c1 = (bench[-1] or {}).get("close")
    if not c0 or not c1:
        return 0.0
    return (c1 / c0 - 1) * 100


def apply_regime_gate(scored, cache, mode="report",
                      pe_high=60.0, oversold_min=8, crash_drop=5.0):
    """对 scored(list of {secid, ratio, ...}) 应用闸门。

    返回 (new_scored, report_lines)。mode=report 时 new_scored 不变（仅出报告）。
    """
    if mode not in ("on", "report"):
        return scored, []
    try:
        from _market_env import env_of
    except Exception:
        return scored, ["_market_env 不可用，闸门跳过"]
    bench = (cache.get("sh000001") or cache.get("sh000300") or {}).get("snaps") or []
    env = env_of(bench)
    regime = env.get("regime")
    rd = _recent_drop(bench, 5)
    weak = (regime == "BEAR") or (rd <= -crash_drop * 0.6)  # BEAR 或近5日跌超~3%
    crash = rd <= -crash_drop                          # 近5日暴跌>=5%
    if not weak and not crash:
        return scored, ["regime=%s 近5日%.1f%% → 闸门不触发" % (regime, rd)]
    pe_map = _load_pe_map()
    report = []
    out = []
    for it in scored:
        secid = str(it.get("secid") or it.get("code") or "")
        ratio = float(it.get("ratio") or 0.0)
        snaps = (cache.get(secid) or {}).get("snaps") or []
        pe = pe_map.get(secid)
        # CRASH + 高PE → 直接拦截
        if crash and pe is not None and pe > pe_high:
            report.append("%s PE%.0f CRASH拦截" % (secid, pe))
            continue
        # 弱市只留超跌反弹
        dd = consecutive_down_days(snaps, oversold_min + 4)
        if dd < oversold_min:
            report.append("%s 弱市非超跌(连跌%d<%d)拦截" % (secid, dd, oversold_min))
            if mode == "on":
                continue
        # 高PE 弱市降权
        new_ratio = ratio
        if pe is not None and pe > pe_high:
            pen = min(0.3, 0.002 * (pe - pe_high))
            new_ratio = ratio - pen
            report.append("%s PE%.0f 降权%.2f" % (secid, pe, pen))
        new_it = dict(it)
        new_it["ratio"] = new_ratio
        out.append(new_it)
    return out, report
