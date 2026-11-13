package com.chin.stockanalysis.strategy.analysis

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * ## K 线趋势识别引擎（扫描 / 个股详情 / AI精选闸门 三处共用）
 *
 * 输入要求：**时间正序**（旧 → 新）的日K列表。
 *
 * 2026-11-12 修「保利发展连跌两天却标绿翻红」严重 bug：
 * - 旧状态机用「近 3 根内**任意一次** MA5 上穿 MA20」，且优先级压倒最新一根的空头判定
 *   → 三天前金叉、后两天连跌仍输出「绿翻红」；crossedDown 同时命中时还被吞掉。
 * - `ma(20, idx)` 在窗口不足 20 根时用「累计均值」冒充 MA20，系统性制造虚假金叉。
 * - 扫描评分给「绿翻红」+100（全表最高），把下跌票顶到第一名，直接影响选股判断。
 *
 * 现口径：**以最新一根 MA5/MA20 与收盘位置为准**；「翻红/翻绿」只标注最新一根刚发生的
 * 交叉；最新收盘转跌且跌破 MA5 一律看空；MA 窗口不足返回 NaN，绝不做近似。
 * 状态机抽成 [stateOf] 单一事实源，[match] 与 [isBullish] 共用（旧 isBullish 依赖
 * match 返回 null 时恒判 false，也是错的）。
 */
object TrendPatternEngine {

    /** 识别结果：cat/tag 与趋势图谱分类对齐；weight 为形态权重；stateLabel/stateBull 为趋势状态 */
    data class Match(
        val cat: String,
        val tag: String,
        val weight: Int,
        val stateLabel: String? = null,
        val stateBull: Boolean = false
    )

    data class State(val label: String, val bull: Boolean)

    /** 趋势状态单一事实源。 */
    fun stateOf(ascCandles: List<DailySnapshotEntity>): State {
        if (ascCandles.size < 20) return State("数据不足", false)
        // 多取 4 根，保证 ma(20, lastIdx-1) 有完整 20 根窗口
        val k = ascCandles.takeLast(minOf(24, ascCandles.size))
        val n = k.size - 1
        fun ma(period: Int, idx: Int): Double {
            val from = idx - period + 1
            if (from < 0) return Double.NaN
            return k.subList(from, idx + 1).map { it.close }.average()
        }
        val m5 = ma(5, n)
        val m20 = ma(20, n)
        val p5 = ma(5, n - 1)
        val p20 = ma(20, n - 1)
        val last = k[n]
        val prev = k[n - 1]
        val falling = last.close < prev.close
        val lastBarBull = m5 > m20 && last.close > m5
        val lastBarBear = m5 < m20 && last.close < m5
        val canCross = !p5.isNaN() && !p20.isNaN() && !m5.isNaN() && !m20.isNaN()
        val justUp = canCross && p5 <= p20 && m5 > m20
        val justDown = canCross && p5 >= p20 && m5 < m20

        return when {
            // 核心修复：最新一根已跌破 MA5 → 无论三天前是否金叉，一律看空
            lastBarBear -> State(if (justDown) "红翻绿" else "空头", false)
            falling && m5 < m20 -> State("空头", false)
            justDown -> State("红翻绿", false)
            justUp && !falling && lastBarBull -> State("绿翻红", true)
            lastBarBull -> State("多头", true)
            m5 >= m20 && !falling -> State("多头", true)
            else -> State("空头", false)
        }
    }

    /** 识别最近 20 根 K 线的形态 + 趋势状态。 */
    fun match(ascCandles: List<DailySnapshotEntity>): Match? {
        if (ascCandles.size < 20) return null
        val k = ascCandles.takeLast(20)
        val last = k.last()
        val st = stateOf(ascCandles)
        val stateLabel: String? = st.label
        val stateBull = st.bull
        val bearishState = stateLabel == "红翻绿" || stateLabel == "空头"
        val m5 = k.takeLast(5).map { it.close }.average()
        val m20 = k.map { it.close }.average()

        // 三白兵：最近3根均阳线且收盘依次抬高（权重 3）
        val last3 = k.takeLast(3)
        if (last3.size == 3 && last3.all { it.close > it.open } &&
            last3[0].close < last3[1].close && last3[1].close < last3[2].close
        ) return Match("three", "三白兵", 3, stateLabel, stateBull)

        // 看涨吞没：前阴后阳，阳线实体吞没前阴实体（权重 2）
        val prev = k[k.size - 2]
        if (prev.close < prev.open && last.close > last.open &&
            last.close >= prev.open && last.open <= prev.close
        ) return Match("two", "看涨吞没", 2, stateLabel, stateBull)

        // 锤子线：下影线 >= 2 倍实体，收盘偏强（低权重 1：空头状态下拦截）
        val body = Math.abs(last.close - last.open)
        val lower = Math.min(last.close, last.open) - last.low
        if (body > 0 && lower >= 2 * body && last.close >= last.open) {
            if (bearishState) return null
            return Match("single", "锤子线(反转)", 1, stateLabel, stateBull)
        }

        // 上升趋势：MA5 > MA20 且收盘站上 MA5（权重 3）
        if (m5 > m20 && last.close > m5) {
            return Match("trend", "上升趋势", 3, stateLabel, stateBull)
        }

        return null
    }

    /** 便捷：仅判断当前趋势状态是否偏多（不再依赖 match 是否命中形态）。 */
    fun isBullish(ascCandles: List<DailySnapshotEntity>): Boolean = stateOf(ascCandles).bull
}
