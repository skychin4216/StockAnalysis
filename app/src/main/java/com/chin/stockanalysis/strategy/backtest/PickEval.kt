package com.chin.stockanalysis.strategy.backtest

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 选股成败统一判定（用户 2026-10-12）。
 *
 * 规则：无论 短线 / 中线 / 长线 / ETF 选股，若买入后 5 个交易日内，
 * 任一日最高价未触及「买入价 × (1 + 手续费)」，则判定为「选股失败」。
 * 手续费默认 0.1%（最高价需比买入价高 0.1% 以上才不亏本）。
 *
 * 与 Python 端 smalltools/_pick_eval.py 同一口径（PICK_FEE_RATE = 0.001）。
 */
object PickEval {
    const val PICK_FEE_RATE = 0.001 // 0.1%

    /**
     * @param entry   买入价
     * @param future  买入日之后的行情（T+1 起）。调用方传入从买入日次日开始的快照列表。
     * @return 5 日内最高价是否 >= entry×(1+fee)；数据不足返回 null。
     */
    fun reachedBreakeven(
        entry: Double,
        future: List<DailySnapshotEntity>,
        nDays: Int = 5,
        fee: Double = PICK_FEE_RATE
    ): Boolean? {
        if (entry <= 0 || future.isEmpty()) return null
        val window = future.take(nDays)
        if (window.size < nDays) return null
        // 2026-11-19：high 离群钳制（与 PC _pick_eval.max_high_window 同口径）——
        // 单根 high 偏离当根 close>21% 视为串码脏点（平安银行11-13 high=3634），钳到 close，
        // 否则未来窗口「最高价」虚高导致保本判定/收益统计全错。
        val maxHigh = window.maxOfOrNull { s ->
            val c = s.close
            if (c > 0 && s.high > c * 1.21) c else s.high
        } ?: return null
        return maxHigh >= entry * (1 + fee)
    }

    /** True=选股失败。 */
    fun pickFailure(
        entry: Double,
        future: List<DailySnapshotEntity>,
        nDays: Int = 5,
        fee: Double = PICK_FEE_RATE
    ): Boolean? = reachedBreakeven(entry, future, nDays, fee)?.not()
}
