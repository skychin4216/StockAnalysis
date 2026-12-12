package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.stock.database.StockDatabase

/**
 * 合成大盘态（2026-10-24）：把 上证 / 深证成指 / 科创50 / 创业板指 四个核心指数的行情阶段
 * （[MarketRegime]）加权投票，得到「全市场状态」，作为大盘层统一真相源。
 *
 * 解决的问题：选股/ETF 门控此前口径分裂——有的看沪深300、有的看上证、有的看 tripleVote，
 * 缺少一个把四大指数综合起来的权威大盘态。本对象统一产出，供：
 *   - 个股选股 Gating（系统性急杀 CRASH 时封禁趋势跟随）
 *   - ETF 选股门控（替代只看沪深300）
 *   - ETF 顺势偏好（领涨指数 → 对应代表性 ETF）
 *
 * 回调兜底：指数数据缺失时各指数按 OSCILLATION 处理，合成态退回中性，调用方应有自己的保守兜底。
 */
object MarketComposite {

    /** 各指数权重（沪深深市主板权重高，科创/创业板偏小）。 */
    private val WEIGHTS = mapOf(
        MarketTrendGuard.INDEX_SH to 1.0,
        MarketTrendGuard.INDEX_SZ to 1.0,
        MarketTrendGuard.INDEX_GEM to 0.8,
        MarketTrendGuard.INDEX_STAR to 0.7
    )

    private fun score(r: MarketRegime): Double = when (r) {
        MarketRegime.UPTREND -> 1.0
        MarketRegime.OSCILLATION -> 0.0
        MarketRegime.DOWNTREND -> -1.0
        MarketRegime.CRASH -> -2.0
    }

    /** 各核心指数 → 行情阶段（读取本地日K；数据不足按 OSCILLATION）。 */
    suspend fun regimes(db: StockDatabase): Map<String, MarketRegime> {
        val out = mutableMapOf<String, MarketRegime>()
        for (idx in MarketTrendGuard.ALL_INDICES) {
            val snaps = try {
                db.dailySnapshotDao().getByCode(idx, 120).sortedBy { it.date }
            } catch (_: Exception) { emptyList() }
            out[idx] = if (snaps.size >= 5) MarketTrendGuard.regimeOf(snaps) else MarketRegime.OSCILLATION
        }
        return out
    }

    /**
     * 合成全市场态：
     * - 任一个「大盘宽基」（上证/深证成指）处于 CRASH → 整体 CRASH（系统性急杀）。
     * - 否则按加权 score：≥0.5 UPTREND；≤-0.5 DOWNTREND；其余 OSCILLATION。
     */
    suspend fun compositeRegime(db: StockDatabase): MarketRegime {
        val rs = regimes(db)
        val broad = listOf(MarketTrendGuard.INDEX_SH, MarketTrendGuard.INDEX_SZ)
        if (broad.any { rs[it] == MarketRegime.CRASH }) return MarketRegime.CRASH
        var num = 0.0; var den = 0.0
        for ((idx, r) in rs) {
            val w = WEIGHTS[idx] ?: 1.0
            num += score(r) * w; den += w
        }
        val s = if (den > 0) num / den else 0.0
        return when {
            s >= 0.5 -> MarketRegime.UPTREND
            s <= -0.5 -> MarketRegime.DOWNTREND
            else -> MarketRegime.OSCILLATION
        }
    }

    /** 合成态 → ETF 三态字符串（与 EtfScreenMath.marketState 同语义）。 */
    suspend fun etfMarketState(db: StockDatabase): String = when (compositeRegime(db)) {
        MarketRegime.UPTREND -> "BULLISH"
        MarketRegime.DOWNTREND, MarketRegime.CRASH -> "BEARISH"
        else -> "OSCILLATION"
    }

    /**
     * 领涨指数：在「非 CRASH / 非 DOWNTREND」的指数里，取近20日相对强度（close/MA20-1）最高者。
     * 用于 ETF「顺势选领涨指数对应 ETF」。
     */
    suspend fun leadingIndex(db: StockDatabase): String? {
        val best = mutableListOf<Pair<String, Double>>()
        for (idx in MarketTrendGuard.ALL_INDICES) {
            val snaps = try {
                db.dailySnapshotDao().getByCode(idx, 60).sortedBy { it.date }
            } catch (_: Exception) { emptyList() }
            if (snaps.size < 20) continue
            val r = MarketTrendGuard.regimeOf(snaps)
            if (r == MarketRegime.CRASH || r == MarketRegime.DOWNTREND) continue
            val closes = snaps.map { it.close }
            val ma20 = closes.takeLast(20).average()
            val rel = if (ma20 > 0) closes.last() / ma20 - 1 else 0.0
            best.add(idx to rel)
        }
        return best.maxByOrNull { it.second }?.first
    }

    /** 领涨指数对应的代表性 ETF（顺势选ETF偏好）。 */
    fun etfsForIndex(indexCode: String): List<String> = when (indexCode) {
        MarketTrendGuard.INDEX_SH -> listOf("sh510300", "sh510050", "sh510500")
        MarketTrendGuard.INDEX_SZ -> listOf("sz159901", "sz159903", "sz159905")
        MarketTrendGuard.INDEX_GEM -> listOf("sz159915", "sz159949")
        MarketTrendGuard.INDEX_STAR -> listOf("sh588000", "sh588080")
        else -> emptyList()
    }

    /** 当前领涨指数对应的偏好 ETF 列表（无则空）。 */
    suspend fun leadingEtfs(db: StockDatabase): List<String> {
        val lead = leadingIndex(db) ?: return emptyList()
        return etfsForIndex(lead)
    }

    /** 人类可读的各大指数态描述（日志/调试用）。 */
    fun describe(regimes: Map<String, MarketRegime>): String {
        val names = mapOf(
            MarketTrendGuard.INDEX_SH to "上证",
            MarketTrendGuard.INDEX_SZ to "深证",
            MarketTrendGuard.INDEX_GEM to "创业板",
            MarketTrendGuard.INDEX_STAR to "科创50"
        )
        return regimes.entries.joinToString(" | ") {
            "${names[it.key] ?: it.key}:${it.value.name}"
        }
    }
}
