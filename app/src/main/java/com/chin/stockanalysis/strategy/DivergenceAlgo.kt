package com.chin.stockanalysis.strategy

/**
 * ## 三维背离算法（APK 镜像，对应 PC smalltools/_divergence.py，2026-11-15）
 *
 * 价格↔MACD(DIF) / 价格↔OBV / 价格↔RSI(6) 三个维度的顶/底背离检测，与 Python 端同口径：
 * - pivot（GAP 邻域局部极值）识别价格摆点；
 * - 价格摆点创极值但指标未同步 → 背离；
 * - 摆点幅度需 ≥ MAG(2%)，过滤微抖动；确认极点距今 ago ≤ RECENT(30) 才计分（时效性闸）；
 * - 底背离看涨（选股加分）、顶背离看跌（减分）。
 *
 * 用法（APK 选股打分 / 背离卡片皆可调用）：
 *   val divs = DivergenceAlgo.divergence3d(bars)
 *   val (pts, detail) = DivergenceAlgo.score(divs)   // 底背离+, 顶背离-
 *   val coef = DivergenceAlgo.regimeCoef(divs, "跌透") // 大盘 regime 闸
 */
object DivergenceAlgo {

    const val GAP = 3
    const val RECENT = 30       // 背离时效性闸：确认极点距今超过该根数视为过期，不计分
    const val MAG = 0.02        // 价格摆点最小幅度（≥2% 才构成可交易摆点，剔除微抖动）
    const val BOTTOM_PTS = 3.0  // 每维度底背离加分
    const val TOP_PTS = -4.0    // 每维度顶背离减分（选股做多，顶背离利空）

    data class Bar(val close: Double, val high: Double, val low: Double, val volume: Double)

    data class DimResult(
        val kind: String,    // "bottom" / "top"
        val p1: Int, val p2: Int,
        val price1: Double, val price2: Double,
        val ind1: Double, val ind2: Double,
        val ago: Int        // 确认极点距今多少根K线
    )

    data class Divergence3D(
        val macd: DimResult?, val obv: DimResult?, val rsi: DimResult?,
        val text: String
    ) {
        val ok: Boolean get() = macd != null || obv != null || rsi != null
    }

    // ───────────────────── 通用 pivot 背离检测 ─────────────────────
    private fun pivots(vals: List<Double>, gap: Int, isLow: Boolean): List<Int> {
        val out = mutableListOf<Int>()
        val n = vals.size
        for (i in gap until n - gap) {
            val seg = vals.subList(i - gap, i + gap + 1)
            if (isLow) {
                val mn = seg.minOrNull() ?: continue
                if (vals[i] <= mn && vals[i] == mn) out.add(i)
            } else {
                val mx = seg.maxOrNull() ?: continue
                if (vals[i] >= mx && vals[i] == mx) out.add(i)
            }
        }
        return out
    }

    private fun detect(
        priceLows: List<Double>, priceHighs: List<Double>, ind: List<Double>, gap: Int
    ): Map<String, DimResult> {
        val res = mutableMapOf<String, DimResult>()
        val lows = pivots(priceLows, gap, true)
        val highs = pivots(priceHighs, gap, false)
        if (lows.size >= 2) {
            val a = lows[lows.size - 2]
            val b = lows.last()
            if (priceLows[b] < priceLows[a] * (1 - MAG) && ind[b] > ind[a]) {
                res["bottom"] = DimResult(
                    "bottom", a, b, priceLows[a], priceLows[b], ind[a], ind[b],
                    priceLows.size - 1 - b
                )
            }
        }
        if (highs.size >= 2) {
            val a = highs[highs.size - 2]
            val b = highs.last()
            if (priceHighs[b] > priceHighs[a] * (1 + MAG) && ind[b] < ind[a]) {
                res["top"] = DimResult(
                    "top", a, b, priceHighs[a], priceHighs[b], ind[a], ind[b],
                    priceHighs.size - 1 - b
                )
            }
        }
        return res
    }

    private fun pick(d: Map<String, DimResult>): DimResult? {
        val b = d["bottom"]
        val t = d["top"]
        if (b != null && t != null) return if (b.ago <= t.ago) b else t
        return b ?: t
    }

    // ───────────────────── 指标序列 ─────────────────────
    private fun ema(vals: List<Double>, n: Int): List<Double> {
        if (vals.isEmpty() || n <= 1) return vals.toList()
        val k = 2.0 / (n + 1)
        val e = mutableListOf<Double>()
        e.add(vals[0])
        for (i in 1 until vals.size) e.add(vals[i] * k + e[i - 1] * (1 - k))
        return e
    }

    private fun macd(closes: List<Double>): Triple<List<Double>, List<Double>, List<Double>> {
        val f = ema(closes, 12)
        val s = ema(closes, 26)
        val dif = closes.indices.map { f[it] - s[it] }
        val dea = ema(dif, 9)
        val hist = dif.indices.map { dif[it] - dea[it] }
        return Triple(dif, dea, hist)
    }

    private fun obv(bars: List<Bar>): List<Double> {
        val out = mutableListOf(0.0)
        for (i in 1 until bars.size) {
            val c = bars[i].close
            val p = bars[i - 1].close
            val v = bars[i].volume
            out.add(
                when {
                    c > p -> out.last() + v
                    c < p -> out.last() - v
                    else -> out.last()
                }
            )
        }
        return out
    }

    private fun rsiWilder(closes: List<Double>, period: Int): List<Double?> {
        val out = MutableList<Double?>(closes.size) { null }
        if (closes.size <= period) return out
        var ag = 0.0
        var al = 0.0
        for (i in 1..period) {
            val d = closes[i] - closes[i - 1]
            if (d >= 0.0) ag += d else al += -d
        }
        ag /= period
        al /= period
        out[period] = if (al == 0.0) 100.0 else 100.0 - 100.0 / (1.0 + ag / al)
        for (i in period + 1 until closes.size) {
            val d = closes[i] - closes[i - 1]
            val g = if (d > 0.0) d else 0.0
            val l = if (d < 0.0) -d else 0.0
            ag = (ag * (period - 1) + g) / period
            al = (al * (period - 1) + l) / period
            out[i] = if (al == 0.0) 100.0 else 100.0 - 100.0 / (1.0 + ag / al)
        }
        return out
    }

    // ───────────────────── 三维背离 ─────────────────────
    fun macdDivergence(bars: List<Bar>, gap: Int = GAP, maxBars: Int = 260): DimResult? {
        val ss = bars.filter { it.close > 0.0 && it.high > 0.0 && it.low > 0.0 }.takeLast(maxBars)
        if (ss.size < 40) return null
        val closes = ss.map { it.close }
        val lows = ss.map { it.low }
        val highs = ss.map { it.high }
        val (dif, _, _) = macd(closes)
        return pick(detect(lows, highs, dif, gap))
    }

    fun obvDivergence(bars: List<Bar>, gap: Int = GAP, maxBars: Int = 260): DimResult? {
        val ss = bars.filter { it.close > 0.0 && it.high > 0.0 && it.low > 0.0 }.takeLast(maxBars)
        if (ss.size < 40) return null
        val lows = ss.map { it.low }
        val highs = ss.map { it.high }
        val ind = obv(ss)
        return pick(detect(lows, highs, ind, gap))
    }

    fun rsiDivergence(bars: List<Bar>, period: Int = 6, gap: Int = GAP, maxBars: Int = 260): DimResult? {
        val ss = bars.filter { it.close > 0.0 }.takeLast(maxBars)
        if (ss.size < 40) return null
        val closes = ss.map { it.close }
        val lows = ss.map { it.low }
        val highs = ss.map { it.high }
        val raw = rsiWilder(closes, period)
        val ind = raw.mapIndexed { i, x -> x ?: (if (i > 0 && raw[i - 1] != null) raw[i - 1]!! else 50.0) }
        return pick(detect(lows, highs, ind, gap))
    }

    fun divergence3d(bars: List<Bar>): Divergence3D {
        val m = macdDivergence(bars)
        val o = obvDivergence(bars)
        val r = rsiDivergence(bars)
        return Divergence3D(m, o, r, textOf(m, o, r))
    }

    fun score(divs: Divergence3D): Pair<Double, Map<String, String>> {
        var pts = 0.0
        val detail = mutableMapOf<String, String>()
        listOf("macd" to divs.macd, "obv" to divs.obv, "rsi" to divs.rsi).forEach { (dim, d) ->
            if (d == null) return@forEach
            if (d.ago > RECENT) return@forEach
            if (d.kind == "bottom") {
                pts += BOTTOM_PTS
                detail[dim] = "bottom"
            } else if (d.kind == "top") {
                pts += TOP_PTS
                detail[dim] = "top"
            }
        }
        return pts to detail
    }

    fun regimeCoef(divs: Divergence3D, regimeLabel: String): Double {
        val hasBottom = divs.macd?.kind == "bottom" || divs.obv?.kind == "bottom" || divs.rsi?.kind == "bottom"
        val hasTop = divs.macd?.kind == "top" || divs.obv?.kind == "top" || divs.rsi?.kind == "top"
        if (!hasBottom && !hasTop) return 1.0
        val lab = regimeLabel
        if (hasBottom) {
            if (lab.contains("跌透") || lab.contains("超跌")) return 1.5
            if (lab.contains("强势")) return 0.5
        }
        if (hasTop) {
            if (lab.contains("强势") || lab.contains("追高")) return 1.3
            if (lab.contains("跌透")) return 0.6
        }
        return 1.0
    }

    private fun textOf(m: DimResult?, o: DimResult?, r: DimResult?): String {
        val parts = mutableListOf<String>()
        listOf("MACD" to m, "OBV" to o, "RSI" to r).forEach { (dim, d) ->
            if (d != null) {
                val lv = if (d.kind == "bottom") "底" else "顶"
                parts.add(
                    "%s背离[%s](%d→%d 价%.2f%s%.2f 而指标未同步)".format(
                        dim, lv, d.p1, d.p2, d.price2, if (d.kind == "bottom") "<" else ">", d.price1
                    )
                )
            }
        }
        return parts.joinToString("；")
    }
}
