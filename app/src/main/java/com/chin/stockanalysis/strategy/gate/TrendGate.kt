package com.chin.stockanalysis.strategy.gate

import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.TechBar

/**
 * 趋势必要条件闸（2026-11-17 用户口径）：共振埋伏只接受「趋势不是持续下跌」的票。
 *
 * 背景：剑桥科技这类不断下移的股票，虽在最低位出现买共振、次日高位可卖，但整体价格中枢持续下移，
 * 按共振买风险极大。用户要求把趋势作为必要条件，且不要求苛刻的 5 日线（对下跌趋势选股不友好）。
 *
 * 判定（2026-11-18 改为 MA10 必要条件，回测验证最优档）：
 *  必要条件：收盘站上 MA10（×0.995 容差）且 MA10 不下行（≥3日前×0.999）；
 *  破 MA10 或 MA10 下行 → 拒绝（剔除连续下跌创新低票）。
 *  MA20 只用于标签细化（多头/走平），不再一票否决。不用 MA5（太苛刻）。
 *
 * 与 PC smalltools/_trend_gate.py 同口径，修改必须双端同步。
 */
object TrendGate {

    data class Result(val pass: Boolean, val label: String, val ma20Up: Boolean, val aboveMa20: Boolean)

    /** 用与技术页同源的 bars（open 已兜底）判定。数据不足时保守放行（不误杀）。 */
    fun evaluate(bars: List<TechBar>): Result {
        if (bars.size < 25) return Result(true, "趋势数据不足·放行", false, false)
        val c = bars.map { it.close.toDouble() }
        fun ma(endExclusive: Int, n: Int): Double {
            if (endExclusive - n < 0) return Double.NaN
            var s = 0.0
            for (i in endExclusive - n until endExclusive) s += c[i]
            return s / n
        }
        val ma10 = ma(c.size, 10)
        val prevMa10 = ma(c.size - 3, 10)
        val ma20 = ma(c.size, 20)
        val prevMa20 = ma(c.size - 5, 20)
        if (ma20.isNaN() || prevMa20.isNaN() || ma20 <= 0) return Result(true, "趋势数据不足·放行", false, false)
        val ma20Up = ma20 > prevMa20 * 1.001          // 上行（0.1% 容差，走平略升也算）
        val close = c.last()
        val aboveMa20 = close > ma20
        // 2026-11-18 用户口径④：回测证明 MA10 档最优（稳健均+0.45%/胜率42.5%/盈亏比1.77），
        // 且能剔除剑桥科技这类「连续下跌/股价创新低」票。MA10 作**必要条件**：
        // 收盘必须站上 MA10 且 MA10 不下行；MA5 太苛刻不用（用户明确反对）。
        val ma10Ok = ma10.isFinite() && prevMa10.isFinite() &&
            close >= ma10 * 0.995 && ma10 >= prevMa10 * 0.999
        val pass = when {
            !ma10Ok -> false                            // 破 MA10 或 MA10 下行 = 下跌趋势，拒绝
            ma20Up && aboveMa20 -> true                 // 站上MA10 + MA20多头 = 最强
            ma20Up || aboveMa20 -> true                 // 站上MA10 + 中轨不坏
            else -> ma10Ok                              // 只要站上不下行的MA10即放行（回测最优档）
        }
        val label = when {
            ma20Up && aboveMa20 -> "站上MA10·MA20多头"
            ma20Up -> "站上MA10·MA20走平向上"
            !ma10Ok -> "破MA10/MA10下行·下跌趋势"
            else -> "站上MA10·有支撑"
        }
        return Result(pass, label, ma20Up, aboveMa20)
    }

    /**
     * 2026-11-20：经典上升趋势（多头排列）单一事实源——供技术扫描页详情列 + 共振信号共用。
     * 判据：MA5>MA10>MA20>MA60 且 收盘>MA5 且 MA20 上行。
     * 数据不足（<60根）返回 false（不误报）。与 PC _trend_gate.classic_uptrend 同口径。
     */
    fun classicUptrend(bars: List<TechBar>): Boolean {
        if (bars.size < 60) return false
        val c = bars.map { it.close.toDouble() }
        fun ma(n: Int) = (c.size - n until c.size).sumOf { c[it] } / n
        val m5 = ma(5); val m10 = ma(10); val m20 = ma(20); val m60 = ma(60)
        val prevM20 = (c.size - 5 - 20 until c.size - 5).sumOf { c[it] } / 20.0
        return m5 > m10 && m10 > m20 && m20 > m60 && c.last() > m5 && m20 > prevM20
    }

    /** 经典上升趋势的文案（扫描页详情列用）。 */
    fun trendLabel(bars: List<TechBar>): String = when {
        classicUptrend(bars) -> "经典多头排列（MA5>10>20>60）"
        else -> evaluate(bars).label
    }
}
