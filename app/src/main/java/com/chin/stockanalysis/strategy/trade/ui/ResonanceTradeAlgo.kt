package com.chin.stockanalysis.strategy.trade.ui

import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.TechBar

/**
 * 共振交易算法（2026-11-18）——PC smalltools/_resonance_trade.py 的 Kotlin 镜像，口径必须逐条一致。
 *
 * 解决用户 4 个根本问题：
 *  ① 信号确认日（图上圈）= raw 共振日；但**执行在次日开盘**（收盘确认信号，当天 low 买不到=未来函数）；
 *  ② 涨停/一字板买不到 → 次日开盘≥前收×阈值(主板9.5%/创业科创19.5%) 跳过；
 *  ③ 卖共振同样次日开盘卖，站 MA20 且次日不低开可延后 1 日（动态止盈）；
 *  ④ 个股历史「买共振→T+1开盘→卖共振/到期」均收益≤0 → 共振买入无效，不推荐。
 */
object ResonanceTradeAlgo {

    data class Entry(val ok: Boolean, val price: Double, val reason: String)
    data class Exit(val price: Double, val reason: String, val exitIdx: Int)

    private fun isStar(code: String) =
        code.startsWith("sh688") || code.startsWith("sh689") ||
            code.startsWith("sz300") || code.startsWith("sz301")
    // 2026-11-18 审查修：北交所 30% 涨停，不能误用主板 9.5%
    private fun limitPct(code: String) = when {
        code.startsWith("bj") -> 0.295
        isStar(code) -> 0.195
        else -> 0.095
    }

    /** 买共振确认日 idx → 次日开盘可执行买入。 */
    fun planEntry(bars: List<TechBar>, idx: Int, code: String): Entry {
        if (idx < 0 || idx + 1 >= bars.size) return Entry(false, 0.0, "信号在最后一根/无次日")
        val closeD = bars[idx].close.toDouble()
        val openNext = bars[idx + 1].open.toDouble()
        if (closeD <= 0 || openNext <= 0) return Entry(false, 0.0, "价格数据缺失")
        val lim = limitPct(code)
        if (openNext >= closeD * (1 + lim))
            return Entry(false, openNext, "次日开盘≥涨停阈值(${"%.1f".format(lim * 100)}%)：买不到")
        if (openNext >= closeD * 1.03)
            return Entry(true, openNext, "次日高开>3%：可买但警惕追高")
        return Entry(true, openNext, "次日开盘买入")
    }

    private fun ma(bars: List<TechBar>, endExclusive: Int, period: Int): Double {
        if (endExclusive - period < 0) return Double.NaN
        var s = 0.0
        for (i in endExclusive - period until endExclusive) s += bars[i].close.toDouble()
        return s / period
    }

    /** 卖共振确认日 sellIdx → 次日开盘卖；站MA20 且次日不低开可延后1日。 */
    fun planExit(bars: List<TechBar>, sellIdx: Int, code: String, trailing: Boolean = true): Exit? {
        val n = bars.size
        if (sellIdx < 0 || sellIdx + 1 >= n) return null
        fun nextOpen(i: Int): Double? = if (i + 1 < n) bars[i + 1].open.toDouble() else null
        var px = nextOpen(sellIdx) ?: return null
        var reason = "卖共振次日开盘卖出"
        var exitIdx = sellIdx + 1
        if (trailing) {
            // 2026-11-18 修未来函数：只在卖信号日收盘判「站MA20」就决定延后，
            // 执行价固定 open[sellIdx+2]，不偷看该开盘价做条件（旧版 nxt>=px 是 look-ahead）。
            val ma20 = ma(bars, sellIdx, 20)
            val closeSell = bars[sellIdx].close.toDouble()
            if (ma20.isFinite() && closeSell > ma20 && sellIdx + 2 < n) {
                val deferred = nextOpen(sellIdx + 1)
                if (deferred != null) {
                    px = deferred; exitIdx = sellIdx + 2
                    reason = "卖共振日站MA20→延后1日卖(动态止盈，收盘决策)"
                }
            }
        }
        return Exit(px, reason, exitIdx)
    }

    /** 个股历史共振买入有效性：返回 (均收益%, 胜率%, 笔数, 是否有效)。 */
    fun effectiveness(
        bars: List<TechBar>, buyMap: Map<Int, Int>, sellMap: Map<Int, Int>,
        code: String, minStrong: Int = 3, maxHold: Int = 10
    ): EffectiveResult {
        val sells = sellMap.filter { it.value >= minStrong }.keys.sorted()
        val rets = mutableListOf<Double>()
        for (b in buyMap.filter { it.value >= minStrong }.keys.sorted()) {
            val e = planEntry(bars, b, code)
            if (!e.ok || e.price <= 0) continue
            val s = sells.firstOrNull { it > b && it <= b + maxHold }
            val exitPx: Double
            if (s != null) {
                exitPx = planExit(bars, s, code, trailing = false)?.price ?: continue
            } else {
                val ei = minOf(b + maxHold, bars.size - 1)
                exitPx = bars[ei].close.toDouble()
            }
            if (exitPx <= 0) continue
            rets.add((exitPx - e.price) / e.price * 100.0)
        }
        if (rets.isEmpty()) return EffectiveResult(0.0, 0.0, 0, false)
        val avg = rets.average()
        val win = rets.count { it > 0 } * 100.0 / rets.size
        return EffectiveResult(avg, win, rets.size, avg > 0 && rets.size >= 2)
    }

    data class EffectiveResult(
        val avgPct: Double, val winPct: Double, val n: Int, val valid: Boolean
    )
}
