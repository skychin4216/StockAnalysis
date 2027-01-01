package com.chin.stockanalysis.strategy.trade

/**
 * 持仓「冲高回落」提醒算法镜像（PC `smalltools/live/position_trail_alert.py`，手册 §331/§332）。
 *
 * 2026-12-31 用户口径：持有 ≥1 个交易日（建仓当天不发）、每票每日不限次，
 * 满足即提醒，仅按 600s 节流防刷屏；必须 PC 1m/3m/5m 分时因果判定：
 * 放量阳线拉升（3m斜率≥+0.6%、量比≥1.5）→ OBV 自峰回落 + BOLL %b 自上轨区拐头 +
 * 3m/5m 斜率转负 + 自峰值回撤 ≥1%，且峰值相对成本浮盈 ≥+2%。
 *
 * 纯计算、无未来函数；是否持有≥1交易日由调用方按 entered_date 判定。
 */
object PositionTrailAlert {
    const val MIN_HOLD_DAYS = 1
    const val ALERT_COOLDOWN_SEC = 600
    const val MIN_PEAK_PNL = 2.0
    const val MIN_PULLBACK = 1.0
    const val RALLY_SLOPE = 0.6
    const val RALLY_VR = 1.5
    const val TURN_SLOPE = -0.30

    data class Signal(val kind: String, val peak: Double, val pullbackPct: Double,
                      val peakPnlPct: Double, val slope3Pct: Double, val rallyT: String)

    fun canAlert(lastAlertEpochSec: Double, nowEpochSec: Double): Boolean =
        lastAlertEpochSec <= 0.0 || nowEpochSec - lastAlertEpochSec >= ALERT_COOLDOWN_SEC

    fun intradaySignal(barsIn: List<TTimingSplit.Bar>, cost: Double): Signal? {
        val bars = barsIn.filter { it.c > 0 }
        val n = bars.size
        if (n < 25 || cost <= 0) return null
        val cl = bars.map { it.c }
        val hi = bars.map { b -> if (b.h > 0) b.h else b.c }
        val vol = bars.map { maxOf(0.0, it.v) }
        val obv = DoubleArray(n)
        for (i in 1 until n)
            obv[i] = obv[i - 1] + (if (cl[i] > cl[i - 1]) vol[i] else if (cl[i] < cl[i - 1]) -vol[i] else 0.0)
        val pctb = DoubleArray(n)
        for (i in 0 until n) {
            val a = maxOf(0, i - 19)
            val w = cl.subList(a, i + 1)
            val mid = w.average()
            val sd = kotlin.math.sqrt(w.sumOf { (it - mid) * (it - mid) } / w.size)
            pctb[i] = if (sd > 0) (cl[i] - mid) / (2 * sd) * 100.0 else 0.0
        }
        val peaks = ArrayList<Int>()
        for (i in 12 until n - 4) {
            val slopeUp = (cl[i] / cl[i - 3] - 1.0) * 100.0
            val baseVol = vol.subList(i - 13, i - 3).average()
            val vr = if (baseVol > 0) vol[i] / baseVol else 0.0
            val rally = slopeUp >= RALLY_SLOPE && vr >= RALLY_VR && cl[i] >= cl[i - 1] &&
                hi[i] >= hi.subList(maxOf(0, i - 5), i).maxOrNull()!!
            if (rally && (peaks.isEmpty() || i - peaks.last() >= 6)) peaks.add(i)
        }
        if (peaks.isEmpty()) return null
        val px = cl.last()
        for (pi in peaks.indices.reversed()) {
            val k = peaks[pi]
            val peak = hi[k]
            if ((peak / cost - 1.0) * 100.0 < MIN_PEAK_PNL) continue
            val pull = (px / peak - 1.0) * 100.0
            if (pull > -MIN_PULLBACK) continue
            val end = minOf(n, k + 4)
            var obvPeak = obv[k]
            var pbPeak = pctb[k]
            for (j in k until end) {
                obvPeak = maxOf(obvPeak, obv[j])
                pbPeak = maxOf(pbPeak, pctb[j])
            }
            val obvTurn = obv[n - 1] < obvPeak
            val bbTurn = pbPeak > 30.0 && pctb[n - 1] < pbPeak - 8.0
            val slope3 = (cl[n - 1] / cl[n - 4] - 1.0) * 100.0
            val slope5 = (cl[n - 1] / cl[n - 6] - 1.0) * 100.0
            val slopeTurn = slope3 <= TURN_SLOPE || slope5 <= TURN_SLOPE
            if (obvTurn && bbTurn && slopeTurn) {
                return Signal("冲高回落(放量阳线→OBV/BB/斜率拐头)", peak,
                    pull, (peak / cost - 1.0) * 100.0, slope3, "")
            }
        }
        return null
    }
}
