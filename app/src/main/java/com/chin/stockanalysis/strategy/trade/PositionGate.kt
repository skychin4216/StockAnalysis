package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlin.math.sqrt

/**
 * 做T 低吸「位置拐点闸」—— APK 镜像（2026-12-01）。
 *
 * 与 PC `smalltools/_t_position_gate.py` 同式同阈值：计算当前 K 线在
 * BB / OBV / WR / SKDJ / RSI6 上的位置读数，给出高位超买否决（overbought）与
 * 波谷低吸合意区（valley）。指标口径、阈值必须与 PC 端保持一致。
 *
 * 阈值（同 PC）：
 *  - 超买否决：%b>0.85 或 J>100 或 RSI6>80
 *  - 波谷确认：%b≤0.30 且 J<20 且 RSI6<35 且 WR10>70
 */
object PositionGate {

    data class Readings(
        val rsi6: Double?,
        val j: Double?,
        val wr10: Double?,
        val percentB: Double?,
        val obvUp5: Boolean,
        val overbought: Boolean,
        val valley: Boolean
    )

    private const val PCTB_OVERBOUGHT = 0.85
    private const val PCTB_VALLEY = 0.30
    private const val J_OVERBOUGHT = 100.0
    private const val J_VALLEY = 20.0
    private const val RSI6_OVERBOUGHT = 80.0
    private const val RSI6_VALLEY = 35.0
    private const val WR_VALLEY = 70.0

    fun blockBuy(r: Readings?): Boolean = r?.overbought == true

    fun evaluate(snaps: List<DailySnapshotEntity>?): Readings? {
        val ss = snaps?.filter { it.close > 0 } ?: return null
        if (ss.size < 30) return null

        val hi = ss.map { it.high }
        val lo = ss.map { it.low }
        val cl = ss.map { it.close }
        val vo = ss.map { it.volume.toDouble() }
        val n = cl.size

        val (mid, up, lob) = boll(cl, 20, 2.0)
        val wr10 = wrSeries(hi, lo, cl, 10)
        val rsi6 = wilderRsi(cl, 6)
        val (k, d) = skdj(hi, lo, cl, 9)

        val obv = DoubleArray(n)
        for (t in 1 until n) {
            when {
                cl[t] > cl[t - 1] -> obv[t] = obv[t - 1] + vo[t]
                cl[t] < cl[t - 1] -> obv[t] = obv[t - 1] - vo[t]
                else -> obv[t] = obv[t - 1]
            }
        }

        val t = n - 1
        val upT = up[t]; val loT = lob[t]
        val pb = if (upT != null && loT != null && upT > loT) {
            (cl[t] - loT) / (upT - loT)
        } else null
        val j = if (k[t] != null && d[t] != null) 3 * k[t]!! - 2 * d[t]!! else null
        val obvUp5 = t >= 5 && obv[t] > obv[t - 5]

        val overbought = (pb != null && pb > PCTB_OVERBOUGHT) ||
            (j != null && j > J_OVERBOUGHT) ||
            (rsi6 != null && rsi6 > RSI6_OVERBOUGHT)
        val valley = (pb != null && pb <= PCTB_VALLEY) &&
            (j != null && j < J_VALLEY) &&
            (rsi6 != null && rsi6 < RSI6_VALLEY) &&
            (wr10[t] != null && wr10[t]!! > WR_VALLEY)

        return Readings(
            rsi6 = rsi6?.let { round1(it) },
            j = j?.let { round1(it) },
            wr10 = wr10[t]?.let { round1(it) },
            percentB = pb?.let { round2(it) },
            obvUp5 = obvUp5,
            overbought = overbought,
            valley = valley
        )
    }

    // ── 指标（同 PC _resonance_engine_bt 同式） ──────────────────────────────

    private fun wilderRsi(closes: List<Double>, period: Int): Double? {
        if (closes.size <= period) return null
        var ag = 0.0; var al = 0.0
        for (i in 1..period) {
            val diff = closes[i] - closes[i - 1]
            if (diff >= 0) ag += diff else al -= diff
        }
        ag /= period; al /= period
        for (i in period + 1 until closes.size) {
            val diff = closes[i] - closes[i - 1]
            val g = if (diff > 0) diff else 0.0
            val l = if (diff < 0) -diff else 0.0
            ag = (ag * (period - 1) + g) / period
            al = (al * (period - 1) + l) / period
        }
        return if (al == 0.0) 100.0 else 100.0 - 100.0 / (1.0 + ag / al)
    }

    private fun wrSeries(hi: List<Double>, lo: List<Double>, cl: List<Double>, period: Int): Array<Double?> {
        val out = arrayOfNulls<Double>(cl.size)
        for (t in period - 1 until cl.size) {
            val hh = hi.subList(t - period + 1, t + 1).maxOrNull() ?: cl[t]
            val ll = lo.subList(t - period + 1, t + 1).minOrNull() ?: cl[t]
            out[t] = if (hh > ll) (hh - cl[t]) / (hh - ll) * 100.0 else 50.0
        }
        return out
    }

    private fun skdj(hi: List<Double>, lo: List<Double>, cl: List<Double>, n: Int): Pair<Array<Double?>, Array<Double?>> {
        val size = cl.size
        val rsv = arrayOfNulls<Double>(size)
        for (t in n - 1 until size) {
            val hh = hi.subList(t - n + 1, t + 1).maxOrNull() ?: cl[t]
            val ll = lo.subList(t - n + 1, t + 1).minOrNull() ?: cl[t]
            rsv[t] = if (hh > ll) (cl[t] - ll) / (hh - ll) * 100.0 else 50.0
        }
        val K = arrayOfNulls<Double>(size)
        val D = arrayOfNulls<Double>(size)
        var pk = 50.0; var pd = 50.0
        for (t in 0 until size) {
            if (rsv[t] == null) continue
            pk = (2 * pk + rsv[t]!!) / 3
            pd = (2 * pd + pk) / 3
            K[t] = pk; D[t] = pd
        }
        return K to D
    }

    private fun boll(closes: List<Double>, n: Int, dev: Double): Triple<Array<Double?>, Array<Double?>, Array<Double?>> {
        val size = closes.size
        val mid = arrayOfNulls<Double>(size)
        val up = arrayOfNulls<Double>(size)
        val lob = arrayOfNulls<Double>(size)
        for (t in n - 1 until size) {
            val w = closes.subList(t - n + 1, t + 1)
            val m = w.average()
            val sd = sqrt(w.sumOf { (it - m) * (it - m) } / n)
            mid[t] = m; up[t] = m + dev * sd; lob[t] = m - dev * sd
        }
        return Triple(mid, up, lob)
    }

    private fun round1(v: Double) = Math.round(v * 10.0) / 10.0
    private fun round2(v: Double) = Math.round(v * 100.0) / 100.0
}
