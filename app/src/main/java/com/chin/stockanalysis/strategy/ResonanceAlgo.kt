package com.chin.stockanalysis.strategy

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine

/**
 * ## 做T 强共振闸算法（APK 镜像，对应 PC smalltools/_t_resonance.py，2026-11-15）
 *
 * 7 信号（趋势 MACD/OBV/BOLL + 买卖点 WR/RSI/SKDJ/BIAS）**不能混在一个共振计数**里，
 * 必须区分 买共振 / 卖共振（与 Python 端同口径）：
 *   · 买共振数 = 近 WIN 日内有多少个不同信号出了【同向买点】（且最后动作是买、非卖）；
 *   · 卖共振数 = 近 WIN 日内有多少个不同信号出了【同向卖点】（且最后动作是卖、非买）。
 * 强共振买🔥（2026-12-26 时间差口径，覆盖「整天反向=0」）：
 *   出现买共振的时刻 T，**T±TIME_DELTA_MIN 分钟内**买信号>=MIN_STRONG 且卖信号=0；
 *   过了 Δ 之后，同一交易日可以同时存在卖点（不同时刻、另一段日内节奏），不 retroactively 否决 T 的买共振。
 * 强共振卖🔥（对称）：T±Δ 内卖>=MIN_STRONG 且买=0。
 * 日线无分钟时间戳时保守退回「当天买>=MIN_STRONG 且当天卖=0」；次日失效同 PC。
 *
 * 做T 方向须与共振方向一致，否则不触发（降频 + 提正确率）。阈值 MIN_STRONG 默认 3，想更严改 4。
 */
object ResonanceAlgo {

    const val WIN = 3            // 共振统计窗口（对应 Python RESONANCE_WIN）
    const val MIN_STRONG = 3     // 强共振阈值（对应 Python RESONANCE_MIN；想更严改 4）
    const val TIME_DELTA_MIN = 10 // 共振时刻 ±Δ 分钟内无反向信号（PC resonance_gate.TIME_DELTA_MIN，5min K×2）

    /** 分钟级时间差口径（与 PC signal_ok_timed 同口径）：同向不同信号>=minStrong 且 Δ 内反向=0。 */
    fun signalOkTimed(
        sameEvents: List<Pair<Int, String>>,
        oppEvents: List<Pair<Int, String>>,
        tMin: Int,
        delta: Int = TIME_DELTA_MIN,
        minStrong: Int = MIN_STRONG
    ): Boolean {
        val same = sameEvents.filter { kotlin.math.abs(it.first - tMin) <= delta }.map { it.second }.toSet()
        val opp = oppEvents.filter { kotlin.math.abs(it.first - tMin) <= delta }.map { it.second }.toSet()
        return same.size >= minStrong && opp.isEmpty()
    }

    data class ResonanceResult(
        val buyCount: Int = 0,
        val sellCount: Int = 0,
        val buySet: Set<String> = emptySet(),
        val sellSet: Set<String> = emptySet(),
        val strongBuy: Boolean = false,
        val strongSell: Boolean = false
    ) {
        val ok: Boolean get() = strongBuy || strongSell
    }

    /** DailySnapshotEntity → TechSignalEngine.TechBar（旧→新升序，调用方需已排序）。 */
    fun toBars(snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>): List<TechSignalEngine.TechBar> {
        return snaps.map {
            TechSignalEngine.TechBar(it.date, it.open, it.high, it.low, it.close, it.volume.toDouble())
        }
    }

    /**
     * 计算买/卖共振。bars 为旧→新升序（TechSignalEngine 要求 ≥35 根，不足返回中性结果）。
     * 2026-12-26 信号日细化口径（与 PC resonance_gate.signal_day_ok/next_day_invalid 同口径）：
     *   ① 信号日当天：买>=minStrong 且 当天卖点=0（同日卖点→买点失效）；
     *   ② 次日出现卖点且收盘下跌（次日收盘<信号日收盘）→ 前一日买点失效；卖侧对称。
     * 在近 win 日窗口内取最近一次有效的买/卖信号日，返回该日原始信号集合与计数。
     */
    fun resonance(bars: List<TechSignalEngine.TechBar>, win: Int = WIN, minStrong: Int = MIN_STRONG): ResonanceResult {
        val outcome = TechSignalEngine.evaluate(bars, TechSignalEngine.Sig.values().toSet()) ?: return ResonanceResult()
        val n = bars.size
        val hi = n - 1
        val dayBuy = HashMap<Int, MutableSet<TechSignalEngine.Sig>>()
        val daySell = HashMap<Int, MutableSet<TechSignalEngine.Sig>>()
        outcome.plots.forEach { (sig, plot) ->
            plot.buys.forEach { idx -> if (idx in 0..hi) dayBuy.getOrPut(idx) { HashSet() }.add(sig) }
            plot.sells.forEach { idx -> if (idx in 0..hi) daySell.getOrPut(idx) { HashSet() }.add(sig) }
        }
        fun setOf(m: HashMap<Int, MutableSet<TechSignalEngine.Sig>>, i: Int): Set<TechSignalEngine.Sig> =
            m[i] ?: emptySet()
        fun closeOf(i: Int): Double = bars[i].close.toDouble()
        // 买：当天买>=min 且 当天卖=0；次日出现卖点且收盘下跌→失效
        fun buyDayOk(d: Int): Boolean {
            if (setOf(daySell, d).isNotEmpty() || setOf(dayBuy, d).size < minStrong) return false
            if (d + 1 <= hi) {
                val s1 = setOf(daySell, d + 1).size
                val c0 = closeOf(d); val c1 = closeOf(d + 1)
                if (s1 > 0 && c0 > 0.0 && c1 > 0.0 && c1 < c0) return false
            }
            return true
        }
        // 卖侧对称：当天卖>=min 且 当天买=0；次日出现买点且收盘上涨→失效
        fun sellDayOk(d: Int): Boolean {
            if (setOf(dayBuy, d).isNotEmpty() || setOf(daySell, d).size < minStrong) return false
            if (d + 1 <= hi) {
                val b1 = setOf(dayBuy, d + 1).size
                val c0 = closeOf(d); val c1 = closeOf(d + 1)
                if (b1 > 0 && c0 > 0.0 && c1 > 0.0 && c1 > c0) return false
            }
            return true
        }
        val lowest = maxOf(0, hi - win)
        val buyDay = (hi downTo lowest).firstOrNull { buyDayOk(it) }
        val sellDay = (hi downTo lowest).firstOrNull { sellDayOk(it) }
        val buySet = if (buyDay != null) setOf(dayBuy, buyDay) else emptySet()
        val sellSet = if (sellDay != null) setOf(daySell, sellDay) else emptySet()
        return ResonanceResult(
            buyCount = buySet.size,
            sellCount = sellSet.size,
            buySet = buySet.map { it.key }.toSet(),
            sellSet = sellSet.map { it.key }.toSet(),
            strongBuy = buyDay != null,
            strongSell = sellDay != null
        )
    }
}
