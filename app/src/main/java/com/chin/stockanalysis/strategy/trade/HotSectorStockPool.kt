package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * ## 热门板块动态选股池 v2.0 — AI 驱动
 *
 * App启动时通过 AI 获取当前热门板块 → 展开到子版块 →
 * 2026-12-06：每个子版块按「市值 × 活跃度」取 3大 + 3中 + 3小（每板块最多 9 只），合并去重。
 *
 * 覆盖板块由 AI 动态决定（不再硬编码）
 */
object HotSectorStockPool {

    private const val TAG = "HotSectorStockPool"

    /** 每个子版块选取的主板股票数量 */
    private const val PER_SIZE_COUNT = 3
    /** 每个子版块选取的科创/创业股票数量 */
    /** 市值分档（元）：>200亿 大盘，50~200亿 中盘，<50亿 小盘 */
    private const val BIG_CAP = 200_0000_0000.0
    private const val MID_CAP = 50_0000_0000.0

    /**
     * 构建热门板块选股池
     * @param context 上下文
     * @param aiSectorNames AI 提供的热门板块名称集合（可选，为空则 fallback 到东方财富）
     * @return 代码集合（用于与其他池合并）
     */
    suspend fun build(
        context: Context,
        aiSectorNames: Set<String> = emptySet()
    ): Set<String> = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(context)
        val pool = mutableSetOf<String>()

        try {
            // 1. 获取板块名称（优先使用 AI 提供的，否则 fallback 到东方财富）
            val sectorNames: List<String> = if (aiSectorNames.isNotEmpty()) {
                Log.i(TAG, "🤖 使用 AI 提供的 ${aiSectorNames.size} 个热门板块")
                aiSectorNames.toList()
            } else {
                Log.i(TAG, "⚠️ AI 未提供板块，fallback 到东方财富")
                val allSectors = (EastMoneyHotSectorSource.conceptSectors +
                        EastMoneyHotSectorSource.industrySectors)
                    .distinctBy { it.name }
                Log.i(TAG, "获取到 ${allSectors.size} 个板块（东方财富）")
                allSectors.map { it.name }
            }

            // 2. 展开每个板块的子版块
            val allSubSectors = mutableSetOf<String>()
            for (sectorName in sectorNames) {
                allSubSectors.add(sectorName)
                try {
                    val subs = com.chin.stockanalysis.stock.data.sources.SectorSubDivision
                        .getSubSectors(sectorName)
                    subs.forEach { allSubSectors.add(it.name) }
                } catch (_: Exception) { /* 无子版块则只用父板块 */ }
            }
            Log.i(TAG, "展开后共 ${allSubSectors.size} 个(子)板块")

            // 3. 快照缓存（避免每个板块重复查同一只票）
            val snapCache = HashMap<String, com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity?>()
            suspend fun latest(code: String): com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity? {
                if (snapCache.containsKey(code)) return snapCache[code]
                val v = runCatching { db.dailySnapshotDao().getByCode(code, 1).firstOrNull() }.getOrNull()
                snapCache[code] = v
                return v
            }

            // 4. 每个子版块按市值分档（大/中/小）+ 活跃度（成交额）排序，各取 3 只
            var totalPicked = 0
            for (subSector in allSubSectors) {
                try {
                    val codes = db.sectorStockDao().getStockCodesBySector(subSector)
                    if (codes.isEmpty()) continue
                    val big = ArrayList<String>(); val mid = ArrayList<String>(); val small = ArrayList<String>()
                    for (code in codes) {
                        val one = latest(code) ?: continue
                        val cap = one.marketCap
                        when {
                            cap > 0.0 && cap >= BIG_CAP -> big.add(code)
                            cap > 0.0 && cap >= MID_CAP -> mid.add(code)
                            cap > 0.0 -> small.add(code)
                            one.close >= 30.0 -> big.add(code)     // 市值缺失时以股价粗分档兜底
                            one.close >= 10.0 -> mid.add(code)
                            else -> small.add(code)
                        }
                    }
                    val amt = HashMap<String, Double>()
                    for (code in codes) amt[code] = latest(code)?.amount ?: 0.0
                    fun byAmount(list: List<String>) = list.sortedByDescending { amt[it] ?: 0.0 }
                    val picked = byAmount(big).take(PER_SIZE_COUNT) +
                                 byAmount(mid).take(PER_SIZE_COUNT) +
                                 byAmount(small).take(PER_SIZE_COUNT)
                    pool.addAll(picked)
                    totalPicked += picked.size
                } catch (_: Exception) { /* skip individual sector errors */ }
            }

            Log.i(TAG, "热门板块选股池构建完成: ${pool.size} 只 (从 ${allSubSectors.size} 个板块选出 $totalPicked 次)")
        } catch (e: Exception) {
            Log.w(TAG, "构建热门板块选股池失败: ${e.message}")
        }

        pool
    }

    private fun isMainBoard(code: String): Boolean =
        !(code.startsWith("sz300") || code.startsWith("sz301") ||
                code.startsWith("sh688") || code.startsWith("bj"))
}