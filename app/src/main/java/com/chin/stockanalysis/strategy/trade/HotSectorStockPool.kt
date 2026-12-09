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

    /**
     * 2026-12-09 用户口径（v3）：
     *  · **传统周期/价值板块**只放「龙头 + 弹性 1~3 只」（最多 4 只，不加小市值）；
     *  · 其余（成长/新兴）板块仍按 3 大 + 3 中 + 3 小 取 9 只。
     *
     * 用户原话：煤炭/钢铁这类「龙头（中国神华）+ 板块弹性比较大的 1~3 个」就够；
     * 房地产这种偶尔涨一天的板块尤其不需要 9 只；小盘题材票留给成长板块。
     *
     * 判定顺序：先看 [GROWTH_KEYWORDS]（命中即**不算**传统，避免「创新药」「新能源车」误判），
     * 再看 [TRADITIONAL_KEYWORDS]。
     * 取样：龙头 = 板块内**成交额最大**（流动性最好，等价直觉上的板块龙头；设备库 market_cap
     * 单位不统一，不作主判据）；弹性 = 排除龙头后、市值≥30亿（或缺失）且成交额≥0.5亿的票里，
     * 按近 20 日振幅降序取 ≤3 只。
     */
    private val TRADITIONAL_KEYWORDS = listOf(
        "煤炭", "焦煤", "动力煤", "煤化工",
        "钢铁", "长材", "板材", "特钢", "冶钢辅料", "普钢",
        "房地产", "地产", "物业管理", "园区", "房屋建设", "基础建设", "专业工程",
        "装修装饰", "园林工程", "钢结构", "化学工程", "工程咨询", "建筑",
        "水泥", "玻璃", "玻纤", "管材", "耐火", "瓷砖", "其他建材",
        "银行", "保险", "证券", "信托", "资产管理", "金融控股", "多元金融",
        "石油", "油气", "炼化", "油品", "石化",
        "黄金", "铜", "铝", "铅锌", "钴", "稀土", "小金属", "工业金属",
        "电力", "火电", "水电", "核电", "燃气", "水务", "热力", "环保",
        "固废", "大气治理", "电能综合",
        "铁路", "公路", "港口", "机场", "航运", "物流", "公交", "高速公路",
        "化工", "氯碱", "纯碱", "氮肥", "磷肥", "钾肥", "复合肥", "农药",
        "涂料", "钛白粉", "炭黑", "橡胶", "塑料", "氟化工", "磷化工",
        "纺织", "服装", "家纺", "印染", "棉纺", "造纸", "包装", "印刷",
        "种植", "养殖", "饲料", "渔业", "农业", "粮油", "果蔬", "肉制品",
        "白酒", "啤酒", "乳品", "食品", "调味", "餐饮", "熟食",
        "家电", "白电", "厨电", "小家电", "冰洗", "厨卫",
        "汽车", "商用车", "载客车",
        "机床", "工程机械", "通用设备", "楼宇设备", "印刷包装机械",
        "贸易", "百货", "超市", "商业", "专业连锁", "旅游", "酒店", "景区",
        "教育", "人力资源", "会展"
    )

    /** 成长/新兴关键词：命中即不按传统板块限量（优先级高于传统表）。 */
    private val GROWTH_KEYWORDS = listOf(
        "药", "医疗", "疫苗", "CXO", "创新", "半导体", "集成电路", "芯片",
        "光伏", "风电", "储能", "锂", "电池", "新能源", "氢", "燃料电池",
        "军工", "航天", "航空", "计算机", "软件", "通信设备", "电子", "元件",
        "传媒", "游戏", "影视", "数字", "机器人", "算力", "低空", "卫星",
        "数据", "云", "人工智能", "信创", "生物", "基因", "美容", "化妆"
    )

    /** 冷门板块：成分当日成交额合计 < 20 亿 → 只取龙头 1 只（2026-12-09 用户口径）。 */
    private const val COLD_AMT = 2_000_000_000.0
    /** 暴涨后暴跌：成长板块近 20 日等权涨幅 ≤ -8% → 只取龙头 + 弹性 ≤4。 */
    private const val CRASH_RET20 = -0.08

    /** 传统板块最多取样数（龙头 1 + 弹性 ≤3）。 */
    private const val TRAD_MAX = 4
    private const val TRAD_MIN_CAP = 300_000_0000.0   // 弹性票市值下限 30 亿
    private const val TRAD_MIN_AMT = 50_000_000.0     // 弹性票成交额下限 0.5 亿

    /** 2026-12-09：传统板块判定（池构建与该口径共用）。 */
    fun isTraditionalSector(name: String): Boolean {
        if (GROWTH_KEYWORDS.any { name.contains(it) }) return false
        return TRADITIONAL_KEYWORDS.any { name.contains(it) }
    }

    /**
     * 2026-12-09：**PC 主算**的板块分类（`filesDir/sector_pool.json`，由 PC
     * `smalltools/sector/sector_pool.py` 生成、push_latest 顶层 `sector_pool` 下发）。
     * 返回 `{板块名: 传统|冷门|暴涨后暴跌|热门}`；文件缺失/损坏返回空表 → 走本地判定兜底。
     */
    private fun loadPcModes(ctx: Context): Map<String, String> {
        val f = java.io.File(ctx.applicationContext.filesDir, "sector_pool.json")
        if (!f.isFile || f.length() == 0L) return emptyMap()
        return try {
            val root = org.json.JSONObject(f.readText(Charsets.UTF_8))
            // 2026-12-09：文件太旧（>15 自然日）就不用 PC 分类 —— 长假/长期没连 PC 时
            // 板块动量已经变了（冷门/暴涨后暴跌会漂移），改用本地现算更准。
            val asof = root.optString("asof")
            if (asof.isNotBlank()) {
                val stale = runCatching {
                    java.time.temporal.ChronoUnit.DAYS.between(
                        java.time.LocalDate.parse(asof), java.time.LocalDate.now()) > 15
                }.getOrDefault(false)
                if (stale) {
                    Log.i(TAG, "sector_pool.json 已过期（asof=$asof），改用本地判定")
                    return emptyMap()
                }
            }
            val sectors = root.optJSONObject("sectors") ?: return emptyMap()
            val out = HashMap<String, String>(sectors.length())
            val it = sectors.keys()
            while (it.hasNext()) {
                val k = it.next()
                val m = sectors.optJSONObject(k)?.optString("m").orEmpty()
                if (m.isNotBlank()) out[k] = m
            }
            if (out.isNotEmpty()) Log.i(TAG, "板块分类来自 PC: ${out.size} 个板块")
            out
        } catch (e: Exception) {
            Log.w(TAG, "sector_pool.json 读取失败: ${e.message}")
            emptyMap()
        }
    }

    /**
     * 返回 `板块名 → 选中票`（保持传入顺序），供
     *  · [com.chin.stockanalysis.strategy.data.CandidatePool] 备选池全量展示
     *  · [com.chin.stockanalysis.strategy.data.StockPoolAggregator] 扫描池按板块配额轮转
     * 共用同一份取样口径（禁止各页手搓）。
     *
     * 板块成分优先级：PC 下发 [SectorMembersStore]（496 板块）> Room sector_stock > 内置 ALL_SECTORS。
     */
    suspend fun buildBySector(
        context: Context,
        sectors: List<String>,
        perSize: Int = PER_SIZE_COUNT
    ): LinkedHashMap<String, List<String>> = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(context)
        val out = LinkedHashMap<String, List<String>>()
        if (sectors.isEmpty()) return@withContext out

        val snapCache = HashMap<String, com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity?>()
        /**
         * **干净的最新一根**（2026-12-09）：设备库存在「指数串码」脏行（sz000001 平安银行被写成
         * 上证指数 3641 元），直接取最新一根会把 3641 元 / 63 万亿市值带进股池。这里取最近 5 根、
         * 按「相对上一个干净收盘跳变 >21% 即跳段」回退到最后一个可信收盘 —— 与
         * [com.chin.stockanalysis.util.DailySnapshotSanitizer] 同判据，但解决「连续两天都写错」
         * （12-07/12-08 彼此一致、只有和 12-04 比才暴露）的情况。
         */
        suspend fun cleanLatest(code: String): com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity? {
            val key = code.trim().lowercase()
            if (snapCache.containsKey(key)) return snapCache[key]
            val v = runCatching {
                val raw = db.dailySnapshotDao().getByCode(key, 5).sortedBy { it.date }
                var anchor = 0.0
                var last: com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity? = null
                for (s in raw) {
                    val c = s.close
                    if (c <= 0) continue
                    if (anchor > 0 && kotlin.math.abs(c / anchor - 1) > 0.21) continue
                    anchor = c
                    last = s
                }
                last
            }.getOrNull()
            snapCache[key] = v
            return v
        }

        // PC 主算的板块分类（2026-12-09）：{板块名: 传统|冷门|暴涨后暴跌|热门}，缺失走本地判定
        val pcModes = loadPcModes(context)
        var hitPc = 0; var hitDb = 0; var miss = 0
        var tradSectors = 0; var coldSectors = 0; var crashSectors = 0
        for (raw in sectors) {
            val sector = raw.trim()
            if (sector.isEmpty() || out.containsKey(sector)) continue
            // 板块成分：PC 全量优先，其次 Room，最后内置静态表
            var codes: List<String> = try {
                com.chin.stockanalysis.stock.data.sources.SectorMembersStore
                    .members(context, sector).orEmpty()
            } catch (_: Exception) { emptyList() }
            if (codes.isNotEmpty()) hitPc++ else {
                codes = try {
                    db.sectorStockDao().getStockCodesBySector(sector)
                } catch (_: Exception) { emptyList() }
                if (codes.isNotEmpty()) hitDb++ else miss++
            }
            if (codes.isEmpty()) {
                codes = try {
                    val subs = com.chin.stockanalysis.stock.data.sources.SectorSubDivision
                        .getSubSectors(sector)
                    (subs.flatMap { it.stocks.map { s -> s.code } } +
                            (com.chin.stockanalysis.stock.data.sources.SectorSubDivision
                                .ALL_SECTORS[sector]?.flatMap { it.stocks.map { s -> s.code } }
                                ?: emptyList())).distinct()
                } catch (_: Exception) { emptyList() }
            }
            if (codes.isEmpty()) continue

            // 先收干净快照（每票只查一次），再按板块类型取样
            val live = ArrayList<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>()
            val codeOf = HashMap<String, String>()      // 快照 code -> 归一化代码
            for (rawCode in codes.distinct()) {
                val code = if (rawCode.length > 6) rawCode.lowercase() else {
                    val b = rawCode.trim()
                    when {
                        b.startsWith("6") -> "sh$b"
                        b.startsWith("0") || b.startsWith("2") || b.startsWith("3") -> "sz$b"
                        else -> b
                    }
                }
                val one = cleanLatest(code) ?: continue
                val nm = one.name
                if (nm.contains("ST", ignoreCase = true) || nm.contains("退")) continue
                if (one.close < 1.0) continue              // 面值退市风险
                codeOf[one.code] = code
                live.add(one)
            }
            if (live.isEmpty()) continue

            val picked: List<String>
            val amtSum = live.sumOf { it.amount }
            // 21 根快照按票缓存：传统板块用它算振幅，成长板块用它算等权 ret20（每次只查一次）
            val bars21 = HashMap<String, List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>>()
            suspend fun bars21Of(code: String): List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity> {
                bars21[code]?.let { return it }
                val v = runCatching {
                    db.dailySnapshotDao().getByCode(code, 21).sortedBy { it.date }
                }.getOrDefault(emptyList())
                bars21[code] = v
                return v
            }
            // 缩量弹性：近 20 根 (high-low)/close 均值（越大越有做T空间）
            suspend fun amp20Of(code: String): Double {
                val bars = bars21Of(code)
                var sum = 0.0; var n = 0
                for (b in bars) {
                    if (b.close > 0 && b.high > 0 && b.low > 0) {
                        sum += (b.high - b.low) / b.close; n++
                    }
                }
                return if (n > 0) sum / n else 0.0
            }
            /** 传统/暴涨板块共用：龙头 + 成交额前 10 里按振幅取 ≤3 只弹性。 */
            suspend fun leadPlusFlex(): List<String> {
                val lead = live.maxByOrNull { it.amount } ?: return emptyList()
                val pool10 = live.filter {
                    it.code != lead.code && it.amount >= TRAD_MIN_AMT &&
                            (it.marketCap <= 0.0 || it.marketCap >= TRAD_MIN_CAP)
                }.sortedByDescending { it.amount }.take(10)
                val ranked = pool10.map { it to amp20Of(codeOf[it.code] ?: it.code) }
                    .sortedByDescending { it.second }
                    .take(TRAD_MAX - 1)
                    .map { codeOf[it.first.code] ?: it.first.code }
                return (listOf(codeOf[lead.code] ?: lead.code) + ranked).distinct()
            }
            // 2026-12-09：**模式优先取 PC 下发的 sector_pool（PC 主算）**，缺失才本地判定
            // （传统/冷门/暴涨后暴跌/热门）。PC 标注后本地不再查 21 根算 ret20，池构建更快。
            var mode: String? = pcModes[sector]
            if (mode == null) {
                mode = when {
                    isTraditionalSector(sector) -> "传统"
                    amtSum < COLD_AMT -> "冷门"
                    else -> {
                        val top6 = live.sortedByDescending { it.amount }.take(6)
                        var sum = 0.0; var n = 0
                        for (x in top6) {
                            val b = bars21Of(codeOf[x.code] ?: x.code)
                            if (b.size >= 21 && b.first().close > 0 && b.last().close > 0) {
                                sum += b.last().close / b.first().close - 1; n++
                            }
                        }
                        val ret20 = if (n > 0) sum / n else 0.0
                        if (ret20 <= CRASH_RET20) "暴涨后暴跌" else "热门"
                    }
                }
            }
            when (mode) {
                "传统", "暴涨后暴跌" -> {
                    // 龙头 + 弹性 1~3 只（≤4）
                    picked = leadPlusFlex()
                    if (picked.isNotEmpty()) {
                        if (mode == "传统") tradSectors++ else crashSectors++
                    }
                }
                "冷门" -> {
                    // 冷门板块（很少有人炒）只取龙头 1 只
                    val lead = live.maxByOrNull { it.amount } ?: continue
                    picked = listOf(codeOf[lead.code] ?: lead.code)
                    coldSectors++
                }
                else -> {
                    // 热门成长板块：3 大 + 3 中 + 3 小（用户口径：小盘题材票留给热门板块）
                    val big = ArrayList<String>(); val mid = ArrayList<String>(); val small = ArrayList<String>()
                val amt = HashMap<String, Double>()
                for (one in live) {
                    val code = codeOf[one.code] ?: one.code
                    val cap = one.marketCap
                    when {
                        cap > 0.0 && cap >= BIG_CAP -> big.add(code)
                        cap > 0.0 && cap >= MID_CAP -> mid.add(code)
                        cap > 0.0 -> small.add(code)
                        one.close >= 30.0 -> big.add(code)   // 市值缺失时按股价粗分档兜底
                        one.close >= 10.0 -> mid.add(code)
                        else -> small.add(code)
                    }
                    amt[code] = one.amount
                }
                fun byAmount(list: List<String>) = list.sortedByDescending { amt[it] ?: 0.0 }
                picked = (byAmount(big).take(perSize) +
                        byAmount(mid).take(perSize) +
                        byAmount(small).take(perSize)).distinct()
                }
            }
            if (picked.isNotEmpty()) out[sector] = picked
        }
        Log.i(TAG, "板块分档取样: ${out.size} 个板块（传统$tradSectors≤4 · 冷门$coldSectors×1 · 暴涨后暴跌$crashSectors≤4 · 其余9；PC成分$hitPc / Room$hitDb / 缺$miss）")
        out
    }
}
