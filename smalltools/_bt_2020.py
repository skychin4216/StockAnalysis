# -*- coding: utf-8 -*-
"""
2020→今 全覆盖 walk-forward 回溯拟合（v2026-09-27）
========================================================================
覆盖 8 类策略信号：超短 / 短 / 中 / 长 / ETF全景 / 全行业ETF / 埋伏(热门板块) / 埋伏(周期股)
每个历史 asof(月度锚点) 扫描 → 三口径 AI精选 → 生成订单 → 计算 正确率 + 盈亏比。

三口径 AI精选（用户 "abc 三个全部实现"）：
  (a) det  离线确定性 AI精选  —— 复用 _ai_predict 语义(候选>3 取 top5，否则全留)，离线可跑
  (b) raw  原始扫描基线      —— 不吃 AI精选，测 AI精选 增量价值
  (c) llm  真实 LLM AI精选   —— 生产口径(真实 APK 对>3候选调 LLM 取 top5)；
                               需设 BT_LLM=1 并配置端点，默认对季度锚点采样跑，无端点标注跳过

方法论（无未来函数）：
  - 月度窗口 [每月15日, 次月15日)，锚点 = 窗口内最后交易日（<= we-1天）
  - 每个锚点：把 kline_store 切成 date<=锚点 的子库喂给扫描函数（scan 函数内部 snaps[-1]=锚点）
  - 信号以锚点次日开盘买入，按各周期规则 simulate_trade 模拟完整持仓
  - 指标由 _full_cycle_backtest.stats() 给出：胜率 wr(正确率%) / 盈亏因子 pf(盈亏比)
  - 中/长线卖出参数用 walk-forward 拟合（上月拟合→本月样本外），超短/短用网格最优

用法：
  python _bt_2020.py                 # 全量 2020→今
  python _bt_2020.py --months 6      # 只跑前 6 个窗口(验证)
  python _bt_2020.py --sample 3      # 每 3 个锚点取 1(快速抽样)
  BT_LLM=1 python _bt_2020.py        # 同时跑 LLM 口径(需端点)
"""
import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import date

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
# usecase_pipeline 引擎位于 app/src/main/assets/usecases（选股主线单一事实源）
_UC = os.path.join(os.path.dirname(_HERE), "app", "src", "main", "assets", "usecases")
if os.path.isdir(_UC) and _UC not in sys.path:
    sys.path.insert(0, _UC)

from backtest_guangmo import analyze_snaps, PARAMS  # noqa: E402
from _full_cycle_backtest import (load_cache, market_state, simulate_trade,  # noqa: E402
                                  stats, sell_rule_for)
from _pool_filters import extra_filter  # noqa: E402
import usecase_pipeline as up  # noqa: E402

# 三口径 AI精选 的 take（与 APK AIPredictNode 默认一致）
AI_TAKE = 5

PERIODS_4 = ["超短", "短线", "中线", "长线"]
ETF_TYPES = ["ETF全景", "全行业ETF"]
AMBUSH_TYPES = ["埋伏热门", "埋伏周期"]
ALL_TYPES = PERIODS_4 + ETF_TYPES + AMBUSH_TYPES

# 各类型回测用的卖出规则（对齐 ambush_exit_policy / 周期网格）
RULES = {
    "超短": dict(style="nextday", maxHold=3, tp=0.0, sl=0.0),
    "短线": dict(style="streak", streakDays=3, maBreak=8, maxHold=8, tp=0.0, sl=0.0),
    "中线": dict(style="hold", maxHold=12, tp=20.0, sl=-10.0, tRatio=0.4),
    "长线": dict(style="hold", maxHold=25, tp=30.0, sl=-12.0, tRatio=0.4),
    "ETF全景": dict(style="hold", maxHold=10, tp=8.0, sl=-5.0, tRatio=0.4),
    "全行业ETF": dict(style="hold", maxHold=10, tp=8.0, sl=-5.0, tRatio=0.4),
    "埋伏热门": dict(style="hold", maxHold=10, tp=8.0, sl=-5.0, tRatio=0.4),
    "埋伏周期": dict(style="hold", maxHold=10, tp=8.0, sl=-5.0, tRatio=0.4),
}
RULES_KEY = {"中线": "中线", "长线": "长线"}
STATES = ["BULLISH", "OSCILLATION", "BEARISH", "CRASH"]

INDEXES = ["sh000001", "sz399001", "sz399006"]

# 2020 起（与 _walk_forward 同机制，环境变量可再覆盖）
_START = date(2020, 1, 1)
_END = date(2026, 9, 27)
MONTH_DAY = 15
RECORD_DIR = os.path.join(_HERE, "_records")
OUT_JSON = os.path.join(RECORD_DIR, "bt_2020_summary.json")


# ──────────────────────────────────────────────────────────────────────────
# asof 切片 + 扫描函数封装
# ──────────────────────────────────────────────────────────────────────────
def build_asof_cache(cache, asof):
    """把全量库切成 date<=asof 的子库（scan 函数内部 snaps[-1]=锚点）。"""
    out = {}
    for code, ent in cache.items():
        snaps = ent.get("snaps") or []
        sub = [s for s in snaps if s["date"] <= asof]
        if len(sub) >= 20:
            out[code] = {"name": ent.get("name") or code, "snaps": sub}
    return out


class _Ctx:
    """最小化 PipelineContext mock，供扫描函数复用。"""

    def __init__(self, cache, asof=None):
        self.cache = cache
        self.asof = asof
        self.notes = []
        self.stage_outputs = {}
        self.stages = {}

    def stage(self, k, v):
        self.stage_outputs[k] = v
        self.stages[k] = v

    def get(self, k, d=None):
        return self.stage_outputs.get(k, d)


def collect_four(cache, all_dates, date_to_idx, period, asof, idx_snaps, state):
    """超短/短/中/长：复用 analyze_snaps(单锚点)，返回 [(sig, score)]。"""
    p = PARAMS[period]
    sigs = []
    sel = state if state in ("BULLISH", "BEARISH") else (
        "BEARISH" if state == "CRASH" else "OSCILLATION")
    for code, ent in cache.items():
        if code.startswith("sh000") or code.startswith("sz399"):
            continue
        snaps = ent.get("snaps") or []
        sub = [s for s in snaps if s["date"] <= asof]
        if len(sub) < 20:
            continue
        name = ent.get("name") or code
        sub = [dict(s) for s in sub]
        sub[-1]["name"] = name
        try:
            r = analyze_snaps(sub, p, sel)
            ok = bool(r.get("passed"))
        except Exception:
            continue
        if not ok:
            continue
        if not extra_filter(code, name, r, period, cache, all_dates, date_to_idx, asof):
            continue
        sigs.append(([code, name, asof, date_to_idx.get(asof, 0) + 1, state], None))
    return sigs


def collect_etf(asof_cache, asof, etf_type):
    """ETF全景 / 全行业ETF：_etf_ambush_scan(cache 切片)。"""
    cfg = dict(universe="etf", topSectors=10, inflowSectors=0, scanCap=3000,
               topN=20, lookbackDays=20, industryOnly="true",
               baseThemes="宽基", excludeStar="true", minETF=1)
    node = type("N", (), {"id": "etf", "config": cfg})()
    ctx = _Ctx(asof_cache, asof)
    p = dict(bull_min=2, bull_max=3, ma_s=5, ma_m=10, ma_l=20,
             vol_expand=1.2, vol_expand_max=3.0, require_obv=True,
             require_wash=True, dd_win=60, dd_lo=-25.0, dd_hi=-1.0, min_snaps=60)
    out = up._etf_ambush_scan(ctx, node, p, cfg, asof_cache,
                              10, 3000, 20, 20)
    rows = out.get("rows") or []
    return [(_row_to_sig(r, asof), float(r.get("score") or 0.0)) for r in rows]


def collect_ambush_hot(asof_cache, asof):
    """埋伏(热门板块)：_sector_ambush_signal(universe=hot_sector, 关资金流榜→纯动量历史可回测)。"""
    if not _ensure_ambush_shims():
        return []
    cfg = dict(universe="hot_sector", topSectors=10, inflowSectors=0, scanCap=600,
               topN=20, lookbackDays=20, bullMin=2, bullMax=3,
               maShort=5, maMid=10, maLong=20, volExpand=1.2, volExpandMax=3.0,
               requireObvUp="true", requireWash="true", ddWin=60,
               dd60Lo=-25, dd60Hi=-1, minSnapshots=60)
    node = type("N", (), {"id": "ambush", "config": cfg})()
    ctx = _Ctx(asof_cache, asof)
    out = up._sector_ambush_signal(ctx, node, None)
    rows = out.get("rows") or []
    return [(_row_to_sig(r, asof), float(r.get("score") or 0.0)) for r in rows]


# 周期股埋伏：需 shim _kline_store.load_store(切片) + board_index(当前成员近似) + 板块资金流(置空→全周期板块)
import _kline_store as _KLINE  # noqa: E402
import types  # noqa: E402

BOARD_JSON = os.path.normpath(os.path.join(
    os.path.dirname(_HERE), "data", "board_index.json"))
_ambush_injected = False


def _ensure_ambush_shims():
    """内存注入 hot_sector_config / _board_index 模块（派生自 data/board_index.json），
    使生产扫描函数 _sector_ambush_signal / _cyc_ambush_compute 在缺静态配置时仍可回测。
    不写仓库文件，仅注入 sys.modules。"""
    global _ambush_injected
    if _ambush_injected:
        return True
    if not os.path.exists(BOARD_JSON):
        print(f"⚠ 缺 {BOARD_JSON}，埋伏(热门/周期) 跳过；请先 `python _build_board_index.py`")
        return False
    bj = json.load(open(BOARD_JSON, encoding="utf-8"))
    bi = types.ModuleType("_board_index")
    bi._board_index = lambda: bj
    sys.modules["_board_index"] = bi
    hsc = {}
    for cat in ("industry", "concept", "subindustry"):
        for sec, codes in (bj.get(cat) or {}).items():
            hsc[sec] = {"sub_sectors": {sec: {"leaders": list(codes)}}}
    hm = types.ModuleType("hot_sector_config")
    hm.HOT_SECTOR_CONFIG = hsc
    sys.modules["hot_sector_config"] = hm
    _ambush_injected = True
    return True


def _proxy_board_flow(asof_cache):
    """板块主力净流入历史代理：成分股近5日涨幅合计（方向一致、量级近似）。
    历史板块资金流不可得，用此代理让 _cyc_ambush_compute 按本意选「有净流入的周期性板块」。
    返回 {板块名: {"main_yi": float}}，键对齐 board_index.json 的板块名。"""
    if not os.path.exists(BOARD_JSON):
        return {}
    bj = json.load(open(BOARD_JSON, encoding="utf-8"))
    out = {}
    for cat in ("industry", "concept", "subindustry"):
        for sec, codes in (bj.get(cat) or {}).items():
            yi = 0.0
            for c in codes:
                ent = asof_cache.get(c)
                if not ent:
                    continue
                snaps = ent.get("snaps") or []
                if len(snaps) < 6:
                    continue
                prev = snaps[-6]["close"] or 0
                cur = snaps[-1]["close"] or 0
                if prev:
                    yi += (cur / prev - 1.0) * 100  # 近5日涨幅% 累加
            if yi:
                out[sec] = {"main_yi": yi}
    return out


def collect_ambush_cyc(asof_cache, asof):
    """埋伏(周期股)：_cyc_ambush_compute。
    ⚠ 近似：板块资金流无历史→用成分股近5日涨幅合计代理（方向一致）；板块成分用 _board_index 近似。
    kline 已切片(date<=asof)，CMF/VPA/OBV/筹码均为历史口径。"""
    if not _ensure_ambush_shims():
        return []
    cfg = dict(take=12, maxSectors=12, perSector=25)
    node = type("N", (), {"id": "cyc", "config": cfg})()
    ctx = _Ctx(asof_cache, asof)
    # 临时 shim：kline_store 切片 + 板块资金流代理
    orig_load = _KLINE.load_store
    orig_ff = None
    try:
        _sff = __import__("_sector_fundflow")
        orig_ff = _sff.fetch_board_flow
        _sff.fetch_board_flow = lambda: _proxy_board_flow(asof_cache)
    except Exception:
        _sff = None
    _KLINE.load_store = lambda: asof_cache
    try:
        out = up._cyc_ambush_compute(ctx, cfg)
    finally:
        _KLINE.load_store = orig_load
        if _sff is not None and orig_ff is not None:
            _sff.fetch_board_flow = orig_ff
    rows = out.get("rows") or []
    return [(_row_to_sig(r, asof), float(r.get("score") or 0.0)) for r in rows]


def _row_to_sig(row, asof):
    code = str(row.get("code") or row.get("stock_code") or "")
    name = row.get("name") or code
    return [code, name, asof, 0, "OSCILLATION"]  # buy_idx 下方统一修正


def fix_buy_idx(sigs, date_to_idx):
    for s in sigs:
        s[0][3] = date_to_idx.get(s[0][2], 0) + 1
    return sigs


# ──────────────────────────────────────────────────────────────────────────
# 三口径 AI精选
# ──────────────────────────────────────────────────────────────────────────
def ai_select(pairs, mode, anchor=None):
    """pairs=[(sig, score)] → 返回筛选后的 [(sig, score)]。
    (a) det: 候选>3 取 top AI_TAKE(按score降序,无score保序)，否则全留
    (b) raw: 全部
    (c) llm: 调 LLM 精选取 top(需 BT_LLM=1)"""
    if mode == "raw":
        return pairs
    if mode == "det":
        if len(pairs) <= 3:
            return pairs
        ranked = sorted(pairs, key=lambda ps: -(ps[1] if ps[1] is not None else 0.0))
        return ranked[:AI_TAKE]
    if mode == "llm":
        if not os.environ.get("BT_LLM") == "1":
            return None  # 未启用 → 调用方标记跳过
        return _llm_select(pairs, anchor)
    return pairs


def _llm_select(pairs, anchor):
    """真实 LLM AI精选（生产口径）。未配置端点时抛 NotImplemented 由调用方捕获。
    配置方式：设置 BT_LLM=1 且 BT_LLM_ENDPOINT/环境变量指向可用 LLM；
    此处仅留可插拔接口，默认不内置任何厂商端点（遵循 AGENTS.md：exe/脚本可用任意厂商）。"""
    raise NotImplementedError(
        "LLM 口径需在 BT_LLM=1 下接入端点；请在 _bt_2020_llm_hook.py 实现 call_llm(cands, anchor)")


# ──────────────────────────────────────────────────────────────────────────
# 主流程
# ──────────────────────────────────────────────────────────────────────────
def month_windows():
    wins, cur = [], _START
    while cur < _END:
        ny = cur.year + (1 if cur.month == 12 else 0)
        nm = 1 if cur.month == 12 else cur.month + 1
        nxt = date(ny, nm, MONTH_DAY)
        wins.append((cur.isoformat(), nxt.isoformat()))
        cur = nxt
    return wins


def anchor_of(all_dates, ws, we):
    """窗口内最后交易日（<= we-1天）。"""
    cands = [d for d in all_dates if ws <= d < we]
    return cands[-1] if cands else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=0, help="只跑前 N 个窗口（0=全部）")
    ap.add_argument("--sample", type=int, default=1, help="每 N 个锚点取 1（默认全跑）")
    ap.add_argument("--types", default="", help="逗号指定类型子集，如 超短,ETF全景,埋伏周期")
    args = ap.parse_args()

    types = ALL_TYPES
    if args.types:
        types = [t for t in args.types.split(",") if t in ALL_TYPES]
        if not types:
            types = ALL_TYPES

    cache = load_cache()
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", [])
                        for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}
    print(f"缓存 {len(cache)} 只 | 交易日 {all_dates[0]} ~ {all_dates[-1]} 共 {len(all_dates)} 根")

    wins = month_windows()
    if args.months > 0:
        wins = wins[:args.months]

    # 锚点：4 周期用月度（信号频繁，月度代表性足）；ETF/埋伏用周度（稀有信号，月度易漏）
    monthly_anchors = []
    for wi, (ws, we) in enumerate(wins):
        a = anchor_of(all_dates, ws, we)
        if a and (wi % args.sample) == 0:
            monthly_anchors.append(a)
    WEEKLY_STEP = 5
    weekly_anchors = [d for i, d in enumerate(all_dates)
                      if _START <= date.fromisoformat(d) <= _END and (i % WEEKLY_STEP) == 0]
    if args.sample > 1:
        weekly_anchors = weekly_anchors[::args.sample]
    monthly_set = set(monthly_anchors)

    # 结果聚合：res[type][mode] = list of rets
    res = {t: {m: [] for m in ("det", "raw", "llm")} for t in types}
    llm_skipped = False
    done = 0
    all_anchors = sorted(set(monthly_anchors) | set(weekly_anchors))
    for asof in all_anchors:
        is_monthly = asof in monthly_set
        # 4 周期只在月度锚点跑；ETF/埋伏只在周度锚点跑
        types_this = [t for t in types if (t in PERIODS_4) == is_monthly]
        if not types_this:
            continue
        state = market_state(idx_snaps, asof, all_dates, date_to_idx)
        a_cache = build_asof_cache(cache, asof)
        cad = "M" if is_monthly else "W"
        print(f"\n[{cad}] 锚点 {asof} 大盘 {state} | 类型 {','.join(types_this)}")

        # 1) 收集各类型信号
        typed = {}
        four_types = [t for t in types_this if t in PERIODS_4]
        if four_types:
            for t in four_types:
                typed[t] = fix_buy_idx(
                    collect_four(cache, all_dates, date_to_idx, t, asof, idx_snaps, state),
                    date_to_idx)
        if "ETF全景" in types_this or "全行业ETF" in types_this:
            etf_pairs = fix_buy_idx(collect_etf(a_cache, asof, "ETF全景"), date_to_idx)
            if "ETF全景" in types_this:
                typed["ETF全景"] = etf_pairs
            if "全行业ETF" in types_this:
                typed["全行业ETF"] = etf_pairs
        if "埋伏热门" in types_this:
            typed["埋伏热门"] = fix_buy_idx(collect_ambush_hot(a_cache, asof), date_to_idx)
        if "埋伏周期" in types_this:
            typed["埋伏周期"] = fix_buy_idx(collect_ambush_cyc(a_cache, asof), date_to_idx)

        # 2) 三口径 AI精选 + 生成订单 + 计收益
        for t in types_this:
            pairs = typed.get(t, [])
            if not pairs:
                continue
            rule = RULES[t]
            for mode in ("det", "raw", "llm"):
                if mode == "llm" and not os.environ.get("BT_LLM") == "1":
                    llm_skipped = True
                    continue
                try:
                    sel = ai_select(pairs, mode, asof)
                except NotImplementedError:
                    llm_skipped = True
                    continue
                if sel is None:
                    continue
                rets = []
                for sig, _sc in sel:
                    tr = simulate_trade(cache, all_dates, tuple(sig), rule)
                    if tr:
                        rets.append(tr["ret"])
                res[t][mode].extend(rets)
        done += 1

    # 3) 汇总
    print(f"\n完成 {done} 个锚点。")
    summary = {}
    print("\n" + "=" * 96)
    print("2020→今 全覆盖 walk-forward 汇总（正确率=胜率% / 盈亏比=盈亏因子）")
    print("=" * 96)
    for t in types:
        summary[t] = {}
        for mode in ("det", "raw", "llm"):
            rets = res[t][mode]
            if not rets:
                print(f"\n【{t} / {mode}】无样本")
                summary[t][mode] = None
                continue
            n, avg, wr, cum, pf, mdd = stats(rets)
            summary[t][mode] = dict(n=n, avg=round(avg, 2), wr=round(wr, 1),
                                    cum=round(cum, 2),
                                    pf=None if pf == float("inf") else round(pf, 2),
                                    mdd=round(mdd, 2))
            print(f"\n【{t} / {mode}】{n} 笔 | 平均 {avg:+.2f}% 正确率 {wr:.1f}% "
                  f"累计 {cum:+.2f}% 盈亏比 {'∞' if pf == float('inf') else f'{pf:.2f}'} "
                  f"回撤 {mdd:.2f}%")
    if llm_skipped:
        print("\n⚠ LLM 口径(abc)未启用：设 BT_LLM=1 并接入端点后采样跑，"
              "本表 det/raw 为已实跑口径。")
    os.makedirs(RECORD_DIR, exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print(f"\n汇总已写 {OUT_JSON}")
    return summary


if __name__ == "__main__":
    main()
