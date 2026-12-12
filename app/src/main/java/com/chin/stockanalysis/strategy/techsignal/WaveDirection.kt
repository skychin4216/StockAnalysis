package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlin.math.sqrt

/**
 * Wave 双向波段判定（APK 镜像，2026-11-25）。
 * 判据/参数/字段与 PC smalltools/_wave_direction.py 完全一致：
 * - wave 向上：高抛留 3 成做 T；
 * - wave 向下：BB/OBV 谷拐上低吸、峰拐下先卖（不会做 T 时）。
 */
object WaveDirection {
    const val UP = "UP"
    const val DOWN = "DOWN"
    const val FLAT = "FLAT"
    const val TURN_BUY = 1
    const val TURN_SELL = -1
    const val TURN_NONE = 0
    const val KEEP_RATIO_ON_UP = 0.30

    data class State(
        val dir: String,
        val bbTurn: Int,
        val obvTurn: Int,
        val action: String,
        val keepRatio: Double,
        val why: String
    )

    private fun sma(v: List<Double>, n: Int): Double? =
        if (v.size >= n) v.takeLast(n).average() else null

    fun direction(c: List<Double>, i: Int, n: Int = 10, span: Int = 5): String {
        if (i < n + span || i >= c.size) return FLAT
        val ma = sma(c.subList(i - n + 1, i + 1), n) ?: return FLAT
        val mp = sma(c.subList(i - n + 1 - span, i + 1 - span), n) ?: return FLAT
        return when {
            c[i] > ma && ma > mp -> UP
            c[i] < ma && ma < mp -> DOWN
            else -> FLAT
        }
    }

    fun turnOf(s: List<Double>, i: Int, win: Int = 5, lo: Double? = null, hi: Double? = null): Int {
        if (i < 2 || i >= s.size) return TURN_NONE
        val hist = s.subList(maxOf(0, i - 1 - win), i)
        val b = s[i - 1]
        val d = s[i]
        return when {
            b <= (hist.minOrNull() ?: b) && d > b && (lo == null || d <= lo) -> TURN_BUY
            b >= (hist.maxOrNull() ?: b) && d < b && (hi == null || d >= hi) -> TURN_SELL
            else -> TURN_NONE
        }
    }

    private fun obvAt(c: List<Double>, v: List<Double>, i: Int): List<Double> {
        val out = MutableList(i + 1) { 0.0 }
        for (k in 1..i) {
            out[k] = when {
                c[k] > c[k - 1] -> out[k - 1] + v[k]
                c[k] < c[k - 1] -> out[k - 1] - v[k]
                else -> out[k - 1]
            }
        }
        return out
    }

    private fun percentB(c: List<Double>, i: Int, n: Int = 20, k: Int = 2): Double? {
        if (i < n - 1 || i >= c.size) return null
        val w = c.subList(i - n + 1, i + 1)
        val ma = w.average()
        val sd = sqrt(w.sumOf { (it - ma) * (it - ma) } / w.size)
        return if (sd > 1e-9) (c[i] - (ma - k * sd)) / (2 * k * sd) * 100.0 else 50.0
    }

    fun state(bars: List<DailySnapshotEntity>, idx: Int? = null): State {
        if (bars.size < 30) {
            return State(FLAT, TURN_NONE, TURN_NONE, "HOLD", 0.0, "数据不足")
        }
        val i = idx ?: (bars.size - 1)
        if (i >= bars.size || i < 30) {
            return State(FLAT, TURN_NONE, TURN_NONE, "HOLD", 0.0, "数据不足")
        }
        val c = bars.take(i + 1).map { it.close }
        val v = bars.take(i + 1).map { (it.volume ?: 0).toDouble() }
        val d = direction(c, i)
        val pb = (maxOf(19, i - 30)..i).mapNotNull { percentB(c, it) }
        // BB 位置约束：谷拐上须在低位 %B<=35，峰拐下须在高位 %B>=65
        val bbTurn = turnOf(pb, pb.size - 1, lo = 35.0, hi = 65.0)
        // OBV 相对位置：谷拐上须在 20 日均线下方，峰拐下须在上方
        val ov = obvAt(c, v, i)
        val obvRaw = turnOf(ov, i)
        val ovMa = if (ov.size >= 20) ov.takeLast(20).average() else null
        val obvTurn = when {
            obvRaw == TURN_BUY && ovMa != null && ov[i] < ovMa -> TURN_BUY
            obvRaw == TURN_SELL && ovMa != null && ov[i] > ovMa -> TURN_SELL
            else -> TURN_NONE
        }
        val bbName = if (bbTurn == TURN_BUY || bbTurn == TURN_SELL) "BB" else "OBV"
        return when {
            d == DOWN && (bbTurn == TURN_BUY || obvTurn == TURN_BUY) ->
                State(d, bbTurn, obvTurn, "LOW_BUY", 0.0, "下行波段·${bbName}拐上→低吸")
            d == DOWN && (bbTurn == TURN_SELL || obvTurn == TURN_SELL) ->
                State(d, bbTurn, obvTurn, "T_SELL", 0.5, "下行波段·${bbName}拐下→不会做T先卖一半")
            d == UP && (bbTurn == TURN_SELL || obvTurn == TURN_SELL) ->
                State(d, bbTurn, obvTurn, "HIGH_SELL_KEEP", KEEP_RATIO_ON_UP,
                    "上行波段·${bbName}拐下→高抛留3成做T")
            d == UP && (bbTurn == TURN_BUY || obvTurn == TURN_BUY) ->
                State(d, bbTurn, obvTurn, "T_BUY_BACK", 0.0, "上行波段·${bbName}拐上→回补")
            else -> State(d, bbTurn, obvTurn, "HOLD", 0.0, "$d·无拐头确认")
        }
    }
}
