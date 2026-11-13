# -*- coding: utf-8 -*-
"""基本面闸门（用户 2026-09-24 需求）：
  A. 三周期选股：剔除总市值<100亿的小票；优先板块前5/前10龙头（按行业内总市值排名）。
  B. 精选 pipeline：优先利润正增长（净利同比 SJLTZ > 0）。

数据源（复用本仓既有、已验证可联网）：
  - 总市值：_sector_quote.quotes（腾讯批量行情，字段 mcap_yi，单位亿）
  - 净利同比：_board_peg_report.em_perf_map（东财 RPT_LICO_FN_CPD，字段 sjltz，单位%）
均为「当前快照」（行业地位近似稳定），回溯用其作代理过滤——与 _backtest_dip_rebound 既有做法一致。

用法（被 _publish_candidates.build_candidates 调用）：
  cap = load_market_cap_map(list(score.keys()))
  prof = load_profit_map(list(score.keys()))
  score, stats = apply_fund_guards(score, cap, prof, industry)
"""
import os
import json
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _sector_quote import quotes as _quotes          # noqa: E402
from _board_peg_report import em_perf_map as _emf     # noqa: E402

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
CAP_CACHE = os.path.join(DATA_DIR, "_fund_cap.json")
PROFIT_CACHE = os.path.join(DATA_DIR, "_fund_profit.json")

MIN_MARKET_CAP_YI = 100.0   # 总市值下限（亿）—— 用户要求剔除 < 100亿
LEADER_TOPN = 10            # 行业内总市值前 N = 龙头（用户说前5/前10，取10覆盖更宽）
CAP_BOOST = 0.06            # 龙头命中率软加权（与 sentiment_boost 同量级）
PROFIT_BOOST = 0.06         # 利润正增长软加权；利润下滑等幅惩罚

# ── 2026-11-12 用户口径：资金缩量时优先低市值 ──
#   背景：11-11 上证当日量/前5日均量 = 0.873（缩量），当日「超跌反包涨停」的
#   剑桥科技(sh603083, 452亿) 与 东山精密(sz002384, 1791亿) 都没进选股主表。
#   旧闸「剔 <100亿小票 + 行业内大市值龙头加权」在缩量环境方向相反：
#   缩量 = 增量资金不足，拉大市值票需要的资金更多 → 应优先低市值、不再因「非龙头」降权。
#   ⚠ 这是 regime 条件分支，**不推翻** _fund_gate_backtest 的「质量/赔率」结论：
#   正常量能下仍走 min_cap 100/120 + 龙头加权；只有 shrink=True 才切档。
SHRINK_VOL_RATIO = 0.95        # 上证当日量 / 前5日均量 < 0.95 = 缩量
SHRINK_MIN_CAP_YI = 30.0       # 缩量档只剔微盘（流动性/退市风险），不再 100/120 亿
SHRINK_SMALL_CAP_BOOST = 0.08  # 市值分位最低 35% 的命中率加权
SHRINK_SMALL_CAP_PCT = 0.35    # 低市值分位线


def load_market_cap_map(secids, force=False):
    """{secid: 总市值(亿)}；腾讯批量行情，6 小时缓存。缺失返回空字典对应键。

    2026-11-12 修：原「只要文件存在就无限期复用」会拿旧市值做闸门与排序 —— 实测
    `_fund_cap.json` 里东山精密 3427 亿（实时 1791 亿）、剑桥科技 769 亿（实时 452 亿），
    直接让「缩量低市值优先」排错序。现加 TTL，过期即重抓并回写。
    """
    cap = {}
    if not force and os.path.exists(CAP_CACHE):
        try:
            if time.time() - os.path.getmtime(CAP_CACHE) < 6 * 3600:
                cap = json.load(open(CAP_CACHE, encoding="utf-8"))
        except Exception:
            cap = {}
    need = [s for s in secids if s not in cap]
    if need:
        cands = [(s, s[2:], "") for s in need]
        try:
            q = _quotes(cands)
            for sid, info in q.items():
                v = info.get("mcap_yi")
                if v:
                    cap[sid] = float(v)
        except Exception as e:  # noqa: BLE001
            print("[fund_guard] 市值抓取失败: %s" % e)
        try:
            json.dump(cap, open(CAP_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass
    return {s: cap.get(s) for s in secids}


def load_profit_map(secids, force=False):
    """{secid: 净利同比%}；东财业绩报表，按日缓存。缺失返回 None。"""
    prof = {}
    if not force and os.path.exists(PROFIT_CACHE):
        try:
            prof = json.load(open(PROFIT_CACHE, encoding="utf-8"))
        except Exception:
            prof = {}
    need = [s for s in secids if s not in prof]
    if need:
        try:
            m = _emf([s[2:] for s in need])
            for s in need:
                d = m.get(s[2:])
                if d and d.get("sjltz") is not None:
                    prof[s] = float(d["sjltz"])
        except Exception as e:  # noqa: BLE001
            print("[fund_guard] 利润抓取失败: %s" % e)
        try:
            json.dump(prof, open(PROFIT_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass
    return {s: prof.get(s) for s in secids}


# ── 动态 regime 阈值（2026-10-25 接入生产）：弱市提高门槛、牛市放宽 ──
#   依据：_fund_gate_backtest.py（2026-09-24，全池 222 只核心池）证明闸门不改胜率（49.9%→50.3%）
#   但显著抬期望（全池 +0.74%，板块前10龙头 +1.90%，利润正增 +1.45%，A+B+龙头 +1.86%）；
#   即「质量/赔率」闸门。弱市小票流动性风险与业绩暴雷概率更高 → 门槛抬到 120 亿、利润下滑罚更重；
#   牛市小票弹性更好 → 降到 60 亿、利润罚减轻（避免砍掉高成长）。OSCILLATION 用原基线。
#   ⚠️ 60/120 与 boost 档位属经验外推（原回测只测过 100 亿/0.06 单一档），待按 regime 分层回测校准。
FUND_GUARD_REGIME = {
    "BULLISH":     dict(min_cap=60.0,  cap_boost=0.06, profit_boost=0.05),
    "OSCILLATION": dict(min_cap=100.0, cap_boost=0.06, profit_boost=0.06),
    "BEARISH":     dict(min_cap=120.0, cap_boost=0.08, profit_boost=0.09),
    "NO_DATA":     dict(min_cap=100.0, cap_boost=0.06, profit_boost=0.06),
}


def volume_shrink(cache):
    """→ (ratio, is_shrink)。与 `_publish_candidates.score_pool.market_vol_ratio` 同口径：
    上证当日量 / 前 5 日均量；数据不足返回 (None, False)（不确定就不切档，避免误判）。
    """
    sn = ((cache or {}).get("sh000001") or {}).get("snaps") or []
    if len(sn) < 6:
        return None, False
    try:
        v5 = sum(float(s.get("volume") or 0) for s in sn[-6:-1]) / 5.0
        cur = float(sn[-1].get("volume") or 0)
    except (TypeError, ValueError):
        return None, False
    if v5 <= 0:
        return None, False
    r = cur / v5
    return round(r, 4), r < SHRINK_VOL_RATIO


def regime_params(trend, shrink=False, **over):
    """按大盘 regime 返回 {min_cap, cap_boost, profit_boost, small_cap_boost}。

    trend: BULLISH / OSCILLATION / BEARISH / NO_DATA（来自 market_state_trend）。
    shrink: 大盘缩量（volume_shrink）→ 切「低市值优先」档：min_cap 降到 30 亿、
        关闭大市值龙头加权、对市值分位最低 35% 加 small_cap_boost。
    over：调用方显式覆盖（None 忽略）；环境变量 FUND_GUARD_MIN_CAP / _CAP_BOOST /
        _PROFIT_BOOST / _SMALL_CAP_BOOST 最高优先。
    """
    p = dict(FUND_GUARD_REGIME.get(str(trend or "").upper())
             or FUND_GUARD_REGIME["OSCILLATION"])
    p["small_cap_boost"] = SHRINK_SMALL_CAP_BOOST if shrink else 0.0
    if shrink:
        p["min_cap"] = SHRINK_MIN_CAP_YI
        p["cap_boost"] = 0.0
    for k, v in (over or {}).items():
        if v is not None:
            p[k] = v
    for k in ("min_cap", "cap_boost", "profit_boost", "small_cap_boost"):
        env = os.environ.get("FUND_GUARD_" + k.upper())
        if env not in (None, ""):
            try:
                p[k] = float(env)
            except ValueError:
                pass
    return p


def leader_set(cap_map, industry, leader_topn=LEADER_TOPN):
    """行业内总市值前 N 的 secid 集合（龙头）。"""
    by_ind = {}
    for sid, c in cap_map.items():
        if c is None:
            continue
        ind = industry.get(sid[2:], "其他")
        by_ind.setdefault(ind, []).append((sid, c))
    leaders = set()
    for _ind, lst in by_ind.items():
        lst.sort(key=lambda x: -x[1])
        leaders.update(s for s, _ in lst[:leader_topn])
    return leaders


def apply_fund_guards(score, cap_map, profit_map, industry,
                     min_cap=MIN_MARKET_CAP_YI, leader_topn=LEADER_TOPN,
                     cap_boost=CAP_BOOST, profit_boost=PROFIT_BOOST,
                     small_cap_boost=0.0):
    """对 score_pool 的 {secid: {period, ratio, pass, total, ...}} 施加基本面闸门：

      - 已知总市值且 < min_cap → 剔除小票（未知市值保留，避免误删）
      - 正常量能：行业内总市值前 leader_topn → +cap_boost（优先龙头）
      - 缩量档（small_cap_boost>0）：关闭龙头加权，市值分位最低 35% → +small_cap_boost
      - 净利同比 > 0 → +profit_boost；< 0 → -profit_boost

    返回 (新score字典, 统计dict)。ratio 上限 1.0 / 下限 0.0。
    """
    leaders = leader_set(cap_map, industry, leader_topn) if cap_boost > 0 else set()
    caps = sorted(c for c in cap_map.values() if c is not None and c > 0)
    cap_cut = (caps[min(len(caps) - 1, int(len(caps) * SHRINK_SMALL_CAP_PCT))]
               if caps else None)
    out, stats = {}, dict(dropped_cap=0, leader_boost=0,
                          profit_up=0, profit_down=0, small_cap_boost=0, kept=0)
    for sid, rec in score.items():
        cap = cap_map.get(sid)
        if cap is not None and cap < min_cap:
            stats["dropped_cap"] += 1
            continue  # 剔除微盘/小票（缩量档阈值已降到 30 亿）
        r = dict(rec)
        if sid in leaders:
            r["ratio"] = round(min(1.0, r.get("ratio", 0) + cap_boost), 2)
            r["leader"] = True
            stats["leader_boost"] += 1
        if small_cap_boost > 0 and cap_cut is not None and cap is not None and cap <= cap_cut:
            r["ratio"] = round(min(1.0, r.get("ratio", 0) + small_cap_boost), 2)
            r["small_cap_pref"] = True
            stats["small_cap_boost"] += 1
        sjltz = profit_map.get(sid)
        if sjltz is not None:
            if sjltz > 0:
                r["ratio"] = round(min(1.0, r.get("ratio", 0) + profit_boost), 2)
                r["profit_up"] = True
                stats["profit_up"] += 1
            else:
                r["ratio"] = round(max(0.0, r.get("ratio", 0) - profit_boost), 2)
                r["profit_down"] = True
                stats["profit_down"] += 1
        out[sid] = r
        stats["kept"] += 1
    return out, stats
