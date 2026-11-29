package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlin.math.max
import kotlin.math.min

/**
 * 中长线五维信号打分 + 分级仓位（2026-11-29 §130）。
 * APK 镜像 PC smalltools/_position_signal.py（双端单一口径，用户定规：APK 必须同步 PC）。
 *
 * T趋势 / M动能 / V量能 / P位置 / W形态，各 -2~+2，S∈[-10,+10]。
 * 硬信号（wave峰拐卖/吊灯破位/硬止损-12%）优先于打分。
 * 档位 A4加仓 / A3满仓 / A2减1/3 / A1减1/2 / A0清仓 / A5回补。
 */
object PositionSignal {

    data class Grade(val code: String, val targetRatio: Double, val action: String)

    private fun sma(x: List<Double>, n: Int): Double =
        if (x.size >= n) x.takeLast(n).average() else if (x.isNotEmpty()) x.average() else 0.0

    private fun rsi(c: List<Double>, n: Int = 14): Double {
        if (c.size < n + 1) return 50.0
        var g = 0.0; var l = 0.0
        for (k in c.size - n until c.size) {
            g += max(c[k] - c[k - 1], 0.0); l += max(c[k - 1] - c[k], 0.0)
        }
        return if (g + l > 0) 100 * g / (g + l) else 50.0
    }

    private fun kdjJ(h: List<Double>, l: List<Double>, c: List<Double>, n: Int = 9): Double {
        var k = 50.0; var d = 50.0
        for (t in n - 1 until c.size) {
            val hh = h.subList(t - n + 1, t + 1).maxOrNull() ?: continue
            val ll = l.subList(t - n + 1, t + 1).minOrNull() ?: continue
            val rsv = if (hh > ll) (c[t] - ll) / (hh - ll) * 100 else 50.0
            k = (2 * k + rsv) / 3; d = (2 * d + k) / 3
        }
        return 3 * k - 2 * d
    }

    private fun macdDif(c: List<Double>, fast: Int = 12, slow: Int = 26): Double {
        if (c.size < slow) return 0.0
        fun ema(v: List<Double>, n: Int): Double {
            val k = 2.0 / (n + 1); var e = v[0]
            for (x in v.drop(1)) e = x * k + e * (1 - k)
            return e
        }
        return ema(c.takeLast(slow), fast) - ema(c, slow)
    }

    private fun obvTurnDown(c: List<Double>, v: List<Double>, i: Int): Boolean {
        if (i < 30) return false
        val obv = DoubleArray(i + 1)
        for (t in 1..i) obv[t] = obv[t - 1] + when {
            c[t] > c[t - 1] -> v[t]
            c[t] < c[t - 1] -> -v[t]
            else -> 0.0
        }
        val win = (max(0, i - 6)..i).map { obv[it] }
        return obv[i - 1] >= (win.maxOrNull() ?: 0.0) && obv[i] < obv[i - 1]
    }

    private fun pb(c: List<Double>, n: Int = 20): Double {
        if (c.size < n) return 50.0
        val w = c.takeLast(n); val hi = w.maxOrNull() ?: return 50.0; val lo = w.minOrNull() ?: return 50.0
        return if (hi > lo) (c.last() - lo) / (hi - lo) * 100 else 50.0
    }

    private fun atr(h: List<Double>, l: List<Double>, n: Int = 14): Double =
        if (h.size < n) 0.0 else (h.size - n until h.size).sumOf { h[it] - l[it] } / n

    /** 返回 (S, dims, hardFlags)。peak=持仓期最高价（吊灯用）。 */
    fun scoreSnapshot(bars: List<DailySnapshotEntity>, peak: Double? = null): Triple<Int, Map<String, Int>, List<String>> {
        if (bars.size < 60) return Triple(0, emptyMap(), emptyList())
        val c = bars.map { it.close.toDouble() }
        val h = bars.map { it.high.toDouble() }
        val l = bars.map { it.low.toDouble() }
        val v = bars.map { it.volume.toDouble() }
        val i = c.lastIndex
        val ma5 = sma(c, 5); val ma10 = sma(c, 10); val ma20 = sma(c, 20); val ma60 = sma(c, 60)
        val ma20Prev = if (c.size >= 25) sma(c.dropLast(5), 20) else ma20
        val dif = macdDif(c)
        val j = kdjJ(h, l, c); val rv = rsi(c)
        val amt20 = v.takeLast(20).average(); val amt = if (amt20 > 0) v[i] / amt20 else 1.0
        val pbv = pb(c)
        val hi60 = h.takeLast(60).maxOrNull() ?: 0.0
        val pos60 = if (hi60 > 0) c[i] / hi60 - 1 else 0.0
        val T = when {
            ma5 > ma10 && ma10 > ma20 && ma20 > ma60 && ma20 > ma20Prev && dif > 0 -> 2
            ma20 < ma20Prev && c[i] < ma20 && dif < 0 -> -2
            else -> 0
        }
        val M = when {
            j < 20 && rv < 35 && T >= 0 -> 2
            j > 100 || rv > 70 -> -2
            else -> 0
        }
        val chg = if (i > 0) (c[i] / c[i - 1] - 1) * 100 else 0.0
        val V = when {
            (amt > 1.5 && chg < 1) || obvTurnDown(c, v, i) -> -2
            amt in 1.0..1.5 && T >= 0 -> 2
            else -> 0
        }
        val P = when {
            pbv <= 35 && pos60 < 0 -> 2
            pbv >= 65 && pos60 >= 0.2 -> -2
            else -> 0
        }
        val hard = mutableListOf<String>()
        val W = when {
            WboCore.isSell(bars) -> { hard.add("WAVE_PEAK_SELL"); 0 }
            WboCore.isBuy(bars, scheme = "B") -> 2
            else -> 0
        }
        val a = atr(h, l)
        if (peak != null && a > 0 && c[i] < peak - 2 * a) hard.add("CHANDELIER_BREAK")
        val S = T + M + V + P + W
        return Triple(S, mapOf("T" to T, "M" to M, "V" to V, "P" to P, "W" to W), hard)
    }

    /** 分级仓位。pullback=自高点回撤(负数)，holdDays 保留参数供后续时间衰减。 */
    fun grade(S: Int, dims: Map<String, Int>, hard: List<String>, pullback: Double? = null,
              holdDays: Int = 0, period: String = "MID"): Grade {
        if (hard.any { it == "WAVE_PEAK_SELL" || it == "CHANDELIER_BREAK" })
            return Grade("A0", 0.0, "硬信号清仓（${hard.joinToString("/")}）")
        if ((period == "LONG" || period == "MID") && pullback != null && pullback <= -12)
            return Grade("A0", 0.0, "中长线硬止损-12%")
        if (S >= 4) {
            if (pullback != null && pullback in -3.5..-2.5)
                return Grade("A4", 1.5, "正金字塔加仓第1笔(回撤-3%,40%预留)")
            if (pullback != null && pullback in -6.5..-5.5)
                return Grade("A4", 1.5, "正金字塔加仓第2笔(回撤-6%,60%预留)")
        }
        if (S >= 3 && (dims["T"] ?: 0) >= 1) return Grade("A3", 1.0, "强趋势满仓持有+吊灯保护")
        if (S >= 0) return Grade("A2", 0.667, "信号中性/趋弱→减1/3")
        if (S >= -3) return Grade("A1", 0.5, "破MA20/OBV峰拐→减1/2")
        if ((dims["V"] ?: 0) < 0 && (dims["P"] ?: 0) > 0)
            return Grade("A5", 1.0, "谷拐修复→分两笔回补")
        return Grade("A1", 0.5, "弱势→减1/2")
    }
}
