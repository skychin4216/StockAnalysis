package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * WBO 主战场核心判据 — PC _wave_main_battle.py / _wave_system_bt.py 的 Kotlin 镜像（2026-11-26）。
 * 单一事实源的本地实现：APK 用同一份算法，不依赖 PC 推送候选。
 *
 * 买 = 底分型(缠论3根/分形5根/ZigZag5%) + BB/OBV 谷拐上（近2日内）
 * 卖 = 顶分型 + BB/OBV 峰拐下（近2日内）
 */
object WboCore {

    /** 缠论3根底/顶分型（确认滞后1根）。 */
    fun chan3(h: List<Double>, l: List<Double>): Pair<Set<Int>, Set<Int>> {
        val tr = mutableSetOf<Int>(); val pk = mutableSetOf<Int>()
        for (i in 1 until l.size - 1) {
            if (l[i] < l[i - 1] && l[i] <= l[i + 1]) tr.add(i)
            if (h[i] > h[i - 1] && h[i] >= h[i + 1]) pk.add(i)
        }
        return tr to pk
    }

    /** Bill Williams 分形5根（确认滞后2根）。 */
    fun fractal5(h: List<Double>, l: List<Double>): Pair<Set<Int>, Set<Int>> {
        val tr = mutableSetOf<Int>(); val pk = mutableSetOf<Int>()
        for (i in 2 until l.size - 2) {
            if (l[i] < minOf(l[i-2], l[i-1], l[i+1], l[i+2])) tr.add(i)
            if (h[i] > maxOf(h[i-2], h[i-1], h[i+1], h[i+2])) pk.add(i)
        }
        return tr to pk
    }

    /** ZigZag 5% 反转阈值（简化）。 */
    fun zigzag(h: List<Double>, l: List<Double>, threshold: Double = 5.0): Pair<Set<Int>, Set<Int>> {
        val tr = mutableSetOf<Int>(); val pk = mutableSetOf<Int>()
        if (h.isEmpty()) return tr to pk
        var direction = 0
        var extI = 0
        var extV = l[0]
        for (i in 1 until h.size) {
            if (direction >= 0 && h[i] > h[extI]) { extI = i; extV = h[i] }
            else if (direction <= 0 && l[i] < l[extI]) { extI = i; extV = l[i] }
            if (direction >= 0 && extV > 0 && (extV - l[i]) / extV * 100 >= threshold) {
                pk.add(extI); direction = -1; extI = i; extV = l[i]
            } else if (direction <= 0 && extV > 0 && (h[i] - extV) / extV * 100 >= threshold) {
                tr.add(extI); direction = 1; extI = i; extV = h[i]
            }
        }
        return tr to pk
    }

    /** BB/OBV 谷拐上买 / 峰拐下卖（镜像 build_turn_maps）。 */
    fun turnMaps(bars: List<DailySnapshotEntity>): Pair<Set<Int>, Set<Int>> {
        val c = bars.map { it.close.toDouble() }
        val v = bars.map { it.volume.toDouble() }
        val n = c.size
        val buy = mutableSetOf<Int>(); val sell = mutableSetOf<Int>()
        val obv = DoubleArray(n)
        for (t in 1 until n) {
            obv[t] = obv[t-1] + when {
                c[t] > c[t-1] -> v[t]
                c[t] < c[t-1] -> -v[t]
                else -> 0.0
            }
        }
        val pb = arrayOfNulls<Double>(n)
        for (t in 19 until n) {
            val w = c.subList(t-19, t+1)
            val m = w.average()
            val sd = sqrt(w.sumOf { (it-m)*(it-m) } / 20.0)
            if (sd > 1e-9) pb[t] = (c[t] - (m-2*sd)) / (4*sd) * 100.0
        }
        for (t in 22 until n) {
            val win = (max(0,t-6)..t).mapNotNull { pb[it] }
            if (pb[t-1] != null && pb[t] != null && win.isNotEmpty()) {
                if (pb[t-2] != null && pb[t-1]!! <= win.minOrNull()!! &&
                    pb[t]!! > pb[t-1]!! && pb[t]!! <= 35) buy.add(t)
                if (pb[t-2] != null && pb[t-1]!! >= win.maxOrNull()!! &&
                    pb[t]!! < pb[t-1]!! && pb[t]!! >= 65) sell.add(t)
            }
            val obvWin = obv.slice(max(0,t-6)..t)
            if (obv[t-1] <= obvWin.minOrNull()!! && obv[t] > obv[t-1] &&
                obv[t] < obv.slice(t-19..t).average()) buy.add(t)
            if (obv[t-1] >= obvWin.maxOrNull()!! && obv[t] < obv[t-1] &&
                obv[t] > obv.slice(t-19..t).average()) sell.add(t)
        }
        return buy to sell
    }

    /** 形态判定：scheme = A(缠论3) / B(分形5) / C(ZigZag5)。 */
    private fun shapes(bars: List<DailySnapshotEntity>, scheme: String): Pair<Set<Int>, Set<Int>> {
        val h = bars.map { if (it.high > 0) it.high.toDouble() else it.close.toDouble() }
        val l = bars.map { if (it.low > 0) it.low.toDouble() else it.close.toDouble() }
        return when (scheme) {
            "B" -> fractal5(h, l)
            "C" -> zigzag(h, l)
            else -> chan3(h, l)
        }
    }

    /** 买点：波谷形态(近2根) + 谷拐上(当日)。 */
    fun isBuy(bars: List<DailySnapshotEntity>, i: Int = bars.size-1, scheme: String = "A"): Boolean {
        if (i < 30 || i >= bars.size) return false
        val (tr, _) = shapes(bars, scheme)
        if (!((maxOf(0, i-2)..i).any { tr.contains(it) })) return false
        val (buyTurn, _) = turnMaps(bars)
        return buyTurn.contains(i)
    }

    /** 卖点：波峰形态(近2根) + 峰拐下(近2根)。 */
    fun isSell(bars: List<DailySnapshotEntity>, i: Int = bars.size-1, scheme: String = "A"): Boolean {
        if (i < 30 || i >= bars.size) return false
        val (_, pk) = shapes(bars, scheme)
        if (!((maxOf(0, i-2)..i).any { pk.contains(it) })) return false
        val (_, sellTurn) = turnMaps(bars)
        return (maxOf(0, i-2)..i).any { sellTurn.contains(it) }
    }

    /** 标记：C=ZigZag陡拐 / B=分形突破 / A=缠论谷拐。 */
    fun mark(bars: List<DailySnapshotEntity>, i: Int = bars.size-1): String = when {
        isBuy(bars, i, "C") -> "⚡C·ZigZag陡拐"
        isBuy(bars, i, "B") -> "📈B·分形突破"
        isBuy(bars, i, "A") -> "▲A·缠论谷拐"
        isSell(bars, i, "A") -> "🔻主战场卖"
        else -> ""
    }
}
