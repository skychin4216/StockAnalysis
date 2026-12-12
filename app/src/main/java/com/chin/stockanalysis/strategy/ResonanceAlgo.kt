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
 * 强共振买🔥 = buyCount≥MIN_STRONG 且 sellCount==0（无反向抵消）；
 * 强共振卖🔥 = sellCount≥MIN_STRONG 且 buyCount==0。
 *
 * 做T 方向须与共振方向一致，否则不触发（降频 + 提正确率）。阈值 MIN_STRONG 默认 3，想更严改 4。
 */
object ResonanceAlgo {

    const val WIN = 3            // 共振统计窗口（对应 Python RESONANCE_WIN）
    const val MIN_STRONG = 3     // 强共振阈值（对应 Python RESONANCE_MIN；想更严改 4）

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
     * 每个信号只认【最近一次动作】：若最近买点比最近卖点更新且在窗口内 → 计入买共振；
     * 反之计入卖共振；两者都在窗口且等新旧 → 都不计（保守，不触发强共振）。
     */
    fun resonance(bars: List<TechSignalEngine.TechBar>, win: Int = WIN, minStrong: Int = MIN_STRONG): ResonanceResult {
        val outcome = TechSignalEngine.evaluate(bars, TechSignalEngine.Sig.values().toSet()) ?: return ResonanceResult()
        val n = bars.size
        val buy = mutableSetOf<String>()
        val sell = mutableSetOf<String>()
        for (sig in TechSignalEngine.Sig.values()) {
            val plot = outcome.plots[sig] ?: continue
            val lastBuy = plot.buys.maxOrNull()
            val lastSell = plot.sells.maxOrNull()
            val buyRecent = lastBuy != null && (n - 1 - lastBuy) <= win
            val sellRecent = lastSell != null && (n - 1 - lastSell) <= win
            when {
                buyRecent && (lastSell == null || lastBuy!! > lastSell) -> buy.add(sig.key)
                sellRecent && (lastBuy == null || lastSell!! > lastBuy) -> sell.add(sig.key)
            }
        }
        val strongBuy = buy.size >= minStrong && sell.isEmpty()
        val strongSell = sell.size >= minStrong && buy.isEmpty()
        return ResonanceResult(buy.size, sell.size, buy, sell, strongBuy, strongSell)
    }
}
