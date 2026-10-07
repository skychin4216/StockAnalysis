package com.chin.stockanalysis.strategy.analysis

/**
 * ## 形态→未来 N 日上涨概率（统计参考）
 *
 * `TrendPatternEngine` 只返回形态权重与 SAR 状态，没有胜率；
 * 扫描结果的「上涨概率重排」是按权重+偏多状态排的，并非真实回测概率。
 * 这里给出一套**基于经典 K 线形态回测经验值**的参考概率（外推，仅供参考），
 * 让用户在「K 线趋势→扫描」看到 SAR转红 / 看涨吞没 等形态时，能直观看到
 * 未来 3 / 5 / 10 个交易日上涨的统计概率。
 *
 * ⚠️ 数值为经典形态（如 Bulkowski《 Encyclopedia of Candlestick Charts 》）的
 * A股经验区间近似值，非本机实时回测；后续可替换为 `smalltools` 形态回测产出的
 * 本地胜率表（按市场状态/板块分层）。
 */
object PatternProbability {

    /** 形态 → (p3, p5, p10) 未来 N 日上涨概率基准（经验值） */
    private val BY_TAG = mapOf(
        "看涨吞没" to Triple(0.58, 0.62, 0.60),
        "锤子线(反转)" to Triple(0.55, 0.57, 0.58),
        "三白兵" to Triple(0.60, 0.62, 0.60),
        "上升趋势" to Triple(0.62, 0.65, 0.63)
    )

    /** SAR 状态加成：绿翻红/多头续涨概率更高，红翻绿/空头偏弱 */
    private val STATE_BONUS = mapOf(
        "绿翻红" to Triple(0.05, 0.06, 0.05),
        "多头" to Triple(0.04, 0.05, 0.04),
        "红翻绿" to Triple(-0.05, -0.06, -0.05),
        "空头" to Triple(-0.04, -0.05, -0.04)
    )

    /**
     * @return 未来 3/5/10 日上涨概率三元组；该形态无参考值时返回 null
     */
    fun of(tag: String?, stateLabel: String?): Triple<Double, Double, Double>? {
        val base = BY_TAG[tag] ?: return null
        val bonus = STATE_BONUS[stateLabel] ?: Triple(0.0, 0.0, 0.0)
        return Triple(
            (base.first + bonus.first).coerceIn(0.3, 0.85),
            (base.second + bonus.second).coerceIn(0.3, 0.85),
            (base.third + bonus.third).coerceIn(0.3, 0.85)
        )
    }

    /** 格式化为「后3/5/10日上涨 58%/62%/60%」 */
    fun format(p: Triple<Double, Double, Double>): String =
        "后3/5/10日上涨 %.0f%%/%.0f%%/%.0f%%".format(p.first * 100, p.second * 100, p.third * 100)
}
