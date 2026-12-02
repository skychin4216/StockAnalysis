# -*- coding: utf-8 -*-
"""四相五层：节点归相表（2026-11-01）。

只干一件事：**告诉日志「这个节点属于哪一相」**。
不维护 pipeline 清单（XML 就是清单），不存参数（XML 就是参数），不做缓存。

    四相（决策阶段）+ 1 执行层 = 5 层

      A 先验   大盘 regime / 仓位上限 / 板块排名 / 龙头启动（不筛票）
      B 粗筛   全池便宜特征 + 高召回
      C 打分   C1 便宜因子 -> 截断 -> C2 贵因子
      D 否决   下跌趋势 / 贴新高 / 恶性孤龙 / 高位放量滞涨
      E 执行   订单 / 持仓合并 / 换股 / 发布（唯一执行期删票点）

为什么 5 层不是 4 层：E 层不选股，但三态把 swap_weak 挂在出单后还删票，
不单独成层就分不清是选股规则还是执行规则砍的。

日志落盘：data/_logs/dag/<YYYYMMDD>/<相>.jsonl（一天一相一个文件）。
"""

import os

# ── 5 层（顺序即执行顺序）────────────────────────────────────────────
LAYERS = [
    ("A", "先验", "大盘 regime / 仓位上限 / 板块排名 / 龙头启动（只出参数，不筛票）"),
    ("B", "粗筛", "全池便宜特征 + 高召回粗筛"),
    ("C", "打分", "C1 便宜因子 -> 截断 top-M -> C2 贵因子"),
    ("D", "否决", "下跌趋势 / 贴新高 / 恶性孤龙 / 高位放量滞涨"),
    ("E", "执行", "订单生成 / 持仓合并 / 换股 / 发布"),
]
LAYER_IDS = [x[0] for x in LAYERS]
LAYER_NAME = {x[0]: x[1] for x in LAYERS}
LAYER_DESC = {x[0]: x[2] for x in LAYERS}

# 四相（决策阶段）—— E 不在其中，它不选股
PHASE_IDS = ["A", "B", "C", "D"]

# ── module -> 相 ────────────────────────────────────────────────────
PHASE_OF_MODULE = {
    # A 先验
    "phase_prior": "A",
    "bg_manager": "A",
    "market_context": "A",
    "a_market_analysis": "A",
    "market_direction": "A",
    "market_ma_unified": "A",
    "direction_label": "A",
    "limit_stats": "A",
    "adaptive_params": "A",
    "index_deviation": "A",
    "cross_day_aggregation": "A",
    "macro_event_bias": "A",
    "multi_period_hot": "A",
    "rotation_penalty": "A",
    "seasonality_boost": "A",
    "sector_boost": "A",
    "sector_relative_pe": "A",
    "sector_stock_pool": "A",
    "sector_strength": "A",
    "style_rotation": "A",
    "etf_flow_leader": "A",
    "mf_focus_consolidate": "A",
    "news_context": "A",
    "inst_pool_build": "A",
    "control_identify": "A",

    # B 粗筛
    "phase_screen": "B",
    "candidate_pool": "B",
    "stock_pool": "B",
    "pool_filter": "B",
    "data_import": "B",
    "financial_health": "B",
    "super_holder_gate": "B",
    "etf_gate": "B",

    # C 打分
    "phase_score": "C",
    "volume_price_factor": "C",
    "zipline_factor": "C",
    "reversal_pick": "C",
    "reversal_confirm": "C",
    "bounce_reversal": "C",
    "signal_merge": "C",
    "strict_selection": "C",
    "heat_score": "C",
    "intraday_analysis": "C",
    "ai_predict": "C",
    "ancestral_rules": "C",
    "base_position_guard": "C",
    "candle_pattern": "C",
    "cyclical_tag": "C",
    "d5_gate": "C",
    "defensive_dividend": "C",
    "inst_tips": "C",
    "inst_buy_recent": "C",
    "inst_holding_judge": "C",
    "kline_idiom": "C",
    "leader_track": "C",
    "main_force_score": "C",
    "main_force_stage": "C",
    "main_force_continuity": "C",
    "news_strength": "C",
    "smart_money_filter": "C",
    "agent_score": "C",
    "ssa_trend": "C",
    "tv_dialectic": "C",
    "oversold_relax": "C",
    "stop_loss_vote": "C",
    "sector_leader_analysis": "C",
    "etf_holdings_rank": "C",
    "etf_industry_scan": "C",
    "etf_pure_screen": "C",
    "fund_flow_sector": "C",
    "fund_flow_screen": "C",
    "fund_flow_level": "C",
    "sector_ambush_signal": "C",
    "sector_ambush_hot": "C",
    "sector_ambush_cyclical": "C",
    "cyc_ambush": "C",
    "national_flow": "C",
    "national_etf_share": "C",
    "etf_dip_signal": "C",
    "etf_exit_policy": "C",
    "dip_market_gate": "C",
    "dip_stock_signal": "C",
    "dip_exit_policy": "C",
    "t_trade_import": "C",
    "holding_guard": "C",

    # D 否决
    "phase_veto": "D",
    "channel_weave_filter": "D",
    "news_guard": "D",

    # E 执行
    "generate_orders": "E",
    "position_merge": "E",
    "swap_weak": "E",
    "crosstab_publish": "E",
    "t1_auto_sell": "E",
}

# ── node id 前缀 -> 相（四相链的显式约定，优先于 module 映射）──────────
_NODE_PREFIX = (
    ("n_prior", "A"), ("n_bg", "A"), ("n_mctx", "A"), ("n_ctx", "A"),
    ("n_market", "A"), ("n_adaptive", "A"), ("n_direction", "A"),
    ("n_screen", "B"), ("n_pool", "B"), ("n_pick_pool", "B"),
    ("n_score", "C"), ("n_veto", "D"),
    ("n_orders", "E"), ("n_merge", "E"), ("n_swap", "E"), ("n_publish", "E"),
)


def phase_of(module=None, node_id=None):
    """推断节点所属相：node_id 前缀 > module 映射 > 默认 C。"""
    if node_id:
        nid = str(node_id)
        for pfx, ph in _NODE_PREFIX:
            if nid.startswith(pfx):
                return ph
    if module:
        m = str(module)
        if m in PHASE_OF_MODULE:
            return PHASE_OF_MODULE[m]
    return "C"


# ── 日志路径：data/_logs/dag/<YYYYMMDD>/<相>.jsonl ──────────────────
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = _HERE
for _ in range(12):
    if os.path.isdir(os.path.join(_ROOT, "app")) and os.path.isdir(os.path.join(_ROOT, "smalltools")):
        break
    _up = os.path.dirname(_ROOT)
    if _up == _ROOT:
        break
    _ROOT = _up
DATA_DIR = os.path.join(_ROOT, "data")


def log_dir(date_str):
    """data/_logs/dag/<date>/"""
    return os.path.join(DATA_DIR, "_logs", "dag", str(date_str))


def log_file(phase, date_str):
    """data/_logs/dag/<date>/<相>.jsonl（一天一相一个文件，行内含 pipeline 字段）。"""
    return os.path.join(log_dir(date_str), "%s.jsonl" % str(phase).upper())


if __name__ == "__main__":
    print("四相五层（仅节点归相，无 pipeline 清单）")
    for ph, nm, desc in LAYERS:
        cnt = sum(1 for v in PHASE_OF_MODULE.values() if v == ph)
        print("%s %-4s %-42s %d 个 module" % (ph, nm, desc, cnt))
