package com.chin.stockanalysis.strategy.dragon

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 预封板龙头打分（2026-12-21，镜像 PC `smalltools/leader/limit_streak3_pattern.py`）。
 *
 * 来源：近10个月「涨停≥3次且连涨节奏/放量调整」强势股分析（2026-12-21 修正口径：
 * 任意连续4日回撤≤1天，或首板后放量调整≥1.5倍）——目标 93 段/68 只 vs 对照 1322 簇，
 * 基准命中率 7.0%；Top10% 命中 16.3%，80-100 分桶命中 13.4%。
 * 权重来自 `data/leader/limit_streak3_weights.json`（PC 拟合落盘，改权重需两端同步）。
 * 只用截至当日的日线，无未来函数。
 */
object PrelimitScore {
    data class Result(val score: Int, val reasons: List<String>)

    private const val TOTAL_POINTS = 80.40

    private fun limitThr(code: String): Double {
        val c = code.takeLast(6)
        return when {
            c.startsWith("30") || c.startsWith("68") -> 19.0
            c.startsWith("8") || c.startsWith("4") -> 29.0
            else -> 9.5
        }
    }

    private fun median(xs: List<Double>): Double {
        if (xs.isEmpty()) return 0.0
        val s = xs.sorted()
        val n = s.size
        return if (n % 2 == 1) s[n / 2] else (s[n / 2 - 1] + s[n / 2]) / 2.0
    }

    fun score(barsIn: List<DailySnapshotEntity>, code: String = ""): Result {
        val bars = barsIn.filter { it.close > 0 }.sortedBy { it.date }
        val n = bars.size
        if (n < 30) return Result(0, emptyList())
        val tEnd = n - 1
        val tStart = maxOf(0, tEnd - 5)
        val cl = bars.map { it.close.toDouble() }
        val hi = bars.map { if (it.high > 0) it.high.toDouble() else it.close.toDouble() }
        val lo = bars.map { if (it.low > 0) it.low.toDouble() else it.close.toDouble() }
        val vol = bars.map { it.volume.toDouble() }
        val c = cl[tEnd]
        if (c <= 0) return Result(0, emptyList())

        fun ma(arr: List<Double>, end: Int, w: Int): Double {
            if (end - w + 1 < 0) return 0.0
            var s = 0.0
            for (k in end - w + 1..end) s += arr[k]
            return s / w
        }

        val ma5 = ma(cl, tEnd, 5)
        val ma10 = ma(cl, tEnd, 10)
        val ma20 = ma(cl, tEnd, 20)
        val ma60 = if (tEnd >= 59) ma(cl, tEnd, 60) else ma20
        val ma20Prev = if (tEnd - 5 >= 19) ma(cl, tEnd - 5, 20) else ma20
        val ma60Prev = if (tEnd - 5 >= 59) ma(cl, tEnd - 5, 60) else ma60

        val ret5 = if (cl[tStart] > 0) (c / cl[tStart] - 1.0) * 100.0 else 0.0
        val ret10 = if (tEnd >= 10 && cl[tEnd - 10] > 0) (c / cl[tEnd - 10] - 1.0) * 100.0 else 0.0
        val ret20 = if (tEnd >= 20 && cl[tEnd - 20] > 0) (c / cl[tEnd - 20] - 1.0) * 100.0 else 0.0
        val distMa20 = if (ma20 > 0) (c / ma20 - 1.0) * 100.0 else 0.0
        val distMa60 = if (ma60 > 0) (c / ma60 - 1.0) * 100.0 else 0.0
        val maBull = if (ma5 > ma10 && ma10 > ma20) 1 else 0
        val aboveMa20 = if (c > ma20) 1 else 0
        val ma20Up = if (ma20 >= ma20Prev) 1 else 0

        val wVol = vol.subList(tStart, tEnd + 1)
        val v5 = if (wVol.isNotEmpty()) wVol.average() else 0.0
        val v20Start = maxOf(0, tEnd - 19)
        val v20 = vol.subList(v20Start, tEnd + 1).average()
        val volRatio520 = if (v20 > 0) v5 / v20 else 0.0

        val amps = ArrayList<Double>()
        val gains = ArrayList<Double>()
        var upDays5 = 0
        for (k in tStart..tEnd) {
            if (k >= 1 && cl[k - 1] > 0) {
                amps.add((hi[k] - lo[k]) / cl[k - 1] * 100.0)
                gains.add((cl[k] / cl[k - 1] - 1.0) * 100.0)
                if (k > tStart && cl[k] > cl[k - 1]) upDays5++
            }
        }
        val amp5 = median(amps)
        val bigYang5 = gains.maxOrNull() ?: 0.0

        val lo60 = lo.subList(maxOf(0, tEnd - 59), tEnd + 1).minOrNull() ?: c
        val hi60 = hi.subList(maxOf(0, tEnd - 59), tEnd + 1).maxOrNull() ?: c
        val pos60 = if (hi60 > lo60) (c - lo60) / (hi60 - lo60) else 0.5
        val fromHigh60 = if (hi60 > 0) (c / hi60 - 1.0) * 100.0 else 0.0
        val wHi = hi.subList(tStart, tEnd + 1)
        val wLo = lo.subList(tStart, tEnd + 1)
        val tight10 = if (c > 0) ((wHi.maxOrNull() ?: c) - (wLo.minOrNull() ?: c)) / c * 100.0 else 0.0

        val tVals = ArrayList<Double>()
        for (k in tStart..tEnd) {
            val tr = bars[k].turnoverRate
            if (tr > 0) tVals.add(tr)
        }
        val turnover5 = if (tVals.isNotEmpty()) tVals.average() else 0.0
        val thr = limitThr(code)
        var luPrev60 = 0
        for (k in maxOf(1, n - 60) until n) {
            if (cl[k - 1] > 0 && (cl[k] / cl[k - 1] - 1.0) * 100.0 >= thr) luPrev60++
        }

        var got = 0.0
        val why = ArrayList<String>()
        fun add(ok: Boolean, pts: Double, tag: String) {
            if (ok) { got += pts; why.add(tag) }
        }
        add(maBull == 1, 10.0, "均线多头")
        add(bigYang5 >= 6.33, 7.47, "大阳${"%.1f".format(bigYang5)}")
        add(luPrev60 >= 2, 6.59, "近60日涨停${luPrev60}")
        add(ret10 >= 2.77, 6.13, "10日+${"%.1f".format(ret10)}%")
        add(fromHigh60 >= -15.58, 5.24, "距60高${"%.1f".format(fromHigh60)}%")
        add(distMa60 >= 5.45, 4.8, "强于MA60")
        add(tight10 >= 16.29,4.45, "振幅${"%.1f".format(tight10)}")
        add(distMa20 >= -0.14, 4.42, "站上MA20")
        add(pos60 >= 0.557, 4.31, "区间位置${"%.2f".format(pos60)}")
        add(ma20Up == 1, 4.28, "MA20上行")
        add(ret5 >= 2.21, 3.87, "5日+${"%.1f".format(ret5)}%")
        add(ret20 >= 5.17, 3.87, "20日+${"%.1f".format(ret20)}%")
        add(aboveMa20 == 1, 3.66, "站上MA20")
        add(amp5 >= 5.66, 3.65, "振幅中位${"%.1f".format(amp5)}")
        add(upDays5 >= 3, 2.66, "5日涨${upDays5}天")
        add(turnover5 >= 3.3, 2.57, "换手${"%.1f".format(turnover5)}%")
        add(volRatio520 >= 1.07, 2.43, "量比${"%.2f".format(volRatio520)}")
        val sc = (100.0 * got / TOTAL_POINTS).coerceIn(0.0, 100.0)
        return Result(Math.round(sc).toInt(), why)
    }
}
