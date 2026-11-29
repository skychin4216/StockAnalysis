package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 持仓动态风控：不等 -12% 才止损，持续盯 BB/OBV/WR/KDJ/量能及时减仓与做T（2026-11-29 §135）。
 * APK 镜像 PC smalltools/_position_risk.py（用户定规：APK 必同步 PC）。
 *
 * R0 硬止损-12%（最后防线）/ R1 波峰共振减仓 / R2 趋势破坏提前减仓 /
 * R3 正T低吸 / R4 持有（含停做T）。
 */
object PositionRisk {

    data class Action(val level: String, val action: String, val ratio: Double?,
                      val why: List<String>, val signals: Map<String, Any>)

    private fun peaks(bars: List<DailySnapshotEntity>): Pair<Set<Int>, Set<Int>> {
        val (buy, sell) = WboCore.turnMaps(bars)
        return buy to sell
    }

    private fun wrSeries(bars: List<DailySnapshotEntity>, p: Int = 10): List<Double> {
        val h = bars.map { it.high.toDouble() }; val l = bars.map { it.low.toDouble() }
        val c = bars.map { it.close.toDouble() }
        return (p - 1 until c.size).map { t ->
            val hh = h.subList(t - p + 1, t + 1).maxOrNull() ?: 0.0
            val ll = l.subList(t - p + 1, t + 1).minOrNull() ?: 0.0
            if (hh > ll) (hh - c[t]) / (hh - ll) * 100 else 50.0
        }
    }

    private fun kdjJ(bars: List<DailySnapshotEntity>, n: Int = 9): Double {
        // 与 PC _resonance_signals._skdj 同口径（K/D 平滑 2/3）
        val h = bars.map { it.high.toDouble() }; val l = bars.map { it.low.toDouble() }
        val c = bars.map { it.close.toDouble() }
        var k = 50.0; var d = 50.0
        for (t in n - 1 until c.size) {
            val hh = h.subList(t - n + 1, t + 1).maxOrNull() ?: continue
            val ll = l.subList(t - n + 1, t + 1).minOrNull() ?: continue
            val rsv = if (hh > ll) (c[t] - ll) / (hh - ll) * 100 else 50.0
            k = (2 * k + rsv) / 3; d = (2 * d + k) / 3
        }
        return 3 * k - 2 * d
    }

    private fun rsi(bars: List<DailySnapshotEntity>, p: Int = 14): Double {
        val c = bars.map { it.close.toDouble() }
        if (c.size < p + 1) return 50.0
        var g = 0.0; var l = 0.0
        for (k in c.size - p until c.size) {
            g += maxOf(c[k] - c[k - 1], 0.0); l += maxOf(c[k - 1] - c[k], 0.0)
        }
        return if (g + l > 0) 100 * g / (g + l) else 50.0
    }

    private fun amtRatio(bars: List<DailySnapshotEntity>): Double {
        if (bars.size < 21) return 1.0
        val v = bars.map { it.volume.toDouble() }
        val base = v.takeLast(21).dropLast(1).average()
        return if (base > 0) v.last() / base else 1.0
    }

    private fun bbWidth(bars: List<DailySnapshotEntity>, n: Int = 20): Double {
        val c = bars.map { it.close.toDouble() }
        if (c.size < n) return 0.0
        val w = c.takeLast(n); val m = w.average()
        val sd = kotlin.math.sqrt(w.sumOf { (it - m) * (it - m) } / n)
        return if (m > 0) 8 * sd / m * 100 else 0.0
    }

    private fun turnPct(bars: List<DailySnapshotEntity>): Double {
        if (bars.size < 20) return 50.0
        val v = bars.map { it.volume.toDouble() }.takeLast(20)
        val cur = v.last()
        return 100.0 * v.count { it <= cur } / v.size
    }

    fun riskAction(allBars: List<DailySnapshotEntity>, cost: Double? = null,
                   index: Int? = null): Action {
        if (allBars.size < 60) return Action("NA", "数据不足", null, emptyList(), emptyMap())
        val bars = if (index != null) allBars.take(index + 1) else allBars
        val c = bars.map { it.close.toDouble() }
        val price = c.last()
        val pnl = if (cost != null && cost > 0) (price / cost - 1) * 100 else null
        val (buyT, sellT) = peaks(bars)
        val wr = wrSeries(bars)
        val j = kdjJ(bars); val rv = rsi(bars)
        val amt = amtRatio(bars); val bw = bbWidth(bars); val turn = turnPct(bars)
        val ma20 = c.takeLast(20).average(); val ma60 = c.takeLast(60).average()
        val n = c.size
        val peakHit = (maxOf(0, n - 3) until n).any { sellT.contains(it) }
        val troughHit = (maxOf(0, n - 3) until n).any { buyT.contains(it) }
        val wrV = wr.lastOrNull() ?: 50.0
        val wrPrev = if (wr.size >= 2) wr[wr.size - 2] else 50.0
        val wrBlunt = (maxOf(0, n - 3) until n).all { k ->
            val idx = k - (c.size - wr.size); idx in wr.indices && (wr[idx] <= 1 || wr[idx] >= 99)
        }
        val noT = wrBlunt || bw > 8 || price < ma60
        val sig = mapOf("bb" to bw, "obv_peak" to peakHit, "obv_trough" to troughHit,
            "wr" to wrV, "j" to j, "rsi" to rv, "amt" to amt, "turn_pct" to turn,
            "ma20" to ma20, "ma60" to ma60, "no_t" to noT)

        // R0 最后防线 -12%
        if (pnl != null && pnl <= -12)
            return Action("R0", "硬止损清仓", 0.0,
                listOf("浮亏${"%.1f".format(pnl)}%≥12%最后防线（应由R1/R2提前减仓）"), sig)

        // R1 波峰共振减仓（手册卖出四条件）
        val sellCnt = listOf(peakHit, wrV <= 20 && wrV >= wrPrev - 5, j > 80, amt > 1.5).count { it }
        val chg = if (n > 1) (c[n - 1] / c[n - 2] - 1) * 100 else 0.0
        if (sellCnt >= 3 || (amt > 1.5 && chg < 1)) {
            val ratio = if (sellCnt >= 3) 0.5 else 0.667
            return Action("R1", "波峰共振减仓", ratio,
                listOf("波峰共振$sellCnt/4(BB/OBV峰拐=$peakHit/WR≤20=${wrV <= 20}/J>80=${j > 80})",
                       "放量滞涨(量比${"%.2f".format(amt)}/涨幅${"%.2f".format(chg)}%)"), sig)
        }

        // R2 趋势破坏提前减仓
        if (price < ma20 && peakHit)
            return Action("R2", "破MA20+OBV峰拐减仓", 0.5,
                listOf("收盘${"%.2f".format(price)}<MA20${"%.2f".format(ma20)} 且 OBV峰拐向下"), sig)
        if (price < ma60 && pnl != null && pnl <= -6)
            return Action("R2", "破MA60浮亏减仓", 0.5,
                listOf("破MA60且浮亏${"%.1f".format(pnl)}%（不等-12%）"), sig)

        // R3 正T低吸
        val buyCnt = listOf(troughHit, wrV >= 80, j < 20, rv < 35).count { it }
        if (troughHit && buyCnt >= 3 && !noT)
            return Action("R3", "正T低吸(≤底仓30%)", null,
                listOf("波谷共振$buyCnt/4(BB/OBV谷拐+WR≥80+J<20+RSI低)"), sig)

        val why = if (noT) listOf("停做T：BB开口${"%.1f".format(bw)}%>8%或WR钝化或破MA60") else emptyList()
        return Action("R4", "持有" + if (noT) "（停做T）" else "（可做T）", null, why, sig)
    }
}
