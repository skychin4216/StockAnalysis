package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 做T/解套 成交带质量（"适宜度"）指标（2026-10-21 用户思路）：
 * 统计相邻多日 K 线的 [low,high] 区间是否有重叠、重叠区是否放量、底部是否下移。
 *  - 重叠大 + 放量 + 底部不降 = 有稳定可交易区间 → 适宜留部分做T；
 *  - 底部持续下移 + 重叠薄 = 无交易带 → 不宜做T / 应清仓。
 * 无未来函数：只用 [0..n-1] 历史。
 */
object OverlapMetrics {
    data class Info(
        val label: String,        // ✅可T / ⚠区间薄 / ❌下移·不宜T / ❌下移·宜清仓 / —
        val score: Int,           // 0-100 适宜度
        val declining: Boolean,   // 底部是否下移
        val overlapRatio: Double, // 多日带交叠占比(0~1)
        val volRatio: Double      // 重叠区成交量占比(0~1)
    )

    fun bandQuality(snaps: List<DailySnapshotEntity>): Info {
        val bars = snaps.sortedBy { it.date }
        if (bars.size < 6) return Info("—", 50, false, 0.0, 0.0)
        val win = minOf(12, bars.size)
        val lo = bars.takeLast(win).map { it.low.toDouble() }
        val hi = bars.takeLast(win).map { it.high.toDouble() }
        val vo = bars.takeLast(win).map { it.volume.toDouble() }
        val n = lo.size
        // 3 日窗口带（回溯，避免未来函数）：band_k = [min low(k-2..k), max high(k-2..k)]
        fun band(k: Int): Pair<Double, Double> {
            val a = maxOf(0, k - 2)
            val l = lo.subList(a, k + 1).minOrNull()!!
            val h = hi.subList(a, k + 1).maxOrNull()!!
            return l to h
        }
        var ratios = 0.0; var rc = 0
        var volIn = 0.0; var totVol = 0.0
        for (j in 0 until n - 1) {
            val (Lj, Hj) = band(j); val (Ln, Hn) = band(j + 1)
            val b = maxOf(Lj, Ln); val t = minOf(Hj, Hn)
            if (t <= b) continue
            val rng = ((Hj - Lj) + (Hn - Ln)) / 2.0
            if (rng <= 0) continue
            val frac = (t - b) / rng
            ratios += frac; rc++
            volIn += (vo[j] + vo[j + 1]) * frac
            totVol += vo[j] + vo[j + 1]
        }
        val overlapRatio = if (rc > 0) ratios / rc else 0.0
        val volRatio = if (totVol > 0) volIn / totVol else 0.0
        // 带中枢漂移：窗口首末 (low+high)/2 比较（可持续下跌才判"下移"，避免小幅波动误判）
        val c0 = (lo.first() + hi.first()) / 2.0
        val cN = (lo.last() + hi.last()) / 2.0
        val declinePct = if (c0 > 0) (cN - c0) / c0 * 100 else 0.0
        val declining = declinePct < -3.0
        val score = when {
            declining -> 15
            overlapRatio >= 0.45 && volRatio >= 0.45 -> 90
            overlapRatio >= 0.35 -> 65
            overlapRatio >= 0.25 -> 45
            else -> 30
        }
        val label = when {
            declining -> "❌下移"
            overlapRatio >= 0.45 && volRatio >= 0.45 -> "✅可T"
            overlapRatio >= 0.35 -> "⚠区间薄"
            else -> "⚠区间薄"
        }
        return Info(label, score, declining, overlapRatio, volRatio)
    }
}
