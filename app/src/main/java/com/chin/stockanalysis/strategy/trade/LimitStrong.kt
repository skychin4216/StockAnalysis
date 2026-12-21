package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 涨停强趋势识别（2026-12-21 用户确认落地，镜像 PC `t_position.limit_strong_snaps`
 * / `short_t_exit.limit_strong_info`）。
 *
 * 条件：近 5~10 交易日出现涨停 + MA5>MA10>MA20 且 MA20 不下行 + 未破 MA10。
 * 用途：做T高抛只减 1/3 留底仓（回踩 MA5/MA10 接回）；短T出场不触发灾难止损/二档全清，
 *      改为跌破 MA10 / 涨停日低点移动止盈。
 */
object LimitStrong {
    data class Info(
        val hit: Boolean,
        val ma5: Double = 0.0, val ma10: Double = 0.0, val ma20: Double = 0.0,
        val luLow: Double = 0.0, val why: String = ""
    )

    private fun limitThr(code: String): Double {
        val c = code.takeLast(6)
        return when {
            c.startsWith("30") || c.startsWith("68") -> 19.0
            c.startsWith("8") || c.startsWith("4") -> 29.0
            else -> 9.5
        }
    }

    fun check(barsIn: List<DailySnapshotEntity>, price: Double = 0.0, code: String = ""): Info {
        val bars = barsIn.filter { it.close > 0 }.sortedBy { it.date }
        if (bars.size < 25) return Info(false, why = "K线不足")
        val n = bars.size
        val cl = bars.map { it.close }
        val thr = limitThr(code)
        var lu = -1
        for (j in maxOf(1, n - 10) until n) {
            if (cl[j - 1] > 0 && (cl[j] / cl[j - 1] - 1.0) * 100.0 >= thr) lu = j
        }
        val ma5 = cl.takeLast(5).average()
        val ma10 = cl.takeLast(10).average()
        val ma20 = cl.takeLast(20).average()
        val ma20p = cl.dropLast(5).takeLast(20).average()
        val px = if (price > 0) price else cl.last()
        if (lu < 0) return Info(false, ma5, ma10, ma20, why = "近10日无涨停")
        val lows = bars.map { if (it.low > 0) it.low else it.close }
        val loRange = maxOf(0, lu - 1)..minOf(n - 1, lu + 1)
        val luLow = loRange.minOf { lows[it] }
        val trend = ma5 > ma10 && ma10 > ma20 && ma20 >= ma20p
        val hit = trend && px >= ma10 * 0.99
        return Info(
            hit, ma5, ma10, ma20, luLow,
            if (hit) "涨停强趋势(${bars[lu].date}涨停,MA5>MA10>MA20,守MA10 %.2f/涨停低 %.2f)".format(ma10, luLow)
            else "涨停但趋势/MA10未满足"
        )
    }
}
