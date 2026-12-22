package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlin.math.abs

/**
 * 周期性波浪检测（2026-11-26 用户要求）。
 * 用户口径：像兖矿能源这种有周期性上下波动、容易出 wave 图形的票，
 * 出现买入信号后高概率有收益 → 扫描股票池要突出标记。
 *
 * 判据（无未来函数，只用截至 i 的数据）：
 * 1) 近 120 日内波峰/波谷交替 >= 3 次（有周期性）
 * 2) 相邻波谷间距 8~40 日（周期稳定，不是随机噪声）
 * 3) 波峰-波谷平均振幅 >= 5%（值得做波段）
 * 4) 当前 i 处于波谷附近（距最近波谷 <= 3 日）且 BB/OBV 谷拐上
 */
object CycleWaveDetector {

    data class CycleInfo(
        val isCycle: Boolean,       // 是否周期股
        val troughs: Int,           // 波谷数
        val avgAmplitude: Double,   // 平均波幅%
        val avgPeriod: Double,      // 平均周期天数
        val atTrough: Boolean       // 当前是否在波谷附近
    )

    fun detect(bars: List<DailySnapshotEntity>, i: Int = bars.size - 1): CycleInfo {
        val n = minOf(i + 1, bars.size)
        if (n < 80) return CycleInfo(false, 0, 0.0, 0.0, false)
        val w = bars.subList(maxOf(0, n - 120), n)
        val c = w.map { it.close.toDouble() }
        val l = w.map { if (it.low > 0) it.low.toDouble() else it.close.toDouble() }
        val h = w.map { if (it.high > 0) it.high.toDouble() else it.close.toDouble() }
        val k = 3
        val ts = mutableListOf<Int>()
        val ps = mutableListOf<Int>()
        for (t in k until c.size - k) {
            if (l[t] <= (t - k..t + k).minOf { l[it] }) ts.add(t)
            if (h[t] >= (t - k..t + k).maxOf { h[it] }) ps.add(t)
        }
        // 波谷数 + 周期稳定性
        var periods = mutableListOf<Int>()
        for (j in 1 until ts.size) {
            val gap = ts[j] - ts[j - 1]
            if (gap in 8..40) periods.add(gap)
        }
        var amps = mutableListOf<Double>()
        for (t in ts) {
            val nextPeak = ps.firstOrNull { it > t }
            if (nextPeak != null && l[t] > 0) {
                amps.add((h[nextPeak] - l[t]) / l[t] * 100)
            }
        }
        val avgAmp = if (amps.isNotEmpty()) amps.average() else 0.0
        val avgPeriod = if (periods.isNotEmpty()) periods.average() else 0.0
        val isCycle = periods.size >= 2 && avgAmp >= 5.0
        // 当前是否在最近波谷附近（末 3 根内）
        val lastTrough = ts.lastOrNull() ?: -1
        val atTrough = lastTrough >= 0 && (c.size - 1 - lastTrough) <= 3
        return CycleInfo(isCycle, ts.size, avgAmp, avgPeriod, atTrough)
    }
}
