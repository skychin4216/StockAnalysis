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
 * 近 [LOOKBACK] 个交易日内出现过金叉、**当前仍红柱**、且收盘站上 MA20。
 * 回测（PC `smalltools/bt/macd_turn_bt.py`，2012-2026 全池 844 只 / 71,266 个金叉）：
 * ```
 * 全部金叉       n=71266  fwd5 +0.92% 胜47.0% PF1.52 | fwd10 PF1.65 | fwd20 PF1.85
 * +站上MA20      n=45265  fwd5 +1.00% 胜46.2% PF1.54 | fwd10 PF1.64 | fwd20 PF1.81
 * ```
 * 15 个年度无负值（最差 2018 +0.02%）。选「+站上MA20」档（略优且收敛数量：
 * 全池近5日命中 131 只 → 近3日+MA20 约 69 只）。
 */
object MacdTurnAlgo {

    const val LOOKBACK = 3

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

    fun eval(closes: List<Double>, lookback: Int = LOOKBACK): R {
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
        val lo = maxOf(1, last - lookback)
        for (i in last downTo lo) {
            if (hist[i] > 0 && hist[i - 1] <= 0) return R(true, last - i, hist[last], above)
        }
        return R(false, -1, hist[last], above)
    }

    /** 埋伏入池判定：近 [lookback] 日翻红 + 当前红柱 + 站上 MA20。 */
    fun hit(closes: List<Double>, lookback: Int = LOOKBACK): R =
        eval(closes, lookback).let { if (it.hit && it.aboveMa20) it else it.copy(hit = false, daysAgo = -1) }
}
