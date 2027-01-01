package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/** 通用指标硬闸 + OBV/BB 软加分 Pipeline（镜像 PC `signals/indicator_pipeline.py` + `indicator_gate.py`，
 * 手册 §322/§324）：共振伏击（APK 备选池埋伏）与四周期选股共用同一事实源。
 *
 *  · 硬剔：KDJ K 从上向下穿 D（≤3根死叉）、MACD 刚变绿（红→绿/死叉 ≤2根）；
 *  · 软加分：OBV>MAOBV(30) 且 BOLL 中轨(MA20)上方 +2，近3根从下向上穿均线各 +1，KDJ 金叉 +1；
 *  · 纯计算、无未来函数：输入旧→新升序日线，仅取截至决策时点的数据。
 */
object IndicatorGate {
    const val KDJ_DEAD_LOOKBACK = 3
    const val MACD_GREEN_LOOKBACK = 2
    const val RECENT_CROSS_BARS = 3
    const val OBV_MA_N = 30
    const val BB_N = 20

    data class Result(val ok: Boolean, val hardVeto: Boolean, val priority: Int,
                      val kdjLabel: String, val macdLabel: String, val obvBbLabel: String,
                      val kdjDead: Boolean = false, val macdJustGreen: Boolean = false,
                      val macdHistShrink: Boolean = false, val obvBbCrossDown: Boolean = false,
                      val pos60: Double = 0.0, val amp20: Double = 0.0,
                      val limitUp10d: Boolean = false, val extraTag: String = "")

    private fun sma(v: List<Double>, n: Int): List<Double?> {
        val out = MutableList<Double?>(v.size) { null }
        if (v.size < n) return out
        var s = v.take(n).sum()
        out[n - 1] = s / n
        for (i in n until v.size) {
            s += v[i] - v[i - n]
            out[i] = s / n
        }
        return out
    }

    private fun ema(v: List<Double>, n: Int): List<Double> {
        if (v.isEmpty()) return emptyList()
        val k = 2.0 / (n + 1)
        var e = v[0]
        val out = MutableList(v.size) { 0.0 }
        out[0] = e
        for (i in 1 until v.size) {
            e = v[i] * k + e * (1 - k)
            out[i] = e
        }
        return out
    }

    fun evaluate(snaps: List<DailySnapshotEntity>, code: String = ""): Result {
        val bad = Result(false, false, 0, "", "", "")
        if (snaps.size < 40) return bad
        val c = snaps.map { kotlin.math.max(0.0, it.close) }
        val h = snaps.mapIndexed { i, s -> if (s.high > 0) s.high else c[i] }
        val l = snaps.mapIndexed { i, s -> if (s.low > 0) s.low else c[i] }
        val v = snaps.map { kotlin.math.max(0.0, it.volume.toDouble()) }
        val n = c.size
        val t = n - 1
        if (c.takeLast(35).minOrNull() ?: 0.0 <= 0.0) return bad

        // KDJ(9,3,3)
        val K = DoubleArray(n); val D = DoubleArray(n); val J = DoubleArray(n)
        var k = 50.0; var d = 50.0
        for (i in 0 until n) {
            val a = maxOf(0, i - 8)
            val hh = h.subList(a, i + 1).maxOrNull() ?: c[i]
            val ll = l.subList(a, i + 1).minOrNull() ?: c[i]
            val rsv = if (hh > ll) (c[i] - ll) / (hh - ll) * 100.0 else 50.0
            k = (k * 2 + rsv) / 3; d = (d * 2 + k) / 3
            K[i] = k; D[i] = d; J[i] = 3 * k - 2 * d
        }
        var cross = ""; var crossAgo = 0
        for (back in 0 until minOf(KDJ_DEAD_LOOKBACK, t)) {
            val i = t - back
            if (K[i - 1] <= D[i - 1] && K[i] > D[i]) { cross = "gold"; crossAgo = back + 1; break }
            if (K[i - 1] >= D[i - 1] && K[i] < D[i]) { cross = "dead"; crossAgo = back + 1; break }
        }
        val kdjDead = cross == "dead" && crossAgo <= KDJ_DEAD_LOOKBACK
        val kdjLabel = when (cross) {
            "gold" -> "K上D金叉${crossAgo}日·J${J[t].toInt()}"
            "dead" -> "K下D死叉${crossAgo}日·J${J[t].toInt()}"
            else -> "K${if (K[t] > D[t]) ">" else "<"}D·J${J[t].toInt()}"
        }

        // MACD(12,26,9)
        val difE = ema(c, 12); val deaE = ema(difE, 9)
        val hist = DoubleArray(n) { 2 * (difE[it] - deaE[it]) }
        var greenAgo: Int? = null
        for (back in 0 until minOf(MACD_GREEN_LOOKBACK, t)) {
            val i = t - back
            if (hist[i] < 0 && hist[i - 1] >= 0) { greenAgo = back + 1; break }
            if (difE[i] < deaE[i] && difE[i - 1] >= deaE[i - 1] && greenAgo == null) greenAgo = back + 1
        }
        val macdGreen = greenAgo != null && greenAgo <= MACD_GREEN_LOOKBACK
        val macdLabel = when {
            greenAgo != null -> "刚变绿${greenAgo}日"
            hist[t] > 0 -> if (hist[t] > hist[t - 1]) "红柱扩大" else "红柱收窄"
            hist[t] < 0 -> if (hist[t] > hist[t - 1]) "绿柱收窄" else "绿柱扩大"
            else -> "零轴"
        }

        // OBV / MAOBV(30) + BOLL 中轨(MA20)
        val obv = DoubleArray(n)
        for (i in 1 until n)
            obv[i] = obv[i - 1] + (if (c[i] > c[i - 1]) v[i] else if (c[i] < c[i - 1]) -v[i] else 0.0)
        val maobv = sma(obv.toList(), OBV_MA_N)
        val mid = sma(c, BB_N)
        val maobvT = maobv[t] ?: return bad
        val midT = mid[t] ?: return bad
        val obvAbove = obv[t] > maobvT
        val bbAbove = c[t] > midT
        var obvCrossAgo: Int? = null; var bbCrossAgo: Int? = null
        var obvDownAgo: Int? = null; var bbDownAgo: Int? = null
        for (back in 0 until minOf(RECENT_CROSS_BARS, t)) {
            val i = t - back
            if (obvCrossAgo == null && obv[i - 1] <= (maobv[i - 1] ?: 0.0) && obv[i] > (maobv[i] ?: 0.0))
                obvCrossAgo = back + 1
            if (bbCrossAgo == null && c[i - 1] <= (mid[i - 1] ?: 0.0) && c[i] > (mid[i] ?: 0.0))
                bbCrossAgo = back + 1
            // 2026-12-31：OBV/BB 自上向下穿均线（镜像 PC indicator_gate.obv_bb_state，供寻找机会卖出/动态离场）
            if (obvDownAgo == null && obv[i - 1] >= (maobv[i - 1] ?: 0.0) && obv[i] < (maobv[i] ?: 0.0))
                obvDownAgo = back + 1
            if (bbDownAgo == null && c[i - 1] >= (mid[i - 1] ?: 0.0) && c[i] < (mid[i] ?: 0.0))
                bbDownAgo = back + 1
        }
        val obvBbCrossDown = obvDownAgo != null || bbDownAgo != null
        val priority = (if (obvAbove && bbAbove) 2 else 0) +
            (if (obvCrossAgo != null) 1 else 0) + (if (bbCrossAgo != null) 1 else 0) +
            (if (cross == "gold") 1 else 0)
        val obBbLabel = (if (obvCrossAgo != null) "OBV上穿均${obvCrossAgo}日" else if (obvAbove) "OBV>均" else "OBV<均") +
            "·" + (if (bbCrossAgo != null) "BB上穿中轨${bbCrossAgo}日" else if (bbAbove) "BB>中轨" else "BB<中轨") +
            (if (obvBbCrossDown) "·下穿(OBV${obvDownAgo ?: "-"}日/BB${bbDownAgo ?: "-"}日)" else "")
        val macdHistShrink = hist[t] > 0 && hist[t] < hist[t - 1]
        // 2027-01-01 公共软特征（镜像 PC indicator_pipeline.extra_features，手册 §340）
        val w60 = c.takeLast(60)
        val pos60 = 100.0 * w60.count { it <= c[t] } / w60.size
        val amps = (n - 20 until n).map { (h[it] - l[it]) / c[it - 1] * 100.0 }
        val amp20 = if (amps.isNotEmpty()) amps.average() else 0.0
        val lim = if (listOf("300", "301", "688").any { code.contains(it) }) 19.8 else 9.8
        val limit10 = (n - 10 until n).any { (c[it] / c[it - 1] - 1.0) * 100.0 >= lim }
        var extraPri = 0
        val tags = ArrayList<String>()
        if (pos60 <= 30.0) { extraPri++; tags.add("低位pos60%.0f%%".format(pos60)) }
        if (amp20 >= 4.0) { extraPri++; tags.add("高振幅%.1f%%".format(amp20)) }
        else if (limit10) { extraPri++; tags.add("涨停后低振幅") }
        if (limit10) tags.add("近10日涨停(仅T标签)")
        return Result(true, kdjDead || macdGreen, priority + extraPri, kdjLabel, macdLabel, obBbLabel,
            kdjDead, macdGreen, macdHistShrink, obvBbCrossDown,
            pos60, amp20, limit10, tags.joinToString("·"))
    }
}
