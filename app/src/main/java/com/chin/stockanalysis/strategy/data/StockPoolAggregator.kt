package com.chin.stockanalysis.strategy.data

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.sector.UserMarketMemory
import com.chin.stockanalysis.strategy.trade.AutoTradePortfolioEngine
import com.chin.stockanalysis.strategy.trade.HotSectorStockPool
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * ## 统一股票池整合器
 *
 * 把以下 7 个来源合并去重（按插入顺序即优先级：自选 > AI精选 > 备选池 > 龙头池
 * > 实仓 > 持仓 > 板块精选池）：
 * 1. 自选（user_watchlist）
 * 2. AI精选（ai_selected_stock）
 * 3. 备选池（CandidatePool：核心龙头 + AI动态）
 * 4. 龙头池（LeaderStockPool）
 * 5. 实仓（real_positions）
 * 6. 持仓（AutoTradePortfolioEngine）
 * 7. **板块精选池**（每板块 5 大票(主板) + 5 小票(科创/创业)）：
 *    由「近期热门板块」展开到子版块后从成分股快照现算，
 *    与一键建仓 DAG 中 SectorStockPoolNode 同源，不额外落盘。
 *
 * 任何“扫描全部股票池”的地方都应调用本函数，保证口径一致。
 */
object StockPoolAggregator {

    /** 2026-12-06：扫描池上限（用户口径：~500 只，且每只必须有真实 K 线） */
    private const val MAX_POOL_SIZE = 500

    /** 收集结果：codes 为去重后的代码列表；countBySource 为各来源原始数量 */
    data class Result(
        val codes: List<String>,
        val countBySource: LinkedHashMap<String, Int>
    )

    /** 主板判定（与 PC mainBoardOnly 同口径：沪 60x / 深 000·001·002·003）。 */
    private fun isMainBoard(code: String): Boolean {
        val b = code.removePrefix("sh").removePrefix("sz").removePrefix("bj")
        return b.startsWith("600") || b.startsWith("601") || b.startsWith("603") ||
            b.startsWith("605") || b.startsWith("000") || b.startsWith("001") ||
            b.startsWith("002") || b.startsWith("003")
    }

    /**
     * 合并收集所有股票池。
     *
     * 2026-12-08 用户口径：
     *  - **过滤完再取前 500**（此前 MAX_POOL_SIZE 声明了却从未使用 → 池子无上限）；
     *  - 过滤项：ST/退市（名含 ST / 退 / 星号）、停牌（当日 volume≤0）、次新（<60 根日线）、
     *    面值低于 1 元；mainBoardOnly=true 时再按主板口径过滤（与选股页「仅主板」开关一致）。
     *  - 排序按「近 5 日成交额」降序（成交额≈流动性，比市值更贴近「热门」）。
     *
     * @param mainBoardOnly 是否只保留主板（由调用方传入页面开关状态）
     */
    suspend fun collect(
        context: Context,
        mainBoardOnly: Boolean = false,
        maxPool: Int = 0
    ): Result = withContext(Dispatchers.IO) {
        // 2026-12-08：池大小做成设置项（股池页下拉 300/500/800），默认 500
        val limit = if (maxPool > 0) maxPool else context
            .getSharedPreferences("candidate_pool_prefs", Context.MODE_PRIVATE)
            .getInt("pool_max_size", MAX_POOL_SIZE)
        val db = StockDatabase.getInstance(context)
        val sourceCodes = linkedMapOf<String, Set<String>>()

        fun put(label: String, codes: Collection<String>) {
            val clean = codes.filter { it.isNotBlank() }.toSet()
            if (clean.isNotEmpty()) sourceCodes[label] = clean
        }

        // 1. 自选
        try {
            put("自选", db.userWatchlistDao().getAll().map { it.stockCode })
        } catch (_: Exception) {}
        // 2. AI精选
        try {
            put("AI精选", db.aiSelectedStockDao().getAll().map { it.stockCode })
        } catch (_: Exception) {}
        // 3. 备选池
        try {
            put("备选池", CandidatePool.getPoolCodes(context))
        } catch (_: Exception) {}
        // 4. 龙头池
        try {
            put("龙头池", LeaderStockPool.getAllCodes(context))
        } catch (_: Exception) {}
        // 5. 实仓
        try {
            put("实仓", db.realPositionDao().getAll().map { it.stockCode })
        } catch (_: Exception) {}
        // 6. 持仓（自动交易模拟盘）
        try {
            put("持仓", AutoTradePortfolioEngine(context).getHoldings().map { it.stockCode })
        } catch (_: Exception) {}
        // 7. 板块精选池：近期热门板块(近5日热度Top) → 每板块 5大+5小
        try {
            val memory = UserMarketMemory(context)
            val hotSectors = memory.getRecentHotSectors().map { it.sectorName }.take(12).toSet()
            val sectorPool = if (hotSectors.isNotEmpty()) {
                HotSectorStockPool.build(context, hotSectors)
            } else {
                // 无板块记录时退化为东方财富默认板块
                HotSectorStockPool.build(context, emptySet())
            }
            if (sectorPool.isNotEmpty()) put("板块池", sectorPool)
        } catch (_: Exception) {}

        // 合并去重（保持来源优先级顺序）
        val merged = LinkedHashSet<String>()
        sourceCodes.values.forEach { merged.addAll(it) }

        // ── 2026-12-08：过滤 + 前 N（此前 MAX_POOL_SIZE 从未生效）──
        val dao = db.dailySnapshotDao()
        val scored = ArrayList<Triple<String, Double, String>>()   // code, 近5日成交额, name
        var dropSt = 0; var dropSusp = 0; var dropNew = 0; var dropPenny = 0; var dropBoard = 0
        for (c in merged) {
            if (mainBoardOnly && !isMainBoard(c)) { dropBoard++; continue }
            val bars = try {
                dao.getByCode(c, 65).sortedBy { it.date }
            } catch (_: Exception) { emptyList() }
            if (bars.size < 60) { dropNew++; continue }          // 次新 / 数据不足（含长期停牌）
            val last = bars.last()
            if (last.volume <= 0.0) { dropSusp++; continue }      // 当日停牌
            if (last.close < 1.0) { dropPenny++; continue }       // 面值退市风险
            val nm = last.name.ifBlank { c }
            if (nm.contains("ST") || nm.contains("退") || nm.contains("*")) { dropSt++; continue }
            val amt5 = bars.takeLast(5).sumOf { it.volume * it.close }
            scored.add(Triple(c, amt5, nm))
        }
        scored.sortByDescending { it.second }
        // 2026-12-08 用户追问「前500会不会漏好票」：**关键来源不参与截断**——
        // 自选/持仓/实仓/龙头池/AI精选 属于「用户自己关心的票」，必须永远在池里；
        // 剩下的名额（500 - 关键数）再按近5日成交额补足热门票。
        val priority = hashSetOf<String>()
        for (label in listOf("自选", "AI精选", "龙头池", "实仓", "持仓")) {
            sourceCodes[label]?.let { priority.addAll(it) }
        }
        val pri = scored.filter { priority.contains(it.first) }.map { it.first }
        val rest = scored.filter { !priority.contains(it.first) }
            .take((limit - pri.size).coerceAtLeast(0)).map { it.first }
        val codes = (pri + rest).take(limit)

        Result(
            codes = codes,
            countBySource = LinkedHashMap(sourceCodes.mapValues { (_, v) -> v.size }).apply {
                put("_drops(ST/停牌/次新/面值/非主板)",
                    dropSt + dropSusp + dropNew + dropPenny + dropBoard)
                put("_merged", merged.size)
                put("_final", codes.size)
            }
        )
    }
}
