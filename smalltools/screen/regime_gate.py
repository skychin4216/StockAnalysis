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
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import glob
import json

EM_PERF_DIR = os.path.normpath(os.path.join(
    TOOLS, "..", "data"))


def _load_pe_map():
    """PE静 映射（2026-11-07 修复：旧实现恒返回空）。

    旧实现有两个 bug：① `sorted(glob("_em_perf_*.json"))[-1]` 按字典序会选到
    `_em_perf_hist.json`（'h' > 日期数字），而不是当日文件；② 无论 hist 还是
    `_em_perf_YYYYMMDD.json`，结构都是 `{period, perf: {6位码: {ystz,sjltz,roe}}}`
    ——**根本没有 pe 字段**，遍历 raw.values() 自然一条都取不到。
    后果：regime 闸门的「高PE弱市降权 / CRASH+高PE剔除」从未真正生效。

    改为读 `data/round_tables/*.csv` 的「PE静」列：
      · 与 `smalltools/pick/pick_quality_gate.py` 的样本外验证特征**同源**（避免口径漂移）
      · PE 变动慢，用最近 14 份归档表足够；零联网、零额外开销
      · 同时写 6 位裸码与 sh/sz/bj 全码键，兼容两种 secid 形态
    """
    import csv
    import re
    round_dir = os.path.normpath(os.path.join(
        TOOLS, "data", "round_tables"))
    files = sorted(glob.glob(os.path.join(round_dir, "*.csv")))[-14:]
    out = {}
    for path in files:
        hdr = None
        try:
            with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
                for cells in csv.reader(f):
                    if not cells:
                        continue
                    if cells[0].strip() == "分段":
                        hdr = [str(c).strip() for c in cells]
                        continue
                    if not hdr:
                        continue
                    idx = {h: i for i, h in enumerate(hdr)}
                    ci, pi = idx.get("代码"), idx.get("PE静")
                    if ci is None or pi is None or ci >= len(cells) or pi >= len(cells):
                        continue
                    bare = str(cells[ci]).strip()
                    if not re.match(r"^\d{6}$", bare):
                        continue
                    try:
                        pe = float(str(cells[pi]).strip())
                    except (TypeError, ValueError):
                        continue
                    if pe == 0 or pe != pe:
                        continue
                    out[bare] = pe
                    for pre in ("sh", "sz", "bj"):
                        out[pre + bare] = pe
        except (OSError, UnicodeError):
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


def _state3(bench):
    """调用市场三态引擎判大盘 BULLISH/OSCILLATION/BEARISH/CRASH；异常回落「中线」。

    三态是 regime 系数与仓位档的单一入口，本地兜底保证选股链不会因指数缺数据中断。
    """
    try:
        from market.market_env import state3
        return state3(bench)
    except Exception:
        return {"label": "中线", "pos60": None, "chg5": 0.0, "chg20": 0.0, "note": ""}


def _pos60(snaps):
    """60 日区间位置 = (现价 - 60日最低) / (60日最高 - 60日最低) × 100。

    用于 regime 闸门的高位/低位判据（高位降系数防追高、低位放宽）；
    少于 20 根 K 线或高低重复时返回 None 表示「样本不足，不施加该判据」。
    """
    if not snaps or len(snaps) < 20:
        return None
    win = snaps[-60:] if len(snaps) >= 60 else snaps
    hi = max(float((s or {}).get("high") or (s or {}).get("close") or 0) for s in win)
    lo = min(float((s or {}).get("low") or (s or {}).get("close") or 1e9) for s in win)
    c = float((snaps[-1] or {}).get("close") or 0)
    if hi <= lo or c <= 0:
        return None
    return (c - lo) / (hi - lo) * 100


def _entry_fields(it):
    """兼容 scored 的两种元素形态（2026-11-01 修）。

    generate_orders 上游给的是 `[(cid, score), ...]` 元组，本模块历史只认
    `{secid/code, ratio}` 字典 → 默认 REGIME_GATE=coef 时必然抛
    `'tuple' object has no attribute 'get'`，被调用方 except 吞掉，regime 系数
    实际从未生效。此处统一取 (secid, ratio)。
    """
    if isinstance(it, dict):
        return (str(it.get("secid") or it.get("code") or ""),
                float(it.get("ratio") or it.get("score") or 0.0))
    try:
        return str(it[0]), float(it[1] or 0.0)
    except (TypeError, IndexError, ValueError):
        return "", 0.0


def _entry_with_ratio(it, new_ratio, coef):
    """按入参形态写回（dict 补 ratio/regime_coef；元组保持 (cid, score)）。"""
    if isinstance(it, dict):
        new_it = dict(it)
        new_it["ratio"] = new_ratio
        new_it["regime_coef"] = round(coef, 3)
        return new_it
    return (it[0], round(new_ratio, 4))


def apply_regime_coef(scored, cache, mode="coef", pe_high=60.0,
                      oversold_min=8, crash_drop=5.0):
    """**系数版** regime 闸门（2026-10-31 用户需求：regime 系数接入选股闸门）。

    与 [apply_regime_gate]（硬拦截）区别：这里默认只**乘系数**，不删票 ——
    硬否决在历史验证里会丢好票（见 docs §16），系数版保留全部候选、只改排序。

    系数规则（bench = 上证指数）：
      · 跌透：非超跌(连跌<oversold_min) ×0.75；高PE(>pe_high) ×0.80；
              超跌(连跌≥oversold_min) ×1.05（跌透时超跌反弹是最优格）
      · 中线：高PE ×0.90；其余 ×1.0
      · 强势：超跌 ×0.95（强势中追跌不划算）；贴新高(pos60≥80) ×1.05；高PE 不罚
      · 任意 regime 下：近5日 ≤ -crash_drop（CRASH）且 高PE → 系数 0（剔除，唯一硬动作）
    mode="report" 只出报告不改动；mode="off" 直接返回。

    返回 (new_scored, report_lines)，report 第 1 行带三态标签供推送复用。
    """
    if mode not in ("on", "coef", "report"):
        return scored, []
    bench = (cache.get("sh000001") or cache.get("sh000300") or {}).get("snaps") or []
    st = _state3(bench)
    rd = _recent_drop(bench, 5)
    crash = rd <= -crash_drop
    label = st.get("label") or "中线"
    head = ("regime系数(%s) 大盘=%s 5日%+.1f%% 20日%+.1f%% | 跌透×0.75非超跌/×0.80高PE"
            % (mode, label, st.get("chg5") or 0, st.get("chg20") or 0))
    pe_map = _load_pe_map()
    out, report = [], [head]
    for it in scored:
        secid, ratio = _entry_fields(it)
        snaps = (cache.get(secid) or {}).get("snaps") or []
        pe = pe_map.get(secid)
        high_pe = pe is not None and pe > pe_high
        dd = consecutive_down_days(snaps, oversold_min + 4)
        oversold = dd >= oversold_min
        pos = _pos60(snaps)
        coef, why = 1.0, ""
        if label == "跌透":
            if not oversold:
                coef *= 0.75
                why += "非超跌×0.75 "
            else:
                coef *= 1.05
                why += "超跌×1.05 "
            if high_pe:
                coef *= 0.80
                why += "高PE×0.80 "
        elif label == "强势":
            if oversold:
                coef *= 0.95
                why += "强势追跌×0.95 "
            if pos is not None and pos >= 80:
                coef *= 1.05
                why += "贴新高×1.05 "
        else:  # 中线
            if high_pe:
                coef *= 0.90
                why += "高PE×0.90 "
        if crash and high_pe:
            coef = 0.0
            why += "CRASH+高PE剔除 "
        new_it = _entry_with_ratio(it, 0.0 if coef == 0 else ratio * coef, coef)
        out.append(new_it)
        if why:
            report.append("%s PE%s %s→×%.2f" % (
                secid, ("%.0f" % pe) if pe is not None else "—", why, coef))
    if mode == "report":
        return scored, report
    return out, report


def apply_regime_gate(scored, cache, mode="report",
                      pe_high=60.0, oversold_min=8, crash_drop=5.0):
    """对 scored(list of {secid, ratio, ...}) 应用闸门。

    返回 (new_scored, report_lines)。mode=report 时 new_scored 不变（仅出报告）。
    """
    if mode not in ("on", "report"):
        return scored, []
    try:
        from market.market_env import env_of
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
        secid, ratio = _entry_fields(it)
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
        new_it = _entry_with_ratio(it, new_ratio, 1.0)
        out.append(new_it)
    return out, report
