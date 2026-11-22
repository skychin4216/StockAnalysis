package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/** BB乖离率(BIAS6) = BIAS(6)乖离率, APK镜像 _huabao_bb.py. MA处BB=0, 不是BOLL. */
object HuabaoBB {
    data class Signal(val action: String, val reason: String, val strength: Int,
                      val bb: Double, val bbma: Double)

    private fun sma(v: List<Double>, p: Int): List<Double> {
        if (v.size < p) return List(v.size) { Double.NaN }
        val out = MutableList(v.size) { Double.NaN }
        var s = 0.0
        // NaN 按 0 处理，避免污染后续累计和（与 PC _huabao_bb.py 同口径）
        for (i in 0 until p) s += if (v[i].isNaN()) 0.0 else v[i]
        out[p - 1] = s / p
        for (i in p until v.size) {
            s += (if (v[i].isNaN()) 0.0 else v[i]) - (if (v[i - p].isNaN()) 0.0 else v[i - p])
            out[i] = s / p
        }
        return out
    }

    @JvmStatic
    fun signal(snaps: List<DailySnapshotEntity>, n: Int = 6, over: Double = 6.0): Signal {
        if (snaps.size < n + 10) return Signal("HOLD", "数据不足", 0, Double.NaN, Double.NaN)
        val c = snaps.filter { it.close > 0 }.map { it.close }
        if (c.size < n + 10) return Signal("HOLD", "数据不足", 0, Double.NaN, Double.NaN)
        val ma = sma(c, n)
        val bbList = c.indices.map { i ->
            if (ma[i].isNaN() || ma[i] == 0.0) Double.NaN else (c[i] - ma[i]) / ma[i] * 100
        }
        val bbma = sma(bbList, n)
        val t = c.size - 1
        if (bbList[t].isNaN() || bbList[t - 1].isNaN() || bbList[t - 2].isNaN()
            || bbma[t].isNaN() || bbma[t - 1].isNaN()) {
            return Signal("HOLD", "BB数据不足", 0, Double.NaN, Double.NaN)
        }
        val turnUp = bbList[t] > bbList[t - 1] && bbList[t - 1] <= bbList[t - 2]
        val turnDn = bbList[t] < bbList[t - 1] && bbList[t - 1] >= bbList[t - 2]
        val crossUp = bbList[t - 1] <= bbma[t - 1] && bbList[t] > bbma[t]
        val crossDn = bbList[t - 1] >= bbma[t - 1] && bbList[t] < bbma[t]
        val B = Math.round(bbList[t] * 10) / 10.0
        val BM = Math.round(bbma[t] * 10) / 10.0
        if (turnUp && bbList[t - 1] < -over) return Signal("BUY", "BB超卖拐头向上", 2, B, BM)
        if (turnUp && crossUp) return Signal("BUY", "BB拐头向上+上穿MA", 2, B, BM)
        if (turnUp || crossUp) return Signal("BUY", "BB拐头向上/金叉", 1, B, BM)
        if (turnDn && bbList[t - 1] > over) return Signal("SELL", "BB超买拐头向下", 2, B, BM)
        if (turnDn && crossDn) return Signal("SELL", "BB拐头向下+下穿MA", 2, B, BM)
        if (turnDn || crossDn) return Signal("SELL", "BB拐头向下/死叉", 1, B, BM)
        return Signal("HOLD", "BB无拐头", 0, B, BM)
    }
}
