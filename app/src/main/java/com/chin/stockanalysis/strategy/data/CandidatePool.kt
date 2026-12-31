package com.chin.stockanalysis.strategy.data

import android.content.Context
import android.content.SharedPreferences
import android.util.Log
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource
import com.chin.stockanalysis.stock.data.sources.SectorSubDivision
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.trade.HotSectorStockPool
import com.chin.stockanalysis.util.StockNameFix
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/**
 * ## 备选池管理器 v2.0 — AI 驱动热门板块
 *
 * 核心设计：通过 AI 直接查询年度/月度/周度/昨日热门板块，
 * 替代原来的 ETF 涨跌 + 东方财富 compositeScore 判断方式。
 *
 * 备选池组成：
 * 1. 核心龙头股（LeaderStockPool，对齐 PC 权威龙头 ~60 只）
 * 2. PC 统一备选项池：中市值池（截留 150 只）+ ETF 每板块 top10
 * 3. AI 查询的年度/月度/周度/昨日热门板块龙头（补充）
 *
 * 去重后总数约 800~1100 只（核心+中军全量+ETF top10+2008起强势股+AI），与 PC 选股 universe 对齐
 */
object CandidatePool {

    private const val TAG = "CandidatePool"
    private const val PREFS_NAME = "candidate_pool_prefs"
    private const val KEY_POOL_CODES = "pool_codes"
    private const val KEY_LAST_UPDATE = "last_update_date"
    private const val KEY_HOT_SECTORS = "hot_sectors"
    private const val KEY_POOL_VERSION = "pool_version"
    /** 池结构版本：midcap 不再截断、ETF 取前10、并入2008起强势股后强制刷新旧缓存。 */
    private const val POOL_VERSION = 5

    private val DATE_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd")

    /** 核心龙头股（产业主线，排除概念板块） */
    private fun getCoreLeaders(context: Context): Set<String> =
        LeaderStockPool.getMainlineCodes(context)

    // ════════════════════════════════════════
    // 数据模型
    // ════════════════════════════════════════

    data class CandidateStock(
        val code: String,
        val name: String,
        val sector: String,
        val subSector: String,
        val source: String,      // "core" / "ai"
        val rankInSector: Int,
        val changePct: Double = 0.0,
        val marketCap: Double = 0.0,
        val peRatio: Double = 0.0,
        val isST: Boolean = false,
        val fundamentalScore: Double = 0.0,  // 0~5 分基本面评分
        val price: Double = 0.0,             // 现价（来自日快照 close，缓存即用，无需实时批量）
        val turnoverRate: Double = 0.0       // 换手率（同上；避免 100~200 只实时批量限频导致空白）
    )

    data class PoolSnapshot(
        val stocks: List<CandidateStock>,
        val hotSectors: List<String>,
        val etfSectors: List<String>,  // 保持兼容，实际为 AI 热门板块
        val updateTime: String,
        val totalCount: Int
    )

    // ════════════════════════════════════════
    // 公共 API
    // ════════════════════════════════════════

    /**
     * 获取当前备选池（优先从缓存，如过期则刷新）
     */
    suspend fun getPool(context: Context, forceRefresh: Boolean = false): PoolSnapshot = withContext(Dispatchers.IO) {
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val lastUpdate = prefs.getString(KEY_LAST_UPDATE, "") ?: ""
        val today = LocalDate.now().format(DATE_FMT)
        val version = prefs.getInt(KEY_POOL_VERSION, 0)

        if (!forceRefresh && lastUpdate == today && version == POOL_VERSION) {
            // 今天已更新，从缓存读取
            val cachedCodes = prefs.getStringSet(KEY_POOL_CODES, emptySet()) ?: emptySet()
            val hotSectors = prefs.getStringSet(KEY_HOT_SECTORS, emptySet())?.toList() ?: emptyList()
            Log.i(TAG, "📦 从缓存读取备选池: ${cachedCodes.size}只")
            return@withContext buildSnapshotFromCodes(context, cachedCodes, hotSectors, today)
        }

        // 需要刷新
        refreshPool(context)
    }

    /**
     * 强制刷新备选池（AI 查询热门板块 → 展开子版块 → 取龙头股）
     */
    suspend fun refreshPool(context: Context): PoolSnapshot = withContext(Dispatchers.IO) {
        Log.i(TAG, "🔄 开始刷新备选池 (AI 驱动)...")
        val today = LocalDate.now().format(DATE_FMT)
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

        val pool = mutableSetOf<String>()
        val allSectorNames = mutableListOf<String>()

        // 1. 加入核心龙头股
        val coreLeaders = getCoreLeaders(context)
        pool.addAll(coreLeaders)
        Log.i(TAG, "✅ 核心龙头: ${coreLeaders.size}只")

        // 1.2 2008年起 10日≥5板/5连板强势股（剔ST，静态资产）
        val strong = loadStrongLeaders(context)
        var addedStrong = 0
        for (c in strong) if (pool.add(c)) addedStrong++
        Log.i(TAG, "✅ 2008起强势股: +${addedStrong}只（名单${strong.size}只）")

        // 1.3 近 N 日涨停收盘且回调 3~15% 的票（PC first_limit_archive.py 日更资产）
        val recentLimit = loadRecentLimitPullback(context)
        var addedLimit = 0
        for (c in recentLimit) if (pool.add(c)) addedLimit++
        if (addedLimit > 0) Log.i(TAG, "✅ 涨停回调: +$addedLimit 只")

        // 1.4 板块 ETF 趋势闸门（PC 日更结论；陈旧数据自动跳过）
        val trendDown = loadEtfTrendDown(context)
        if (trendDown.isNotEmpty()) {
            val before = pool.size
            pool.removeAll { it.takeLast(6) in trendDown }
            if (before != pool.size) Log.i(TAG, "📉 板块趋势向下排除 ${before - pool.size} 只")
        }

        // 1.5 并入 PC 统一备选项池（核心龙头已在 Leaders；补 中市值 + ETF 每板块 top10），对齐 PC 口径
        val uni = loadUniverse(context)
        if (uni != null) {
            // 关注池/实仓最优先
            var addedWatch = 0
            for (c in (uni.watch + uni.holdings)) if (pool.add(c)) addedWatch++
            // 2026-12-02：midcap 资产本身是 50~500亿中军池（805只），不能再截 150，
            // 否则备选池只剩 269 只，和 PC universe 严重不一致。
            var addedMid = 0
            for (c in uni.midcap) if (pool.add(c)) addedMid++
            var addedEtf = 0
            val seenEtf = pool.toMutableSet()
            // ETF 板块资产是 top10，名称即 top10；这里取完整 10 只（原为 take(5)）。
            for ((_, codes) in uni.etfTop10) {
                for (c in codes.take(10)) if (seenEtf.add(c)) { pool.add(c); addedEtf++ }
            }
            Log.i(TAG, "✅ PC统一池: 关注/实仓+${addedWatch}只, 中军+${addedMid}只, ETF板块top10+${addedEtf}只")
        }

        // 2. 🤖 AI 查询热门板块（年度/月度/周度/昨日）
        val hotSectors = try {
            val result = AIHotSectorProvider.getHotSectors(context)
            Log.i(TAG, "🤖 AI 热门板块: 年度${result.annualSectors.size}个, 月度${result.monthlySectors.size}个, 周度${result.weeklySectors.size}个, 昨日${result.yesterdaySectors.size}个")
            allSectorNames.addAll(result.allSectors)
            result
        } catch (e: Exception) {
            Log.w(TAG, "AI 热门板块查询失败，使用备用列表: ${e.message}")
            val fallback = AIHotSectorProvider.getDefaultHotSectors(context)
            allSectorNames.addAll(fallback.allSectors)
            fallback
        }

        // 3. 🏗️ 板块取样：热门板块（AI）排前 + **PC 下发的全部板块**（496 个）补齐，
        //    每个（子）板块按市值分档取 3 大 + 3 中 + 3 小。
        //    2026-12-09 用户口径「每一个板块三大三小三中，所有板块都有」——
        //    此前只展开 AI 热门板块，煤炭这类没进热门的板块整块消失。
        var addedFromSectors = 0
        val sectorNames = LinkedHashSet<String>()
        sectorNames.addAll(hotSectors.allSectors)
        try {
            com.chin.stockanalysis.stock.data.sources.SectorMembersStore
                .load(context).keys.forEach { sectorNames.add(it) }
        } catch (_: Exception) {}
        try {
            val picksBySector = HotSectorStockPool.buildBySector(context, sectorNames.toList(), 3)
            for ((_, codes) in picksBySector) {
                for (code in codes) if (pool.add(code)) addedFromSectors++
            }
            Log.i(TAG, "✅ 板块取样: ${picksBySector.size} 个板块（含全量）→ 新增 $addedFromSectors 只")
        } catch (e: Exception) {
            Log.w(TAG, "板块取样失败: ${e.message}")
        }

        // 4. 统一代码格式（资产里 ETF top10 是裸码，midcap 是 sh/sz 全码；不归一会导致匹配不到日线）
        val normalizedPool = pool.map { normalizeCode(it) }.toSet()

        // 2026-12-27 用户口径：ST/*ST/PT/退 一律不管理、不进备选池（落盘前单点总闸）
        val nameMap = uni?.names.orEmpty()
        val stRemoved = normalizedPool.filterNot { c ->
            val bare = c.takeLast(6)
            val nm = nameMap[bare] ?: nameMap[c] ?: ""
            com.chin.stockanalysis.strategy.trade.ui.ResonanceAmbushKit.isTradeableForPool(c, nm)
        }.toSet()
        val cleanPool = normalizedPool - stRemoved
        if (stRemoved.isNotEmpty()) Log.i(TAG, "🚫 ST/退剔除 ${stRemoved.size} 只: ${stRemoved.take(5)}")

        prefs.edit().apply {
            putStringSet(KEY_POOL_CODES, cleanPool)
            putString(KEY_LAST_UPDATE, today)
            putStringSet(KEY_HOT_SECTORS, allSectorNames.toSet())
            putInt(KEY_POOL_VERSION, POOL_VERSION)
            apply()
        }

        Log.i(TAG, "✅ 备选池刷新完成: ${cleanPool.size}只 (核心${coreLeaders.size} + 强势${strong.size} + AI动态${cleanPool.size - coreLeaders.size})")
        buildSnapshotFromCodes(context, cleanPool, allSectorNames, today)
    }

    /**
     * 获取备选池股票代码列表（用于策略扫描）
     */
    suspend fun getPoolCodes(context: Context): List<String> = withContext(Dispatchers.IO) {
        getPool(context).stocks.map { it.code }
    }

    /**
     * 获取热门板块列表
     */
    suspend fun getHotSectors(context: Context): List<String> = withContext(Dispatchers.IO) {
        getPool(context).hotSectors
    }

    /**
     * 检查是否需要更新（跨天或强制刷新）
     */
    fun needsUpdate(context: Context): Boolean {
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val lastUpdate = prefs.getString(KEY_LAST_UPDATE, "") ?: ""
        return lastUpdate != LocalDate.now().format(DATE_FMT)
    }

    // ════════════════════════════════════════
    // 内部方法
    // ════════════════════════════════════════

    /** PC 统一备选项池（assets/data/candidate_universe.json）：核心龙头 + 中市值 + ETF 每板块 top10 */
    private data class Universe(
        val leaders: List<Pair<String, List<String>>>,
        val midcap: List<String>,
        val etfTop10: Map<String, List<String>>,
        // 2026-11-16 用户口径：关注池 + 实仓强制并入备选池（伊利这类「市值超中市值上限、
        // 又不是 ETF 前五」的必需票不能被漏掉）
        val watch: List<String> = emptyList(),
        val holdings: List<String> = emptyList(),
        // 2026-12-04：代码→名称（APK 本地无该票日线时用它显示，修「只有代码没有名称」）
        val names: Map<String, String> = emptyMap()
    )

    /**
     * 代码 → 名称（2026-12-04）。本地日线/行情都没有该票时用作兜底显示。
     * @param code 支持 sz002177 / 002177 两种写法
     */
    fun nameOf(context: Context, code: String): String? {
        if (code.isBlank()) return null
        val bare = code.takeLast(6)
        val u = loadUniverse(context.applicationContext)
        val fromPool = u?.names?.get(code) ?: u?.names?.get(bare)
        if (!fromPool.isNullOrBlank()) return fromPool
        // 2026-12-05：备选池 names 缺票时（如 601658 邮储银行）回落到本机日线表名称
        return runCatching { snapshotName(context.applicationContext, code) }.getOrNull()
    }

    private fun snapshotName(ctx: Context, code: String): String? {
        val c = if (code.length > 6) code else (if (code.startsWith("6")) "sh$code" else "sz$code")
        val db = com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
        return kotlinx.coroutines.runBlocking {
            db.dailySnapshotDao().getByCode(c, 1).firstOrNull()?.name
        }?.takeIf { it.isNotBlank() }
    }

    private fun loadUniverse(context: Context): Universe? = try {
        // 2026-12-06：优先读 PC 周更下发的覆盖文件（filesDir），assets 作为首次安装兜底。
        // 覆盖文件由 push_bundle 下发，带 updated 字段；不因池子变化删除任何 K 线数据。
        val override = java.io.File(context.applicationContext.filesDir, "candidate_universe_override.json")
        val txt = if (override.isFile && override.length() > 0) override.readText()
                  else context.assets.open("data/candidate_universe.json").bufferedReader().use { it.readText() }
        val root = org.json.JSONObject(txt)
        val leaders = mutableListOf<Pair<String, List<String>>>()
        val la = root.getJSONArray("leaders")
        for (i in 0 until la.length()) {
            val o = la.getJSONObject(i)
            val codes = mutableListOf<String>()
            val ca = o.getJSONArray("codes")
            for (k in 0 until ca.length()) codes.add(ca.getString(k))
            leaders.add(o.getString("sector") to codes)
        }
        val midcap = mutableListOf<String>()
        val ma = root.getJSONArray("midcap")
        for (k in 0 until ma.length()) midcap.add(ma.getString(k))
        val etfTop10 = mutableMapOf<String, List<String>>()
        val ea = root.getJSONObject("etf_top10")
        val ek = ea.keys()
        while (ek.hasNext()) {
            val key = ek.next()
            val arr = ea.getJSONArray(key)
            val lst = mutableListOf<String>()
            for (k in 0 until arr.length()) lst.add(arr.getString(k))
            etfTop10[key] = lst
        }
        fun arr(name: String): List<String> {
            val out = mutableListOf<String>()
            if (!root.has(name)) return out
            val a = root.optJSONArray(name) ?: return out
            for (k in 0 until a.length()) out.add(a.getString(k))
            return out
        }
        val namesMap = mutableMapOf<String, String>()
        root.optJSONObject("names")?.let { nm ->
            val nk = nm.keys()
            while (nk.hasNext()) {
                val k = nk.next()
                val v = nm.optString(k)
                if (v.isNotBlank()) namesMap[k] = v
            }
        }
        Universe(leaders, midcap, etfTop10, arr("watch"), arr("holdings"), namesMap)
    } catch (_: Exception) { null }

    /** assets/data/etf_sector_trend.json：板块趋势向下的成分股（PC 日更结论资产）。 */
    private fun loadEtfTrendDown(context: Context): Set<String> = try {
        val txt = context.assets.open("data/etf_sector_trend.json")
            .bufferedReader().use { it.readText() }
        val root = org.json.JSONObject(txt)
        if (root.optBoolean("stale")) emptySet() else {
            val exempt = mutableSetOf<String>()
            val ex = root.optJSONArray("early_absorb_exempt")
            if (ex != null) for (i in 0 until ex.length()) exempt.add(ex.optString(i).takeLast(6))
            val obj = root.optJSONObject("stock_overrides") ?: org.json.JSONObject()
            val out = linkedSetOf<String>()
            for (k in obj.keys()) {
                val c6 = k.takeLast(6)
                if ("down" == obj.optJSONObject(k)?.optString("trend") && c6 !in exempt) out.add(c6)
            }
            out
        }
    } catch (_: Exception) { emptySet() }

    /** assets/data/recent_limit_pullback.json：近 N 日涨停收盘且回调 3~15%（PC 日更，单一事实源）。 */
    private fun loadRecentLimitPullback(context: Context): Set<String> = try {
        val txt = context.assets.open("data/recent_limit_pullback.json")
            .bufferedReader().use { it.readText() }
        val arr = org.json.JSONObject(txt).optJSONArray("rows") ?: org.json.JSONArray()
        val out = linkedSetOf<String>()
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val code = o.optString("code").orEmpty().trim()
            val nm = o.optString("name").orEmpty()
            // 2026-12-19 用户口径：ST/*ST/退市不进池；1星回测冲高概率高（D+1 高点>0 84%/≥1% 73%），保留入池
            if (nm.contains("ST", ignoreCase = true) || nm.contains("退") || nm.contains("*")) continue
            if (code.isNotBlank()) out.add(StockNameFix.fullCode(code))
        }
        out
    } catch (_: Exception) { emptySet() }

    /** assets/data/strong_leaders_since2008.json：2008 起 10日≥5板/5连板，已剔 ST/退。 */
    private fun loadStrongLeaders(context: Context): Set<String> = try {
        val txt = context.assets.open("data/strong_leaders_since2008.json")
            .bufferedReader().use { it.readText() }
        val root = org.json.JSONObject(txt)
        val arr = root.optJSONArray("rows") ?: org.json.JSONArray()
        val out = linkedSetOf<String>()
        for (i in 0 until arr.length()) {
            val obj = arr.optJSONObject(i) ?: continue
            val code = obj.optString("code").orEmpty().trim()
            val nm = obj.optString("name").orEmpty().trim()
            if (code.isNotBlank() && com.chin.stockanalysis.strategy.trade.ui.ResonanceAmbushKit.isTradeableForPool(code, nm)) {
                out.add(StockNameFix.fullCode(code))
            }
        }
        out
    } catch (_: Exception) { emptySet() }

    private suspend fun buildSnapshotFromCodes(
        context: Context,
        codes: Set<String>,
        hotSectors: List<String>,
        date: String
    ): PoolSnapshot = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(context)
        val coreLeaders = getCoreLeaders(context)

        // 从 stock_basics 获取名称映射
        val nameMap = try {
            db.stockBasicDao().getAll().associate { it.code to it.name }
        } catch (_: Exception) { emptyMap() }

        // 获取最近可用交易日（今天没数据则回退到最近交易日）
        val today = LocalDate.now().toString()
        val availableDates = try { db.dailySnapshotDao().getAvailableDates(5) } catch (_: Exception) { emptyList() }
        val targetDate = availableDates.filter { it <= today }.maxOrNull() ?: date

        // 从日快照获取行情数据
        val snaps = try { db.dailySnapshotDao().getByDate(targetDate) } catch (_: Exception) { emptyList() }
        val snapMap = snaps.associateBy { it.code }

        // 获取 stock_basics 用于 ST 过滤
        val basicsMap = try {
            db.stockBasicDao().getAll().associateBy { it.code }
        } catch (_: Exception) { emptyMap() }

        val stocks = mutableListOf<CandidateStock>()
        var filteredST = 0

        for (code in codes) {
            val snap = snapMap[code]
            val name = StockNameFix.nameOf(code, snap?.name ?: nameMap[code])
            val basic = basicsMap[code]

            // ── ST / 退市 过滤 ──
            if (name.contains("ST", ignoreCase = true) || name.contains("退", ignoreCase = true)) {
                filteredST++
                continue
            }

            // 查找所属板块（从持久化配置 + DB 查询）
            val (sector, subSector) = findSectorForCode(context, db, code)
            stocks.add(CandidateStock(
                code = code,
                name = name,
                sector = sector,
                subSector = subSector,
                source = if (code in coreLeaders) "core" else "ai",
                rankInSector = 0,
                changePct = snap?.changePct ?: 0.0,
                marketCap = 0.0,
                peRatio = 0.0,
                isST = false,
                fundamentalScore = 0.0,
                price = snap?.close ?: 0.0,
                turnoverRate = snap?.turnoverRate ?: 0.0
            ))
        }

        if (filteredST > 0) {
            Log.i(TAG, "🧹 过滤: ST/退市 ${filteredST}只")
        }

        PoolSnapshot(
            stocks = stocks.sortedByDescending { it.changePct },
            hotSectors = hotSectors,
            etfSectors = hotSectors,
            updateTime = targetDate,
            totalCount = stocks.size
        )
    }

    private suspend fun findSectorForCode(context: Context, db: StockDatabase, code: String): Pair<String, String> {
        // 1. 先查持久化配置（LeaderStockPool）
        for (cfg in LeaderStockPool.getAllConfigs(context)) {
            for (ss in cfg.subSectors) {
                if (code in ss.stocks) {
                    return cfg.name to ss.name
                }
            }
        }
        // 2. 从 DB 查（AI 动态板块新增的股票）
        try {
            val sectorNames = db.sectorStockDao().getSectorNamesByStockCode(code)
            if (sectorNames.isNotEmpty()) {
                // 取第一个非 "其他" 的板块名
                val mainSector = sectorNames.firstOrNull { it != "其他" && it.isNotBlank() } ?: sectorNames.first()
                // 如果有子板块（第2级），作为 subSector
                val subSector = sectorNames.getOrNull(1)?.takeIf { it.isNotBlank() && it != "其他" } ?: ""
                return mainSector to subSector
            }
        } catch (_: Exception) {}
        return "其他" to ""
    }

    /**
     * 判断是否为主板股票（非科创非创业）
     */
    private fun isMainBoard(code: String): Boolean {
        // 2026-12-13：统一走 BoardUtils（旧写法 sh6/sz0/sz2 对裸码 600519 会误杀、对 sz200 B 股会误放）
        return com.chin.stockanalysis.util.BoardUtils.isMainBoard(code)
    }

    /**
     * 标准化股票代码（确保格式一致）
     */
    private fun normalizeCode(code: String): String {
        val c = code.trim().lowercase()
        return when {
            c.startsWith("6") -> "sh$c"
            c.startsWith("0") || c.startsWith("2") || c.startsWith("3") -> "sz$c"
            c.startsWith("sh") || c.startsWith("sz") -> c
            else -> c
        }
    }
}