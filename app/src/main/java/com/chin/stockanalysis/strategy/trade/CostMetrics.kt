package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 成本指标（2026-10-21 用户需求：持仓/做T/解套 三页「成本」列统一展示 实时价/主力成本/套牢成本）。
 *
 * - 主力成本：复刻 PC `smalltools/_chip_dist.compute` 筹码口径——近120日典型价按换手衰减加权，
 *   再取前30%大成交日金额加权（与 FundamentalFetcher.chipMainCost 同一公式）。
 * - 套牢成本：当前水下持仓者的加权平均成本（近120日典型价 ≥ 现价 的成交量加权）。
 *   现价处于高位（少有成交高于现价）时返回 null，UI 显示「—」。这是 PC「套牢盘成本」的本地轻量代理。
 */
object CostMetrics {
    fun mainCost(snaps: List<DailySnapshotEntity>): Double {
        val n = snaps.size
        if (n < 5) return 0.0
        val weights = DoubleArray(n) { k -> Math.pow(0.5, (n - 1 - k) / 60.0) }
        val wsum = weights.sum().coerceAtLeast(1e-9)
        val norm = weights.map { it / wsum }
        val typical = snaps.map { (it.high + it.low + it.close) / 3.0 }
        val vols = snaps.map { it.volume.toDouble().coerceAtLeast(0.0) }
        val idx = vols.indices.sortedByDescending { vols[it] }
        val k = maxOf(1, (n * 0.3).toInt())
        val big = idx.take(k)
        val vsum = big.sumOf { vols[it] }
        return if (vsum > 0) big.sumOf { typical[it] * vols[it] } / vsum
        else typical.zip(norm).sumOf { (t, w) -> t * w }
    }

    /** 返回当前水下持仓者的加权平均成本；若无成交高于现价则返回 null。 */
    fun trappedCost(snaps: List<DailySnapshotEntity>, cur: Double): Double? {
        if (snaps.size < 5 || cur <= 0) return null
        var num = 0.0
        var den = 0.0
        for (s in snaps) {
            val tp = (s.high + s.low + s.close) / 3.0
            if (tp >= cur) {
                val v = s.volume.toDouble().coerceAtLeast(0.0)
                num += tp * v
                den += v
            }
        }
        return if (den > 0) num / den else null
    }
}
