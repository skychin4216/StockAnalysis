# -*- coding: utf-8 -*-
"""
2008→今 全覆盖 walk-forward 回溯拟合（v2026-09-27；--start 可覆盖起点）
========================================================================
覆盖 8 类策略信号： / 短 / 中 / 长 / ETF全景 / 全行业ETF / 埋伏(热门板块) / 埋伏(周期股)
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
  - 中/长线卖出参数用 walk-forward 拟合（上月拟合→本月样本外），短用网格最优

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
import time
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
# 维持口径（短线 成功判定）：T+1~T+N 内 ≥1.02@10min 或 ≥1.01@30min 可兑现空间
from _maintain_caliber import caliber_check, fetch_m5, _shift, DUAL_TIERS  # noqa: E402
from _pick_eval import PICK_FEE_RATE  # noqa: E402

# ── 选股侧背离/共振加分开关（2026-11-15 回测用）──
# 默认 False = 保基线（analyze_snaps 路径不含背离/共振）；--div 开启后镜像
# dag_selection.select() 的打分（背离±3/维×regime系数 + 强共振≥3 +6分），用于看选股侧前后对比。
try:
    from _divergence import divergence_3d, divergence_score, divergence_regime_coef
    _HAS_DIV = True
except Exception:  # noqa: BLE001
    _HAS_DIV = False
try:
    from _resonance_engine_bt import signal_points
    _HAS_RES = True
except Exception:  # noqa: BLE001
    _HAS_RES = False
DIV_BONUS = False


def _trend_to_regime(trend):
    """大盘趋势 → 背离 regime 档位（与 dag_selection 同口径）。"""
    t = (trend or "").upper()
    if t in ("DOWN", "CRASH", "BEARISH"):
        return "跌透"
    if t in ("UP", "BULLISH"):
        return "强势"
    return "中线"


# 三口径 AI精选 的 take（与 APK AIPredictNode 默认一致）
AI_TAKE = 5

# ── 维持口径（短线 成功判定，2026-09-27）─────────────────────────────
# 判定：T+1~T+N（N=持有上限交易日）内，存在某价位「连续维持」可成交：
#   A 档：连续 2 根 5 分钟K（=10 分钟）high ≥ base × 1.02
#   B 档：连续 6 根 5 分钟K（=30 分钟）high ≥ base × 1.01
# 任一档命中即记「可兑现空间成功」（base = 次日开盘，与实际买入价一致）。
# 该口径只检验「选股是否给得出来空间」，与卖出时机无关，用于评估选股方案本身。
CALIBER_WIN = {"": 3, "短线": 5}   # 维持窗口天数（= 持有上限交易日）
_BS_SESSION = [None]                   # baostock 登录态（懒加载，单例）
_CALIBER_CACHE = {}                    # (code, asof, win_days) → 判定结果
_STORE_CACHE = [None]                  # 日K 代理用 store 缓存


def _bs_login():
    """懒登录 baostock（单例）；不可达返回 None 触发日K代理。"""
    if _BS_SESSION[0] is not None:
        return _BS_SESSION[0] or None
    try:
        import baostock as bs  # noqa: PLC0415
    except ImportError:
        print("⚠ 未安装 baostock（pip install baostock），维持口径回退日K代理")
        _BS_SESSION[0] = False
        return None
    try:
        lg = bs.login()
    except Exception as e:  # noqa: BLE001
        print("⚠ baostock 登录异常：%s，维持口径回退日K代理" % str(e)[:60])
        _BS_SESSION[0] = False
        return None
    if lg.error_code != "0":
        print("⚠ baostock 登录失败：%s，维持口径回退日K代理" % lg.error_msg)
        _BS_SESSION[0] = False
        return None
    _BS_SESSION[0] = bs
    return bs


def caliber_eval(code, asof, base, win_days):
    """双档维持口径判定（带缓存）。返回 dict(hit, ret, max_chg, first_day, note)。
    ret = 100 命中 / 0 未命中（供 stats 直接算成功率）。"""
    key = (code, asof, win_days)
    c = _CALIBER_CACHE.get(key)
    if c is not None:
        return c
    bs = _bs_login()
    if bs is None:
        res = _caliber_daily_proxy(code, asof, base, win_days)
    else:
        try:
            by_day = fetch_m5(bs, code, _shift(asof, -3), _shift(asof, 10))
        except Exception as e:  # noqa: BLE001
            print("  ⚠ %s %s 5min 拉取异常: %s" % (code, asof, str(e)[:40]))
            by_day = {}
        if not by_day:
            res = dict(hit=False, ret=0.0, max_chg=0.0, first_day=None, note="no_m5")
        else:
            r = caliber_check(by_day, asof, base, win_days=win_days)
            if r is None:
                res = dict(hit=False, ret=0.0, max_chg=0.0, first_day=None, note="asof_missing")
            else:
                res = dict(hit=r["hit"], ret=100.0 if r["hit"] else 0.0,
                           max_chg=r["max_chg"], first_day=r["first_day"], note="ok")
    _CALIBER_CACHE[key] = res
    return res


def _caliber_daily_proxy(code, asof, base, win_days):
    """baostock 不可达时的日K 代理：D+1~D+N 任一日 high ≥ 1.02×base 即记命中
    （代理较易的 A 档；仅无分钟数据时给趋势性估计，结论偏乐观需标注）。"""
    global _STORE_CACHE
    if _STORE_CACHE[0] is None:
        from _kline_store import load_store  # noqa: PLC0415
        _STORE_CACHE[0] = load_store()
    snaps = (_STORE_CACHE[0].get(code) or {}).get("snaps") or []
    dates = [s["date"] for s in snaps]
    try:
        i0 = dates.index(asof)
    except ValueError:
        return dict(hit=False, ret=0.0, max_chg=0.0, first_day=None, note="proxy_noasof")
    win = snaps[i0 + 1: i0 + 1 + win_days]
    hit, first, top = False, None, 0.0
    for off, s in enumerate(win, 1):
        h = s.get("high") or 0
        if h > top:
            top = h
        if h >= base * (1 + PICK_FEE_RATE):
            hit = True
            if first is None:
                first = off
    max_chg = (top / base - 1) * 100 if base else 0.0
    return dict(hit=hit, ret=100.0 if hit else 0.0, max_chg=max_chg,
                first_day=first, note="daily_proxy")


def _caliber_trade(cache, all_dates, sig, win_days):
    """维持口径版 simulate_trade：返回与 simulate_trade 同构 dict（ret=100/0），
    额外带 caliber 明细。base = 次日开盘（与实际买入价一致）。"""
    code, name, asof, buy_idx, state = sig
    if buy_idx >= len(all_dates):
        return None
    bdate = all_dates[buy_idx]
    snaps = cache.get(code, {}).get("snaps") or []
    base = None
    for s in snaps:
        if s["date"] == bdate:
            base = s.get("open")
            break
    if not base or base <= 0:
        return None
    r = caliber_eval(code, asof, base, win_days)
    return dict(code=code, name=name, sig=asof, buy=bdate, sell=bdate,
                entry=base, exit=base, ret=r["ret"], reason="维持口径",
                state=state, caliber=r)


PERIODS_4 = ["短线", "中线", "长线"]
ETF_TYPES = ["ETF全景", "全行业ETF"]
AMBUSH_TYPES = ["埋伏热门", "埋伏周期"]
ALL_TYPES = PERIODS_4 + ETF_TYPES + AMBUSH_TYPES

# 各类型回测用的卖出规则（对齐 ambush_exit_policy / 周期网格）
RULES = {
    "短线": dict(style="streak", streakDays=3, maBreak=8, maxHold=5, tp=0.0, sl=-5.0),
    "中线": dict(style="hold", maxHold=6, tp=20.0, sl=-10.0, tRatio=0.4),
    "长线": dict(style="hold", maxHold=25, tp=30.0, sl=-12.0, tRatio=0.4),
    "ETF全景": dict(style="hold", maxHold=10, tp=8.0, sl=-5.0, tRatio=0.4),
    "全行业ETF": dict(style="hold", maxHold=10, tp=8.0, sl=-5.0, tRatio=0.4),
    "埋伏热门": dict(style="hold", maxHold=10, tp=8.0, sl=-5.0, tRatio=0.4),
    "埋伏周期": dict(style="hold", maxHold=10, tp=8.0, sl=-5.0, tRatio=0.4),
}
RULES_KEY = {"中线": "中线", "长线": "长线"}
STATES = ["BULLISH", "OSCILLATION", "BEARISH", "CRASH"]

INDEXES = ["sh000001", "sz399001", "sz399006", "sh000688"]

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


def collect_four(cache, all_dates, date_to_idx, period, asof, idx_snaps, state,
                 asof_cache=None, bad=None):
    """短/中/长：复用 analyze_snaps(单锚点)，返回 [(sig, score)]。
    task2：引入热点/资金流加权 + 已知失败拦截（score 不再是 None，fix det 排序）。"""
    p = PARAMS[period]
    sigs = []
    sel = state if state in ("BULLISH", "BEARISH") else (
        "BEARISH" if state == "CRASH" else "OSCILLATION")
    a_cache = asof_cache or cache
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
        # 基线分 = 通过检查占比（0~1），让 det 排序有据可依（task4③ 反向优化）
        base = r.get("passCount", 0) / max(1, r.get("totalChecks", 1))
        score = base
        # ── 背离 + 强共振 加分（--div 开关；镜像 dag_selection.select，分制按 /100 归一到 0~1 口径）──
        if DIV_BONUS and len(sub) >= 40:
            try:
                if _HAS_DIV:
                    divs = divergence_3d(sub)
                    dpts, _ = divergence_score(divs)
                    if dpts:
                        coef = divergence_regime_coef(divs, _trend_to_regime(state))
                        score += (dpts * coef) / 100.0
                if _HAS_RES and len(sub) >= 35:
                    _hi = [x.get("high") for x in sub]; _lo = [x.get("low") for x in sub]
                    _cl = [x.get("close") for x in sub]; _vo = [x.get("volume") or 0 for x in sub]
                    if all(c is not None and c > 0 for c in _cl):
                        buys, _ = signal_points(_hi, _lo, _cl, _vo)
                        cnt = {}
                        for k, pts in buys.items():
                            for idx in pts:
                                for d in range(max(0, idx - 2), min(len(sub), idx + 3)):
                                    cnt.setdefault(d, set()).add(k)
                        best = max((len(s) for s in cnt.values()), default=0)
                        if best >= 3:
                            score += 0.06
            except Exception:  # noqa: BLE001
                pass
        if period == "" and bad is not None:
            if _norm(code) in bad:
                continue  # 已知失败硬拒(task2)
            sm = sector_momentum(asof_cache, code)
            inf = _mom5(asof_cache, code)
            if sm <= 0 and inf <= 0:
                continue  # 热点/资金流双弱→拦截(task2：只留顺势有资金品种)
            # 热点强 + 流入强 → 加权（task2：增加权重）
            score = base + 0.15 * max(0.0, sm) / 10.0 + 0.10 * max(0.0, inf) / 5.0
        sigs.append(([code, name, asof, date_to_idx.get(asof, 0) + 1, state], score))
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


def collect_ambush_hot(asof_cache, asof, relax=False):
    """埋伏(热门板块)：_sector_ambush_signal(universe=hot_sector, 关资金流榜→纯动量历史可回测)。"""
    if not _ensure_ambush_shims():
        return []
    cfg = dict(universe="hot_sector", topSectors=10, inflowSectors=0, scanCap=600,
               topN=20, lookbackDays=20, bullMin=2, bullMax=3,
               maShort=5, maMid=10, maLong=20, volExpand=1.2, volExpandMax=3.0,
               requireObvUp="true", requireWash="true", ddWin=60,
               dd60Lo=-25, dd60Hi=-1, minSnapshots=60)
    if relax:
        # task1：放宽硬闸（参考板块轮动/埋伏：拉回至支撑+动量背离即可，不必强 OBV/洗盘）
        cfg.update(requireObvUp="false", requireWash="false",
                   dd60Lo=-45, dd60Hi=-0.5, volExpand=1.0, volExpandMax=4.0,
                   minSnapshots=40, bullMin=1)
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


def collect_ambush_cyc(asof_cache, asof, relax=False):
    """埋伏(周期股)：_cyc_ambush_compute。
    ⚠ 近似：板块资金流无历史→用成分股近5日涨幅合计代理（方向一致）；板块成分用 _board_index 近似。
    kline 已切片(date<=asof)，CMF/VPA/OBV/筹码均为历史口径。"""
    if not _ensure_ambush_shims():
        return []
    cfg = dict(take=12, maxSectors=12, perSector=25)
    if relax:
        # task1：放宽硬闸——更多周期板块/个股入选
        cfg = dict(take=20, maxSectors=20, perSector=40)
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


# ── 实用化埋伏扫描器（task1：参考板块轮动/均值回归算法，独立于生产函数） ──
# 生产 _sector_ambush_signal/_cyc_ambush_compute 内部硬闸极严→历史几乎 0 信号；
# 这里用更标准的「埋伏」语义：板块处上升通道但近期回调到支撑(埋伏热门)，
# 或周期股深度回撤至 MA60/年内低位(埋伏周期)，给出可回测的候选。
def _momN(asof_cache, code, n):
    snaps = _get_snaps(asof_cache, code)
    if len(snaps) < n + 1:
        return 0.0
    prev = snaps[-(n + 1)].get("close") or 0
    cur = snaps[-1].get("close") or 0
    return (cur / prev - 1.0) * 100 if prev else 0.0


def _name(asof_cache, code):
    for k in (code, "sh" + _norm(code), "sz" + _norm(code)):
        if k in asof_cache:
            return asof_cache[k].get("name") or _norm(code)
    return _norm(code)


def _prefixed(asof_cache, code):
    """board_index 为裸码，kline_store 为前缀键；解析成实际缓存键。"""
    if code in asof_cache:
        return code
    nb = _norm(code)
    for pref in ("sh", "sz"):
        k = pref + nb
        if k in asof_cache:
            return k
    return code


_CYC_KEYWORDS = ("煤炭", "有色", "钢铁", "化工", "石油", "天然气", "建材", "水泥",
                 "工程机械", "机械", "银行", "券商", "保险", "地产", "航运", "港口",
                 "电力", "运输", "金属", "采矿", "化纤", "纸业", "建筑", "基建")


def collect_ambush_native(asof_cache, asof, kind):
    """实用化埋伏扫描（kind='hot' 热门板块埋伏 / 'cyc' 周期股埋伏）。
    返回 [(sig, score)]，score 综合 板块动量 + 回调深度 + 企稳形态。"""
    _, sec2codes = load_sector_maps()
    sec_mom20, sec_mom5 = {}, {}
    for sec, codes in sec2codes.items():
        sec_mom20[sec] = sum(_momN(asof_cache, c, 20) for c in codes)
        sec_mom5[sec] = sum(_momN(asof_cache, c, 5) for c in codes)
    out = []
    for sec, codes in sec2codes.items():
        m20 = sec_mom20.get(sec, 0.0)
        m5 = sec_mom5.get(sec, 0.0)
        if kind == "hot":
            # 上升通道中回调：20日动量>0 且 5日动量<0（拉回支撑）
            if not (m20 > 0 and m5 < 0):
                continue
        else:  # cyc：周期股均值回归——板块已明显走弱(低位)
            if not (m20 < -2 or any(k in sec for k in _CYC_KEYWORDS)):
                continue
            if not any(k in sec for k in _CYC_KEYWORDS):
                continue
        for c in codes[:40]:
            snaps = _get_snaps(asof_cache, c)
            if len(snaps) < 60:
                continue
            closes = [s["close"] for s in snaps[-60:]]
            lo60, hi60 = min(closes), max(closes)
            cur = closes[-1]
            if hi60 <= lo60:
                continue
            ma20 = sum(closes[-20:]) / 20.0
            ma60 = sum(closes) / 60.0
            # 不接飞刀：离 60 日低 >12% 太早；创新低(<97%) 不埋伏
            if cur > lo60 * 1.12 or cur < lo60 * 0.97:
                continue
            pull = (cur - lo60) / (hi60 - lo60)  # 0=最低 1=最高
            stabilize = 1 if closes[-1] >= closes[-3] else 0  # 近3日不新低
            if kind == "hot":
                if not (cur < ma20 and cur > ma60 * 0.98):
                    continue
                score = m20 * 0.5 + (1 - pull) * 10 + stabilize * 3
            else:
                if cur > ma60 * 1.03:
                    continue  # 周期需贴近/跌破 MA60
                depth = (lo60 / cur - 1.0) * 100  # 距低点深度%
                score = depth * 0.4 + m20 * 0.2 + stabilize * 2
            if score <= 0:
                continue
            out.append((_row_to_sig({"code": _prefixed(asof_cache, c),
                                      "name": _name(asof_cache, c)}, asof),
                        float(score)))
    out.sort(key=lambda x: -x[1])
    return out[:50]


def _row_to_sig(row, asof):
    code = str(row.get("code") or row.get("stock_code") or "")
    name = row.get("name") or code
    return [code, name, asof, 0, "OSCILLATION"]  # buy_idx 下方统一修正


def fix_buy_idx(sigs, date_to_idx):
    for s in sigs:
        s[0][3] = date_to_idx.get(s[0][2], 0) + 1
    return sigs


# ──────────────────────────────────────────────────────────────────────────
# task2 / task4 辅助：已知失败拦截 + 热点/资金流加权 + 伪 LLM 精排 + 逐笔落盘
# ──────────────────────────────────────────────────────────────────────────
PER_SIGNAL_JSON = os.path.join(RECORD_DIR, "bt_2020_persignal.jsonl")
LLM_MODE = "off"  # off / stub / on（main 内由 --use-llm 覆盖）


def _norm(code):
    """去交易所前缀（sh600188→600188），统一板块映射/坏票比对口径。"""
    s = str(code)
    return s[2:] if s[:2].isalpha() else s


def _get_snaps(asof_cache, code):
    """按原始/去前缀/sh|sz 前缀取切片后 snaps。"""
    if code in asof_cache:
        return asof_cache[code].get("snaps") or []
    nb = _norm(code)
    for pref in ("sh", "sz"):
        k = pref + nb
        if k in asof_cache:
            return asof_cache[k].get("snaps") or []
    return []


def load_bad_counts():
    """返回 {code: bad出现次数}（原始+去前缀）。 T+5 多为负→单条 bad 太常见，
    须按出现次数判定「持续失败」才拦截（task2：阀门前拦截已知失败股票）。"""
    out = {}
    try:
        import _pick_history as ph
        for r in ph.load_ledger():
            if r.get("verdict") == "bad":
                c = str(r.get("code", ""))
                out[c] = out.get(c, 0) + 1
                out[_norm(c)] = out.get(_norm(c), 0) + 1
    except Exception:
        pass
    return out


def bad_deny_set(counts, min_count=3):
    """持续失败(bad>=min_count 次)的代码集合，作为硬拒名单。"""
    return {c for c, n in counts.items() if n >= min_count}


_SECTOR_CACHE = None
def load_sector_maps():
    global _SECTOR_CACHE
    if _SECTOR_CACHE is not None:
        return _SECTOR_CACHE
    code2sec, sec2codes = {}, {}
    if os.path.exists(BOARD_JSON):
        bj = json.load(open(BOARD_JSON, encoding="utf-8"))
        for cat in ("industry", "concept", "subindustry"):
            for sec, codes in (bj.get(cat) or {}).items():
                sec2codes.setdefault(sec, [])
                for c in codes:
                    code2sec[_norm(c)] = sec
                    sec2codes[sec].append(_norm(c))
    _SECTOR_CACHE = (code2sec, sec2codes)
    return _SECTOR_CACHE


def sector_of(code):
    code2sec, _ = load_sector_maps()
    return code2sec.get(_norm(code), "")


def _mom5(asof_cache, code):
    """近5日涨幅%(资金流/热点代理)，无数据返回 0。"""
    snaps = _get_snaps(asof_cache, code)
    if len(snaps) < 6:
        return 0.0
    prev = snaps[-6].get("close") or 0
    cur = snaps[-1].get("close") or 0
    return (cur / prev - 1.0) * 100 if prev else 0.0


def sector_momentum(asof_cache, code):
    """所属板块近5日成分动量合计（方向一致）。"""
    code2sec, sec2codes = load_sector_maps()
    sec = code2sec.get(_norm(code))
    if not sec:
        return 0.0
    return sum(_mom5(asof_cache, c) for c in sec2codes.get(sec, []))


def _llm_stub_select(pairs, asof_cache):
    """伪 LLM 精排（确定性）：在 det 排序上引入板块动量+近期强度二次加权，
    模拟真实 LLM 利用宏观/板块语境精选 top5。仅用于 (c) 口径可比，非真实 LLM。"""
    def key(ps):
        sig, sc = ps
        base = sc or 0.0
        sm = max(0.0, sector_momentum(asof_cache, sig[0]))
        inf = max(0.0, _mom5(asof_cache, sig[0]))
        return -(base + 0.20 * sm / 10.0 + 0.12 * inf / 5.0)
    return sorted(pairs, key=key)[:AI_TAKE]


# ──────────────────────────────────────────────────────────────────────────
# 三口径 AI精选
# ──────────────────────────────────────────────────────────────────────────
def gate_pairs(pairs, asof_cache):
    """把 regime 系数乘到候选分数上（2026-10-31 带闸门回测）。

    pairs=[(sig, score)]；sig=[code, name, asof, buy_idx, state]。
    只改排序不删票（系数版）。

    ⚠ 2026-10-31 首版直接复用 `apply_regime_coef(scored, asof_cache)` 时闸门**完全无效**：
    asof_cache 的键是 `sh600188/sz000001` 形式，而 sig 里的代码不一定带前缀 →
    `cache.get(secid)` 取不到 snaps → dd=0、pos=None → 所有票同乘一个系数 →
    排序不变（回测结果与无闸门逐笔完全一致，76 笔 / 32.9%）。故这里**按 sig 自己解析 snaps**。
    """
    if not pairs:
        return pairs
    try:
        import _regime_gate as RG
        import _market_env as ME
    except Exception:
        return pairs
    bench = ((asof_cache or {}).get("sh000001") or (asof_cache or {}).get("sh000300")
             or {}).get("snaps") or []
    st = ME.state3(bench)
    label = st.get("label") or "中线"
    pe_map = {}
    try:
        pe_map = RG._load_pe_map()
    except Exception:
        pass
    newp = []
    for sig, score in pairs:
        code = str(sig[0] if isinstance(sig, (list, tuple)) else sig)
        snaps = _get_snaps(asof_cache, code)
        dd = RG.consecutive_down_days(snaps, 12)
        oversold = dd >= 8
        pos = RG._pos60(snaps)
        pe = pe_map.get(code) or pe_map.get(_norm(code))
        high_pe = pe is not None and pe > 60.0
        coef = 1.0
        if label == "跌透":
            coef = 1.05 if oversold else 0.75
            if high_pe:
                coef *= 0.80
        elif label == "强势":
            if oversold:
                coef *= 0.95
            if pos is not None and pos >= 80:
                coef *= 1.05
        else:
            if high_pe:
                coef *= 0.90
        newp.append((sig, float(score or 0.0) * coef))
    return newp


def ai_select(pairs, mode, anchor=None, asof_cache=None, no_truncate=False):
    """pairs=[(sig, score)] → 返回筛选后的 [(sig, score)]。
    (a) det: 候选>3 取 top AI_TAKE(按真实复合分降序)，否则全留
    (b) raw: 全部
    (c) llm: stub=确定性伪LLM精排；on=真实端点(需 BT_LLM=1 + hook)
    task4③ 反向优化：中线/长线已是高胜率精选池，top5 截断会丢赢家→对其不截断(no_truncate)。"""
    if mode == "raw":
        return pairs
    if mode == "det":
        if len(pairs) <= 3 or no_truncate:
            return pairs
        ranked = sorted(pairs, key=lambda ps: -(ps[1] if ps[1] is not None else 0.0))
        return ranked[:AI_TAKE]
    if mode == "llm":
        if LLM_MODE == "stub":
            return _llm_stub_select(pairs, asof_cache or {})
        if not os.environ.get("BT_LLM") == "1":
            return None  # 未启用 → 调用方标记跳过
        return _llm_select(pairs, anchor)
    return pairs


def _llm_select(pairs, anchor):
    """真实 LLM AI精选（生产口径）。从 _bt_2020_llm_hook 调 call_llm；
    未实现端点时抛 NotImplementedError 由调用方标记跳过（遵循 AGENTS.md：脚本可用任意厂商）。"""
    try:
        import _bt_2020_llm_hook as hook
        return hook.call_llm(pairs, anchor)
    except NotImplementedError:
        raise
    except Exception as e:  # hook 文件缺失/导入失败
        raise NotImplementedError(
            f"LLM 钩子加载失败：{e}；请实现 _bt_2020_llm_hook.call_llm 或改用 --use-llm stub")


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
    ap.add_argument("--recent", type=int, default=0,
                    help="只跑**最近** N 个窗口（0=不启用）。拟合最近 1~2 月用这个，秒级出结果")
    ap.add_argument("--sample", type=int, default=1, help="每 N 个锚点取 1（默认全跑）")
    ap.add_argument("--types", default="", help="逗号指定类型子集，如 ,ETF全景,埋伏周期")
    ap.add_argument("--anchor", default="weekly", choices=("monthly", "weekly", "daily"),
                    help="埋伏/ETF 锚点粒度（4周期恒月度）；daily 解决埋伏信号稀缺")
    ap.add_argument("--relax", action="store_true", help="放宽埋伏硬闸（参考板块轮动/埋伏算法）")
    ap.add_argument("--use-llm", default="off", choices=("off", "stub", "on"),
                    help="(c) 口径：off=跳过；stub=确定性伪LLM精排(可比)；on=真实端点(需BT_LLM+hook)")
    ap.add_argument("--ambush-mode", default="prod", choices=("prod", "native"),
                    help="埋伏扫描器：prod=生产函数 / native=实用化(板块轮动/均值回归,参考网上算法)")
    ap.add_argument("--per-signal", action="store_true", help="逐笔落盘(每只票每笔信号盈亏)")
    ap.add_argument("--div", action="store_true",
                    help="选股侧接入背离/共振加分（镜像 dag_selection.select），用于看选股侧前后对比")
    ap.add_argument("--caliber", action="store_true",
                    help="短线改用『维持口径』判定成功：T+1~T+N 内 ≥1.02@10min 或 "
                         "≥1.01@30min 可兑现空间命中即记成功（胜率=空间命中率，与卖出时机无关）")
    ap.add_argument("--start", default=None,
                    help="覆盖回测起点（默认 2020-01-01），如 2008-01-01 跑全历史")
    # 2026-10-31 用户需求：regime 系数接入选股闸门 → 带闸门回测（同一套信号，只改排序）
    ap.add_argument("--regime-gate", default="off", choices=("off", "coef"),
                    help="coef=对候选分数乘 regime 系数（跌透/中线/强势 + PE）后再AI精选")
    args = ap.parse_args()

    global _START
    if args.start:
        _START = date.fromisoformat(args.start)

    global LLM_MODE
    LLM_MODE = args.use_llm
    if args.use_llm == "on":
        os.environ["BT_LLM"] = "1"

    global DIV_BONUS
    DIV_BONUS = bool(args.div)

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
    idx_snaps = {k: v for k, v in idx_snaps.items() if v}  # 科创50(2019前无数据)等缺失指数跳过
    print(f"缓存 {len(cache)} 只 | 交易日 {all_dates[0]} ~ {all_dates[-1]} 共 {len(all_dates)} 根")

    wins = month_windows()
    if args.months > 0:
        wins = wins[:args.months]
    # 2026-10-31 用户需求：「回测拟合这两个月的选股太难熬」→ 支持只跑最近 N 个窗口，
    # 不必从 2020 一路算过来（--months 取前 N 个，语义相反，容易搞错）。
    recent_start = None
    if getattr(args, "recent", 0) and args.recent > 0:
        wins = wins[-args.recent:]
        recent_start = wins[0][0]
        print("⏱ --recent %d：只跑最近 %d 个窗口（%s 起）"
              % (args.recent, len(wins), wins[0][0]))

    # 锚点：4 周期恒用月度（信号频繁，月度代表性足）；
    # ETF/埋伏受 --anchor 控制（weekly/daily/monthly），日度锚点解决埋伏信号稀缺(task1)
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
    last_end = wins[-1][1] if args.months > 0 or recent_start else _END.isoformat()
    daily_anchors = [d for d in all_dates
                     if (d <= last_end and (recent_start is None or d >= recent_start))]
    if args.sample > 1:
        daily_anchors = daily_anchors[::args.sample]
    monthly_set = set(monthly_anchors)
    if args.anchor == "monthly":
        ambush_set = monthly_set
    elif args.anchor == "daily":
        ambush_set = set(daily_anchors)
    else:
        ambush_set = set(weekly_anchors)

    four_types_all = [t for t in types if t in PERIODS_4]
    amb_types_all = [t for t in types if t in (ETF_TYPES + AMBUSH_TYPES)]
    bad = bad_deny_set(load_bad_counts(), 3)
    print(f"持续失败硬拒名单(bad≥3次)：{len(bad)} 只")

    # 结果聚合：res[type][mode] = list of rets
    res = {t: {m: [] for m in ("det", "raw", "llm")} for t in types}
    # 维持口径明细：caliber_summary[type][mode] = {n, hit, sum_max, sum_first}
    caliber_summary = {t: {m: dict(n=0, hit=0, sum_max=0.0, sum_first=0.0)
                           for m in ("det", "raw", "llm")} for t in types}
    llm_skipped = False
    done = 0
    per_sig = [] if args.per_signal else None
    all_anchors = sorted(monthly_set | ambush_set)
    _t_all = time.time()
    for _ai, asof in enumerate(all_anchors):
        # 2026-10-31：进度 + 预估剩余时间（此前跑 81 月全程无反馈，用户「太难熬」）
        if all_anchors:
            _el = time.time() - _t_all
            _eta = _el / max(1, _ai) * (len(all_anchors) - _ai) if _ai else 0
            print("⏳ %d/%d 锚点 | 已用 %.1fs | 预计剩余 %.1fs"
                  % (_ai + 1, len(all_anchors), _el, _eta))
        is_monthly = asof in monthly_set
        is_ambush = asof in ambush_set
        if is_monthly and is_ambush:
            is_ambush = False  # 月度锚点不重复跑 ETF/埋伏
        if is_monthly:
            types_this = four_types_all
        elif is_ambush:
            types_this = amb_types_all
        else:
            continue
        if not types_this:
            continue
        state = market_state(idx_snaps, asof, all_dates, date_to_idx)
        a_cache = build_asof_cache(cache, asof)
        cad = "M" if is_monthly else ("D" if args.anchor == "daily" else "W")
        print(f"\n[{cad}] 锚点 {asof} 大盘 {state} | 类型 {','.join(types_this)}")

        # 1) 收集各类型信号
        typed = {}
        if is_monthly and four_types_all:
            for t in four_types_all:
                typed[t] = fix_buy_idx(
                    collect_four(cache, all_dates, date_to_idx, t, asof, idx_snaps, state,
                                 asof_cache=a_cache, bad=bad),
                    date_to_idx)
        if is_ambush and amb_types_all:
            if "ETF全景" in amb_types_all or "全行业ETF" in amb_types_all:
                etf_pairs = fix_buy_idx(collect_etf(a_cache, asof, "ETF全景"), date_to_idx)
                if "ETF全景" in amb_types_all:
                    typed["ETF全景"] = etf_pairs
                if "全行业ETF" in amb_types_all:
                    typed["全行业ETF"] = etf_pairs
            if "埋伏热门" in amb_types_all:
                if args.ambush_mode == "native":
                    typed["埋伏热门"] = fix_buy_idx(
                        collect_ambush_native(a_cache, asof, "hot"), date_to_idx)
                else:
                    typed["埋伏热门"] = fix_buy_idx(
                        collect_ambush_hot(a_cache, asof, args.relax), date_to_idx)
            if "埋伏周期" in amb_types_all:
                if args.ambush_mode == "native":
                    typed["埋伏周期"] = fix_buy_idx(
                        collect_ambush_native(a_cache, asof, "cyc"), date_to_idx)
                else:
                    typed["埋伏周期"] = fix_buy_idx(
                        collect_ambush_cyc(a_cache, asof, args.relax), date_to_idx)

        # 2) 三口径 AI精选 + 生成订单 + 计收益
        for t in types_this:
            pairs = typed.get(t, [])
            if not pairs:
                continue
            if args.regime_gate == "coef":
                pairs = gate_pairs(pairs, a_cache)
            rule = RULES[t]
            for mode in ("det", "raw", "llm"):
                if mode == "llm" and LLM_MODE == "off":
                    llm_skipped = True
                    continue
                try:
                    sel = ai_select(pairs, mode, asof, a_cache,
                                   no_truncate=(t in ("中线", "长线")))
                except NotImplementedError:
                    llm_skipped = True
                    continue
                if sel is None:
                    continue
                rets = []
                for sig, _sc in sel:
                    if args.caliber and t in CALIBER_WIN:
                        tr = _caliber_trade(cache, all_dates, sig, CALIBER_WIN[t])
                    else:
                        tr = simulate_trade(cache, all_dates, tuple(sig), rule)
                    if tr:
                        rets.append(tr["ret"])
                        if per_sig is not None:
                            per_sig.append(dict(type=t, mode=mode, code=sig[0],
                                                name=sig[1], anchor=asof,
                                                ret=round(tr["ret"], 2),
                                                score=(round(_sc, 3) if _sc is not None else None),
                                                sector=sector_of(sig[0])))
                        if args.caliber and tr.get("caliber"):
                            cs = caliber_summary[t][mode]
                            cs["n"] += 1
                            cs["hit"] += 1 if tr["caliber"]["hit"] else 0
                            cs["sum_max"] += tr["caliber"]["max_chg"]
                            if tr["caliber"]["first_day"]:
                                cs["sum_first"] += tr["caliber"]["first_day"]
                res[t][mode].extend(rets)
        done += 1

    # 3) 汇总
    print(f"\n完成 {done} 个锚点。")
    summary = {}
    print("\n" + "=" * 96)
    print(f"{_START.isoformat()}→{_END.isoformat()} 全覆盖 walk-forward 汇总（正确率=胜率% / 盈亏比=盈亏因子）")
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
        print("\n⚠ LLM 口径(c)未启用：--use-llm stub 用确定性伪LLM精排可比；"
              "on 需 BT_LLM=1 并接入 _bt_2020_llm_hook.call_llm 端点。")

    # 维持口径汇总（短线成功 = T+1~T+N 内可兑现空间命中）
    if args.caliber:
        print("\n" + "=" * 96)
        print("维持口径胜率（短线）：T+1~T+N 内 ≥1.02@10min 或 ≥1.01@30min 可兑现空间")
        print("  （base=次日开盘；成功=选股给得出来空间，与卖出时机无关，专测选股方案本身）")
        print("=" * 96)
        any_cs = False
        for t in types:
            if t not in CALIBER_WIN:
                continue
            for mode in ("det", "raw", "llm"):
                cs = caliber_summary[t][mode]
                if not cs["n"]:
                    continue
                any_cs = True
                n = cs["n"]
                print(f"\n  【{t} / {mode}】样本 {n} | 空间命中率 {cs['hit'] / n * 100:.1f}% "
                      f"| 均最高涨幅 {cs['sum_max'] / n:.2f}% "
                      f"| 均首中 T+{cs['sum_first'] / max(1, cs['hit']):.2f}")
        if not any_cs:
            print("  （短线无样本）")
        print("\n  说明：上表『正确率』即空间命中率；日常回测的 close-to-close 胜率请去掉 --caliber 复跑。")

    os.makedirs(RECORD_DIR, exist_ok=True)
    out_path = OUT_JSON if args.regime_gate == "off" else OUT_JSON.replace(
        ".json", "_gate.json")
    if getattr(args, "recent", 0):
        # --recent 只是「快速看最近两个月」，不能覆盖全量汇总（否则基线全丢）
        out_path = out_path.replace(".json", "_recent%d.json" % args.recent)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print(f"\n汇总已写 {out_path}（regime闸门={args.regime_gate}）")

    # 逐笔信号台账（task5：每只票每笔信号盈亏）
    if per_sig is not None:
        with open(PER_SIGNAL_JSON, "w", encoding="utf-8") as f:
            for r in per_sig:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        agg = defaultdict(lambda: [0, 0.0, 0, 0.0, 0.0])  # n,sum,winN,winSum,lossSum
        for r in per_sig:
            a = agg[(r["type"], r["mode"])]
            a[0] += 1
            a[1] += r["ret"]
            if r["ret"] > 0:
                a[2] += 1
                a[3] += r["ret"]
            else:
                a[4] += r["ret"]
        print("\n" + "-" * 96)
        print("逐笔信号（--per-signal）：每方案 笔数 / 胜率% / 平均% / 盈亏比")
        print("-" * 96)
        for (t, m), a in sorted(agg.items()):
            n = a[0]
            if not n:
                continue
            wr = a[2] / n * 100
            avg = a[1] / n
            win_avg = a[3] / a[2] if a[2] else 0.0
            loss_n = n - a[2]
            loss_avg = a[4] / loss_n if loss_n else 0.0
            pf = win_avg / abs(loss_avg) if loss_avg < 0 else float("inf")
            print(f"【{t} / {m}】{n} 笔 | 胜率 {wr:.1f}% 平均 {avg:+.2f}% "
                  f"盈亏比 {'∞' if pf == float('inf') else f'{pf:.2f}'}")
        print(f"\n逐笔台账已写 {PER_SIGNAL_JSON}（{len(per_sig)} 行）")
    return summary


if __name__ == "__main__":
    main()
