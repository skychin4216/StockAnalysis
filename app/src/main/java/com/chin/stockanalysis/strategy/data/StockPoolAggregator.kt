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
    /**
     * 2026-12-09 用户口径：**默认不限制**（0 = 不限）。
     * 实测本机 809 只日线 → 全板块去重约 651 只（80%），扫描开销可接受；
     * 页面下拉仍可切 300 / 500 / 800。
     */
    private const val MAX_POOL_SIZE = 0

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
        // 7. 板块池：热门板块排前 + PC 下发的**全部板块**补齐，每板块 3大+3中+3小（2026-12-09）
        var sectorPicks: LinkedHashMap<String, List<String>> = LinkedHashMap()
        try {
            val memory = UserMarketMemory(context)
            val hotSectors = memory.getRecentHotSectors().map { it.sectorName }
            val names = LinkedHashSet<String>()
            names.addAll(hotSectors)
            try {
                com.chin.stockanalysis.stock.data.sources.SectorMembersStore
                    .load(context).keys.forEach { names.add(it) }
            } catch (_: Exception) {}
            if (names.isEmpty()) {
                val fb = HotSectorStockPool.build(context, emptySet())
                if (fb.isNotEmpty()) put("板块池", fb)
            } else {
                sectorPicks = HotSectorStockPool.buildBySector(context, names.toList(), 3)
                if (sectorPicks.isNotEmpty()) put("板块池", sectorPicks.values.flatten())
            }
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
        // 2026-12-09 用户口径「每一个板块三大三小三中，所有板块都有」+「不对 size 做限制」：
        //   · limit > 0：**板块配额轮转优先** —— 每板块先保 1 只（板块内按成交额最强），
        //     再第 2/3 只…，名额用完为止；否则 500 只按成交额排序会把小板块（煤炭/焦炭）整体挤掉。
        //   · limit == 0（默认，不限）：板块池全量纳入，其余来源按成交额补在后面。
        // 实测设备 809 只日线口径：全板块 ≈ 651 只（占 80%），不会爆炸。
        val passed = scored.map { it.first }.toHashSet()
        val quota = LinkedHashSet<String>()
        if (sectorPicks.isNotEmpty()) {
            if (limit > 0) {
                var round = 0
                var progressed = true
                while (progressed && quota.size < limit) {
                    progressed = false
                    for ((_, codes) in sectorPicks) {
                        if (quota.size >= limit) break
                        val c = codes.getOrNull(round) ?: continue
                        progressed = true
                        if (c in passed) quota.add(c)
                    }
                    round++
                    if (round > 8) break
                }
            } else {
                for ((_, codes) in sectorPicks) for (c in codes) if (c in passed) quota.add(c)
            }
        }
        val used = hashSetOf<String>()
        val head = ArrayList<String>()
        for (c in priority.filter { passed.contains(it) } + quota) {
            if (used.add(c)) head.add(c)
        }
        val rest = if (limit > 0) {
            scored.filter { !used.contains(it.first) }
                .take((limit - head.size).coerceAtLeast(0)).map { it.first }
        } else {
            scored.filter { !used.contains(it.first) }.map { it.first }
        }
        val codes = if (limit > 0) (head + rest).take(limit) else head + rest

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
