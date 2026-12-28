package com.chin.stockanalysis.stock.data.sources

import android.util.Log
import com.chin.stockanalysis.config.DataConfig
import com.chin.stockanalysis.stock.data.HttpClientProvider
import com.chin.stockanalysis.stock.database.ChinaMarketTradingHours as A股TradingHours
import kotlinx.coroutines.*
import okhttp3.Request
import org.json.JSONObject

class EastMoneyHotSectorSource {
    private val client = HttpClientProvider.realtimeClient
    private val tag = "HotPool"

    /** 最近一次 fetchSectorsByTypeDirect 失败原因（诊断展示用） */
    @Volatile var lastError: String? = null

    companion object {
        private val INDEX_CODES = listOf(
            "1.000001" to "上证指数", "0.399001" to "深证成指",
            "0.399106" to "深证综指", "0.399006" to "创业板指", "1.000300" to "沪深300",
            "100.KS11" to "韩国KOSPI", "100.NDX" to "纳斯达克",
            "100.DJI" to "道琼斯", "100.SPX" to "标普500",
            "100.HSI" to "恒生指数", "1.510050" to "ETF", "1.159915" to "ETF"
        )
        @Volatile var industrySectors: List<HotSector> = emptyList()
        @Volatile var conceptSectors: List<HotSector> = emptyList()
        @Volatile var indexSectors: List<HotSector> = emptyList()
        @Volatile var globalIndices: List<GlobalIndex> = emptyList()

        private var poolJob: Job? = null; private var sortJob: Job? = null
        private var started = false

        fun startPoolScheduler(scope: CoroutineScope) {
            if (started) return; started = true
            scope.launch {
                try {
                    coroutineScope { awaitCancellation() }
                } finally {
                    started = false
                }
            }
            val source = EastMoneyHotSectorSource()
            poolJob = scope.launch(Dispatchers.IO) {
                // 立即拉取第一次
                try { source.refreshPool() } catch (_: Exception) {}
                while (isActive) { delay(3 * 60_000L); try { source.refreshPool() } catch (_: Exception) {} }
            }
            sortJob = scope.launch(Dispatchers.IO) {
                delay(3000) // 等 poolJob 完成
                while (isActive) { try { source.resortPool() } catch (_: Exception) {}; delay(10 * 60_000L) }
            }
            scope.launch(Dispatchers.IO) {
                delay(1000)
                try { globalIndices = source.fetchIndexRaw() } catch (_: Exception) {}
                while (isActive) {
                    // 智能刷新：根据市场状态调整间隔
                    val interval = A股TradingHours.获取刷新间隔()
                    // 如果所有市场都已收盘且已有数据，降低刷新频率
                    if (!A股TradingHours.是否有市场在交易() && globalIndices.isNotEmpty()) {
                        delay(5 * 60_000L)  // 收盘后每5分钟检查一次即可
                    } else {
                        delay(interval)
                    }
                    if (isActive) {
                        try { globalIndices = source.fetchIndexRaw() } catch (_: Exception) {}
                    }
                }
            }
            Log.i("HotPool", "🚀 池调度已启动 (池3min/排序10min)")
        }
        fun stopPoolScheduler() { poolJob?.cancel(); sortJob?.cancel(); started = false }
    }

    data class HotSector(
        val code: String, val name: String, val changePercent: Double,
        val sectorIndex: Double, val hotScore: Double = 0.0,
        val turnoverRate: Double = 0.0, val mainNetInflow: Double = 0.0,
        /**
         * 板块**市值**（亿元，优先取东财 `f21` 流通市值，缺失时回退 `f20` 总市值）。
         * 2026-09-22 新增：资金流热力图用它把绝对净流入归一化成可比强度
         * （净流入 ÷ 市值）。取流通市值而非总市值，是因为要跟「换手率」同口径 ——
         * 换手率的分母就是流通市值。
         */
        val marketCap: Double = 0.0,
        val top1StockName: String = "", val top1StockCode: String = "",
        val top1ChangePercent: Double = 0.0, val compositeScore: Double = 0.0,
        val sectorType: Int = 2,
        val change5d: Double = 0.0, val change10d: Double = 0.0, val change20d: Double = 0.0
    )
    /** 2026-11-13：新增 `amount`（成交额，元）= 东财 f6；用于「沪深成交相加」（上证指数=沪全量 + 深证综指=深市全量）。 */
    data class GlobalIndex(val code: String, val name: String, val price: Double, val changePercent: Double, val changeAmount: Double, val amount: Double = 0.0)
    data class LeaderStock(
        val code: String, val name: String, val price: Double, val changePercent: Double,
        val turnoverRate: Double, val mainNetInflow: Double, val marketCap: Double = 0.0,
        val isBoard: Boolean = false, val limitDays: Int = 0, val threeDayInflow: Double = 0.0,
        val board: String = ""
    )

    /** 板块名称中常见的编号后缀，需要剥离后去重合并 */
    private val STRIP_SUFFIX_REGEX = Regex("[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅠⅠⅠⅠⅠⅠ]|[0-9]+|\\([^)]*\\)|（[^）]*）$")
    private val BLACKLIST_KW = listOf("房地产","足球","彩票","赛马","博彩","电竞","地摊","盲盒","宠物","网红","直播","ST股","ST板","退市","壳资源","预亏","预盈")
    private val MERGE_KW: List<Pair<String,String>> = listOf(
        "钼" to "有色金属","钨" to "有色金属","钴" to "有色金属","镍" to "有色金属",
        "锑" to "有色金属","锗" to "有色金属","镓" to "有色金属",
        "铌" to "稀有小金属","钽" to "稀有小金属","铍" to "稀有小金属",
        "铬" to "有色金属","锰" to "有色金属","铟" to "稀有小金属",
        "锆" to "稀有小金属","铪" to "稀有小金属",
        "非金属材料" to "化工","有机硅" to "化工","氟化工" to "化工",
        "钛白粉" to "化工","氦气" to "化工","氖气" to "化工","钛" to "有色金属",
    )
    private fun computeScore(c: Double, t: Double, i: Double, top: Double): Double {
        val tn = (t / 20.0).coerceIn(-1.0, 1.0) * 10
        val inN = (i / 50.0).coerceIn(-1.0, 1.0) * 10
        return c * 0.45 + tn * 0.20 + inN * 0.20 + top * 0.15
    }
    private fun stripSuffix(name: String): String {
        return name.replace(STRIP_SUFFIX_REGEX, "").trim().replace("·$".toRegex(), "").replace("\\.$".toRegex(), "")
    }

    /** 根据股票代码判断所属板块（主板/创业板/科创板/北交所） */
    private fun boardOf(code: String): String = when {
        code.startsWith("300") || code.startsWith("301") -> "创业板"
        code.startsWith("688") || code.startsWith("689") -> "科创板"
        code.startsWith("8") || code.startsWith("4") || code.startsWith("920") -> "北交所"
        else -> "主板"
    }
    private fun filterAndMerge(raw: List<HotSector>): List<HotSector> {
        val filtered = raw
            .filter { s -> !BLACKLIST_KW.any { s.name.contains(it, true) } }
            .map { s -> MERGE_KW.firstOrNull { s.name.contains(it.first, true) }?.let { s.copy(name = "${it.second}·${s.name}") } ?: s }
        // 剥离编码后缀（如Ⅰ/Ⅱ/III）后按名称去重，保留compositeScore最高的那条
        return filtered
            .groupBy { Pair(it.sectorType, stripSuffix(it.name)) }
            .map { (_, group) -> group.maxByOrNull { it.compositeScore } ?: group.first() }
    }

    // ============ 全量池 ============
    private var rawPool: List<HotSector> = emptyList()

    private suspend fun refreshPool() {
        val all = mutableListOf<HotSector>()
        for (type in listOf(2, 3)) {
            try {
                val timestamp = System.currentTimeMillis()
                val url = "${DataConfig.eastmoneyPush2}/clist/get?" +
                    "pn=1&pz=50&po=1&np=1&ut=bd1d9ddb04089700cf9c27f6f7426281" +
                    "&fltt=2&invt=2&fid=f3&fs=m:90+t:${type}+f:!50" +
                    "&fields=f2,f3,f5,f8,f12,f14,f20,f21,f62,f109,f185,f186,f128,f140,f124&_=$timestamp"
                val req = Request.Builder()
                    .url(url)
                    .addHeader("User-Agent", "Mozilla/5.0")
                    .addHeader("Cache-Control", "no-cache, no-store, must-revalidate")
                    .addHeader("Pragma", "no-cache")
                    .addHeader("Expires", "0")
                    .addHeader("Connection", "close")   // 东财常提前断开 keep-alive 连接，禁复用
                    .addHeader("Referer", "https://quote.eastmoney.com/")  // 东财 clist 无 Referer 会断连
                    .build()
                val resp = client.newCall(req).execute()
                if (!resp.isSuccessful) continue
                val diffs = JSONObject(resp.body?.string() ?: "").optJSONObject("data")?.optJSONArray("diff") ?: continue
                for (i in 0 until diffs.length()) {
                    val item = diffs.getJSONObject(i)
                    val c = item.optDouble("f3", 0.0); val t = item.optDouble("f8", 0.0)
                    val inflow = item.optDouble("f62", 0.0) / 1_0000_0000; val top = item.optDouble("f124", 0.0)
                    val c5 = item.optDouble("f109", 0.0); val c10 = item.optDouble("f185", 0.0); val c20 = item.optDouble("f186", 0.0)
                    // 市值（亿元）：优先流通市值 f21，缺失/为 0 时回退总市值 f20。
                    // 与 turnoverRate(f8) 同口径 —— 换手率的分母就是流通市值。
                    val mc = item.optDouble("f21", 0.0).let { if (it > 0) it else item.optDouble("f20", 0.0) } / 1_0000_0000
                    all.add(HotSector(code = item.optString("f12", ""), name = item.optString("f14", ""),
                        changePercent = c, sectorIndex = item.optDouble("f2", 0.0),
                        hotScore = Math.abs(c) + t * 0.5 + (inflow / 10.0).coerceIn(0.0, 5.0),
                        turnoverRate = t, mainNetInflow = inflow, marketCap = mc,
                        top1StockName = item.optString("f128", ""),
                        top1StockCode = item.optString("f140", "").ifEmpty { item.optString("f136", "") },
                        top1ChangePercent = top, compositeScore = computeScore(c, t, inflow, top), sectorType = type,
                        change5d = c5, change10d = c10, change20d = c20))
                }
            } catch (_: Exception) {}
        }
        if (all.isNotEmpty()) { rawPool = filterAndMerge(all); resortPool(); Log.i(tag, "🔄 池刷新: ${rawPool.size}") }
    }

    private fun resortPool() {
        if (rawPool.isEmpty()) return
        industrySectors = rawPool.filter { it.sectorType == 2 }.sortedByDescending { it.compositeScore }.take(20)
        conceptSectors = rawPool.filter { it.sectorType == 3 }.sortedByDescending { it.compositeScore }.take(20)
        indexSectors = rawPool.filter { it.sectorType == 1 || it.name.contains("指数") }.sortedByDescending { it.compositeScore }.take(20)
        Log.i(tag, "📊 排序: 行业${industrySectors.size} 概念${conceptSectors.size}")
    }

    private suspend fun fetchIndexRaw(): List<GlobalIndex> {
        try {
            val codes = INDEX_CODES.joinToString(",") { it.first }
            val timestamp = System.currentTimeMillis()
            val url = "${DataConfig.eastmoneyPush2}/ulist.np/get?fltt=2&invt=2&fields=f2,f3,f4,f6,f12,f14&secids=$codes&_=$timestamp"
            val req = Request.Builder()
                .url(url)
                .addHeader("User-Agent", "Mozilla/5.0")
                .addHeader("Cache-Control", "no-cache, no-store, must-revalidate")
                .addHeader("Pragma", "no-cache")
                .addHeader("Expires", "0")
                .build()
            val resp = client.newCall(req).execute()
            if (!resp.isSuccessful) return emptyList()
            val diffs = JSONObject(resp.body?.string() ?: "").optJSONObject("data")?.optJSONArray("diff") ?: return emptyList()
            return (0 until diffs.length()).map { i ->
                val item = diffs.getJSONObject(i); val code = item.optString("f12", "")
                val mapped = INDEX_CODES.firstOrNull { it.first.endsWith(code) }?.second ?: ""
                GlobalIndex(code = code, name = mapped.ifEmpty { item.optString("f14", "") },
                    price = item.optDouble("f2", 0.0), changePercent = item.optDouble("f3", 0.0),
                    changeAmount = item.optDouble("f4", 0.0), amount = item.optDouble("f6", 0.0))
            }
        } catch (_: Exception) { return emptyList() }
    }

    /** Fallback：按类型直接获取（当缓存为空时 UI 触发） */
    fun fetchSectorsByTypeDirect(type: Int, topN: Int = 20): List<HotSector> {
        return try {
            // 添加时间戳参数确保获取最新数据
            val timestamp = System.currentTimeMillis()
            val url = "${DataConfig.eastmoneyPush2}/clist/get?" +
                "pn=1&pz=$topN&po=1&np=1&ut=bd1d9ddb04089700cf9c27f6f7426281" +
                "&fltt=2&invt=2&fid=f3&fs=m:90+t:${type}+f:!50" +
                "&fields=f2,f3,f5,f8,f12,f14,f62,f109,f185,f186,f128,f140,f124&_=$timestamp"
            val req = Request.Builder()
                .url(url)
                .addHeader("User-Agent", "Mozilla/5.0")
                .addHeader("Cache-Control", "no-cache, no-store, must-revalidate")
                .addHeader("Pragma", "no-cache")
                .addHeader("Expires", "0")
                .addHeader("Connection", "close")   // 东财常提前断开 keep-alive 连接，禁复用防 unexpected end of stream
                .addHeader("Referer", "https://quote.eastmoney.com/")  // 东财 clist 无 Referer 会断连（PC 侧已验证口径）
                .build()
            val resp = client.newCall(req).execute()
            if (!resp.isSuccessful) {
                lastError = "HTTP ${resp.code}"
                Log.w(tag, "fetchSectorsByTypeDirect(type=$type) $lastError")
                return emptyList()
            }
            val diffs = JSONObject(resp.body?.string() ?: "").optJSONObject("data")?.optJSONArray("diff")
            if (diffs == null) {
                lastError = "响应无 data.diff"
                Log.w(tag, "fetchSectorsByTypeDirect(type=$type) $lastError")
                return emptyList()
            }
            val result = (0 until diffs.length()).map { i ->
                val item = diffs.getJSONObject(i)
                val c = item.optDouble("f3", 0.0); val t = item.optDouble("f8", 0.0)
                val inflow = item.optDouble("f62", 0.0) / 1_0000_0000; val top = item.optDouble("f124", 0.0)
                val c5 = item.optDouble("f109", 0.0); val c10 = item.optDouble("f185", 0.0); val c20 = item.optDouble("f186", 0.0)
                HotSector(code = item.optString("f12", ""), name = item.optString("f14", ""),
                    changePercent = c, sectorIndex = item.optDouble("f2", 0.0),
                    hotScore = Math.abs(c) + t * 0.5 + (inflow / 10.0).coerceIn(0.0, 5.0),
                    turnoverRate = t, mainNetInflow = inflow,
                    top1StockName = item.optString("f128", ""),
                    top1StockCode = item.optString("f140", "").ifEmpty { item.optString("f136", "") },
                    top1ChangePercent = top, compositeScore = computeScore(c, t, inflow, top), sectorType = type,
                    change5d = c5, change10d = c10, change20d = c20)
            }
            val out = filterAndMerge(result).sortedByDescending { it.compositeScore }.take(topN)
            if (out.isEmpty()) {
                lastError = "过滤后为空（原始 ${result.size} 条）"
                Log.w(tag, "fetchSectorsByTypeDirect(type=$type) $lastError")
            }
            out
        } catch (e: Exception) {
            lastError = "${e.javaClass.simpleName}: ${e.message?.take(60)}"
            Log.w(tag, "fetchSectorsByTypeDirect(type=$type) 失败: $lastError")
            emptyList()
        }
    }

    /**
     * 拉取板块成分股龙头榜。
     * @param blockCode 板块代码（BKxxxx）
     * @param topN 返回前 N 名
     * @param fid 排序字段：f20=按总市值（默认），f3=按当日涨幅（板块龙头异动监测推荐）
     */
    fun fetchSectorLeaders(blockCode: String, topN: Int = 10, fid: String = "f20"): List<LeaderStock> {
        if (blockCode.isBlank()) return emptyList()
        // 2026-11-14：push2delay 偶发限流/超时 → 双域名回退；
        // 2026-11-15：域名间加 300ms 间隔，避免连续猛打。两域名都空才判「取不到」。
        val bases = listOf(DataConfig.eastmoneyPush2, DataConfig.eastmoneyPush2Raw)
            .filter { it.isNotBlank() }.distinct()
        for (base in bases) {
            val list = fetchSectorLeadersFrom(base, blockCode, topN, fid)
            if (list.isNotEmpty()) return list
            if (base != bases.last()) runCatching { Thread.sleep(300L) }
        }
        return emptyList()
    }

    /** [fetchSectorLeaders] 的单域名实现（拆出来只为做多域名回退）。
     *  2026-11-15：东财限流常表现为 200 空 diff / 连接重置（unexpected end of stream）。
     *  同域名重试 2 次、退避 0.5s/1s；仍空才判「取不到」，缓解偶发限流。 */
    private fun fetchSectorLeadersFrom(
        base: String, blockCode: String, topN: Int, fid: String,
    ): List<LeaderStock> {
        val timestamp = System.currentTimeMillis()
        val url = "$base/clist/get?" +
            "pn=1&pz=$topN&po=1&np=1&ut=bd1d9ddb04089700cf9c27f6f7426281" +
            "&fltt=2&invt=2&fid=$fid&fs=b:${blockCode}+f:!50" +
            "&fields=f2,f3,f8,f12,f14,f20,f62,f184&_=$timestamp"
        val req = Request.Builder()
            .url(url)
            .addHeader("User-Agent", "Mozilla/5.0")
            .addHeader("Cache-Control", "no-cache, no-store, must-revalidate")
            .addHeader("Pragma", "no-cache")
            .addHeader("Expires", "0")
            .build()
        for (attempt in 0 until 3) {
            try {
                val resp = client.newCall(req).execute()
                if (!resp.isSuccessful) {
                    if (attempt < 2) { Thread.sleep(500L * (attempt + 1)); continue }
                    return emptyList()
                }
                val body = resp.body?.string() ?: ""
                val diffs = runCatching {
                    JSONObject(body).optJSONObject("data")?.optJSONArray("diff")
                }.getOrNull()
                if (diffs != null && diffs.length() > 0) {
                    return (0 until diffs.length()).map { i ->
                        val item = diffs.getJSONObject(i)
                        LeaderStock(code = item.optString("f12", ""), name = item.optString("f14", ""),
                            price = item.optDouble("f2", 0.0), changePercent = item.optDouble("f3", 0.0),
                            turnoverRate = item.optDouble("f8", 0.0),
                            mainNetInflow = item.optDouble("f62", 0.0) / 1_0000_0000,
                            marketCap = item.optDouble("f20", 0.0) / 1_0000_0000,
                            // f192 是北向持股变动比例，不是连板数；涨停/连板由本地日线统一回填。
                            isBoard = item.optDouble("f3", 0.0) >=
                                com.chin.stockanalysis.strategy.trade.FirstLimitGate
                                    .limitThr(item.optString("f12", "")) - 0.3,
                            limitDays = 0,
                            threeDayInflow = item.optDouble("f184", 0.0) / 1_0000_0000,
                            board = boardOf(item.optString("f12", "")))
                    }
                }
                // 空 diff（限流）→ 退避重试
                if (attempt < 2) Thread.sleep(500L * (attempt + 1))
            } catch (e: Exception) {
                if (attempt < 2) runCatching { Thread.sleep(500L * (attempt + 1)) } else return emptyList()
            }
        }
        return emptyList()
    }

    /**
     * 计算板块 N 日涨跌幅（从板块日K推算，clist 接口不提供 10/20/29 日字段，恒返回 "-"）。
     * @param boardCode 板块代码，如 "BK1296"
     * @param days 交易日天数（如 10 / 29）
     * @return 百分比涨跌幅，取不到返回 0.0
     */
    suspend fun fetchBoardNdayChange(boardCode: String, days: Int): Double {
        return try {
            val url = "${DataConfig.eastmoneyPush2his}/stock/kline/get?secid=90.$boardCode&klt=101&fqt=1" +
                "&fields1=f1,f2,f3&fields2=f51,f53&lmt=${days + 6}"
            val req = Request.Builder().url(url).addHeader("User-Agent", "Mozilla/5.0").build()
            val resp = client.newCall(req).execute()
            if (!resp.isSuccessful) return 0.0
            val obj = JSONObject(resp.body?.string() ?: "")
            val klines = obj.optJSONObject("data")?.optJSONArray("klines") ?: return 0.0
            val closes = (0 until klines.length()).mapNotNull {
                klines.optString(it).split(",").getOrNull(2)?.toDoubleOrNull()
            }
            if (closes.size <= days) return 0.0
            val last = closes.last()
            val prev = closes[closes.size - 1 - days]
            if (prev <= 0.0) 0.0 else (last - prev) / prev * 100.0
        } catch (_: Exception) { 0.0 }
    }

    /** 一次拉取板块日K，同时算出 10日 与 20日 涨跌幅（减少请求次数）。取不到返回 (0.0, 0.0) */
    suspend fun fetchBoardNdayChanges(boardCode: String): Pair<Double, Double> {
        return try {
            val url = "${DataConfig.eastmoneyPush2his}/stock/kline/get?secid=90.$boardCode&klt=101&fqt=1" +
                "&fields1=f1,f2,f3&fields2=f51,f53&lmt=27"
            val req = Request.Builder().url(url).addHeader("User-Agent", "Mozilla/5.0").build()
            val resp = client.newCall(req).execute()
            if (!resp.isSuccessful) return 0.0 to 0.0
            val obj = JSONObject(resp.body?.string() ?: "")
            val klines = obj.optJSONObject("data")?.optJSONArray("klines") ?: return 0.0 to 0.0
            val closes = (0 until klines.length()).mapNotNull {
                klines.optString(it).split(",").getOrNull(2)?.toDoubleOrNull()
            }
            fun pct(days: Int): Double {
                if (closes.size <= days) return 0.0
                val last = closes.last(); val prev = closes[closes.size - 1 - days]
                return if (prev <= 0.0) 0.0 else (last - prev) / prev * 100.0
            }
            pct(10) to pct(20)
        } catch (_: Exception) { 0.0 to 0.0 }
    }
}