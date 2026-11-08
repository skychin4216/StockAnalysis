# -*- coding: utf-8 -*-
"""
exe 自我回溯拟合:APK XML pipeline(usecase_pipeline.py)三阶段(震荡→牛市→熊市)逐日回溯,
按大盘状态分别用 趋势跟随(牛)/均线粘合严选(震荡/熊),模拟交易统计成功率,
在参数空间中搜索使各阶段成功率 ≥85% 的组合,并把最优参数写回 XML pipeline。

阶段 = 人工锚点(典型行情段) + 最近 regime 自动识别段, 状态过滤保证样本充足:
  震荡: 2026-03-05~03-18 + 2026-05-20~05-26 (OSCILLATION) + 最近同状态段
  牛市: 2025-12-23~2026-01-20 + 2026-04-14~04-29 (BULLISH) + 最近同状态段
  熊市: 2026-02-03~02-11 + 2026-03-24~04-08 + 2026-06-01~... (BEARISH+CRASH)
        含 7 月 CRASH 暴跌段; 窗口终点由 build_phases() 按最新 K 线动态延长
  ⚠️ 窗口**不再写死终点**: 2026-09-14 修复 —— 原来熊市写死到 2026-08-31,
     K 线更新到哪天都覆盖不到, 于是"回溯拟合明明跑了, App 上数据永远停在 8 月"。

搜索策略:
  联合搜索 —— APK/exe 实际部署时三阶段共用同一组参数:
    strict(震荡/熊市) + tf+guard(牛市) + top_n(每日下单数)
  评分 = 三阶段平均胜率(85% 有奖励) + 样本量小激励

性能(2026-09):
  耗时热点 = candidate_pool→extra_filter→sector_ret20 无预计算表时全量扫描
  (实测 run_phase 熊市扩展窗口 166s 中占 161s)。启动时 build_sector_ret_table
  一次(0.2s)后 sector_ret20 O(1) 查询, run_phase 降至秒级。
  市场状态逐日判定也做进程级缓存 + SQLite 持久化(下次运行直接引用)。

用法:
  python -X utf8 _self_fit_pipeline.py               # 联合搜索 + 报告
  python -X utf8 _self_fit_pipeline.py --write       # 写回 XML
  python -X utf8 _self_fit_pipeline.py --period short --iters 120
"""
import argparse
import json
import os
import random
import sys
import time
from bisect import bisect_right
from collections import OrderedDict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "smalltools"))
sys.path.insert(0, os.path.join(HERE, "..", "app", "src", "main", "assets", "usecases"))  # usecase_pipeline 引擎

from _full_cycle_backtest import load_cache, market_state, simulate_trade, sell_rule_for
from _trend_proto import trend_follow_scan
from backtest_guangmo import analyze_snaps, PARAMS

# 阶段定义: label -> 命中的大盘状态
PHASE_STATES = {
    "震荡": ["OSCILLATION"],
    "牛市": ["BULLISH"],
    "熊市": ["BEARISH", "CRASH"],
}
# 人工挑选的"历史典型段"锚点（含 7 月 CRASH 等极端行情，保证样本充足、覆盖剧烈波动）。
# 只描述**已知有代表性的段**，不靠它划定范围上限 —— 见 build_phases()。
PHASE_ANCHORS = {
    "震荡": [("2026-03-05", "2026-03-18"), ("2026-05-20", "2026-05-26")],
    "牛市": [("2025-12-23", "2026-01-20"), ("2026-04-14", "2026-04-29")],
    "熊市": [("2026-02-03", "2026-02-11"), ("2026-03-24", "2026-04-08"), ("2026-06-01", "2026-08-31")],
}
RECENT_LOOKBACK_BARS = 80   # 自动追加「最近 regime」的回看交易日数（约 4 个月）
RECENT_BARS = RECENT_LOOKBACK_BARS   # 运行时覆盖：--recent-bars（6个月≈125）
MIN_SEG_BARS = 4            # 连续状态段下限：短于此的段样本不足且状态判定有噪音
MAX_PHASE_BARS = 150        # 单阶段窗口总交易日上限，防自动追加后单次评估耗时爆炸

# 运行时阶段表: label -> (state 列表, [(起,止), ...])。
# 由 build_phases() 在 main() / worker 初始化时按**当时最新的 K 线**重算并原地更新，
# run_phase / score / _print_res 直接引用本全局，故不需要改它们的签名。
PHASES = {k: (v, list(PHASE_ANCHORS.get(k, []))) for k, v in PHASE_STATES.items()}

# 本次拟合实际使用的 K 线区间 [起, 止]（写回 backtest_params.json 时作为拟合窗口）
FIT_RANGE = []


def _bars_between(all_dates, a, b):
    return sum(1 for d in all_dates if a <= d <= b)


def _state_segments(state_map, all_dates, states, start, end):
    """把 [start, end] 内「连续命中 states」的交易日切成区间段。"""
    segs, cur = [], None
    for d in all_dates:
        if d < start or d > end:
            continue
        if state_map.get(d) in states:
            if cur is None:
                cur = [d, d]
            else:
                cur[1] = d
        elif cur is not None:
            segs.append((cur[0], cur[1]))
            cur = None
    if cur is not None:
        segs.append((cur[0], cur[1]))
    return [(a, b) for a, b in segs if _bars_between(all_dates, a, b) >= MIN_SEG_BARS]


def _merge_windows(windows):
    """按起始日排序并合并重叠/相邻窗口。"""
    out = []
    for a, b in sorted(windows):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return [tuple(w) for w in out]


def _trim_windows(windows, all_dates, max_bars):
    """超预算时从**最旧**的窗口开始裁：拟合要贴当前 regime，不能为了保留陈年样本丢掉最近行情。"""
    kept = list(windows)
    while len(kept) > 1 and sum(_bars_between(all_dates, a, b) for a, b in kept) > max_bars:
        kept.pop(0)
    return kept


def build_phases(state_map, all_dates):
    """
    构建本次拟合的阶段窗口，并**原地更新**全局 PHASES。

    历史 bug（2026-09-14 修）：窗口终点被写死（熊市到 2026-08-31 为止），K 线更新到
    哪天都不影响它 —— 于是 App 里"参数生成时间/拟合窗口"永远停在 8 月，用户看到的
    现象就是"让你回溯拟合，数据还是 08-19"。

    现在 = 人工锚点(典型段) ∪ 最近 RECENT_LOOKBACK_BARS 根内自动识别的同状态段，
    每次运行都自动贴合最新交易日，无需人工改日期。
    """
    if not all_dates or not state_map:
        return PHASES
    dmax = all_dates[-1]
    start = all_dates[max(0, len(all_dates) - RECENT_BARS)]
    for phase, states in PHASE_STATES.items():
        ws = list(PHASE_ANCHORS.get(phase, []))
        ws += _state_segments(state_map, all_dates, states, start, dmax)
        PHASES[phase] = (states, _trim_windows(_merge_windows(ws), all_dates, MAX_PHASE_BARS))
    # 兜底：最新一根 K 线所在的状态段若短于 MIN_SEG_BARS 会被上面过滤掉，
    # 但"回溯到最新"要求它必须被采样 —— 这里按最后一段的起点强制补上。
    tail_state = state_map.get(dmax)
    i = len(all_dates) - 1
    while i > 0 and state_map.get(all_dates[i - 1]) == tail_state:
        i -= 1
    for phase, states in PHASE_STATES.items():
        if tail_state not in states:
            continue
        st_, ws = PHASES[phase]
        PHASES[phase] = (st_, _trim_windows(
            _merge_windows(ws + [(all_dates[i], dmax)]), all_dates, MAX_PHASE_BARS))
    if not FIT_RANGE:
        FIT_RANGE[:] = [all_dates[0], dmax]
    return PHASES


def fit_window_str():
    """本次拟合覆盖的区间（所有阶段窗口的并集）。"""
    ws = [w for _, ws_ in PHASES.values() for w in ws_]
    if not ws:
        return ""
    return "%s ~ %s" % (min(a for a, _ in ws), max(b for _, b in ws))


def build_state_map(cache, all_dates, date_to_idx, since="2024-01-01"):
    """since 以来的逐日大盘状态（与 run_phase 内部用的是同一函数，结论必然一致）。"""
    idx_snaps = {s: cache.get(s, {}).get("snaps", [])
                 for s in ("sh000001", "sz399001", "sz399006")}
    return {d: market_state(idx_snaps, d, all_dates, date_to_idx)
            for d in all_dates if d >= since}
SELL_KEY = {"short": "短线"}

STRICT_SPACE = {
    "convergenceThreshold": [2.0, 2.5, 3.0, 3.5, 4.0],
    "volumeBreakoutRatio": [1.0, 1.5, 2.0, 2.5],
    "minChangePct": [0.0, 0.5, 1.0, 2.0, 3.0],
    "minDrawdownPct": [5.0, 10.0, 15.0, 20.0],
    "minPassCount": [5, 6, 7],
    "requireThreeDayConfirm": [True, False],
    "requireOpenBelowMAs": [True, False],
    "requireCloseAboveConvergenceTop": [True, False],
    "allowQuietRise": [True, False],
    # ── 新增：动态修改 n_strict(均线粘合严选)节点的拦截开关 ──
    #   这些开关此前多被硬编码成激进值(全 true)，疑似震荡市过度过滤→胜率掉到 20.3%。
    #   纳入搜索后让拟合自己决定开/关，恢复震荡正确率。
    "useMA60": [True, False],
    "requireAboveAllMAs": [True, False],
    "requireChangePct": [True, False],
    "convergenceDurationRatio": [0.6, 0.7, 0.8, 0.9],
    "convergenceDurationDays": [5, 10, 15],
    "swingLeftN": [3, 5, 7],
    "swingRightN": [1, 2, 3],
    "quietVolumeRatio": [0.8, 1.0, 1.2],
    "allowStableDip": [True, False],
}
TF_SPACE = {
    "nearHighDrawdownPct": [0.3, 0.5, 0.8, 1.0, 1.5],
    "volumeRatio": [2.0, 2.5, 3.0, 4.0],
    "minPassCount": [5, 6],
    "requireChangePct": [True],
    "guard_chg": [0.0, 1.0, 2.0, 3.0, 4.0],
    "guard_vr": [0.0, 1.5, 2.0, 2.5, 3.0],
}
TOP_N_SPACE = [1, 2, 3]

TF_DEFAULT = {"nearHighDrawdownPct": 8.0, "volumeRatio": 1.2,
              "minPassCount": 5, "requireChangePct": True}

_cand_cache = {}
_snaps_index = {}    # cid -> (dates, snaps, is_sorted)：只建一次，供二分定位
_snap_cache = OrderedDict()   # (cid, asof) -> 截断后的切片（LRU，防 asof 组合爆炸）
_state_cache = {}   # asof -> 大盘状态(同一进程内多次 run_phase 复用)

# 单次评估真正需要的回看长度：strict_selection 的 lookbackDays ≤ 250、MA250 要 250 根
# 再叠 maRisingDays；取 520 根（≈2 年）留足余量，结果与全量口径完全等价。
HISTORY_BARS = 520
# 切片缓存上限：候选池 243 只 × 约 6 个 asof，超过就淘汰最旧的，
# 避免 (243 × 阶段窗口 150 天) 级别的条目把内存吃满。
SNAP_CACHE_MAX = 1500


def _ms_state(idx_snaps, asof, all_dates, date_to_idx):
    """market_state 结果进程内缓存（窗口 eval 数百次迭代中只算一次）。"""
    if asof in _state_cache:
        return _state_cache[asof]
    st = market_state(idx_snaps, asof, all_dates, date_to_idx)
    _state_cache[asof] = st
    return st


def _base_params(period):
    return PARAMS.get("短线", PARAMS["短线"])


def _stock_snaps(cid, cache, all_dates, date_to_idx, asof):
    """
    取「截至 asof」的个股 K 线切片。

    历史 bug（2026-09-14 修）：原实现把该股**全部** 2008 年以来的 K 线
    （≈4400 根）逐条 dict 拷贝并**永久**缓存 —— 一个 worker 里
    (243 只 × 阶段窗口 150 个交易日) 能堆出 3 万多个切片（几十 GB），
    既把内存打满招致 MemoryError（2026-09-14 第一轮拟合就这么崩的、白跑 2 小时），
    又让 analyze_snaps 每次都在数千根上重算均线（CPU 全程做无用功）。

    现在：① 每个 cid 只建一次「日期索引」，用二分定位 asof；
    ② 只保留尾部 HISTORY_BARS 根（足够覆盖 lookbackDays/MA250/maRisingDays）；
    ③ 切片缓存加上限（LRU）。
    截断不改变结果 —— analyze_snaps / trend_follow_scan 的一切窗口都相对尾部取，
    且 len(snaps) < HISTORY_BARS 时切片即全量。
    """
    key = (cid, asof)
    hit = _snap_cache.get(key)
    if hit is not None:
        _snap_cache.move_to_end(key)
        return hit
    ent = _snaps_index.get(cid)
    if ent is None:
        snaps = cache.get(cid, {}).get("snaps") or []
        dates = [s["date"] for s in snaps]
        ent = (dates, snaps, dates == sorted(dates))
        _snaps_index[cid] = ent
    dates, snaps, ordered = ent
    if ordered:
        hi = bisect_right(dates, asof)
        out = [dict(s) for s in snaps[max(0, hi - HISTORY_BARS):hi]]
    else:
        # 异常数据（非升序）退回线性过滤，保持与旧口径逐条一致
        out = [dict(s) for s in snaps if s["date"] <= asof][-HISTORY_BARS:]
    _snap_cache[key] = out
    if len(_snap_cache) > SNAP_CACHE_MAX:
        _snap_cache.popitem(last=False)
    return out


def candidate_pool(cache, all_dates, date_to_idx, asof, period):
    key = (asof, period)
    if key in _cand_cache:
        return _cand_cache[key]
    from _pool_filters import extra_filter
    cn = {"short": "短线"}[period]
    pool = []
    for cid, ent in cache.items():
        if cid.startswith(("sh000", "sz399", "sh880", "bj")) or len(ent.get("snaps", [])) < 20:
            continue
        name = ent.get("name", "")
        if "ST" in name.upper() or "退" in name:
            continue
        r = extra_filter(cid, name, {}, cn, cache, all_dates, date_to_idx, asof)
        if r:
            pool.append(cid)
    _cand_cache[key] = pool
    return pool


_BOOL_KEYS = frozenset({
    "useMA60", "requireChangePct", "requireCloseAboveConvergenceTop",
    "requireOpenBelowMAs", "requireThreeDayConfirm", "allowQuietRise",
    "requireAboveAllMAs", "requireMA60Rising", "requireAboveYearLine",
    "requireMA250Rising", "allowStableDip",
})
_INT_KEYS = frozenset({
    "convergenceDurationDays", "swingLeftN", "swingRightN", "lookbackDays",
    "minPassCount", "maRisingDays",
})
_FLOAT_KEYS = frozenset({
    "convergenceThreshold", "convergenceDurationRatio", "volumeBreakoutRatio",
    "minChangePct", "minDrawdownPct", "quietVolumeRatio",
})


def apply_strict(cfg, strict):
    """XML 全键覆盖: 支持 bool/int/float 键(对齐 usecase_pipeline._xml_params)。"""
    p = dict(cfg)
    for k, v in (strict or {}).items():
        if k in _BOOL_KEYS:
            p[k] = bool(v)
        elif k in _INT_KEYS:
            p[k] = int(v)
        elif k in _FLOAT_KEYS:
            p[k] = float(v)
        else:
            p[k] = v
    return p


_ENV_PFX = {"震荡": "oscillation", "牛市": "bullish", "熊市": "bearish"}
_PERIOD_PFX = {"short": "short_term"}
_xml_base_cache = {}


def _xml_strict_base(period, phase):
    """真实引擎基线: XML pipeline strict_selection config 覆盖 PARAMS(对齐 usecase_pipeline)。"""
    key = (period, phase)
    if key in _xml_base_cache:
        return _xml_base_cache[key]
    import xml.etree.ElementTree as ET
    from usecase_pipeline import _xml_params
    pfx = _PERIOD_PFX[period]
    en = _ENV_PFX[phase]
    path = os.path.normpath(os.path.join(HERE, "..", "app", "src", "main", "assets",
                                         "usecases", "%s_%s_pipeline.xml" % (pfx, en)))
    base = _base_params(period)
    if os.path.exists(path):
        try:
            tree = ET.parse(path)
            for node in tree.findall(".//NodeList/Node"):
                if node.get("module") != "strict_selection":
                    continue
                cfg = {}
                cfg_el = node.find("config")
                if cfg_el is not None:
                    for pc in cfg_el.findall("param"):
                        cfg[pc.get("name")] = pc.get("value")
                base = _xml_params(type("_n", (), {"config": cfg}), base)
                break
        except (ET.ParseError, OSError):
            pass
    _xml_base_cache[key] = base
    return base


def scan_day(cache, all_dates, date_to_idx, asof, period, state,
             strict, tf_cfg, top_n=3, env_base=None):
    max_hold = {"short": 5}[period]
    take = max(top_n, 1)
    base = apply_strict(env_base or _base_params(period), strict)
    guard_chg = float(tf_cfg.get("guard_chg", 0.0))
    guard_vr = float(tf_cfg.get("guard_vr", 0.0))
    scored = []
    for cid in candidate_pool(cache, all_dates, date_to_idx, asof, period):
        snaps = _stock_snaps(cid, cache, all_dates, date_to_idx, asof)
        if len(snaps) < 30:
            continue
        snaps[-1]["name"] = cache[cid].get("name", "")
        try:
            if state == "BULLISH" and period == "short":
                res = trend_follow_scan(snaps, state, period)
                passed = bool(res[0]) if isinstance(res, tuple) else bool(res)
                if passed and (guard_chg > 0 or guard_vr > 0):
                    extra = res[4] if isinstance(res, tuple) and len(res) > 4 else {}
                    chg = float(extra.get("chg", -99.0))
                    vr = float(extra.get("vr", 0.0))
                    if chg < guard_chg or vr < guard_vr:
                        passed = False
                if passed:
                    pc = res[1] if isinstance(res, tuple) and len(res) > 1 else 0
                    scored.append((cid, float(pc)))
            else:
                r = analyze_snaps(snaps, base, state)
                if r and r.get("passed"):
                    scored.append((cid, float(r.get("score", 0))))
        except Exception:
            continue
    scored.sort(key=lambda x: -x[1])
    return scored[:min(take, max_hold)]


def run_phase(cache, all_dates, date_to_idx, phase, period, strict, tf_cfg, top_n=3):
    states, windows = PHASES[phase]
    idx = {s: cache.get(s, {}).get("snaps", []) for s in ("sh000001", "sz399001", "sz399006")}
    # 真实引擎基线: 各环境 XML strict_selection config(震荡/熊市 pipeline 不同)
    env_base = _xml_strict_base(period, phase)
    trades, n_sig = [], 0
    for a, b in windows:
        for asof in all_dates:
            if not (a <= asof <= b):
                continue
            state = _ms_state(idx, asof, all_dates, date_to_idx)
            if state not in states:
                continue
            for cid, sc in scan_day(cache, all_dates, date_to_idx, asof, period, state,
                                    strict, tf_cfg, top_n, env_base):
                n_sig += 1
                sig = (cid, cache.get(cid, {}).get("name", ""), asof,
                       date_to_idx.get(asof, 0) + 1, state)
                t = simulate_trade(cache, all_dates, sig, sell_rule_for(SELL_KEY[period], state))
                if t:
                    trades.append(t)
    return trades, n_sig


def eval_params(cache, all_dates, date_to_idx, period, strict, tf_cfg,
                phases=None, top_n=3):
    import _trend_proto
    orig = _trend_proto._tf_cfg

    def _fake_cfg(mode):
        cfg = dict(orig(mode))
        for src, dst in (("nearHighDrawdownPct", "nearHigh"),
                         ("volumeRatio", "volRatio")):
            if src in tf_cfg:
                cfg[dst] = float(tf_cfg[src])
        if "minPassCount" in tf_cfg:
            cfg["minPass"] = int(tf_cfg["minPassCount"])
        if "requireChangePct" in tf_cfg:
            cfg["requireChange"] = bool(tf_cfg["requireChangePct"])
        return cfg

    _trend_proto._tf_cfg = _fake_cfg
    try:
        out = {}
        for phase in (phases or list(PHASES)):
            trades, n_sig = run_phase(cache, all_dates, date_to_idx, phase, period,
                                      strict, tf_cfg, top_n)
            rets = [t["ret"] for t in trades]
            n = len(rets)
            wr = sum(1 for r in rets if r > 0) / n * 100 if n else 0.0
            avg = sum(rets) / n if n else 0.0
            cum = sum(rets)
            out[phase] = dict(n=n, n_sig=n_sig, wr=wr, avg=avg, cum=cum)
        return out
    finally:
        _trend_proto._tf_cfg = orig


# ── 多进程并行搜索: worker 各自加载 cache, 模块级候选池/状态缓存进程内复用 ──
_W = {}


def _worker_init():
    """子进程初始化: 加载缓存 + 预计算板块表(每个 worker 一次, 供多 job 复用)。"""
    _W["cache"] = load_cache()
    _W["all_dates"] = sorted({d for e in _W["cache"].values()
                              for s in e.get("snaps", []) for d in [s["date"]]})
    _W["d2i"] = {d: i for i, d in enumerate(_W["all_dates"])}
    from _pool_filters import build_sector_ret_table
    build_sector_ret_table(_W["cache"])
    # 阶段窗口必须和主进程一致：worker 里也按最新 K 线重算（否则并行结果与串行不一致）
    build_phases(build_state_map(_W["cache"], _W["all_dates"], _W["d2i"]), _W["all_dates"])


def _eval_job(job):
    """worker 执行单个参数组合评估, 返回 (job, res)。job=(period, phase, is_tf, kw, top_n)。"""
    period, phase, is_tf, kw, top_n = job
    base_strict = {"convergenceThreshold": 3.5, "volumeBreakoutRatio": 1.5,
                   "minChangePct": 0.5, "minDrawdownPct": 10.0, "minPassCount": 6,
                   "requireThreeDayConfirm": False, "requireOpenBelowMAs": True,
                   "requireCloseAboveConvergenceTop": False, "allowQuietRise": True,
                   "useMA60": True, "requireAboveAllMAs": True, "requireChangePct": True,
                   "convergenceDurationRatio": 0.8, "convergenceDurationDays": 10,
                   "swingLeftN": 5, "swingRightN": 2, "quietVolumeRatio": 1.0,
                   "allowStableDip": True}
    base_tf = dict(TF_DEFAULT)
    strict, tf_cfg = (base_strict, kw) if is_tf else (kw, base_tf)
    r = eval_params(_W["cache"], _W["all_dates"], _W["d2i"], period, strict,
                    tf_cfg, phases=[phase], top_n=top_n)[phase]
    return job, r


def score(res, need_wr=85.0, min_n=5):
    """联合评分:三阶段都要有样本;平均胜率(≥85 加 10 分);样本太少惩罚。"""
    vals = [res[p] for p in PHASES]
    if any(v["n"] < 1 for v in vals):
        return -1e9, 0
    wr = sum(v["wr"] for v in vals) / 3
    n_total = sum(v["n"] for v in vals)
    penalty = -5.0 * sum(1 for v in vals if v["n"] < min_n)
    bonus = 10.0 if wr >= need_wr else 0.0
    return wr + bonus + penalty + min(n_total, 80) * 0.01, n_total


def _print_res(res):
    for p in PHASES:
        r = res[p]
        if r is None:
            print("  %-4s --  未搜索(跳过)" % p)
            continue
        flag = "OK" if (r["wr"] >= 85 and r["n"] >= 5) else "--"
        print("  %-4s %s 订单=%3d 模拟=%3d 胜率=%5.1f%% 平均=%+6.2f%% 累计=%+7.2f%%"
              % (p, flag, r["n_sig"], r["n"], r["wr"], r["avg"], r["cum"]))


def _load_saved(save_path):
    """读取 --save 文件里已有的 best_all(便于断点续跑/分段搜索)。"""
    if not save_path or not os.path.exists(save_path):
        return {}
    try:
        with open(save_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _flush_saved(save_path, best_all):
    if not save_path:
        return
    try:
        with open(save_path, "w", encoding="utf-8") as f:
            json.dump(best_all, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="写回 XML pipeline")
    ap.add_argument("--period", default=None, choices=["short"])
    ap.add_argument("--iters", type=int, default=200, help="每阶段随机搜索次数")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--workers", type=int, default=0,
                    help="并行搜索进程数(默认0=单进程; 建议 4~8)")
    ap.add_argument("--phase", default=None, choices=["震荡", "牛市", "熊市"])
    ap.add_argument("--save", default=None, help="增量保存/续跑的最优参数 JSON 路径")
    ap.add_argument("--no-search", action="store_true",
                    help="跳过搜索: 仅从 --save 文件加载结果(配合 --write 写回)")
    ap.add_argument("--recent-bars", type=int, default=RECENT_LOOKBACK_BARS,
                    help="最近 regime 回看交易日数(默认80≈4个月；6个月≈125)")
    args = ap.parse_args()
    global RECENT_BARS
    RECENT_BARS = args.recent_bars

    best_all = _load_saved(args.save)
    cache = load_cache()
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    # 性能：预计算板块涨幅表(0.2s) → sector_ret20 O(1)，避免每次候选池全量扫描(实测占 96% 耗时)
    from _pool_filters import build_sector_ret_table
    t_sec = time.time()
    build_sector_ret_table(cache)
    print("板块涨幅表预计算 %.2fs" % (time.time() - t_sec))
    # 市场状态历史：SQLite 持久化，后续回溯/推送直接引用，避免重复判定
    state_map = build_state_map(cache, all_dates, date_to_idx)
    try:
        from _market_db import sync_market_states
        sync_market_states(state_map)
        print("市场状态历史写入 SQLite: %d 天" % len(state_map))
    except Exception as e:
        print("市场状态持久化跳过:", type(e).__name__, e)
    # 阶段窗口：按最新 K 线动态生成（自动贴到最新交易日，不再写死终点）
    build_phases(state_map, all_dates)
    rng = random.Random(args.seed)

    print("股票池 %d 只 | K线 %s ~ %s" % (len(cache), all_dates[0], all_dates[-1]))
    print("阶段: %s" % ", ".join("%s(%s)" % (p, "+".join("%s~%s" % w for w in ws))
          for p, (_, ws) in PHASES.items()))
    if args.save and os.path.exists(args.save):
        print("已加载历史最优: %s" % args.save)

    periods = [args.period] if args.period else ["short"]
    phases_sel = [args.phase] if args.phase else list(PHASES)
    base_strict = {
        "convergenceThreshold": 3.5, "volumeBreakoutRatio": 1.5,
        "minChangePct": 0.5, "minDrawdownPct": 10.0, "minPassCount": 6,
        "requireThreeDayConfirm": False, "requireOpenBelowMAs": True,
        "requireCloseAboveConvergenceTop": False, "allowQuietRise": True,
        # 新增拦截开关（初始取当前 XML 的激进值，让搜索探索「关掉」它们）
        "useMA60": True, "requireAboveAllMAs": True, "requireChangePct": True,
        "convergenceDurationRatio": 0.8, "convergenceDurationDays": 10,
        "swingLeftN": 5, "swingRightN": 2, "quietVolumeRatio": 1.0,
        "allowStableDip": True,
    }
    base_tf = dict(TF_DEFAULT)

    for period in periods:
        t0 = time.time()
        best_phase = dict(best_all.get(period) or {})  # 保留已搜到的阶段，支持分段续跑
        for p in PHASES:
            best_phase.setdefault(p, None)
        # 旧缓存可能出现 strict/tf=None（尤其牛市阶段无提升时），联合验证会 AttributeError。
        for p, bp in list(best_phase.items()):
            if isinstance(bp, dict):
                bp["strict"] = bp.get("strict") or base_strict
                bp["tf"] = bp.get("tf") or base_tf
                bp["top_n"] = bp.get("top_n") or 3

        def _s(r_):
            if r_["n"] < 5:      # 样本不足直接拒绝（防止 1 个样本 100% 虚高）
                return -1e9
            return r_["wr"] + (10.0 if r_["wr"] >= 85 else 0) + min(r_["n"], 30) * 0.1

        if args.no_search:
            print("\n[--no-search] 跳过搜索，直接使用已加载结果(%s)" % period)
            best_all[period] = best_phase
            _flush_saved(args.save, best_all)
            continue

        for phase in phases_sel:
            if phase == "牛市":
                space, label, is_tf = TF_SPACE, "tf+guard", True
            else:
                space, label, is_tf = STRICT_SPACE, "strict", False
            kw_key = "tf" if is_tf else "strict"

            def _pack(kw, top_n, res):
                # 牛市阶段搜的是 tf+guard；strict 必须保持 base_strict，不能把 tf 参数塞进 strict。
                if is_tf:
                    return dict(strict=base_strict, tf=kw or base_tf,
                                top_n=top_n, res=res)
                return dict(strict=kw or base_strict, tf=base_tf,
                            top_n=top_n, res=res)

            res0 = eval_params(cache, all_dates, date_to_idx, period, base_strict,
                               base_tf, phases=[phase], top_n=3)[phase]
            print("\n[%s] %s基线: 胜率=%.1f%% 样本=%d" % (period, phase, res0["wr"], res0["n"]))
            cur_res, cur_kw, cur_top = res0, None, 3
            # 若文件里已有该阶段历史最优且更优，则作为起点继续搜索(断点续跑)
            old = best_phase.get(phase)
            if old and old.get("res") and old.get("res", {}).get("n", 0) >= 5 \
                    and _s(old["res"]) > _s(cur_res):
                cur_res, cur_kw, cur_top = old["res"], old.get(kw_key), old.get("top_n", 3)
                print("  载入历史最优起点: 胜率=%.1f%% 样本=%d %s=%s top_n=%s"
                      % (cur_res["wr"], cur_res["n"], kw_key,
                         json.dumps(cur_kw, ensure_ascii=False), cur_top))
            # 生成 iters 个随机参数组合(可复现), 并行/串行评估后统一择优
            jobs = []
            for it in range(args.iters):
                kw = {k: rng.choice(v) for k, v in space.items()}
                top_n = rng.choice(TOP_N_SPACE)
                jobs.append((it, kw, top_n))
            use_mp = args.workers and args.workers > 1 and len(jobs) > 1
            results = [None] * len(jobs)
            if use_mp:
                from concurrent.futures import ProcessPoolExecutor
                t_p = time.time()
                print("  [%s] 并行搜索 %d 次 (workers=%d) ..." % (phase, len(jobs), args.workers))
                with ProcessPoolExecutor(max_workers=args.workers, initializer=_worker_init) as ex:
                    for i, (_, r) in enumerate(ex.map(
                            _eval_job,
                            [(period, phase, is_tf, kw, top_n) for _, kw, top_n in jobs])):
                        results[i] = r
                print("  并行评估完成 %.1fs" % (time.time() - t_p))
            else:
                for i, (_, kw, top_n) in enumerate(jobs):
                    strict, tf_cfg = (base_strict, kw) if is_tf else (kw, base_tf)
                    results[i] = eval_params(cache, all_dates, date_to_idx, period,
                                             strict, tf_cfg, phases=[phase], top_n=top_n)[phase]
            for (it, kw, top_n), r in zip(jobs, results):
                s, base_s = _s(r), _s(cur_res)
                if s > base_s:
                    cur_res, cur_kw, cur_top = r, kw, top_n
                    print("  [%s] #%d 提升 胜率=%.1f%% 样本=%d %s=%s top_n=%d"
                          % (phase, it, r["wr"], r["n"], label,
                             json.dumps(kw, ensure_ascii=False), top_n))
                    best_phase[phase] = _pack(cur_kw, cur_top, cur_res)
                    best_all[period] = best_phase
                    _flush_saved(args.save, best_all)   # 每有提升即落盘
            print("[%s] %s最优: 胜率=%.1f%% 样本=%d top_n=%d" % (period, phase, cur_res["wr"], cur_res["n"], cur_top))
            best_phase[phase] = _pack(cur_kw, cur_top, cur_res)
            best_all[period] = best_phase
            _flush_saved(args.save, best_all)

        # ── 联合验证(各阶段用各自最优参数;--phase 单阶段时缺失阶段跳过) ──
        final = {}
        for phase in list(PHASES):
            bp = best_phase[phase]
            if bp is None:
                final[phase] = None
                continue
            final[phase] = eval_params(cache, all_dates, date_to_idx, period,
                                       bp["strict"], bp["tf"], phases=[phase],
                                       top_n=bp["top_n"])[phase]
        print("\n" + "=" * 70)
        print("[%s] 联合验证(各阶段独立最优参数):" % period)
        _print_res(final)
        for phase in list(PHASES):
            bp = best_phase[phase]
            if bp is None:
                continue
            kw_name = "strict" if phase != "牛市" else "tf"
            print("  %s %s: %s top_n=%d" % (phase, kw_name,
                                            json.dumps(bp[kw_name], ensure_ascii=False),
                                            bp["top_n"]))
        print("  耗时 %.1fs" % (time.time() - t0))
        best_all[period] = best_phase
        _flush_saved(args.save, best_all)

    if args.write:
        write_back(best_all)


def _set_xml_strict(xml_path, strict, param_keys):
    """文本级就地改写 strict_selection 的 param value —— 返回是否命中该节点。

    ★ 不用 ElementTree 写（parse + tree.write 会**丢掉 XML 注释与原有缩进/空行**：
      pipeline XML 里的注释是规则说明，实测曾被抹平产生 488 行 diff、注释全灭）。
      这里只在 strict_selection 的节点文本片段内替换 name/value，节点内缺失才追加。
    """
    import re as _re
    with open(xml_path, "r", encoding="utf-8", newline="") as f:
        txt = f.read()
    m = _re.search(r'<Node\b[^>]*module="strict_selection".*?</Node>', txt, _re.S)
    if not m:
        return False
    seg, missing = m.group(0), []
    for k in param_keys:
        if k not in strict:
            continue
        v = strict[k]
        s = "true" if v is True else "false" if v is False else str(v)
        pat = _re.compile(r'(name="%s"\s+value=")([^"]*)(")' % _re.escape(k))

        def _rep(mm, _v=s):
            return mm.group(1) + _v + mm.group(3)

        seg, n = pat.subn(_rep, seg)
        if not n:
            missing.append((k, s))
    if missing:
        cm = _re.search(r'\n([ \t]*)</config>', seg)
        if cm:
            pad = cm.group(1)
            block = "".join('\n%s<param name="%s" value="%s" />' % (pad, k, s)
                            for k, s in missing)
            seg = seg[:cm.start()] + block + seg[cm.start():]
    txt = txt[:m.start()] + seg + txt[m.end():]
    with open(xml_path, "w", encoding="utf-8", newline="") as f:
        f.write(txt)
    return True


def write_back(best_all):
    period_map = {"short": "short_term"}
    env_map = {"震荡": "oscillation", "牛市": "bullish", "熊市": "bearish"}
    param_keys = ["convergenceThreshold", "volumeBreakoutRatio", "minChangePct",
                  "minDrawdownPct", "minPassCount", "requireThreeDayConfirm",
                  "requireOpenBelowMAs", "requireCloseAboveConvergenceTop",
                  "allowQuietRise",
                  # 新增的拦截开关（动态修改 n_strict 节点）
                  "useMA60", "requireAboveAllMAs", "requireChangePct",
                  "convergenceDurationRatio", "convergenceDurationDays",
                  "swingLeftN", "swingRightN", "quietVolumeRatio", "allowStableDip"]

    for period, best_phase in best_all.items():
        pfx = period_map[period]
        # 震荡/熊市 → strict(写 strict_selection config);牛市 → trend_follow 参数
        for env, en in env_map.items():
            bp = best_phase.get(env)
            if bp is None:
                continue
            if env == "牛市":
                continue  # 牛市参数写 backtest_params.json
            strict = bp["strict"]
            xml_path = os.path.normpath(os.path.join(
                HERE, "..", "app", "src", "main", "assets", "usecases",
                "%s_%s_pipeline.xml" % (pfx, en)))
            if not os.path.exists(xml_path):
                print("  [跳过] %s 不存在" % xml_path)
                continue
            if _set_xml_strict(xml_path, strict, param_keys):
                print("  [已写] %s" % os.path.relpath(xml_path, HERE))
            else:
                print("  [跳过] %s 无 strict_selection" % xml_path)
        # trend_follow 写回 backtest_params.json（即使本轮没搜牛市，元数据也必须刷新）
        bp_n = best_phase.get("牛市")
        pj_path = os.path.normpath(os.path.join(
            HERE, "..", "app", "src", "main", "assets", "backtest_params.json"))
        try:
            with open(pj_path, "r", encoding="utf-8") as f:
                pj = json.load(f)
        except (OSError, ValueError):
            pj = {}
        tf_key = "短线"
        tf_cfg = None
        if bp_n:
            tf_cfg = bp_n["tf"]
            tf_sec = pj.setdefault("trend_follow", {}).setdefault(tf_key, {})
            for k, v in tf_cfg.items():
                tf_sec[k] = v
        # ── 元数据必须刷新（不能只在"搜到牛市"时才刷）──
        # App 的「参数生成时间」读顶层 generated、「拟合窗口」读顶层 period
        # （BacktestParamsLoader.generatedAt/fitWindow）。历史 bug：这里只改
        # trend_follow 数值、从不更新这两个字段；且整段被 `if bp_n:` 包住，
        # 于是分段/续跑（只搜震荡或熊市）时界面上永远看不出重新拟合过，
        # 一直显示 2026-08-19 —— 用户看到的就是"拟合数据还是 08-19"。
        now = time.strftime("%Y-%m-%d %H:%M")
        pj["generated"] = now
        fw = fit_window_str()
        if fw:
            pj["period"] = fw
        meta = pj.setdefault("meta", {})
        meta["fit_time"] = now
        meta["fit_source"] = "AutoQuant _self_fit_pipeline.py 三状态回溯自拟合"
        if FIT_RANGE and len(FIT_RANGE) == 2:
            meta["fit_data_range"] = "%s ~ %s" % (FIT_RANGE[0], FIT_RANGE[1])
        meta["fit_phases"] = {
            phase: ["%s ~ %s" % (a, b) for a, b in ws]
            for phase, (_, ws) in PHASES.items()
        }
        with open(pj_path, "w", encoding="utf-8") as f:
            json.dump(pj, f, ensure_ascii=False, indent=2)
            f.write("\n")     # 保留末尾换行，避免 diff 出现 "\ No newline at end of file"
        if tf_cfg is not None:
            print("  [已写] backtest_params.json trend_follow.%s = %s"
                  % (tf_key, json.dumps(tf_cfg, ensure_ascii=False)))
        else:
            print("  [已写] backtest_params.json 元数据刷新 generated=%s period=%s"
                  % (now, fw))


if __name__ == "__main__":
    main()
