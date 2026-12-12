package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * BB家族三信号（2026-11-21）—— 依据《BB指标全解手册》，APK镜像 smalltools/_bb_family.py。
 * %B布林极限 / BBW带宽(Squeeze挤压、Bulge膨胀) / BBIBOLL多空布林线(BBI中轨)。
 * 用于 APK 买入闸的变盘风险控制（PC端用于选股加分）。
 */
object BBFamily {
    private fun sma(v: List<Double>, p: Int): List<Double> {
        if (v.size < p) return List(v.size) { Double.NaN }
        val out = MutableList(v.size) { Double.NaN }
        var s = 0.0
        for (i in 0 until p) s += v[i]
        out[p - 1] = s / p
        for (i in p until v.size) { s += v[i] - v[i - p]; out[i] = s / p }
        return out
    }

    private fun std(w: List<Double>): Double {
        if (w.isEmpty()) return 0.0
        val m = w.sum() / w.size
        return Math.sqrt(w.sumOf { (it - m) * (it - m) } / w.size)
    }

    /** %B = (C-LOWER)/(UPPER-LOWER)，0~1；带宽<eps输出0.5。 */
    @JvmStatic
    fun percentB(snaps: List<DailySnapshotEntity>, n: Int = 20, k: Double = 2.0): List<Double> {
        val c = snaps.map { it.close }
        val mid = sma(c, n)
        val out = MutableList(c.size) { Double.NaN }
        for (i in n - 1 until c.size) {
            val w = c.subList(i - n + 1, i + 1)
            val sd = std(w)
            val up = mid[i] + k * sd
            val lo = mid[i] - k * sd
            out[i] = if (up - lo < 1e-9) 0.5 else (c[i] - lo) / (up - lo)
        }
        return out
    }

    /** BBI=(MA3+MA6+MA12+MA24)/4。 */
    private fun bbi(c: List<Double>): List<Double> {
        val mas = listOf(3, 6, 12, 24).map { sma(c, it) }
        return c.indices.map { i ->
            val vals = mas.map { it[i] }
            if (vals.all { !it.isNaN() }) vals.sum() / 4 else Double.NaN
        }
    }

    data class Variant(val risk: String, val reason: String, val pb: Double, val aboveBbi: Boolean)

    /** 变盘风险识别：BBW挤压后突破 + BBI方向 → 向上启动 / 向下变盘 / 挤压待变 / 无。 */
    @JvmStatic
    fun variantRisk(snaps: List<DailySnapshotEntity>): Variant {
        if (snaps.size < 60) return Variant("unknown", "数据不足", Double.NaN, false)
        val c = snaps.map { it.close }
        val bbiLine = bbi(c)
        val t = c.size - 1
        val above = !bbiLine[t].isNaN() && c[t] > bbiLine[t]
        // BBW：用 20/60 日带宽比判断收敛后发散
        fun bw(i: Int, n: Int): Double {
            val mid = sma(c.subList(0, i + 1), n).lastOrNull() ?: return Double.NaN
            val w = c.subList(i - n + 1, i + 1)
            val sd = std(w)
            return (2 * 2 * sd) / mid * 100
        }
        val wNow = bw(t, 20)
        val wBefore = bw(Math.max(20, t - 20), 20)
        val pb = percentB(snaps)
        val curPb = pb[t]
        if (wNow.isNaN() || wBefore.isNaN()) return Variant("unknown", "BBW数据不足", curPb, above)
        val converged = wNow < wBefore * 0.7   // 收敛
        val expanding = wNow > wBefore * 1.1   // 发散
        if (converged) return Variant("squeeze", "BBW挤压(变盘临近,等方向)", curPb, above)
        if (expanding && above) return Variant("up", "BBW发散+站上BBI(向上变盘)", curPb, true)
        if (expanding && !above) return Variant("down", "BBW发散+跌破BBI(向下变盘)", curPb, false)
        return Variant("none", "无变盘信号", curPb, above)
    }
}
