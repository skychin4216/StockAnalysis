package com.chin.stockanalysis.common

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * ## 沪深两市成交额（唯一口径）
 *
 * 工作台 / 行情页的「成交 xxx」都走这里，避免两处各写一份、口径跑偏。
 *
 * ### 2026-11-08 修的两个坑
 * 1. **选错日期**：原来取「最近有数据的日期」直接求和。周末常有 1~2 只零星快照
 *    （2026-11-07 周六只有闽发铝业 1 行），于是把一只票的成交额当成了全市场 → 显示「成交 5.39万亿」。
 *    现在要求该日覆盖 ≥ [MIN_COVERAGE] 只才采用。
 * 2. **amount 被放大 1e4**：EastMoney clist 的 f6 本来就是「元」，旧代码又 ×10000
 *    （已在 [com.chin.stockanalysis.strategy.data.HistoricalDataFetcher] 修正并做了一次性清洗）。
 *    这里仍保留 [repairGuard] 兜底，避免清洗未跑完时显示天文数字。
 *
 * ### 口径
 * 上证指数(sh000001) 的成交额 = 沪市全部；深证成指(sz399001) = 深市全部。
 * 两者相加即「沪深两市成交额」，比逐只个股求和更准（个股行会漏 ETF、且容易被脏行带偏）。
 * 指数行缺失时才退化为个股求和（只保留 A 股个股代码）。
 */
object MarketTurnover {

    /** 该日至少要有这么多只票的快照，才认为它是真正的交易日（而非周末零星写入） */
    private const val MIN_COVERAGE = 100

    /** 单日沪深成交额上界（元）。超过说明是 ×1e4 的脏数据 */
    private const val SANE_MAX = 1e14

    private val INDEX_CODES = listOf("sh000001", "sz399001")

    data class Snapshot(val date: String, val amountYuan: Double, val coverage: Int)

    suspend fun latest(context: Context): Snapshot? = withContext(Dispatchers.IO) {
        try {
            val dao = StockDatabase.getInstance(context).dailySnapshotDao()
            val today = java.time.LocalDate.now().toString()
            val counts = dao.countByDate(20).filter { it.date <= today }
            val picked = counts.firstOrNull { it.cnt >= MIN_COVERAGE }
                ?: counts.firstOrNull()
                ?: return@withContext null
            val rows = dao.getByDate(picked.date)
            if (rows.isEmpty()) return@withContext null

            val indexSum = rows.filter { it.code in INDEX_CODES }.sumOf { it.amount }
            val raw = if (indexSum > 1e10) indexSum else rows.filter { isStock(it.code) }.sumOf { it.amount }
            Snapshot(picked.date, repairGuard(raw), picked.cnt)
        } catch (_: Exception) {
            null
        }
    }

    /** A 股个股：沪 6xx / 深 00x、30x / 北交所；排除指数（000xxx、399xxx）、ETF（5xx、15x）、转债 */
    fun isStock(code: String): Boolean {
        val c = code.lowercase()
        return c.startsWith("sh6") || c.startsWith("sz00") || c.startsWith("sz30") || c.startsWith("bj")
    }

    /** 兜底：明显是 ×1e4 的脏值就地折回（清洗未跑完 / 老数据） */
    private fun repairGuard(v: Double): Double = if (v >= SANE_MAX) v / 10000.0 else v

    fun label(amountYuan: Double): String = when {
        amountYuan >= 1e12 -> "成交 %.2f万亿".format(amountYuan / 1e12)
        amountYuan >= 1e8 -> "成交 %.0f亿".format(amountYuan / 1e8)
        else -> "成交 --"
    }
}
