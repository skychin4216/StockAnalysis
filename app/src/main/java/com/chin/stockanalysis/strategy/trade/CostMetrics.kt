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

    /**
     * 近期主力成本（2026-10-24 用户修正：暴跌期散户割肉出清，当前主力=抄底资金/国家队，
     * 其成本应贴近底部而非把已离场的高位套牢盘成交量也加权进去）。
     *
     * 取最近 [win] 根日线（按日期升序）的典型价(H+L+C)/3，按成交量加权；并对窗口内处于
     * 低位区(下40%分位)的交易日加权倾斜（抄底资金在低位承接更多），得到「当前主力(抄底资金)
     * 平均成本」。相比 [mainCost]（120日，含已离场高位盘）在暴跌期会失真偏高。
     *
     * 注：不假设入参顺序，内部按 date 升序处理（DAO 返回 DESC 也能正确取最近 [win] 根）。
     */
    fun recentMainCost(snaps: List<DailySnapshotEntity>, win: Int = 15): Double {
        val n = snaps.size
        if (n < 5) return 0.0
        val sorted = snaps.sortedBy { it.date }
        val sub = if (sorted.size <= win) sorted else sorted.takeLast(win)
        val m = sub.size
        val typical = sub.map { (it.high + it.low + it.close) / 3.0 }
        val vols = sub.map { it.volume.toDouble().coerceAtLeast(0.0) }
        val thr = typical.sorted()[maxOf(0, (m * 0.4).toInt() - 1)]   // 低位区阈值(下40%分位)
        val tiltK = 1.6
        var num = 0.0
        var den = 0.0
        for (i in 0 until m) {
            val w = vols[i] * (if (typical[i] <= thr) tiltK else 1.0)
            num += typical[i] * w
            den += w
        }
        return if (den > 0) num / den else typical.average()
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
