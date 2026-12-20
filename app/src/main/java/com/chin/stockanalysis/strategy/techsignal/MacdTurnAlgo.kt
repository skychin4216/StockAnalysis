package com.chin.stockanalysis.strategy.techsignal

/**
 * MACD「绿翻红」判定（2026-12-14 用户需求，APK 镜像端）。
 *
 * ## 定义（与 PC `smalltools/signals/macd_turn.py` **同式，改必须两端同改**）
 * 绿翻红 = MACD 柱 `HIST = (DIF − DEA) × 2` 由 **≤0 转 >0**，即 DIF 上穿 DEA（金叉）。
 * 参数用市场标准 **(12, 26, 9)**，EMA 递推首值取第 0 根（vnpy/talib 同式）。
 *
 * ⚠ 与 [TechSignalEngine] 里的 `MACD(6,13,9)「绿柱收缩=买」` **不是一回事**，不可混用。
 *
 * ## 入埋伏口径
 * 近 [LOOKBACK] 个交易日内出现过金叉、**当前仍红柱**、收盘站上 MA20、且**距 60 日高 ≤ [DROP60_MAX]%**（低位）。
 * 回测（PC `smalltools/bt/macd_turn_bt.py`，2012-2026 全池 844 只 / 71,266 个金叉）：
 * ```
 * 纯金叉          n=71256 收盘+0.92% 胜47.0% PF1.52 · 兑现≥3% 39.2% ≥5% 25.5%
 * +站上MA20       n=45254 收盘+1.00% 胜46.3% PF1.54 · 兑现≥3% 40.4% ≥5% 26.9%
 * +距60日高≤-20%  n=16787 收盘+1.17% 胜48.8% PF1.64 · 兑现≥3% 45.2% ≥5% 30.9%  ← 采用
 * 「金叉后没怎么涨」反而差（PF1.30）；首次翻红/红柱/量能/MA5 均无增量
 * ```
 * 2026-12-14 用户「69 只太多」→ 加低位闸后当天命中 59 → **9 只**。
 */
object MacdTurnAlgo {

    const val LOOKBACK = 3
    /** 低位闸：距 60 日最高收盘 ≤ −20%（回测唯一稳定提升项） */
    const val DROP60_MAX = -20.0

    data class R(
        val hit: Boolean,
        val daysAgo: Int,      // 0=今日金叉；-1=无信号
        val hist: Double,      // 当前 MACD 柱（红=正）
        val aboveMa20: Boolean // 收盘是否站上 MA20
    ) {
        /** 表格展示文本：今日金叉=「翻红」；否则「金叉D+n」 */
        fun text(): String = when {
            !hit -> ""
            daysAgo <= 0 -> "翻红"
            else -> "金叉D+$daysAgo"
        }
    }

    private fun ema(vals: List<Double>, n: Int): DoubleArray {
        val k = 2.0 / (n + 1)
        var v = if (vals.isEmpty()) 0.0 else vals[0]
        val out = DoubleArray(vals.size)
        for (i in vals.indices) {
            v = vals[i] * k + v * (1 - k)
            out[i] = v
        }
        return out
    }

    fun eval(closes: List<Double>, lookback: Int = LOOKBACK, drop60Max: Double? = null): R {
        val n = closes.size
        if (n < 37) return R(false, -1, 0.0, false)
        val ef = ema(closes, 12)
        val es = ema(closes, 26)
        val dif = DoubleArray(n) { ef[it] - es[it] }
        val dea = ema(dif.toList(), 9)
        val hist = DoubleArray(n) { (dif[it] - dea[it]) * 2.0 }
        val last = n - 1
        val ma20 = if (n >= 20) closes.subList(n - 20, n).average() else closes.average()
        val above = closes[last] > ma20
        if (hist[last] <= 0) return R(false, -1, hist[last], above)
        if (drop60Max != null) {
            val hi60 = if (n >= 60) closes.subList(n - 60, n).max() else closes.max()
            if (hi60 <= 0 || (closes[last] / hi60 - 1.0) * 100.0 > drop60Max) {
                return R(false, -1, hist[last], above)
            }
        }
        val lo = maxOf(1, last - lookback)
        for (i in last downTo lo) {
            if (hist[i] > 0 && hist[i - 1] <= 0) return R(true, last - i, hist[last], above)
        }
        return R(false, -1, hist[last], above)
    }

    /** 埋伏入池判定：近 [lookback] 日翻红 + 当前红柱 + 站上 MA20 + 低位（距60日高 ≤ [DROP60_MAX]%）。 */
    fun hit(closes: List<Double>, lookback: Int = LOOKBACK,
            drop60Max: Double? = DROP60_MAX): R =
        eval(closes, lookback, drop60Max).let {
            if (it.hit && it.aboveMa20) it else it.copy(hit = false, daysAgo = -1)
        }
}
