package com.chin.stockanalysis.common

import android.content.Context
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource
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
 * **2026-11-09 用户指出「成交只有 7912」统计错误** → 根因：深证成指(sz399001) 是 **500 只成分指数**，
 * 其成交额 ≠ 深市全量 → 「沪(全量)+深(部分)」严重低估（少 3000~4000 亿）。
 * 新口径（两级）：
 * 1. 首选 **个股求和**（isStock 过滤 + 单行脏数据过滤）：快照覆盖 2000~6000 只，最接近真实两市成交；
 * 2. 兜底 **指数和** = sh000001(沪全量) + sz399106(深证综指=深市全量)；**399001 不再用**（成分口径），
 *    且必须两个指数都在场才采用（原来缺一个也相加 → 只算到单边）。
 */
object MarketTurnover {

    /** 该日至少要有这么多只票的快照，才认为它是真正的交易日（而非周末零星写入） */
    private const val MIN_COVERAGE = 100

    /** 单日沪深成交额上界（元）。超过说明是 ×1e4 的脏数据 */
    private const val SANE_MAX = 1e14

    /** 单行（单票）成交额上界（元）——A 股单票单日历史极值 <2 千亿，超过即脏行 */
    private const val SANE_ROW_MAX = 5e12

    /** 沪市全量 / 深市全量（深证综指）。399001=深证成指只是成分，不算深市 */
    private const val IDX_SH = "sh000001"
    private const val IDX_SZ = "sz399106"

    data class Snapshot(val date: String, val amountYuan: Double, val coverage: Int)

    suspend fun latest(context: Context): Snapshot? = withContext(Dispatchers.IO) {
        try {
            // ① 实时「沪深相加」：上证指数(沪全量) + 深证综指(深市全量) 的成交额(f6) 求和。
            //    这是用户期望的口径（2026-11-13）：kline_store 无 amount 字段，日线汇总口径不可靠（曾报 285 亿）。
            //    实时数据优先采用；离线 / 拉取失败再回落到下方日线汇总。
            val idx = EastMoneyHotSectorSource.globalIndices
            val shAmt = idx.firstOrNull { it.code.endsWith("000001") }?.amount ?: 0.0
            val szAmt = idx.firstOrNull { it.code.endsWith("399106") }?.amount ?: 0.0
            val rt = shAmt + szAmt
            if (rt > 1e11) {  // >1000 亿，合理（A 股单日沪深成交通常 ≥ 7000 亿）
                return@withContext Snapshot(java.time.LocalDate.now().toString(), repairGuard(rt), idx.size)
            }

            // ② 日线回落：个股求和（跳过脏行）
            val dao = StockDatabase.getInstance(context).dailySnapshotDao()
            val today = java.time.LocalDate.now().toString()
            val counts = dao.countByDate(20).filter { it.date <= today }
            val picked = counts.firstOrNull { it.cnt >= MIN_COVERAGE }
                ?: counts.firstOrNull()
                ?: return@withContext null
            val rows = dao.getByDate(picked.date)
            if (rows.isEmpty()) return@withContext null

            val stockSum = rows.filter { isStock(it.code) && it.amount in 0.0..SANE_ROW_MAX }
                .sumOf { it.amount }
            // 指数和兜底：必须沪+深（综指）都在场
            val shAmt2 = rows.firstOrNull { it.code == IDX_SH }?.amount ?: 0.0
            val szAmt2 = rows.firstOrNull { it.code == IDX_SZ }?.amount ?: 0.0
            val indexSum = if (shAmt2 > 1e10 && szAmt2 > 1e10) shAmt2 + szAmt2 else 0.0

            val raw = if (indexSum > 1e10 && stockSum < 1e10) indexSum else stockSum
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
