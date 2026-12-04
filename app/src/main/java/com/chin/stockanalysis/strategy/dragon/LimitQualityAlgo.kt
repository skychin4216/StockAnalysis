package com.chin.stockanalysis.strategy.dragon

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.FirstLimitGate

/**
 * 首板质量打分（APK 镜像，2026-12-04）
 *
 * 口径与 PC `smalltools/first_limit/limit_quality.py` 完全一致，依据两个全市场回测：
 * ```
 * 首板前 MA20 连续 10 日不减（缓升）  fwd5 +0.38% 胜45.3%  → −2.5
 * 首板前 MA20 5 日上升（上行）        fwd5 −0.43% 胜42.2%  → −1.5
 * 首板前平淡/下行（plain）            fwd5 +1.48% 胜51.2%  → +3.0
 * 首板后 3 日良性震荡（不破实体+缩量+站MA5）              → +2.0
 * ```
 * 结论：**均线缓升后摸板不是可关注信号**，反而应减分；真正好的是长期平淡/下跌后的第一个涨停。
 *
 * 只影响雷达/选股排序分，不改变任何链路结构。
 */
object LimitQualityAlgo {

    const val W_PLAIN = 3.0
    const val W_MA_UP = -1.5
    const val W_SLOW_UP = -2.5
    const val W_BENIGN = 2.0

    /** 最近 [recent] 根内出现「首板」才给分；否则 0。 */
    fun delta(bars: List<DailySnapshotEntity>, code: String, recent: Int = 5): Double =
        info(bars, code, recent).first

    /** 返回 (delta, 标签列表)。 */
    fun info(bars: List<DailySnapshotEntity>, code: String, recent: Int = 5): Pair<Double, List<String>> {
        if (bars.size < 40) return 0.0 to emptyList()
        val lu = runCatching { FirstLimitGate.luFlags(bars, code) }.getOrNull() ?: return 0.0 to emptyList()
        val last = bars.lastIndex
        // 找最近一个首板：涨停且前 20 日无涨停
        var li = -1
        for (i in last downTo maxOf(20, last - recent)) {
            if (!lu[i]) continue
            var prior = false
            for (j in (i - 20) until i) {
                if (j >= 0 && lu[j]) { prior = true; break }
            }
            if (!prior) { li = i; break }
        }
        if (li < 0) return 0.0 to emptyList()

        val c = bars.map { it.close }
        if (c[li] <= 0.0) return 0.0 to emptyList()
        var tags = ArrayList<String>(2)
        var d = 0.0

        val maNow = ma(c, li, 20)
        val ma5 = ma(c, li - 5, 20)
        val maUp = maNow != null && ma5 != null && maNow > ma5
        var slow = maUp
        if (slow) {
            for (k in 0 until 10) {
                val a = ma(c, li - k, 20)
                val b = ma(c, li - k - 1, 20)
                if (a == null || b == null) { slow = false; break }
                if (a < b) { slow = false; break }
            }
        }
        if (slow) { d += W_SLOW_UP; tags.add("缓升首板(减)") }
        else if (maUp) { d += W_MA_UP; tags.add("均线上行首板(减)") }
        else { d += W_PLAIN; tags.add("plain首板(加)") }

        // 首板后 3 日良性震荡（需已有 4 根）
        if (li + 4 <= last) {
            val winLow = (li + 1..li + 3).minOf { bars[it].low }
            val winVol = (li + 1..li + 3).sumOf { bars[it].volume } / 3.0
            val m5 = ma(c, li + 3, 5)
            if (winLow >= c[li] * 0.96 && bars[li].volume > 0 && winVol <= bars[li].volume * 0.7 &&
                m5 != null && c[li + 3] >= m5
            ) { d += W_BENIGN; tags.add("良性震荡(加)") }
        }
        return d to tags
    }

    private fun ma(c: List<Double>, i: Int, n: Int): Double? {
        if (i < n - 1 || i >= c.size) return null
        var s = 0.0
        for (k in i - n + 1..i) s += c[k]
        return s / n
    }
}
