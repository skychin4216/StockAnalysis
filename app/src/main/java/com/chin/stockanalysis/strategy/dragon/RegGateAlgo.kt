package com.chin.stockanalysis.strategy.dragon

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.FirstLimitGate

/**
 * REG 监管距离闸（APK 镜像，2026-12-04；来源 v3.0 手册第一部分 §3）。
 *
 * 规则约束优先于概率判断：
 *  · 近 10 日涨停 ≥ 5 或 30 日涨幅 ≥ 60% → REG=2：仓位 ×0.5，**禁止新开**
 *  · 近 10 日涨停 ≥ 4 或 30 日涨幅 ≥ 40% → REG=1：仓位 ×0.7，只减不加
 *  · 其余                                 → REG=0：×1.0
 *
 * PC 对应：`smalltools/leader/reg_gate.py::reg_of / coef_of`。
 */
object RegGateAlgo {

    const val N10_WARN = 4
    const val N10_HIT = 5
    const val R30_WARN = 0.40
    const val R30_HIT = 0.60

    data class Info(val reg: Int, val n10: Int, val r30: Double?) {
        val coef: Double get() = when (reg) { 1 -> 0.7; 2 -> 0.5; else -> 1.0 }
        val blockNew: Boolean get() = reg >= 2
        fun label(): String = when (reg) {
            2 -> "REG2·触及异动(禁新开)"
            1 -> "REG1·预警(只减不加)"
            else -> ""
        }
    }

    fun of(bars: List<DailySnapshotEntity>, code: String, back: Int = 10, days30: Int = 30): Info {
        if (bars.size < 35) return Info(0, 0, null)
        val lu = runCatching { FirstLimitGate.luFlags(bars, code) }.getOrDefault(BooleanArray(bars.size))
        var n10 = 0
        for (i in maxOf(1, bars.size - back) until bars.size) if (lu[i]) n10++
        val closes = bars.map { it.close }
        val last = closes.lastIndex
        val base = closes[maxOf(0, last - days30)]
        val r30 = if (base > 0) closes[last] / base - 1.0 else null
        val reg = when {
            n10 >= N10_HIT || (r30 != null && r30 >= R30_HIT) -> 2
            n10 >= N10_WARN || (r30 != null && r30 >= R30_WARN) -> 1
            else -> 0
        }
        return Info(reg, n10, r30)
    }
}
