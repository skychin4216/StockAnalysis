package com.chin.stockanalysis.strategy.leader

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.data.HistoricalDataFetcher
import com.chin.stockanalysis.strategy.ssa.SsaRecoPipeline
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.atomic.AtomicInteger

/**
 * 龙头战法数据管线：
 *  - [scanLocal]：纯本地（Room 日线快照）扫描，秒级出结果；
 *  - [updateData]：联网增量补拉日线（首次约 3~8 分钟，之后每天几十秒）；
 *  - [backtest]：用本次扫描的日线做简化打板回测；
 *  - 扫描结果落盘 filesDir/leader/last_scan.json，冷启动可直接展示上次结果。
 */
class LeaderPipeline(context: Context) {

    private val appContext = context.applicationContext
    private val dataPipe = SsaRecoPipeline(appContext)
    private val dir = File(appContext.filesDir, "leader")
    private val cacheFile = File(dir, "last_scan.json")

    /** 一次扫描的完整数据（含日线，供回测用） */
    data class ScanData(
        val date: String,
        val total: Int,
        val scanned: Int,
        val emotion: LeaderCore.Emotion,
        val sectors: List<LeaderCore.SectorStat>,
        val candidates: List<LeaderCore.Candidate>,
        val warnings: List<Pair<LeaderCore.StockStat, String>>,
        val names: Map<String, String>,
        val sectorOf: Map<String, String>,
        val barsByCode: Map<String, List<LeaderCore.Bar>>
    )

    suspend fun currentPool(): List<String> = withContext(Dispatchers.IO) {
        val raw = runCatching { HistoricalDataFetcher.getCoreStockPool(appContext) }.getOrDefault(emptySet())
        raw.toList().sorted()
    }

    /** 读本地日线（不联网） */
    private suspend fun readBars(code: String): List<LeaderCore.Bar> = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(appContext)
        runCatching {
            db.dailySnapshotDao().getByCode(code, 2000)
                .filter { it.close > 0 && it.high > 0 && it.low > 0 }
                .sortedBy { it.date }
                .map {
                    LeaderCore.Bar(
                        it.date, it.open.ifZero(it.close), it.high, it.low, it.close,
                        it.volume.toDouble()
                    )
                }
        }.getOrDefault(emptyList())
    }

    private fun Double.ifZero(f: Double) = if (this <= 0) f else this

    /** 本地扫描：读取池内全部日线 → 指标 → 板块梯队 → 候选 → 情绪 */
    suspend fun scanLocal(
        pool: List<String>,
        isCancelled: () -> Boolean = { false },
        onProgress: (done: Int, total: Int) -> Unit = { _, _ -> }
    ): ScanData? = withContext(Dispatchers.IO) {
        if (pool.isEmpty()) return@withContext null
        val db = StockDatabase.getInstance(appContext)
        val names = runCatching { db.stockBasicDao().getAll().associate { it.code to it.name } }
            .getOrDefault(emptyMap())
        val sectorOf = runCatching {
            db.sectorStockDao().getAllStockSectorPairs()
                .filter { it.sector_name.isNotBlank() && it.sector_name != "其他" }
                .groupBy { it.stock_code }
                .mapValues { it.value.first().sector_name }
        }.getOrDefault(emptyMap())

        val barsByCode = HashMap<String, List<LeaderCore.Bar>>(pool.size)
        val sem = Semaphore(8)
        val done = AtomicInteger(0)
        kotlinx.coroutines.coroutineScope {
            pool.map { code ->
                launch {
                    sem.withPermit {
                        if (!isCancelled()) {
                            val bars = readBars(code)
                            if (bars.size >= 25) synchronized(barsByCode) { barsByCode[code] = bars }
                        }
                    }
                    onProgress(done.incrementAndGet(), pool.size)
                }
            }.joinAll()
        }
        if (barsByCode.isEmpty()) return@withContext null

        val marketDate = barsByCode.values.maxOf { it.last().date }
        val stats = barsByCode.mapNotNull { (code, bars) ->
            val s = LeaderCore.analyze(code, bars) ?: return@mapNotNull null
            if (s.date == marketDate) s else null
        }
        val sectors = LeaderCore.sectorStats(stats, sectorOf, names)
        val emotion = LeaderCore.emotion(stats, barsByCode)
        val candidates = LeaderCore.candidates(stats, sectors, sectorOf, names, emotion)
            .map { it.copy(badges = computeBadges(barsByCode[it.stat.code] ?: emptyList())) }
        val warnings = stats.filter { s ->
            (s.brokeBoard && s.boards == 0) || s.close < s.ma5 * 0.99
        }.filter { s ->
            val sec = sectors.firstOrNull { it.name == sectorOf[s.code] }
            (sec != null && sec.limitUp >= 2) || s.limitCount20 >= 3
        }.map { s ->
            val reason = when {
                s.brokeBoard -> "今日断板（昨日涨停未封住）"
                s.close < s.ma5 -> "收盘跌破 5 日线"
                else -> "高位走弱"
            }
            s to reason
        }.sortedByDescending { it.first.boards }

        val data = ScanData(
            marketDate, pool.size, barsByCode.size, emotion, sectors, candidates, warnings,
            names, sectorOf, barsByCode
        )
        runCatching { saveCache(data) }
        data
    }

    /** 联网增量补拉池内日线 */
    suspend fun updateData(
        pool: List<String>,
        isCancelled: () -> Boolean = { false },
        onProgress: (done: Int, total: Int, code: String) -> Unit = { _, _, _ -> }
    ): Int = withContext(Dispatchers.IO) {
        var ok = 0
        val sem = Semaphore(4)
        val done = AtomicInteger(0)
        kotlinx.coroutines.coroutineScope {
            pool.map { code ->
                launch {
                    sem.withPermit {
                        if (!isCancelled()) {
                            val r = runCatching { dataPipe.loadDailyBars(code, incremental = true) }
                            if (r.getOrNull() != null) ok++
                        }
                    }
                    onProgress(done.incrementAndGet(), pool.size, code)
                }
            }.joinAll()
        }
        ok
    }

    /** 共振徽章：SSA 多头 / 缠论三买 / BB 上穿 MA6 / OBV 多头 / OBV 新高 */
    private fun computeBadges(bars: List<LeaderCore.Bar>): List<String> {
        val out = ArrayList<String>()
        if (bars.size < 60) return out
        // ① SSA 趋势分量斜率向上
        runCatching {
            val closes = bars.takeLast(200).map { it.close }.toDoubleArray()
            if (closes.size > 60) {
                val d = com.chin.stockanalysis.strategy.ssa.SsaEngine.decompose(closes, 30)
                val t = d.trend
                if (t.size > 6 && t[t.size - 1] > t[t.size - 6]) out.add("SSA多头")
            }
        }
        // ② 缠论三买（近 15 根内出现）
        runCatching {
            val cb = bars.takeLast(300).map {
                com.chin.stockanalysis.strategy.chanlun.ChanlunEngine.Bar(
                    it.date, it.open, it.high, it.low, it.close, it.volume
                )
            }
            val st = com.chin.stockanalysis.strategy.chanlun.ChanlunEngine.compute(cb)
            val b3 = st.bsp.lastOrNull { it.isBuy && (it.type == "3a" || it.type == "3b") }
            if (b3 != null && cb.size - 1 - b3.idx <= 15) out.add("缠论三买")
        }
        // ③ BB 上穿 MA6
        if (LeaderCore.bbCrossUp(bars)) out.add("BB上穿MA6")
        // ④ OBV
        val (obvAbove, obvNewHigh) = LeaderCore.obvFlags(bars)
        if (obvAbove) out.add("OBV多头")
        if (obvNewHigh) out.add("OBV新高")
        // ⑤ 筹码峰
        val (widthPct, peakShare, earned) = LeaderCore.chipStats(bars)
        if (earned > 80.0) out.add("⚠️高位获利盘")
        else if (widthPct < 20.0 && earned < 50.0) out.add("筹码低位集中")
        if (peakShare > 0.08) out.add("单峰密集")
        return out
    }

    /** 简化日线回测 */
    suspend fun backtest(data: ScanData): LeaderCore.BacktestResult = withContext(Dispatchers.Default) {
        LeaderCore.backtest(data.barsByCode, data.sectorOf)
    }

    // ── 缓存 ─────────────────────────────────────────────

    suspend fun loadCache(): ScanData? = withContext(Dispatchers.IO) {
        if (!cacheFile.exists()) return@withContext null
        runCatching {
            val o = JSONObject(cacheFile.readText())
            val emotion = o.getJSONObject("emotion")
            val sectors = o.getJSONArray("sectors").let { a ->
                (0 until a.length()).map { i ->
                    val s = a.getJSONObject(i)
                    LeaderCore.SectorStat(
                        s.getString("name"), s.getInt("limitUp"), s.getDouble("avgPct"),
                        s.getInt("maxBoards"), s.getString("leaderCode"),
                        s.getString("leaderName"), s.getInt("leaderBoards")
                    )
                }
            }
            val names = o.optJSONObject("names")?.let { n ->
                n.keys().asSequence().associateWith { n.optString(it) }
            } ?: emptyMap()
            val sectorOf = o.optJSONObject("sectorOf")?.let { n ->
                n.keys().asSequence().associateWith { n.optString(it) }
            } ?: emptyMap()
            val candidates = o.getJSONArray("candidates").let { a ->
                (0 until a.length()).map { i ->
                    val c = a.getJSONObject(i)
                    val st = c.getJSONObject("stat")
                    val stat = LeaderCore.StockStat(
                        st.getString("code"), st.getString("date"), st.getDouble("close"),
                        st.getDouble("pct"), st.getInt("boards"), st.getBoolean("isLimitUp"),
                        st.getBoolean("isFirstBoard"), st.getBoolean("isSecondBoard"),
                        st.getBoolean("brokeBoard"), st.getDouble("volRatio"),
                        st.getDouble("ma5"), st.getDouble("ma10"), st.getDouble("ma20"),
                        st.getDouble("closePos"), st.getDouble("ret5"), st.getDouble("ret20"),
                        st.getInt("limitCount20")
                    )
                    val secName = c.optString("sector", "")
                    LeaderCore.Candidate(
                        stat, c.getString("name"),
                        sectors.firstOrNull { it.name == secName },
                        c.getDouble("score"), c.getString("buyType"),
                        c.getJSONArray("reasons").let { r ->
                            (0 until r.length()).map { r.getString(it) }
                        },
                        c.getBoolean("watchOnly"),
                        c.optJSONArray("badges")?.let { b ->
                            (0 until b.length()).map { b.getString(it) }
                        } ?: emptyList()
                    )
                }
            }
            val warnings = o.optJSONArray("warnings")?.let { a ->
                (0 until a.length()).map { i ->
                    val w = a.getJSONObject(i)
                    val st = w.getJSONObject("stat")
                    LeaderCore.StockStat(
                        st.getString("code"), st.getString("date"), st.getDouble("close"),
                        st.getDouble("pct"), st.getInt("boards"), st.getBoolean("isLimitUp"),
                        st.getBoolean("isFirstBoard"), st.getBoolean("isSecondBoard"),
                        st.getBoolean("brokeBoard"), st.getDouble("volRatio"),
                        st.getDouble("ma5"), st.getDouble("ma10"), st.getDouble("ma20"),
                        st.getDouble("closePos"), st.getDouble("ret5"), st.getDouble("ret20"),
                        st.getInt("limitCount20")
                    ) to w.getString("reason")
                }
            } ?: emptyList()
            ScanData(
                o.getString("date"), o.getInt("total"), o.getInt("scanned"),
                LeaderCore.Emotion(
                    emotion.getString("stage"), emotion.getString("position"),
                    emotion.getInt("limitUpCount"), emotion.getInt("maxBoards"),
                    emotion.getDouble("yesterdayAvg"), emotion.getString("note")
                ),
                sectors, candidates, warnings, names, sectorOf, emptyMap()
            )
        }.getOrNull()
    }

    private fun saveCache(d: ScanData) {
        if (!dir.exists()) dir.mkdirs()
        fun statJson(s: LeaderCore.StockStat) = JSONObject().apply {
            put("code", s.code); put("date", s.date); put("close", s.close); put("pct", s.pct)
            put("boards", s.boards); put("isLimitUp", s.isLimitUp)
            put("isFirstBoard", s.isFirstBoard); put("isSecondBoard", s.isSecondBoard)
            put("brokeBoard", s.brokeBoard); put("volRatio", s.volRatio)
            put("ma5", s.ma5); put("ma10", s.ma10); put("ma20", s.ma20)
            put("closePos", s.closePos); put("ret5", s.ret5); put("ret20", s.ret20)
            put("limitCount20", s.limitCount20)
        }
        val o = JSONObject().apply {
            put("date", d.date); put("total", d.total); put("scanned", d.scanned)
            put("emotion", JSONObject().apply {
                put("stage", d.emotion.stage); put("position", d.emotion.position)
                put("limitUpCount", d.emotion.limitUpCount); put("maxBoards", d.emotion.maxBoards)
                put("yesterdayAvg", d.emotion.yesterdayAvg); put("note", d.emotion.note)
            })
            put("sectors", JSONArray().apply {
                d.sectors.forEach { s ->
                    put(JSONObject().apply {
                        put("name", s.name); put("limitUp", s.limitUp); put("avgPct", s.avgPct)
                        put("maxBoards", s.maxBoards); put("leaderCode", s.leaderCode)
                        put("leaderName", s.leaderName); put("leaderBoards", s.leaderBoards)
                    })
                }
            })
            put("candidates", JSONArray().apply {
                d.candidates.forEach { c ->
                    put(JSONObject().apply {
                        put("stat", statJson(c.stat)); put("name", c.name)
                        put("sector", c.sector?.name ?: ""); put("score", c.score)
                        put("buyType", c.buyType)
                        put("reasons", JSONArray().apply { c.reasons.forEach { put(it) } })
                        put("badges", JSONArray().apply { c.badges.forEach { put(it) } })
                        put("watchOnly", c.watchOnly)
                    })
                }
            })
            put("warnings", JSONArray().apply {
                d.warnings.forEach { (s, reason) ->
                    put(JSONObject().apply { put("stat", statJson(s)); put("reason", reason) })
                }
            })
            put("names", JSONObject().apply { d.names.forEach { (k, v) -> put(k, v) } })
            put("sectorOf", JSONObject().apply { d.sectorOf.forEach { (k, v) -> put(k, v) } })
        }
        cacheFile.writeText(o.toString())
    }
}
