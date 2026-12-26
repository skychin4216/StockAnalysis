package com.chin.stockanalysis.strategy.trade.trading

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 趋势走坏·浮盈提前减仓（2026-12-24 用户口径，PC `smalltools/live/short_t_exit.py::trend_break_reduce` 同口径）。
 *
 * 买卖评估已判「走势走坏」(现价 < MA20 且 MA20 < MA60 或 MA20 下行) 时，
 * 若持仓仍有浮盈且此前峰值浮盈 ≥5%，按 MACD/KDJ/OBV/BOLL/BBI 五指标确认（≥2 项偏空），
 * 提前卖出大部分（峰值浮盈≥10% 卖 80%，否则 70%），不等 5 日到期、不被小仓位滚动反T顶掉。
 */
object TrendBreakExit {
    data class Result(val hit: Boolean = false, val ratio: Double = 0.0, val why: String = "")

    private fun ema(xs: List<Double>, n: Int): DoubleArray {
        val a = 2.0 / (n + 1)
        var e = xs[0]
        val out = DoubleArray(xs.size)
        for (i in xs.indices) {
            e = xs[i] * a + e * (1 - a)
            out[i] = e
        }
        return out
    }

    fun evaluate(snaps: List<DailySnapshotEntity>, px: Double, cost: Double,
                 peakPx: Double = 0.0, minPeakProfit: Double = 0.05): Result {
        val bars = snaps.filter { it.close > 0.0 }
        if (bars.size < 60 || px <= 0.0 || cost <= 0.0) return Result()
        val cl = bars.map { it.close }
        val hi = bars.map { if (it.high > 0.0) it.high else it.close }
        val lo = bars.map { if (it.low > 0.0) it.low else it.close }
        val vol = bars.map { it.volume.toDouble() }
        val n = cl.size
        val ma20 = cl.takeLast(20).average()
        val ma60 = cl.takeLast(60).average()
        val ma20Prev = cl.subList(n - 25, n - 5).average()
        val broken = px < ma20 && (ma20 < ma60 || ma20 < ma20Prev)
        if (!broken) return Result()
        val chg = px / cost - 1.0
        val pk = maxOf(peakPx, hi.takeLast(15).maxOrNull() ?: 0.0, px)
        val peakChg = pk / cost - 1.0
        if (chg <= 0.0 || peakChg < minPeakProfit) return Result()
        val votes = LinkedHashMap<String, Boolean>()
        // MACD 12/26/9
        val e12 = ema(cl, 12)
        val e26 = ema(cl, 26)
        val dif = DoubleArray(n) { e12[it] - e26[it] }
        val difList = dif.toList()
        val dea = ema(difList, 9)
        val histLast = (dif[n - 1] - dea[n - 1]) * 2
        val histPrev = (dif[n - 2] - dea[n - 2]) * 2
        votes["MACD"] = dif[n - 1] < dea[n - 1] || histLast < histPrev
        // KDJ 9,3,3
        var k = 50.0
        var d = 50.0
        for (i in maxOf(8, n - 30) until n) {
            val hh = (i - 8..i).maxOf { hi[it] }
            val ll = (i - 8..i).minOf { lo[it] }
            val rsv = if (hh > ll) (cl[i] - ll) / (hh - ll) * 100.0 else 50.0
            k = 2.0 / 3.0 * k + rsv / 3.0
            d = 2.0 / 3.0 * d + k / 3.0
        }
        val jv = 3 * k - 2 * d
        votes["KDJ"] = k < d || jv < 20.0
        // OBV
        val obv = DoubleArray(n)
        for (i in 1 until n) {
            obv[i] = obv[i - 1] + (if (cl[i] > cl[i - 1]) vol[i]
                else if (cl[i] < cl[i - 1]) -vol[i] else 0.0)
        }
        votes["OBV"] = obv[n - 1] < obv.takeLast(10).average() || obv[n - 1] < obv[n - 6]
        // BOLL 中轨下行
        votes["BOLL"] = ma20 < ma20Prev
        // BBI
        val bbi = (cl.takeLast(3).average() + cl.takeLast(6).average() +
                cl.takeLast(12).average() + cl.takeLast(24).average()) / 4.0
        votes["BBI"] = px < bbi
        val bear = votes.count { it.value }
        if (bear < 2) return Result()
        val ratio = if (peakChg >= 0.10) 0.8 else 0.7
        val on = votes.filter { it.value }.keys.joinToString(",")
        val why = "趋势走坏·浮盈提前减仓：现价%.2f<MA20 %.2f 且MA20<MA60 %.2f/下行，" +
                "峰值浮盈%.1f%% 现浮盈%+.1f%% → 卖%.0f%%（%s 确认%d/5）".format(
            px, ma20, ma60, peakChg * 100, chg * 100, ratio * 100, on, bear)
        return Result(true, ratio, why)
    }
}
