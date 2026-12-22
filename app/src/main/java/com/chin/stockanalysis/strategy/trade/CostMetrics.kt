package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/**
 * 成本指标（2026-10-21 用户需求：持仓/做T/解套 三页「成本」列统一展示 实时价/主力成本/套牢成本）。
 *
 * - 主力成本：复刻 PC `smalltools/_chip_dist.compute` 筹码口径——近120日典型价按换手衰减加权，
 *   再取前30%大成交日金额加权（与 FundamentalFetcher.chipMainCost 同一公式）。
 * - 套牢成本：当前水下持仓者的加权平均成本（近120日典型价 ≥ 现价 的成交量加权）。
 *   现价处于高位（少有成交高于现价）时返回 null，UI 显示「—」。这是 PC「套牢盘成本」的本地轻量代理。
 */
object CostMetrics {
    fun mainCost(snaps: List<DailySnapshotEntity>): Double {
        val n = snaps.size
        if (n < 5) return 0.0
        val weights = DoubleArray(n) { k -> Math.pow(0.5, (n - 1 - k) / 60.0) }
        val wsum = weights.sum().coerceAtLeast(1e-9)
        val norm = weights.map { it / wsum }
        val typical = snaps.map { (it.high + it.low + it.close) / 3.0 }
        val vols = snaps.map { it.volume.toDouble().coerceAtLeast(0.0) }
        val idx = vols.indices.sortedByDescending { vols[it] }
        val k = maxOf(1, (n * 0.3).toInt())
        val big = idx.take(k)
        val vsum = big.sumOf { vols[it] }
        return if (vsum > 0) big.sumOf { typical[it] * vols[it] } / vsum
        else typical.zip(norm).sumOf { (t, w) -> t * w }
    }

    /**
     * 近期主力成本（2026-10-24 用户修正：暴跌期散户割肉出清，当前主力=抄底资金/国家队，
     * 其成本应贴近底部而非把已离场的高位套牢盘成交量也加权进去）。
     *
     * 取最近 [win] 根日线（按日期升序）的典型价(H+L+C)/3，按成交量加权；并对窗口内处于
     * 低位区(下40%分位)的交易日加权倾斜（抄底资金在低位承接更多），得到「当前主力(抄底资金)
     * 平均成本」。相比 [mainCost]（120日，含已离场高位盘）在暴跌期会失真偏高。
     *
     * 注：不假设入参顺序，内部按 date 升序处理（DAO 返回 DESC 也能正确取最近 [win] 根）。
     */
    fun recentMainCost(snaps: List<DailySnapshotEntity>, win: Int = 15, tiltK: Double = 1.6): Double {
        val n = snaps.size
        if (n < 5) return 0.0
        val sorted = snaps.sortedBy { it.date }
        val sub = if (sorted.size <= win) sorted else sorted.takeLast(win)
        val m = sub.size
        val typical = sub.map { (it.high + it.low + it.close) / 3.0 }
        val vols = sub.map { it.volume.toDouble().coerceAtLeast(0.0) }
        val thr = typical.sorted()[maxOf(0, (m * 0.4).toInt() - 1)]   // 低位区阈值(下40%分位)
        var num = 0.0
        var den = 0.0
        for (i in 0 until m) {
            val w = vols[i] * (if (typical[i] <= thr) tiltK else 1.0)
            num += typical[i] * w
            den += w
        }
        return if (den > 0) num / den else typical.average()
    }

    /**
     * 抄底/国家队成本（暴跌期主力成本锚定）：取最近 [win] 根日线，
     * 在「低位区(下40%分位) 且 大成交量(top30%)」的交易日上做量加权 →
     * 即拉升前/急杀中「放量承接点」的均价，对应抄底资金与国家队 ETF 护盘点。
     * 若低位无放量，则退化为全部大成交量日加权。
     */
    fun accumulationCost(snaps: List<DailySnapshotEntity>, win: Int = 60): Double {
        val n = snaps.size
        if (n < 5) return 0.0
        val sorted = snaps.sortedBy { it.date }
        val sub = if (sorted.size <= win) sorted else sorted.takeLast(win)
        val m = sub.size
        val typical = sub.map { (it.high + it.low + it.close) / 3.0 }
        val vols = sub.map { it.volume.toDouble().coerceAtLeast(0.0) }
        val priceThr = typical.sorted()[maxOf(0, (m * 0.4).toInt() - 1)]
        val bigIdx = vols.indices.sortedByDescending { vols[it] }.take(maxOf(1, (m * 0.3).toInt()))
        val sel = bigIdx.filter { typical[it] <= priceThr }
        val use = if (sel.isEmpty()) bigIdx else sel
        val vsum = use.sumOf { vols[it] }
        return if (vsum > 0) use.sumOf { typical[it] * vols[it] } / vsum else typical.average()
    }

    /**
     * 动态主力成本（2026-10-24 用户需求：按大盘/个股行情阶段切换算法）。
     * - 上升期：主力持续推升 → 跟随近期（量加权，无底部倾斜）。
     * - 震荡期：中枢 → 120日筹码成本（chip 分布）。
     * - 下跌期：主力派发/下移 → 近期成本，轻微底部倾斜（光迅≈146）。
     * - 暴跌期：散户出清，当前主力=抄底资金/国家队 → 贴近近期底部（recentMainCost 15日，
     *   底部倾斜 1.6；光迅≈145.27），而非把已离场高位盘成交量也算进来（accumulationCost 60日偏高达≈167）。
     */
    fun dynamicMainCost(snaps: List<DailySnapshotEntity>, regime: MarketRegime): Double {
        if (snaps.size < 5) return 0.0
        return when (regime) {
            MarketRegime.UPTREND -> recentMainCost(snaps, win = 25, tiltK = 1.0)
            MarketRegime.OSCILLATION -> mainCost(snaps)
            MarketRegime.DOWNTREND -> recentMainCost(snaps, win = 15, tiltK = 1.3)
            MarketRegime.CRASH -> recentMainCost(snaps, win = 15, tiltK = 1.6)
        }
    }

    /** 返回当前水下持仓者的加权平均成本；若无成交高于现价则返回 null。 */
    fun trappedCost(snaps: List<DailySnapshotEntity>, cur: Double): Double? {
        if (snaps.size < 5 || cur <= 0) return null
        var num = 0.0
        var den = 0.0
        for (s in snaps) {
            val tp = (s.high + s.low + s.close) / 3.0
            if (tp >= cur) {
                val v = s.volume.toDouble().coerceAtLeast(0.0)
                num += tp * v
                den += v
            }
        }
        return if (den > 0) num / den else null
    }

    /**
     * 便捷封装：给定个股 code 与本地日线，自动按对应指数行情阶段计算动态主力成本。
     * 供持仓/解套/做T 等所有成本列复用，避免每处重复 regime 判定逻辑。
     */
    suspend fun dynamicMainCostForStock(db: StockDatabase, code: String, snaps: List<DailySnapshotEntity>): Double {
        if (snaps.size < 5) return 0.0
        val regime = try {
            val idxCode = MarketTrendGuard.indexForStock(code)
            val idxRegime = MarketTrendGuard.regimeOf(db.dailySnapshotDao().getByCode(idxCode, 120))
            val stockRegime = MarketTrendGuard.regimeOf(snaps)
            // 取更严峻的阶段：个股自身已崩/走坏(连跌、单日暴跌)时切到个股阶段，
            // 避免被宽基指数「假震荡」平滑掉（如光迅自身 CRASH 但深证成指 OSCILLATION→成本卡在169）。
            moreSevere(idxRegime, stockRegime)
        } catch (_: Exception) { MarketRegime.OSCILLATION }
        return dynamicMainCost(snaps, regime)
    }

    /** 阶段严重度排序：CRASH > DOWNTREND > OSCILLATION > UPTREND，取更严峻者用于成本算法切换。 */
    private fun moreSevere(a: MarketRegime, b: MarketRegime): MarketRegime {
        val order = mapOf(
            MarketRegime.UPTREND to 0,
            MarketRegime.OSCILLATION to 1,
            MarketRegime.DOWNTREND to 2,
            MarketRegime.CRASH to 3
        )
        return if ((order[a] ?: 1) >= (order[b] ?: 1)) a else b
    }

    /**
     * 数据截至标签：返回「数据截至 yyyy-MM-dd + 分时」，标注成本/价格已含当日分时(实时)数据。
     * 不复判"已过期"：最近交易日(周末/节假日回退)本身即数据终点，避免误报。
     */
    fun dataAsOfLabel(snaps: List<DailySnapshotEntity>): String {
        val last = snaps.maxByOrNull { it.date }?.date ?: return "—"
        val display = try {
            LocalDate.parse(last, DateTimeFormatter.ofPattern("yyyyMMdd"))
                .format(DateTimeFormatter.ofPattern("yyyy-MM-dd"))
        } catch (_: Exception) { last }
        return "数据截至 $display + 分时"
    }
}
