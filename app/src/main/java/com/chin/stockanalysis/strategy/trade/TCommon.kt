package com.chin.stockanalysis.strategy.trade

/**
 * 做T公共参数单一事实源（APK 镜像 PC `smalltools/t/t_common.py`，2026-12-27）。
 *
 * 所有制度参数、斜率/撤改参数、预检/方向闸门与低开正T阈值集中在此，
 * 供 TPreflight / TDirectionGate / TTradeDiscipline / AutoTradeExecutor 共用，
 * 避免与 PC 回测/生产口径漂移。修改时须同步 t_common.py。
 */
object TCommon {
    // ── 四模式与早盘承接实证参数（镜像 PC t/t_mode_config.py；手册 §315/§317）──
    const val EARLY_A_RALLY_MIN_PCT = 0.4
    const val EARLY_A_VOL_MIN = 1.5
    const val EARLY_B_BOLL_K = 0.2
    const val EARLY_B_VOL_MIN = 1.0
    const val EARLY_TAKE_PROFIT_PCT = 0.8
    const val EARLY_STOP_PCT = -0.5
    const val IDX_WEAK_PCT = -0.5
    const val OVERNIGHT_REVERSE_SCORE = -3
    const val OVERNIGHT_FORWARD_SCORE = 4

    // ── 1m 量价方向分流与低吸量能确认（镜像 PC t/t_mode_config.py；手册 §322/§323）──
    const val RALLY_SLOPE_MIN_PCT = 0.25
    const val RALLY_VWAP_MIN_PCT = 0.15
    const val FALL_SLOPE_MAX_PCT = -0.30
    const val DIP_VWAP_MAX_PCT = -0.05
    const val FWD_UP_DOWN_VR_MIN = 0.8
    const val FWD_R3_P10_MIN = 1.1
    const val FWD_VR_MIN = 0.90
    const val FWD_VWAP_DEV_MAX_PCT = 0.20

    // ── 制度与时段 ──
    const val REVERSE_T_CUTOFF_MIN = 14 * 60 + 45    // REVERSE_T_CUTOFF_HM = 1445
    const val REVERSE_T_NO_NEW_AFTER_MIN = 14 * 60 + 30
    const val REVERSE_T_TIMEOUT_MIN = 90
    const val REVERSE_T_MAX_ROUNDS = 2
    const val REVERSE_T_MAX_CHASE_PCT = 0.0
    const val FEE_RATE = 0.0001   // 万1（2026-12-28 用户实际券商口径）
    const val FEE_MIN = 6.0
    const val DECISION_COST_PCT = 0.3

    // ── 挂单斜率与撤改 ──
    const val SLOPE_ENABLED = true
    const val SLOPE_WINDOW_MIN = 2.0
    const val SLOPE_MIN_SAMPLES = 3
    const val SLOPE_MIN_SPAN_SEC = 60
    const val SLOPE_MIN_PCT = 0.30
    const val SLOPE_MIN_CONSISTENCY = 0.70
    const val SLOPE_BUY_UP_CANCEL = true
    const val SLOPE_SELL_DOWN_REPLACE = true
    const val SELL_REPLACE_MODE = "ticks"
    const val SELL_REPLACE_TICKS = 1
    const val SELL_REPLACE_MAX_PCT = 0.0015
    const val CLOSE_SELL_REPLACE_PCT = 0.01
    const val BUY_TIMEOUT_MIN = 30
    const val SELL_TIMEOUT_MIN = 20
    const val MAX_CANCEL_RETRY_SEC = 25
    const val EXPORT_STALE_SEC = 300
    const val BREAKDOWN_DAY_PCT = -4.0
    const val BREAKDOWN_BELOW_MA10_PCT = -2.0
    const val BREAKDOWN_BELOW_MA20_PCT = -1.0
    const val STALE_SURGE_PCT = 6.0
    const val MONITOR_INTERVAL_SEC = 5

    // ── 反T纪律 ──
    const val ALLOW_CHASE_REBUY = false
    const val REVERSE_T_PULLBACK_PCT = 1.5
    const val REVERSE_T_CHASE_PCT = 2.5
    const val T_MIN_SPREAD_PCT = 1.5
    const val T_DAILY_LOSS_STOP = true

    // ── 预检 ──
    const val GAP_HIGH_PCT = 0.3
    const val GAP_LOW_PCT = -0.3
    const val T1_MOVE_PCT = 0.3
    const val STEP_MIN = 0.01
    const val STEP_MAX = 0.02
    const val STOP_UP_PCT = 0.5
    const val STRONG_NEXT_BENCH_PCT = 0.3
    val STRONG_NEXT_REGIMES = listOf("K涨S跌", "KS齐涨")

    // ── 方向闸门 ──
    const val WR_OVERSOLD = 80.0
    const val WR_OVERBOUGHT = 20.0
    const val IDX_20D_STOP_PCT = -8.0
    const val IDX_20D_TREND_PCT = 1.0
    const val DIRECTION_SESSION_FROM_MIN = 10 * 60

    // ── 低开正T ──
    const val FWD_ENTRY_FROM_MIN = 9 * 60 + 31
    const val FWD_ENTRY_TO_MIN = 9 * 60 + 40
    const val FWD_BUY_OFFSET_TICKS = 3
    const val FWD_VR_SHRINK = 0.8
    const val FWD_VR_EXPAND = 1.3
    const val FWD_VR_WINDOW = 5
    const val FWD_BUY_WAIT_MIN = 10.0
    const val FWD_STOP_DOWN_PCT = 0.006
    const val FWD_TAKE_UP_PCT = 0.010
}
