# -*- coding: utf-8 -*-
"""做T算法公共制度参数（单一事实源，2026-12-27）。

为什么要有本文件：
  此前 14:45 反T截止、90 分钟超时、最大 2 轮、不追高、手续费、时段分桶等
  分散在 t_time_opt_588170.py / t_588170_param_lab.py / t_588170_bucket_granularity.py /
  qmt_order_monitor.py / t_direction_gate.py / AutoTradeExecutor.kt 等处，
  改一次口径要手改 6+ 个文件，容易漏改导致 PC 回测与生产不一致。

参数分类（回答「这些是需要用户输入的么」）：
  · 制度参数（本文件）：截止 14:45、超时 90 分、最多 2 轮、不追高、费用模型
    —— 全局统一，由统计回测定稿，**不是**用户每天输入项；
  · 个股/策略参数（data/t_stock_profiles.json、data/t_plans/）：step、lot、稳健/激进档
    —— 可按票调；
  · 时段分桶粒度与最佳做T窗口（本文件 + 统计落盘）：**由统计自动选**，
    允许在 data/t_timing_config.json 里覆盖（UI 显示/编辑入口可读同一份文件）。

  · 统计分桶粒度(3/5/10/15/30 分钟) 与 挂单斜率决策窗口(2 分钟) 是两个不同概念：
    前者用于盘后统计「哪个时段启动最好」，后者用于盘中判断「未成交挂单的价格斜率」。
    588170 243 日 1m 实证：2min 窗口 +0.30% 捕获尖峰回落 85.7%（中位延迟 2 分），
    5min 仅 42.6%（延迟 5 分）；窗口过长会错过 0.938→0.905 这类急跌尖峰。

双端同步：APK `AutoTradeExecutor.kt` 的 REVERSE_T_CUTOFF_MIN 必须镜像
`REVERSE_T_CUTOFF_HM`（14:45）。
"""
import io
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
ROOT = os.path.dirname(_TOOLS)
DATA_DIR = os.path.join(ROOT, "data")
STATS_ARCHIVE = os.path.join(DATA_DIR, "stats_archive")
TIMING_CONFIG = os.path.join(DATA_DIR, "t_timing_config.json")
TIMING_AUTO = os.path.join(DATA_DIR, "t_timing_auto.json")
BUCKET_STATS = os.path.join(STATS_ARCHIVE, "t_588170_bucket_granularity.json")

# ── 全局制度参数（统计定稿，非用户日常输入）────────────────────────────
REVERSE_T_CUTOFF_HM = 1445       # 反T截止 14:45（2026-12-27 用户口径，14:40→14:45）
REVERSE_T_NO_NEW_AFTER_HM = 1430 # 14:30 后不再新开反T轮次
REVERSE_T_TIMEOUT_MIN = 90       # 单轮持有超时分钟
REVERSE_T_MAX_ROUNDS = 2         # 单票每日最多轮次
REVERSE_T_MAX_CHASE_PCT = 0.0    # 绝不高于卖价追回
FEE_RATE = 0.0001                # ETF 单边佣金费率（万1，2026-12-28 用户实际券商口径）
FEE_MIN = 6.0                    # 单轮最低佣金

# 分桶候选粒度（分钟）：统计分桶（3/5/10/15/30）与斜率决策窗口分开定义
BUCKET_MINUTES_CANDIDATES = (3, 5, 10, 15, 30)

# ── 挂单斜率 / 撤单 / 改价参数（2026-12-27 由 qmt_order_monitor.DEFAULTS 收口）──
# 588170 243日1m 实证（t_588170_slope_window_ab.py）：
#   2min 窗口+0.30% 捕获尖峰回落 85.7%（中位延迟2分）；5min 仅42.6%（延迟5分）→ 用 2min
#   卖单改价 cur-0.001(1tick) 10分成交99.7%、让价20元/轮；cur*0.995 让价164.3元/轮
SLOPE_ENABLED = True
SLOPE_WINDOW_MIN = 2.0            # 斜率窗口（分钟，非统计分桶粒度）
SLOPE_MIN_SAMPLES = 3             # 至少 3 个采样点
SLOPE_MIN_SPAN_SEC = 60           # 实时轮询(5s)最短观察跨度，防几十秒抖动误判
SLOPE_MIN_PCT = 0.30              # 持续方向最小幅度 %
SLOPE_MIN_CONSISTENCY = 0.70      # 方向一致性（同向 diff 占比）
SLOPE_BUY_UP_CANCEL = True        # 买单斜率向上=低吸失效→撤单不追高
SLOPE_SELL_DOWN_REPLACE = True    # 卖单斜率向下=离挂价越来越远→下移改价
SELL_REPLACE_MODE = "ticks"       # ticks / pct
SELL_REPLACE_TICKS = 1            # ticks 模式：1 tick（588170 = 0.001 元）
SELL_REPLACE_PCT = 0.005          # pct 模式：0.5%（仅显式切换到 pct 时用）
SELL_REPLACE_MAX_PCT = 0.0015     # 让价上限 0.15%（防高价股用 ticks 让价过多）
CLOSE_SELL_REPLACE_PCT = 0.01     # 14:50 临近收盘确保离场改价 1%

BUY_TIMEOUT_MIN = 30
SELL_TIMEOUT_MIN = 20
CLOSE_CANCEL_TIME = "14:50"
BREAKDOWN_DAY_PCT = -4.0
BREAKDOWN_BELOW_MA10_PCT = -2.0
BREAKDOWN_BELOW_MA20_PCT = -1.0
STALE_SURGE_PCT = 6.0
MAX_CANCEL_RETRY_SEC = 25
EXPORT_STALE_SEC = 300

AM_SESSIONS = ((930, 1130),)
PM_SESSIONS = ((1300, 1500),)
SESSIONS = AM_SESSIONS + PM_SESSIONS

# ── 挂单监控 / 反T纪律 / 尾部放弃参数（2026-12-27 由 qmt_order_monitor.DEFAULTS 收口）──
MONITOR_INTERVAL_SEC = 5
ALLOW_PLACE = True
ALLOW_CHASE_REBUY = False          # 卖飞不追高（次日高开概率仅 38%）
CANCEL_ON_BREAKDOWN = True
CANCEL_ON_TIMEOUT = True
REVERSE_T_PULLBACK_PCT = 1.5       # 反T买回较卖价回落 1.5%
REVERSE_T_CHASE_PCT = 2.5          # 超过则视为卖飞、不追
REVERSE_T_NEAR_REBUY = True
REVERSE_T_NEAR_REBUY_MAX_TICKS = 10
REVERSE_T_NEAR_REBUY_MIN_PROFIT_YUAN = 50.0
REVERSE_T_CHASE_FEE_BUFFER_PCT = 0.05
REVERSE_T_CHASE_REQUIRE_P_UP = 55.0
REVERSE_T_DEFER_ON_FLY = True
T_MIN_SPREAD_PCT = 1.5             # 预期差价 <1.5% 不触发
T_DAILY_LOSS_STOP = True           # 单日亏损后停手
FULL_ROLL_ABANDON_MODE = "off"     # off / auto / ticks / pct
FULL_ROLL_ABANDON_TICKS = 0.0
FULL_ROLL_ABANDON_PCT = 0.0
FULL_ROLL_ABANDON_BY_CODE = {}
FULL_ROLL_DEFER_CAP_TICKS = 0.0    # 0=自动(≈放弃阈值1/4，至少1tick)
FULL_ROLL_DEFER_CAP_PCT = 0.2
FULL_ROLL_DEFER_MAX_WAIT = 5
VP_QUADRANT_GATE = False

# ── 做T预检阈值（与 APK TPreflight.kt 镜像）───────────────────────────
GAP_HIGH_PCT = 0.3                 # 高开 gap >= +0.3%
GAP_LOW_PCT = -0.3                 # 低开 gap <= -0.3%
T1_MOVE_PCT = 0.3                  # T-1 板块/上证明显方向阈值 %
STEP_MIN = 0.01                    # 低价 ETF 反T step 下限
STEP_MAX = 0.02                    # step 上限
STOP_UP_PCT = 0.5                  # 强次日 +0.5% 认错买回
STRONG_NEXT_BENCH_PCT = 0.3
STRONG_NEXT_REGIMES = ("K涨S跌", "KS齐涨")
DECISION_COST_PCT = 0.3            # A股双边成本（留一倍余量）

# ── 方向闸门 / 低开正T状态机阈值（与 APK TDirectionGate.kt 镜像）──────
WR_OVERSOLD = 80.0                 # WR>80 超卖偏多（0~100口径）
WR_OVERBOUGHT = 20.0               # WR<20 超买偏空
IDX_20D_STOP_PCT = -8.0            # 大盘20日跌幅<-8% 全账户停做T
IDX_20D_TREND_PCT = 1.0
DIRECTION_SESSION_FROM_HM = 1000   # 方向闸门：9:30-10:00 只观察
FWD_ENTRY_FROM = "09:31"
FWD_ENTRY_TO = "09:40"             # 2026-12-28 §272：低吸限价挂单窗口延至09:40（网格最优）
FWD_BUY_OFFSET_TICKS = 3           # 低吸限价 = min(触发价, 09:31收盘) - 3 tick，不追价
FWD_VR_SHRINK = 0.8                # 1m量比<0.8 缩量止跌 → 少下浮1tick（买更近）
FWD_VR_EXPAND = 1.3                # 1m量比>1.3 放量波动 → 多下浮1tick（不接飞刀）
FWD_VR_WINDOW = 5                  # 量比分母：前5根1m均量
T_VOL_BUCKET_MIN = 5               # 做T时段画像主分桶粒度（5/10可选）
T_TIMING_HOT_AMP = 1.3             # 5min量能放大阈值（后5min振幅0.69%）
T_TIMING_COLD_AMP = 0.7            # 5min地量阈值（后5min振幅0.35%，观望）
FWD_BUY_WAIT_MIN = 10.0            # 09:40 前未成交撤单（不追价）
FWD_STOP_DOWN_PCT = 0.006          # 正T止损 -0.6%
FWD_TAKE_UP_PCT = 0.010            # 正T止盈 +0.010 元
# 2026-12-30 §301：588170 QMT 1m 246日统计，11:10~11:30 买入下午最高>买价 85.9%
# (+0.5% 67.1%，先不破-0.5%再+0.5% 49.8%) 为上午最优窗 → 午后止盈目标下调至 +0.004 / 止损 -0.5%
FWD_MID_ENTRY_FROM = "11:10"
FWD_MID_ENTRY_TO = "11:30"
FWD_MID_BUY_OFFSET_TICKS = 2
FWD_MID_STOP_DOWN_PCT = 0.005
FWD_MID_TAKE_UP_PCT = 0.004


def sell_replace_price(cur, tick=0.001, mode=None, ticks=None, pct=None, max_pct=None):
    """未成交卖单斜率向下时的改价（单一事实源，供生产与回测/UI 共用）。

    tick 必须按标的最小变动价位传入（ETF 0.001 / 股票 0.01），价格严格对齐 tick 栅格，
    否则 10 元以上股票减 0.001 会被四舍五入回原价，造成「改价无效」。
    """
    cur = float(cur or 0)
    if cur <= 0:
        return 0.0
    tk = float(tick or 0.001)
    nd = max(0, min(4, len(("%.4f" % tk).rstrip("0").split(".")[-1])))
    m = str(mode or SELL_REPLACE_MODE).lower()
    if m == "pct":
        px = round(cur * (1.0 - float(pct if pct is not None else SELL_REPLACE_PCT)), nd)
    else:
        n_ticks = int(ticks if ticks is not None else SELL_REPLACE_TICKS)
        px = round(cur - n_ticks * tk, nd)
    # 上限保护：让价不超过 SELL_REPLACE_MAX_PCT，且同样对齐 tick 栅格
    cap = round(cur * (1.0 - float(max_pct if max_pct is not None else SELL_REPLACE_MAX_PCT)), nd)
    cap = round(int(round(cap / tk)) * tk, nd)
    return max(px, cap, round(tk, nd))


def wall_min(hm):
    """1430 -> 870（当日分钟数，跨午休按钟表时间）。"""
    hm = int(hm)
    return (hm // 100) * 60 + (hm % 100)


def hm_to_int(s):
    return int(str(s).replace(":", ""))


def reverse_t_cutoff_time():
    """'14:45'（qmt_order_monitor / 配置默认统一取此处）。"""
    return "%02d:%02d" % divmod(REVERSE_T_CUTOFF_HM, 100)


def make_buckets(minutes):
    """按分钟粒度切分交易时段（上午/下午分别切，绝不跨午休生成假桶）。

    minutes 支持 3/5/10/15/30；下午 15:00 为半开上界（1501）。
    """
    minutes = int(minutes)
    out = []
    for label, (lo, hi) in (("am", AM_SESSIONS[0]), ("pm", PM_SESSIONS[0])):
        t = lo
        while t < hi:
            e = min(t + minutes, hi)
            out.append(("%02d:%02d-%02d:%02d" % (t // 100, t % 100,
                                                 min(e, 1500) // 100, min(e, 1500) % 100),
                        t, e, label))
            t = e
    return out


def _load_json(path):
    try:
        with io.open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def load_auto_timing():
    """读统计自动结论（t_588170_bucket_granularity.json / t_timing_auto.json）。"""
    auto = _load_json(TIMING_AUTO)
    src = _load_json(BUCKET_STATS)
    if not auto and src:
        # 从 5min 启动网格自动推出净利最高的启动窗口（>=2 样本正收益）
        grid = src.get("start_grid_5min_cutoff1445") or []
        pos = sorted([r for r in grid if float(r.get("profit") or 0) > 0],
                     key=lambda r: -float(r.get("profit") or 0))
        if pos:
            best = pos[0]
            auto = {"bucket_min": 5, "best_start_hm": best.get("start"),
                    "best_profit": best.get("profit"), "best_pf": best.get("profit_factor"),
                    "source": "t_588170_bucket_granularity.json/start_grid"}
    return auto if isinstance(auto, dict) else {}


def common_param_groups(user_cfg=None):
    """全部做T公共参数（按来源分组），UI / 生产 / 回测共用同一清单。

    返回 [(分组名, [(key, 中文名, 当前值, 说明), ...]), ...]；
    `common_params()` 返回拍平后的 4 元组列表，兼容既有调用方。
    """
    cfg = dict(user_cfg or {})
    if not cfg:
        cfg = _load_json(TIMING_CONFIG)
    tm = effective_timing(user_cfg=cfg)
    def _v(key, default):
        return cfg.get(key, default)
    def _on(key, default):
        return "开" if _v(key, default) else "关"
    return [
        ("制度与时段", [
            ("reverse_t_cutoff_hm", "反T截止", tm["cutoff_time"],
             "14:40→14:45 统计 A/B 定稿；截止后未成交撤单"),
            ("reverse_t_no_new_after_hm", "停止新开反T", "%02d:%02d" % divmod(
                int(_v("no_new_after_hm", REVERSE_T_NO_NEW_AFTER_HM)), 100), "尾盘不再开新轮"),
            ("reverse_t_timeout_min", "单轮超时", "%d 分" % tm["timeout_min"], "超过强制买回/撤单"),
            ("reverse_t_max_rounds", "单票日轮次上限", "%d 轮" % tm["max_rounds"], "防过度交易"),
            ("reverse_t_max_chase_pct", "买回最大追高", "%.2f%%" % tm["max_chase_pct"], "0=绝不高于卖价追回"),
            ("bucket_min", "统计分桶粒度", "%d 分" % tm["bucket_min"],
             "仅用于盘后统计；与盘中斜率窗口分开（统计自动：%s）" % (tm["best_start_hm"] or "—")),
            ("fee_rate", "单边费率", "%.2f%%" % (100 * FEE_RATE), "ETF 免印花税"),
            ("fee_min", "单轮最低佣金", "%.1f 元" % FEE_MIN, "费用模型下限"),
            ("decision_cost_pct", "决策双边成本", "%.2f%%" % DECISION_COST_PCT, "gap_t_study 留一倍余量"),
        ]),
        ("挂单斜率与撤改", [
            ("slope_enabled", "斜率判据", _on("slope_enabled", SLOPE_ENABLED), "未成交挂单价格方向判断"),
            ("slope_window_min", "斜率决策窗口", "%.1f 分" % float(
                _v("slope_window_min", SLOPE_WINDOW_MIN)), "2min 尖峰捕获 85.7%；5min 仅 42.6%"),
            ("slope_min_samples", "斜率最少采样", "%d 点" % int(
                _v("slope_min_samples", SLOPE_MIN_SAMPLES)), "实时轮询价序列"),
            ("slope_min_span_sec", "斜率最短观察", "%d 秒" % int(
                _v("slope_min_span_sec", SLOPE_MIN_SPAN_SEC)), "5s 轮询防短抖动误判"),
            ("slope_min_pct", "斜率最小幅度", "%.2f%%" % float(
                _v("slope_min_pct", SLOPE_MIN_PCT)), "持续方向判据"),
            ("slope_min_consistency", "斜率方向一致性", "%.0f%%" % (100 * float(
                _v("slope_min_consistency", SLOPE_MIN_CONSISTENCY))), "同向 diff 占比"),
            ("slope_buy_up_cancel", "买单上行撤单", _on("slope_buy_up_cancel", SLOPE_BUY_UP_CANCEL),
             "价格远离低吸挂价→撤单不追高"),
            ("slope_sell_down_replace", "卖单下行改价", _on("slope_sell_down_replace", SLOPE_SELL_DOWN_REPLACE),
             "价格远离卖价→下移 1 tick 保离场"),
            ("sell_replace_mode", "卖单改价模式", str(_v("sell_replace_mode", SELL_REPLACE_MODE)),
             "ticks=按最小变动价位；pct=按百分比"),
            ("sell_replace_ticks", "卖单改价 tick 数", "%d tick" % int(
                _v("sell_replace_ticks", SELL_REPLACE_TICKS)), "588170 = 0.001元/轮，比 0.5% 少让 7.2 tick"),
            ("sell_replace_max_pct", "卖单让价上限", "%.2f%%" % (100 * float(
                _v("sell_replace_max_pct", SELL_REPLACE_MAX_PCT))), "防高价股让价过大"),
            ("close_sell_replace_pct", "尾盘确保离场改价", "%.1f%%" % (100 * float(
                _v("close_sell_replace_pct", CLOSE_SELL_REPLACE_PCT))), "14:50 后未成交卖单"),
            ("buy_timeout_min", "买单超时", "%d 分" % int(_v("buy_timeout_min", BUY_TIMEOUT_MIN)), "未成交撤单"),
            ("sell_timeout_min", "卖单超时", "%d 分" % int(_v("sell_timeout_min", SELL_TIMEOUT_MIN)),
             "挂价高于现价3%才改价"),
            ("close_cancel_time", "收盘清场", str(_v("close_cancel_time", CLOSE_CANCEL_TIME)), "未成交单清理"),
            ("max_cancel_retry_sec", "撤单重试冷却", "%d 秒" % int(
                _v("max_cancel_retry_sec", MAX_CANCEL_RETRY_SEC)), "抑制重复撤单日志"),
            ("export_stale_sec", "委托导出保鲜", "%d 秒" % int(
                _v("export_stale_sec", EXPORT_STALE_SEC)), "超过视为陈旧"),
            ("breakdown_day_pct", "暴跌破位日跌幅", "%.1f%%" % float(
                _v("breakdown_day_pct", BREAKDOWN_DAY_PCT)), "日内跌破则撤低吸单"),
            ("breakdown_below_ma10_pct", "破位 MA10 缓冲", "%.1f%%" % float(
                _v("breakdown_below_ma10_pct", BREAKDOWN_BELOW_MA10_PCT)), "现价低于 MA10 幅度"),
            ("breakdown_below_ma20_pct", "破位 MA20 缓冲", "%.1f%%" % float(
                _v("breakdown_below_ma20_pct", BREAKDOWN_BELOW_MA20_PCT)), "现价低于 MA20 幅度"),
            ("stale_surge_pct", "急拉失效幅度", "%.1f%%" % float(
                _v("stale_surge_pct", STALE_SURGE_PCT)), "挂单长时间未成交且急拉"),
            ("monitor_interval_sec", "监控轮询间隔", "%d 秒" % int(
                _v("monitor_interval_sec", MONITOR_INTERVAL_SEC)), "qmt_order_monitor"),
            ("allow_place", "允许监控补单", _on("allow_place", ALLOW_PLACE), "监控器可代下单"),
            ("cancel_on_breakdown", "破位撤单", _on("cancel_on_breakdown", CANCEL_ON_BREAKDOWN), ""),
            ("cancel_on_timeout", "超时撤单", _on("cancel_on_timeout", CANCEL_ON_TIMEOUT), ""),
        ]),
        ("反T纪律与尾部放弃", [
            ("allow_chase_rebuy", "允许卖飞追买", _on("allow_chase_rebuy", ALLOW_CHASE_REBUY),
             "次日开盘>当日尾盘仅38%"),
            ("reverse_t_pullback_pct", "反T回落阈值", "%.1f%%" % float(
                _v("reverse_t_pullback_pct", REVERSE_T_PULLBACK_PCT)), "较卖价回落才接回"),
            ("reverse_t_chase_pct", "反T卖飞阈值", "%.1f%%" % float(
                _v("reverse_t_chase_pct", REVERSE_T_CHASE_PCT)), "超过视为卖飞不追"),
            ("reverse_t_near_rebuy", "近价买回", _on("reverse_t_near_rebuy", REVERSE_T_NEAR_REBUY),
             "卖价 -1~10 tick 接回"),
            ("reverse_t_near_rebuy_max_ticks", "近价买回最大tick", "%d tick" % int(
                _v("reverse_t_near_rebuy_max_ticks", REVERSE_T_NEAR_REBUY_MAX_TICKS)), ""),
            ("reverse_t_near_rebuy_min_profit_yuan", "近价买回最低收益", "%.0f 元" % float(
                _v("reverse_t_near_rebuy_min_profit_yuan", REVERSE_T_NEAR_REBUY_MIN_PROFIT_YUAN)), ""),
            ("reverse_t_chase_fee_buffer_pct", "追高费用缓冲", "%.2f%%" % float(
                _v("reverse_t_chase_fee_buffer_pct", REVERSE_T_CHASE_FEE_BUFFER_PCT)), ""),
            ("reverse_t_chase_require_p_up", "追高所需上涨概率", "%.0f%%" % float(
                _v("reverse_t_chase_require_p_up", REVERSE_T_CHASE_REQUIRE_P_UP)), ""),
            ("reverse_t_defer_on_fly", "飞涨延后买回", _on("reverse_t_defer_on_fly", REVERSE_T_DEFER_ON_FLY), ""),
            ("t_min_spread_pct", "最小差价闸门", "%.1f%%" % float(
                _v("t_min_spread_pct", T_MIN_SPREAD_PCT)), "振幅不足降级观察"),
            ("t_daily_loss_stop", "单日亏损停手", _on("t_daily_loss_stop", T_DAILY_LOSS_STOP), ""),
            ("full_roll_abandon_mode", "满仓放弃买回", str(_v("full_roll_abandon_mode", FULL_ROLL_ABANDON_MODE)),
             "off/auto/ticks/pct；默认off因+0.5%认错更优"),
            ("full_roll_abandon_ticks", "放弃买回 tick", "%s" % _v("full_roll_abandon_ticks", FULL_ROLL_ABANDON_TICKS), ""),
            ("full_roll_abandon_pct", "放弃买回 pct", "%s" % _v("full_roll_abandon_pct", FULL_ROLL_ABANDON_PCT), ""),
            ("full_roll_defer_cap_ticks", "延后买回上限tick", "%s" % _v("full_roll_defer_cap_ticks", FULL_ROLL_DEFER_CAP_TICKS), "0=自动"),
            ("full_roll_defer_cap_pct", "延后买回上限pct", "%.1f%%" % float(
                _v("full_roll_defer_cap_pct", FULL_ROLL_DEFER_CAP_PCT)), "兼容旧口径"),
            ("full_roll_defer_max_wait", "延后轮次上限", "%d 次" % int(
                _v("full_roll_defer_max_wait", FULL_ROLL_DEFER_MAX_WAIT)), ""),
            ("vp_quadrant_gate", "量价象限闸", _on("vp_quadrant_gate", VP_QUADRANT_GATE), ""),
        ]),
        ("预检与方向闸门", [
            ("gap_high_pct", "高开阈值", "+%.1f%%" % GAP_HIGH_PCT, "T-1 + 开盘缺口选档"),
            ("gap_low_pct", "低开阈值", "%.1f%%" % GAP_LOW_PCT, "低于该值转低开正T"),
            ("t1_move_pct", "T-1明显方向", "±%.1f%%" % T1_MOVE_PCT, "板块/上证"),
            ("step_min", "step 下限", "%.3f" % STEP_MIN, "低价 ETF 反T差价"),
            ("step_max", "step 上限", "%.3f" % STEP_MAX, ""),
            ("stop_up_pct", "强次日认错买回", "+%.1f%%" % STOP_UP_PCT, "卖价上方止损买回"),
            ("strong_next_bench_pct", "强次日板块阈值", "+%.1f%%" % STRONG_NEXT_BENCH_PCT, ""),
            ("wr_oversold", "WR 超卖", "%.0f" % WR_OVERSOLD, "0~100口径偏多"),
            ("wr_overbought", "WR 超买", "%.0f" % WR_OVERBOUGHT, "0~100口径偏空"),
            ("idx_20d_stop_pct", "大盘20日停做闸", "%.1f%%" % IDX_20D_STOP_PCT, "跌破全账户停做T"),
            ("idx_20d_trend_pct", "大盘趋势判定", "±%.1f%%" % IDX_20D_TREND_PCT, ""),
        ]),
        ("低开正T", [
            ("fwd_entry_from", "入场窗口起", FWD_ENTRY_FROM, "首根1m确认，不抢开盘"),
            ("fwd_entry_to", "入场窗口止", FWD_ENTRY_TO, "低吸限价挂单，每日一次"),
            ("fwd_buy_offset_ticks", "低吸限价下浮", "%d tick" % FWD_BUY_OFFSET_TICKS, "按触发价/首根价取低再下浮"),
            ("fwd_vr_shrink", "缩量买近阈值", "%.1f 量比" % FWD_VR_SHRINK, "1m量比<此值少下浮1tick"),
            ("fwd_vr_expand", "放量挂远阈值", "%.1f 量比" % FWD_VR_EXPAND, "1m量比>此值多下浮1tick"),
            ("t_vol_bucket_min", "做T量能分桶", "%d min" % T_VOL_BUCKET_MIN, "5/10min 时段画像"),
            ("t_timing_hot_amp", "放量时段阈值", "%.1fx" % T_TIMING_HOT_AMP, "后5min振幅0.69%"),
            ("t_timing_cold_amp", "地量观望阈值", "%.1fx" % T_TIMING_COLD_AMP, "后5min振幅0.35%"),
            ("fwd_buy_wait_min", "买单未成交撤单", "%.1f 分" % FWD_BUY_WAIT_MIN, "不追价"),
            ("fwd_stop_down_pct", "正T止损", "-%.1f%%" % (100 * FWD_STOP_DOWN_PCT), "跌破离场"),
            ("fwd_take_up_pct", "正T止盈", "+%.3f 元" % FWD_TAKE_UP_PCT, "或 14:45 强制离场"),
        ]),
        ("下单前价格闸（单票档案）", [
            ("min_sell_price", "最低卖出价", "按票设置（操作参数窗→低档卖价）",
             "信号照发；仅写 QMT 订单前拦截卖价低于此值的单，落 data/records/t_order_gate.json"),
            ("max_buy_price", "最高买入价", "按票设置（操作参数窗→最高买价）",
             "信号照发；仅写 QMT 订单前拦截买价高于此值的单；0=不设"),
        ]),
    ]


def common_params(user_cfg=None):
    """全部做T公共参数的统一展示清单（UI 只读展示，改值走用户覆盖 cfg）。

    返回 [(key, 中文名, 当前值, 说明), ...]，供 exe「全局做T参数」与回测/生产共用。
    """
    return [p for _, rows in common_param_groups(user_cfg) for p in rows]


def effective_timing(code=None, user_cfg=None):
    """返回生效的做T时段参数：统计自动值 + 用户可选覆盖（UI 编辑入口同一份）。

    优先级：user_cfg > data/t_timing_config.json > 统计自动结论 > 公共默认。
    """
    cfg = dict(user_cfg or {})
    if not cfg:
        cfg = _load_json(TIMING_CONFIG)
    auto = load_auto_timing()
    cutoff = int(cfg.get("reverse_t_cutoff_hm") or REVERSE_T_CUTOFF_HM)
    bucket_min = int(cfg.get("bucket_min") or auto.get("bucket_min") or 5)
    if bucket_min not in BUCKET_MINUTES_CANDIDATES:
        bucket_min = 5
    out = {
        "cutoff_hm": cutoff,
        "cutoff_time": "%02d:%02d" % divmod(cutoff, 100),
        "no_new_after_hm": int(cfg.get("no_new_after_hm") or REVERSE_T_NO_NEW_AFTER_HM),
        "timeout_min": int(cfg.get("timeout_min") or REVERSE_T_TIMEOUT_MIN),
        "max_rounds": int(cfg.get("max_rounds") or REVERSE_T_MAX_ROUNDS),
        "max_chase_pct": float(cfg.get("max_chase_pct", REVERSE_T_MAX_CHASE_PCT)),
        "bucket_min": bucket_min,
        "slope_window_min": float(cfg.get("slope_window_min", SLOPE_WINDOW_MIN)),
        "slope_min_pct": float(cfg.get("slope_min_pct", SLOPE_MIN_PCT)),
        "slope_min_consistency": float(cfg.get("slope_min_consistency", SLOPE_MIN_CONSISTENCY)),
        "slope_min_span_sec": int(cfg.get("slope_min_span_sec", SLOPE_MIN_SPAN_SEC)),
        "sell_replace_mode": str(cfg.get("sell_replace_mode") or SELL_REPLACE_MODE),
        "sell_replace_ticks": int(cfg.get("sell_replace_ticks", SELL_REPLACE_TICKS)),
        "sell_replace_max_pct": float(cfg.get("sell_replace_max_pct", SELL_REPLACE_MAX_PCT)),
        "best_start_hm": cfg.get("best_start_hm") or auto.get("best_start_hm"),
        "best_profit": auto.get("best_profit"),
        "best_pf": auto.get("best_pf"),
        "auto_source": auto.get("source") or "",
        "user_override": bool(cfg),
    }
    if code:
        out["code"] = str(code)
    return out


def save_user_timing(**kwargs):
    """供 UI 编辑写回唯一覆盖文件 data/t_timing_config.json。"""
    cfg = _load_json(TIMING_CONFIG)
    cfg.update({k: v for k, v in kwargs.items() if v is not None})
    with io.open(TIMING_CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    return effective_timing()


if __name__ == "__main__":
    print(json.dumps(effective_timing(), ensure_ascii=False, indent=1))
