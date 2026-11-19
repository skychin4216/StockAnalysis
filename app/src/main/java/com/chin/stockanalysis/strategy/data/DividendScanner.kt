package com.chin.stockanalysis.strategy.data

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.GlobalMarketCollector
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.UserWatchlistEntity
import com.chin.stockanalysis.strategy.topology.nodes.IndexBeta
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * ## 💰 高股息埋伏 —— **APK 端自算**（2026-10-27）
 *
 * 之前手机「股息」页只读 PC 同步的缓存（`DividendScanNode` 读 filesDir/dividend_watch.json），
 * 用户要求「APK 自己实现一份同样逻辑」。本文件即 Kotlin 镜像，
 * 与 PC `smalltools/_dividend_watch.py` 逐项对齐（阈值/公式/字段完全同口径）：
 *
 * | 环节 | PC | APK |
 * |---|---|---|
 * | 池子 | `POOL_GROUPS`（银行/煤炭/石油/钢铁/电力/高速/港口/建材/化工/消费 共 60 只） | 同一份 |
 * | 股息率 | 东财 `RPT_SHAREBONUS_DET`（近 4 年，税前每 10 股派息 /10 → 每股），近 365 日累加 | 同接口同算法 |
 * | 现价 | 腾讯 qt.gtimg | `GlobalMarketCollector.fetchAQuotes`（同源） |
 * | 位置 | kline_store 近 60 日 `(close-min(low))/(max(high)-min(low))` | `daily_snapshot` 近 60 根同公式 |
 * | 距 52 周高 | `close/max(high,250)-1` | 同 |
 * | 打分 | 股息率 35 + 位置 40 + 深跌 15 + 分红年限 10 | 同权重 |
 * | 分级 | ≥70 S / ≥55 A / ≥42 B / 其余观察 | 同 |
 *
 * 输出 JSON 与 PC 的 `_dividend_watch.json` **字段一致**（generated_at/capital/n_pool/n_hit/rows），
 * 因此：
 * - 手机「⟳ 刷新」= 本文件现算 → 落盘 `filesDir/dividend_local.json` 展示；
 * - 手机「☁ 云同步」= 把该 JSON 传 COS（`cloud_sync.dividend_apk_key`）→ PC `_dividend_watch.pull_apk()` 可取。
 */
object DividendScanner {

    private const val TAG = "DividendScanner"
    // 2026-11-09：分红窗口 1500→4500 天，旧缓存是 4 年截断数据，换文件名强制重拉
    private const val CACHE_NAME = "dividend_div_cache_v2.json"
    private const val OUT_NAME = "dividend_local.json"
    private const val OUT_HIGH_DIV = "dividend_highdiv.json"
    private const val TTL_HOURS = 12

    /** 高股息池在 user_watchlist 的来源标记（股票池中心据此单独分区/筛选）。 */
    const val HIGH_DIV_SOURCE = "highdiv"

    /**
     * 严苛高股息池筛选参数（2026-11-07 用户口径）：
     * 高股息 + 周期 + 不会退市(央企/龙头白名单) + 分红连续性 + 派息率健康 + 现金流 + 低负债。
     */
    data class HighDivOptions(
        val minDivYield: Double = 4.0,           // 股息率下限（高于通用入池线 2%）
        val minDivYears: Int = 5,                // 连续分红年数下限（分红连续性）
        val maxDebt: Double = 65.0,             // 资产负债率上限 %（银行/保险豁免）
        val maxDist52w: Double = -0.15,         // 距52周高阈值：≤该值视为历史相对低位（高息埋伏区）
        val requireSoeLeader: Boolean = true,    // 仅限「央企/龙头·不会退市」白名单 pool()
        val minOperatingCashFlow: Double = 0.0, // 经营现金流净额下限（元）；0=不查
        val minPayoutRatio: Double = 0.0,       // 派息率下限（30%~70%健康）；需EPS数据，暂未接入
        val maxPayoutRatio: Double = 0.0,       // 派息率上限；0=不查
        val capital: Double = 100000.0,
        val top: Int = 20
    )

    /** 池子（与 PC POOL_GROUPS 完全一致）。 */
    private val POOL_GROUPS = linkedMapOf(
        "银行" to "601398 601939 601288 601988 601328 600036 601166 600000 600016 601818 " +
            "601998 600015 601169 601229 600926 601838 601658 601916",
        "煤炭" to "601088 601225 600188 601898 600971 600985 601699 000983",
        "石油" to "600028 601857 600938 601808 600583",
        "钢铁" to "600019 600010 000898 000709 600282",
        "电力" to "600900 600011 600886 600795 000883 601985",
        "高速" to "600548 601518 600377",
        "港口" to "600018 601018",
        "建材" to "600585 600801",
        "化工资源" to "600141 600096 000792 600426",
        "消费" to "000651 000333 600690",
        // 2026-10-29 依《四大行业高股息分析与操作指引》补充 10 个高息行业（与 PC POOL_GROUPS 同源）
        "保险" to "601318 601601 601628 601336 601319",
        "通信运营" to "600941 601728 600050",
        "铁路" to "601006 601333 600125",
        "水务燃气" to "601158 600461 000685 601139 002267",
        "白酒" to "000568 002304 000858 600519 600809",
        "有色" to "601600 000807 600362 000630",
        "券商" to "600030 601688 601211 000776",
        "出版传媒" to "601098 601928 600373 601900",
        "医药商业" to "000028 601607 600998",
        "汽车零部件" to "600741 000559"
    )

    /**
     * 股息率三条线（2026-11-08 修订：取消「<5% 压 B」硬闸，评级改由 5 维评分决定）：
     * · **MIN_DIV_YIELD = 2.0** = 入池底线，取「银行定存利率 2%」作参考（低于它不值得当收息票）
     * · **HIGH_DIV_YIELD = 5.0** = 合格高息线（仅标签 / 表格分隔线）：≥5.0% 视为「合格高息」，
     *   但**不再硬压级**——低位高息票即便 <5% 也可凭 5 维评分达 A 级 / 建议买入。
     * · **BANK_DEPOSIT_YIELD = 2.0** = 银行定存利率，作为评分第 5 维「超额收益」的基准。
     * PC 端 `_dividend_watch.MIN_DIV_YIELD / HIGH_DIV_YIELD / BANK_DEPOSIT_YIELD` 同值，改一处必须同步另一端。
     */
    const val MIN_DIV_YIELD = 2.0
    const val HIGH_DIV_YIELD = 5.0
    const val BANK_DEPOSIT_YIELD = 2.0

private val GRADE_AMOUNT = mapOf("S" to 15000.0, "A" to 10000.0, "B" to 5000.0)

// ── 2026-11-11 用户需求⑥：综合评分 grade_score（PC _dividend_watch.py 同式）──
// 五要素 = 派息概率25 + 股息率25 + 距低位20 + 距高位15 + 板块前景15。
// 旧 scoreRow 保留为基础分；评级、排序一律用 gradeScore。state 只作标签不参与排序。
// ⚠ 改这张表或任一权重，必须同步 smalltools/_dividend_watch.py。
private val SECTOR_OUTLOOK = mapOf(
    "银行" to 7.0, "煤炭" to 7.5, "石油" to 7.5, "电力" to 7.0, "高速" to 6.5,
    "港口" to 6.5, "铁路" to 6.5, "水务燃气" to 7.0, "通信运营" to 7.0,
    "保险" to 6.0, "白酒" to 6.0, "消费" to 6.0, "化工资源" to 6.5,
    "有色" to 6.0, "家电" to 6.0, "汽车零部件" to 5.5, "医药商业" to 5.0,
    "出版传媒" to 5.0, "券商" to 4.5, "钢铁" to 4.0, "建材" to 3.5, "地产" to 3.0
)

private fun sectorOutlookOf(sector: String): Double {
    for ((k, v) in SECTOR_OUTLOOK) if (k in sector) return v
    return 5.0
}

private fun payoutProbOf(divYears: Int, payout: Double): Double {
    var base = when {
        divYears >= 5 -> 0.92
        divYears >= 3 -> 0.82
        divYears == 2 -> 0.68
        divYears == 1 -> 0.50
        else -> 0.35
    }
    if (payout > 0) {
        when {
            payout > 100 -> base -= 0.15
            payout < 20 -> base -= 0.05
            payout in 30.0..70.0 -> base += 0.05
        }
    }
    return Math.round(base.coerceIn(0.05, 1.0) * 1000) / 1000.0
}

private fun gradeScoreOf(divYield: Double, pos: Double?, dist: Double?, divYears: Int,
                         sector: String, payout: Double): Double {
    val prob = payoutProbOf(divYears, payout) * 100.0
    val yld = (divYield / 8.0).coerceAtMost(1.0).coerceAtLeast(0.0) * 100.0
    val low = if (pos != null) (1.0 - pos.coerceIn(0.0, 1.0)) * 100.0 else 50.0
    val high = if (dist != null) (kotlin.math.abs(dist) / 0.45).coerceAtMost(1.0) * 100.0 else 50.0
    val outlook = sectorOutlookOf(sector) * 10.0
    val s = 0.25 * prob + 0.25 * yld + 0.20 * low + 0.15 * high + 0.15 * outlook
    return Math.round(s * 10) / 10.0
}

    private fun sdf(): SimpleDateFormat = SimpleDateFormat("yyyy-MM-dd", Locale.CHINA)

    fun fullCode(bare: String): String {
        val b = bare.trim()
        if (b.length != 6 || !b.all { it.isDigit() }) return b
        return when (b[0]) {
            '6' -> "sh$b"
            '0', '3' -> "sz$b"
            else -> "bj$b"
        }
    }

    fun pool(): List<Pair<String, String>> {
        val out = ArrayList<Pair<String, String>>()
        for ((sector, s) in POOL_GROUPS) {
            for (bare in s.split(" ").filter { it.isNotBlank() }) {
                out.add(fullCode(bare) to sector)
            }
        }
        return out
    }

    // ── 数据层 ──

    private data class Bar(val date: String, val high: Double, val low: Double, val close: Double)

    private suspend fun bars(ctx: Context, code: String): List<Bar> {
        val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
        // DAO 是 ORDER BY date DESC，这里翻成升序（与 kline_store 的 snaps 同序）
        return dao.getByCode(code, 320)
            .sortedBy { it.date }
            .map { Bar(it.date, it.high.coerceAtLeast(0.0), it.low.coerceAtLeast(0.0), it.close) }
    }

    private fun posInRange(bars: List<Bar>, win: Int = 60): Double? {
        if (bars.size < win + 1) return null
        val seg = bars.takeLast(win)
        val lo = seg.minOf { it.low }
        val hi = seg.maxOf { it.high }
        if (hi <= lo) return null
        return (seg.last().close - lo) / (hi - lo)
    }

    private fun dist52w(bars: List<Bar>): Double? {
        val seg = if (bars.size >= 250) bars.takeLast(250) else bars
        if (seg.size < 60) return null
        val hi = seg.maxOf { it.high }
        return if (hi > 0) seg.last().close / hi - 1.0 else null
    }

    private fun ma(bars: List<Bar>, win: Int): Double? {
        if (bars.size < win) return null
        return bars.takeLast(win).sumOf { it.close } / win
    }

    /** 2026-10-28：板块归属（因子页「是否周期股」标签用）；不在股息池内返回 null。 */
    fun sectorOf(bare: String): String? {
        val b = if (bare.length > 6) bare.takeLast(6) else bare
        for ((sector, s) in POOL_GROUPS) if (s.split(" ").contains(b)) return sector
        return null
    }

    /** 2026-10-28：股息率%（近一年每股派息合计 / 现价）；取不到返回 null。 */
    suspend fun yieldOf(ctx: Context, bare: String, price: Double): Double? {
        if (price <= 0) return null
        val b = if (bare.length > 6) bare.takeLast(6) else bare
        val m = try { fetchDividends(ctx, listOf(b)) } catch (e: Exception) { return null }
        val list = m[b].orEmpty()
        if (list.isEmpty()) return null
        val oneYearAgo = sdf().format(Date(System.currentTimeMillis() - 365L * 24 * 3600 * 1000))
        val recent = list.filter { it.first >= oneYearAgo }.ifEmpty { list.take(1) }
        val dps = recent.sumOf { it.second }
        return if (dps > 0) dps / price * 100 else null
    }

    /**
     * 东财分红（近 12 年），12h 文件缓存。返回 bare6 → [{date, dps}]。
     * 2026-11-09 用户报「年≥5 全是 ✗」：原来 cutoffDays=1500（≈4.1 年），自然年去重最多 ~4 年，
     * 「连续分红≥5 年」永远不达标。拉长到 4500 天（≈12 年）后 years 才可能 ≥5。
     */
    private suspend fun fetchDividends(
        ctx: Context,
        codes: List<String>,
        ttlHours: Int = TTL_HOURS,
        cutoffDays: Int = 4500
    ): Map<String, List<Pair<String, Double>>> = withContext(Dispatchers.IO) {
        val cacheFile = File(ctx.filesDir, CACHE_NAME)
        val now = System.currentTimeMillis()
        if (cacheFile.isFile) {
            try {
                val c = JSONObject(cacheFile.readText())
                val ts = c.optLong("_ts", 0L)
                val data = c.optJSONObject("data")
                if (ts > 0 && now - ts < ttlHours * 3600_000L && data != null) {
                    val decoded = decodeDivs(data)
                    // 2026-11-08 用户报「高息只剩一两只」：缓存可能是上次**部分批次失败**时写的，
                    // 只覆盖少量票却仍被当成完整缓存复用 → 整页只剩那几只。
                    // 覆盖率不足一半就视为不完整，走网络重新拉（拉完会覆盖缓存）。
                    if (decoded.size * 2 >= codes.size) return@withContext decoded
                    Log.w(TAG, "分红缓存不完整(${decoded.size}/${codes.size})，重新拉取")
                }
            } catch (e: Exception) {
                Log.w(TAG, "分红缓存损坏: ${e.message}")
            }
        }
        val out = JSONObject()
        val bares = codes.map { if (it.length > 6) it.substring(2) else it }
        val cutoff = sdf().format(Date(now - cutoffDays.toLong() * 24 * 3600 * 1000))
        for (chunk in bares.chunked(50)) {
            val filter = "(SECURITY_CODE in (" + chunk.joinToString(",") { "\"$it\"" } + "))"
            val params = linkedMapOf(
                "reportName" to "RPT_SHAREBONUS_DET",
                "columns" to "SECURITY_CODE,SECURITY_NAME_ABBR,REPORT_DATE," +
                    "PRETAX_BONUS_RMB,EX_DIVIDEND_DATE",
                "filter" to filter,
                "pageSize" to "500",
                "sortColumns" to "EX_DIVIDEND_DATE",
                "sortTypes" to "-1",
                "source" to "WEB",
                "client" to "WEB"
            )
            val qs = params.entries.joinToString("&") {
                URLEncoder.encode(it.key, "UTF-8") + "=" + URLEncoder.encode(it.value, "UTF-8")
            }
            var body = httpGet(
                "https://datacenter-web.eastmoney.com/api/data/v1/get?$qs",
                mapOf("Referer" to "https://data.eastmoney.com/")
            )
            if (body.isNullOrBlank()) {
                // 2026-11-08：单批失败直接 continue 会让后半池的票「近 4 年无分红记录」→
                // 命中只剩一两只。这里重试一次（300ms），仍失败才跳过该批。
                try { Thread.sleep(300) } catch (_: Exception) { }
                body = httpGet(
                    "https://datacenter-web.eastmoney.com/api/data/v1/get?$qs",
                    mapOf("Referer" to "https://data.eastmoney.com/")
                )
            }
            if (body.isNullOrBlank()) {
                Log.w(TAG, "分红批次失败，跳过 ${chunk.size} 只")
                continue
            }
            try {
                val arr = JSONObject(body).optJSONObject("result")?.optJSONArray("data") ?: continue
                for (i in 0 until arr.length()) {
                    val x = arr.optJSONObject(i) ?: continue
                    val exd = x.optString("EX_DIVIDEND_DATE").take(10)
                    if (exd.isBlank() || exd < cutoff) continue
                    val code = x.optString("SECURITY_CODE")
                    if (code.isBlank() || x.isNull("PRETAX_BONUS_RMB")) continue
                    val dps = x.optDouble("PRETAX_BONUS_RMB", 0.0) / 10.0
                    val name = x.optString("SECURITY_NAME_ABBR")
                    val list = out.optJSONArray(code) ?: JSONArray().also { out.put(code, it) }
                    list.put(JSONObject().put("date", exd).put("dps", dps).put("name", name))
                }
            } catch (e: Exception) {
                Log.w(TAG, "分红解析失败: ${e.message}")
            }
        }
        if (out.length() > 0) {
            try {
                cacheFile.writeText(JSONObject().put("_ts", now).put("data", out).toString())
            } catch (e: Exception) {
                Log.w(TAG, "分红缓存写盘失败: ${e.message}")
            }
            return@withContext decodeDivs(out)
        }
        emptyMap()
    }

    private fun decodeDivs(data: JSONObject): Map<String, List<Pair<String, Double>>> {
        val out = HashMap<String, MutableList<Pair<String, Double>>>()
        for (code in data.keys()) {
            val arr = data.optJSONArray(code) ?: continue
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                out.getOrPut(code) { ArrayList() }
                    .add(o.optString("date") to o.optDouble("dps", 0.0))
            }
        }
        return out
    }

    /** 三小数位；null → JSONObject.NULL（与现有 pos60/dist52w 同格式）。 */
    private fun r3(v: Double?): Any =
        if (v == null) JSONObject.NULL else Math.round(v * 1000) / 1000.0

    private fun httpGet(url: String, headers: Map<String, String> = emptyMap()): String? {
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 15000
                readTimeout = 15000
                setRequestProperty("User-Agent", "Mozilla/5.0")
                headers.forEach { (k, v) -> setRequestProperty(k, v) }
            }
            if (conn.responseCode != 200) {
                Log.w(TAG, "HTTP ${conn.responseCode} $url")
                null
            } else {
                conn.inputStream.bufferedReader().use { it.readText() }
            }
        } catch (e: Exception) {
            Log.w(TAG, "请求失败: ${e.message}")
            null
        } finally {
            runCatching { conn?.disconnect() }
        }
    }

    // ── 打分（5 维，与 PC _dividend_watch.py 同步；2026-11-08 加「银行利息对比」第 5 维）──

    /**
     * 评分（5 维，权重和 100）：
     * ① 股息率(绝对) 25      —— 股息率越高越好（≥8% 满分）
     * ② 银行利息对比(超额) 15 —— (股息率 − 银行定存 BANK_DEPOSIT_YIELD)/5% 满分：相对无风险收益的吸引力
     * ③ 位置 pos60 35         —— 越深埋(低位)越好（回测：跌透了比刚跌一点好得多）
     * ④ 距52周高(深跌) 15     —— 离 52 周高越远(深跌)越好
     * ⑤ 分红连续性 10         —— 连续分红年数越多越好
     * 注：埋伏区/深度埋伏判定与以上均用【叠加上证指数后】的 pos/dist（见 scan/scanHighDiv 的 posUse/distUse）。
     */
    private fun scoreRow(divYield: Double, pos: Double?, dist: Double?, divYears: Int): Double {
        var s = 0.0
        // ① 股息率(绝对) 25
        s += ((divYield / 8.0).coerceAtMost(1.0)) * 25.0
        // ② 银行利息对比(超额) 15 —— 相对无风险收益
        val excess = (divYield - BANK_DEPOSIT_YIELD).coerceAtLeast(0.0)
        s += ((excess / 5.0).coerceAtMost(1.0)) * 15.0
        // ③ 位置 pos60 35
        if (pos != null) {
            s += when {
                pos <= 0.20 -> 35.0
                pos <= 0.35 -> 29.0
                pos <= 0.45 -> 21.0
                pos <= 0.60 -> 11.0
                pos <= 0.80 -> 4.0
                else -> 0.0
            }
        }
        // ④ 距52周高(深跌) 15
        if (dist != null) {
            s += when {
                dist <= -0.40 -> 15.0
                dist <= -0.30 -> 11.0
                dist <= -0.20 -> 6.0
                else -> 0.0
            }
        }
        // ⑤ 分红连续性 10
        s += when {
            divYears >= 3 -> 10.0
            divYears == 2 -> 6.0
            divYears == 1 -> 2.0
            else -> 0.0
        }
        return Math.round(minOf(100.0, s) * 10) / 10.0
    }

    private fun gradeOf(score: Double): String = when {
        score >= 70 -> "S"
        score >= 55 -> "A"
        score >= 42 -> "B"
        else -> "观察"
    }

    private fun expectOf(pos: Double?): Pair<Double, Int> {
        if (pos == null) return 8.0 to 55
        val p = minOf(0.60, maxOf(0.0, pos))
        val ret = 8.0 + (0.45 - p) * 12.0
        val days = Math.round(45 + (0.45 - p) * 40).toInt()
        return (Math.round(ret * 100) / 100.0) to maxOf(25, days)
    }

    private fun stateOf(pos: Double?, dist: Double?): String = when {
        pos == null -> "数据不足"
        pos <= 0.20 && (dist == null || dist <= -0.35) -> "🟢 深度埋伏"
        pos <= 0.35 -> "🟢 埋伏区"
        pos <= 0.45 -> "🟡 可小仓"
        pos <= 0.60 -> "⚪ 等回落"
        else -> "🔴 高位勿追"
    }

    /** 2026-11-09 用户需求：状态转成分数（可排序），埋伏区得分高于高位。 */
    fun stateScoreOf(pos: Double?, dist: Double?): Int = when {
        pos == null -> 0
        pos <= 0.20 && (dist == null || dist <= -0.35) -> 5   // 深度埋伏
        pos <= 0.35 -> 4                                     // 埋伏区
        pos <= 0.45 -> 3                                     // 可小仓
        pos <= 0.60 -> 2                                     // 等回落
        else -> 1                                            // 高位勿追
    }

    private fun ttHint(pos: Double?): String = when {
        pos == null -> "—"
        pos <= 0.45 -> "底仓不动吃趋势（回测：埋伏段做T是负贡献）"
        pos >= 0.80 -> "高位可分批减 1/3（pos≥0.8），回落 pos≤0.4 再接"
        else -> "小仓可做T（区间见做T页），别动底仓"
    }

    // ── 主扫描 ──

    /** 与 PC `scan()` 同口径；返回结构也相同，可直接被 PC 复用/上传 COS。 */
    // 2026-11-16 修「格力电器搜不到」：池 94 只但原来只存前 40 名，格力(综合分64.7)排到 40 名外被截断
    // → rows 直接覆盖全池命中（页面本来就全量渲染、不额外截断）
    suspend fun scan(ctx: Context, capital: Double = 100000.0, top: Int = 200): JSONObject =
        withContext(Dispatchers.IO) {
            val items = pool()
            val codes = items.map { it.first }
            var divErr = ""
            val divs = try {
                fetchDividends(ctx, codes)
            } catch (e: Exception) {
                Log.w(TAG, "分红数据不可用: ${e.message}")
                divErr = e.javaClass.simpleName + ": " + (e.message ?: "")
                emptyMap()
            }
            // 2026-10-31 用户反馈「高息页没有显示股息/分类」：
            // 分红源整体失败时 divs 为空 → 每只票 divYield=0 → 全被 2% 底线筛掉 →
            // 页面显示「0 只命中」，看不出是数据源挂了。这里把失败原因写进 doc，页面明确报错。
            if (divs.isEmpty()) {
                // 2026-11-08 修「高息页突然没有数据、日期还停在昨天」：
                // 原来分红源失败就直接用 rows=[] **覆盖**掉上一次成功的文件 —— 雷达页点一次
                // 「刷新」调本方法，只要分红接口抖一下，整页高息表就被清空（用户看到的 0 只命中）。
                // 现在：旧文件里有数据就**沿用旧 rows**（标 stale=true + 错误原因），绝不覆盖成空。
                val oldRows = try {
                    val f = File(ctx.filesDir, OUT_NAME)
                    if (f.exists() && f.length() >= 4) {
                        JSONObject(f.readText()).optJSONArray("rows") ?: JSONArray()
                    } else JSONArray()
                } catch (e: Exception) {
                    JSONArray()
                }
                val oldDoc = try {
                    val f = File(ctx.filesDir, OUT_NAME)
                    if (f.exists() && f.length() >= 4) JSONObject(f.readText()) else null
                } catch (e: Exception) {
                    null
                }
                val bad = JSONObject().apply {
                    put("generated_at", SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA)
                        .format(Date()))
                    put("capital", capital)
                    put("n_pool", items.size)
                    put("n_hit", oldRows.length())
                    put("skipped_no_bars", 0)
                    put("source", "apk")
                    put("div_source_ok", false)
                    put("div_error", if (divErr.isNotBlank()) divErr
                    else "东财分红接口返回空（RPT_SHAREBONUS_DET）")
                    if (oldRows.length() > 0) {
                        // 沿用上一次成功的行，日期也沿用（页面显示「数据 <日期> · 本次刷新失败」）
                        put("rows", oldRows)
                        put("stale", true)
                        put("data_date", oldDoc?.optString("data_date") ?: "")
                        put("generated_at", oldDoc?.optString("generated_at")
                            ?: getString("generated_at"))
                    } else {
                        put("rows", JSONArray())
                    }
                }
                try {
                    // 只有在「旧文件也没有可用 rows」时才写盘；有旧数据就不动它
                    if (oldRows.length() == 0) {
                        File(ctx.filesDir, OUT_NAME).writeText(bad.toString())
                    }
                } catch (e: Exception) {
                    Log.w(TAG, "落盘失败: ${e.message}")
                }
                return@withContext bad
            }
            val quotes = try {
                GlobalMarketCollector.fetchAQuotes(codes)
            } catch (e: Exception) {
                Log.w(TAG, "实时行情失败（回落到日线收盘）: ${e.message}")
                emptyMap()
            }
            // 2026-11-08：腾讯实时整体不可用时（本机实测偶发），用东财 ulist.np 兜底取价，
            // 避免「价格全 0 → 全被 skipped_no_bars 跳过 → 页面命中 0」。
            val emQuotes: Map<String, com.chin.stockanalysis.stock.StockRealtime> =
                if (quotes.size < codes.size / 2) {
                    runCatching {
                        com.chin.stockanalysis.stock.data.sources.EastMoneyStockSource().fetchRealtime(codes)
                    }.getOrDefault(emptyMap())
                } else emptyMap()
            fun priceOf(fullCode: String): Double {
                val b = if (fullCode.length > 6) fullCode.takeLast(6) else fullCode
                return quotes[fullCode]?.price?.takeIf { it > 0 }
                    ?: emQuotes[fullCode]?.price?.takeIf { it > 0 }
                    ?: emQuotes[b]?.price?.takeIf { it > 0 }
                    ?: 0.0
            }
            val cutoff12 = sdf().format(Date(System.currentTimeMillis() - 365L * 24 * 3600 * 1000))
            val rows = ArrayList<JSONObject>()
            val db = StockDatabase.getInstance(ctx)
            val idx = IndexBeta.series(ctx)   // 上证指数序列（叠加上证算高低点）
            // 2026-11-08：数据日期（本机日线最新交易日）——页面用它代替「今天」，避免缓存/周末显示串日期
            val dataDate = runCatching {
                db.dailySnapshotDao().getAvailableDates(1).firstOrNull()
            }.getOrNull() ?: ""
            var skippedNoBars = 0
            var noDivRec = 0
            var stSkipped = 0
            var lowYieldSkipped = 0
            for ((code, sector) in items) {
                val bs = bars(ctx, code)
                val bare = if (code.length > 6) code.substring(2) else code
                // 2026-10-30 用户口径修正：原要求本机有 ≥80 根日线才入池，而 APK 只有部分票
                // （主要是做过的持仓/自选）日线够深度 → 格力/海尔/神华这类 ≥5% 高息票被整片筛掉，
                // 表里只剩兖矿能源。现改为「有实时价就能算股息率」，pos60/距52周高 在根数不足时按「—」展示。
                val price = priceOf(code).takeIf { it > 0 }
                    ?: bs.lastOrNull()?.close ?: 0.0
                if (price <= 0) {
                    skippedNoBars++
                    continue
                }
                val recs = divs[bare] ?: emptyList()
                if (recs.isEmpty()) {
                    noDivRec++          // 该票近 12 年无分红记录（或接口缺该票）
                    continue
                }
                val dps12 = recs.filter { it.first >= cutoff12 }.sumOf { it.second }
                val years = recs.map { it.first.take(4) }.toSet().size
                val divYield = dps12 / price * 100.0
                val name = quotes[code]?.name?.takeIf { it.isNotBlank() } ?: code
                if (name.uppercase().contains("ST")) { stSkipped++; continue }   // 风险警示直接排除
                if (divYield < MIN_DIV_YIELD) { lowYieldSkipped++; continue }     // 低于 2%（银行定存参考线）
                val pos = posInRange(bs)
                val dist = dist52w(bs)
                // 叠加指数后的值：失败/缺指数则回退原始值（优雅降级）
                val adj = runCatching {
                    IndexBeta.compute(bs.map { IndexBeta.Bar(it.date, it.high, it.low, it.close) }, idx)
                }.getOrNull()
                val posUse = adj?.pos60Adj ?: pos
                val distUse = adj?.dist52wAdj ?: dist
                val snap = db.dailySnapshotDao().getByCode(code, 1).firstOrNull()
                val pe = snap?.pe ?: 0.0
                val payout = if (pe > 0) Math.round(divYield * pe * 10) / 10.0 else 0.0
                val debt = snap?.debtToAsset ?: Double.NaN
                val ocf = snap?.operatingCashFlow ?: Double.NaN
                val score = scoreRow(divYield, posUse, distUse, years)
                // 2026-11-11：综合分 = 派息概率+股息率+距低位+距高位+板块前景，评级/排序全用它
                val gradeScore = gradeScoreOf(divYield, posUse, distUse, years, sector, payout)
                var grade = gradeOf(gradeScore)
                // 仅当股息率低于银行定存(BANK_DEPOSIT_YIELD) 才兜底压 B（入池底线=2.0% 实际不触发）。
                if (divYield < BANK_DEPOSIT_YIELD && grade != "B") grade = "B"
                val (expRet, expDays) = expectOf(posUse)
                val amount = minOf(GRADE_AMOUNT[grade] ?: 0.0, capital * 0.15)
                rows.add(JSONObject().apply {
                    put("code", code)
                    put("name", name)
                    put("sector", sector)
                    put("price", Math.round(price * 100) / 100.0)
                    put("div_yield", Math.round(divYield * 100) / 100.0)
                    put("div_years", years)
                    put("payout", payout)
                    put("debt", if (debt.isNaN()) JSONObject.NULL else Math.round(debt * 100) / 100.0)
                    put("ocf", if (ocf.isNaN()) JSONObject.NULL else ocf)
                    put("pos60", r3(pos))
                    put("dist52w", r3(dist))
                    put("pos60_adj", r3(adj?.pos60Adj))
                    put("dist52w_adj", r3(adj?.dist52wAdj))
                    put("high52_adj", r3(adj?.high52Adj))
                    put("low52_adj", r3(adj?.low52Adj))
                    put("idx_now", if (adj != null) Math.round(adj.idxNow * 100) / 100.0 else JSONObject.NULL)
                    put("ma20", ma(bs, 20)?.let { Math.round(it * 100) / 100.0 } ?: JSONObject.NULL)
                    put("score", score)
                    put("grade_score", gradeScore)
                    put("payout_prob", payoutProbOf(years, payout))
                    put("sector_outlook", sectorOutlookOf(sector))
                    put("grade", grade)
                    put("state", stateOf(posUse, distUse))
                    // 2026-11-09 用户需求：状态转成分数，可排序（埋伏区得分高于高位）
                    put("state_score", stateScoreOf(posUse, distUse))
                    put("suggest_amount", Math.round(amount))
                    put("exp_ret_pct", expRet)
                    put("exp_days", expDays)
                    put("tt_hint", ttHint(posUse))
                    put("source", "apk")
                })
            }
            // 2026-11-11 用户需求⑥：按综合分 grade_score 降序；state 只作状态标签，不参与排序。
            rows.sortWith(compareByDescending<JSONObject> {
                if (it.isNull("grade_score")) it.optDouble("score", 0.0)
                else it.optDouble("grade_score", 0.0)
            }.thenByDescending { it.optDouble("div_yield", 0.0) })
            // 2026-11-08 用户报「刷新一下就没数据」：本次算出 0 只（行情/日线短暂失败）
            // **不覆盖**上次成功的 rows，沿用并标 stale —— 表里始终有内容，不至于被一次刷新清空。
            var kept: List<JSONObject> = if (rows.size > top) rows.subList(0, top) else rows
            var stale = false
            var oldDoc: JSONObject? = null
            if (kept.isEmpty()) {
                oldDoc = runCatching {
                    val f = File(ctx.filesDir, OUT_NAME)
                    if (f.exists() && f.length() >= 4) JSONObject(f.readText()) else null
                }.getOrNull()
                val oldRows = oldDoc?.optJSONArray("rows") ?: JSONArray()
                if (oldRows.length() > 0) {
                    val tmp = ArrayList<JSONObject>(oldRows.length())
                    for (i in 0 until oldRows.length()) oldRows.optJSONObject(i)?.let { tmp.add(it) }
                    kept = tmp
                    stale = true
                }
            }
            val doc = JSONObject().apply {
                put("generated_at", SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA)
                    .format(Date()))
                put("capital", capital)
                put("n_pool", items.size)
                put("n_hit", rows.size)
                put("stale", stale)
                put("skipped_no_bars", skippedNoBars)
                put("div_source_ok", true)
                // 2026-10-31：诊断计数 —— 池里有多少票「近4年无分红记录」被跳过，
                // 页面把这三个数（池/无日线/无分红）都显示出来，才能定位"为什么没股息"。
                put("n_no_div", noDivRec)
                put("n_st", stSkipped)
                put("n_low_yield", lowYieldSkipped)
                put("n_em_quotes", emQuotes.size)
                put("data_date", if (dataDate.isNotBlank()) dataDate
                else oldDoc?.optString("data_date") ?: "")
                put("div_codes", divs.size)
                put("source", "apk")
                put("rows", JSONArray().also { a -> kept.forEach { a.put(it) } })
            }
            try {
                File(ctx.filesDir, OUT_NAME).writeText(doc.toString())
            } catch (e: Exception) {
                Log.w(TAG, "落盘失败: ${e.message}")
            }
            doc
        }

    fun localFile(ctx: Context): File = File(ctx.filesDir, OUT_NAME)

    /** 读本机高息扫描结果（dividend_local.json）中指定票的行；用于详情页与「💰高息」页同源展示。 */
    fun localRow(ctx: Context, bare: String): JSONObject? {
        val f = localFile(ctx)
        if (!f.isFile) return null
        val doc = try { JSONObject(f.readText()) } catch (_: Exception) { return null }
        val rows = doc.optJSONArray("rows") ?: return null
        for (i in 0 until rows.length()) {
            val r = rows.optJSONObject(i) ?: continue
            if (r.optString("code").takeLast(6) == bare) return r
        }
        return null
    }

    // ══════════════════════════════════════════════════════════════════════════
    // 🧧 分红操盘（2026-10-28 新增）—— **本机自算，不再依赖 PC 下载**
    //   PC 端 `_dividend_hold.py --upload` → COS → APK 下载这条路经常失败，
    //   且用户要的「建议买多少手 / 小仓可做T / 点击直接看做T方案」本来就是本地数据能算的，
    //   所以这里按 PC 同口径在 APK 复算（分红数据复用本类的东财缓存，日线用 daily_snapshot）。
    //
    //   口径（与 `_dividend_hold.py` 对齐）：
    //   · 红利税差别化：持股 <1月 20% / 1月~1年 10% / ≥1年 0（按 buyDate 推算）
    //   · 除权参考价 = 现价 − 每股派息（那天跌是机械除权，不算破位）
    //   · 建议买入手数 = 目标单票市值(本金×20%) / 现价 − 现有手数，按 3 批投入
    //   · 小仓（市值 < 1 万）→ 适合做T，给低吸/高抛价与每次股数
    // ══════════════════════════════════════════════════════════════════════════

    data class HoldInput(
        val name: String,
        val bare: String,
        val qty: Int,
        val cost: Double,
        val buyDate: String = "",
        val price0: Double = 0.0
    )

    private fun holdYears(buyDate: String): Double {
        if (buyDate.isBlank()) return 2.0          // 未知按 ≥1 年（不征税），保守提示会写进 note
        return try {
            val d = sdf().parse(buyDate) ?: return 2.0
            (System.currentTimeMillis() - d.time) / (365.0 * 24 * 3600 * 1000)
        } catch (e: Exception) {
            2.0
        }
    }

    private fun taxRateOf(years: Double): Int = when {
        years < 1.0 / 12 -> 20
        years < 1.0 -> 10
        else -> 0
    }

    /** 近 20 日振幅中位数（%）—— 做T空间的粗估，口径同 PC `_dividend_hold` 的 amp20。 */
    private fun amp20Of(bars: List<Bar>): Double {
        val seg = bars.takeLast(20).mapNotNull { b ->
            if (b.close > 0 && b.high > 0 && b.low > 0) (b.high - b.low) / b.close * 100 else null
        }.sorted()
        if (seg.isEmpty()) return 0.0
        return seg[seg.size / 2]
    }

    /**
     * 生成持仓分红操盘卡（PC `dividend_hold.json` 同形 + APK 新增建议买入手数/分批/做T方案）。
     *
     * @param capital 账户本金（用于算目标单票市值；<=0 时按 10 万默认，只在 note 里标注）
     */
    suspend fun holdPlan(ctx: Context, holds: List<HoldInput>, capital: Double = 0.0): JSONObject {
        val divs = try {
            fetchDividends(ctx, holds.map { it.bare })
        } catch (e: Exception) {
            Log.w(TAG, "分红数据不可用: ${e.message}")
            emptyMap()
        }
        val cap = if (capital > 0) capital else 100000.0
        val cards = ArrayList<JSONObject>()
        for (h in holds) {
            val bars = bars(ctx, fullCode(h.bare))
            val price = if (h.price0 > 0) h.price0
            else (bars.lastOrNull()?.close ?: 0.0)
            // 2026-10-28：NaN/Inf 也要挡掉（`NaN <= 0` 为 false，会穿透到 JSONObject.put 抛
            // "Forbidden numeric value: NaN"，用户侧表现为「分红操盘计算失败」）
            if (price.isNaN() || price.isInfinite() || price <= 0 || h.qty <= 0) continue
            val priceSrc = if (h.price0 > 0) "持仓现价" else "日线收盘"

            val recs = divs[h.bare] ?: emptyList()
            val today = sdf().format(Date())
            val future = recs.filter { it.first > today }.sortedBy { it.first }
            val past = recs.filter { it.first <= today }.sortedBy { it.first }
            val nextEx = future.firstOrNull()?.first ?: ""
            val dps = (future.firstOrNull() ?: past.lastOrNull())?.second ?: 0.0
            val dps12 = past.filter { it.first >= sdf().format(Date(System.currentTimeMillis() - 365L * 24 * 3600 * 1000)) }
                .sumOf { it.second }
            val divYield = if (dps12 > 0) dps12 / price * 100 else if (dps > 0) dps / price * 100 else 0.0

            val years = holdYears(h.buyDate)
            val tax = taxRateOf(years)
            val gross = h.qty * dps
            val net = gross * (1 - tax / 100.0)

            // ── 建议买入手数（分批）──
            val targetValue = cap * 0.20
            val targetLots = if (price > 0) (targetValue / (price * 100)).toInt() else 0
            val holdLots = h.qty / 100
            val needLots = (targetLots - holdLots).coerceAtLeast(0)

            // ── 做T方案（小仓优先提示）──
            // 2026-10-28：振幅可能因脏日线（high/low/close 为 NaN 或 0）算出 NaN，统一归零，
            // 避免 JSONObject.put 抛 "Forbidden numeric value: NaN"。
            val amp20 = amp20Of(bars).let { if (it.isNaN() || it.isInfinite()) 0.0 else it }
            val tLow = if (amp20 > 0) price * (1 - amp20 / 200.0) else price * 0.99
            val tHigh = if (amp20 > 0) price * (1 + amp20 / 200.0) else price * 1.01
            val tQty = (((h.qty / 3) / 100) * 100).coerceAtLeast(100)
            val small = h.qty * price < 10000.0
            val ttHint = when {
                small -> "小仓可做T（%d股一次，低吸%.2f/高抛%.2f）".format(tQty, tLow, tHigh)
                amp20 >= 2.5 -> "可做T（振幅%.2f%%够，%d股一次）".format(amp20, tQty)
                else -> "振幅仅%.2f%%，空间不足不做T，底仓不动".format(amp20)
            }

            cards.add(JSONObject().apply {
                put("name", h.name)
                put("bare", h.bare)
                put("qty", h.qty)
                put("cost", h.cost)
                put("price", price)
                put("price_src", priceSrc)
                put("pnl_pct", if (h.cost > 0) (price / h.cost - 1) * 100 else 0.0)
                put("div_pending", nextEx.isNotBlank())
                put("next_ex_date", nextEx)
                put("last_ex_date", past.lastOrNull()?.first ?: "")
                put("dps_next", dps)
                put("div_yield", divYield)
                put("gross_div", gross)
                put("net_div", net)
                put("tax_rate", tax)
                put("tax_free_day", if (tax > 0) "持股满1年免红利税" else "")
                put("ex_ref_price", if (dps > 0) price - dps else price)
                put("amp20", amp20)
                put("one_t_benefit", amp20 / 100.0 / 2 * tQty * price)
                put("t_times_needed", 0)
                // ── APK 新增 ──
                put("target_lots", targetLots)
                put("hold_lots", holdLots)
                put("suggest_lots", needLots)
                put("batch_lots", if (needLots >= 3) needLots / 3 else needLots)
                put("small_pos", small)
                put("tt_hint", ttHint)
                put("t_low", tLow)
                put("t_high", tHigh)
                put("t_qty", tQty)
                put("note", if (h.buyDate.isBlank()) "买入日未知，红利税按≥1年(0%)估算" else "")
            })
        }
        cards.sortWith(compareBy({ -(it.optDouble("div_yield", 0.0)) }))
        return JSONObject().apply {
            put("generated_at", SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date()))
            put("source", "apk")
            put("capital", cap)
            put("n", cards.size)
            put("cards", JSONArray().also { a -> cards.forEach { a.put(it) } })
            }
            }

            // ══════════════════════════════════════════════════════════════════════════
            // 🏦 严苛高股息池（2026-11-07 用户口径）
            //   在 scan() 的「股息率 + 位置 + 分红年限」基础上，叠加：
            //   股息率≥4% / 连续分红≥5年 / 低负债(≤65%，银行保险豁免) / 距52周高≤-15%(历史低位) /
            //   经营现金流为正(可选) / 仅限「央企·龙头·不会退市」白名单 pool()。
            //   派息率 30%~70% 需 EPS 数据（daily_snapshot 暂无），参数位已预留但未生效。
            //   结果可经 saveHighDivPool() 写入股票池中心（user_watchlist, source=highdiv）。
            // ══════════════════════════════════════════════════════════════════════════

            /**
            * 严苛高股息池扫描：返回与 [scan] 同形 JSON，rows 仅含通过全部硬筛选的标的。
            */
            suspend fun scanHighDiv(ctx: Context, opts: HighDivOptions = HighDivOptions()): JSONObject =
            withContext(Dispatchers.IO) {
                val items = pool()
                val codes = items.map { it.first }
                val divs = try {
                    fetchDividends(ctx, codes, cutoffDays = 2000)
                } catch (e: Exception) {
                    Log.w(TAG, "分红数据不可用: ${e.message}")
                    emptyMap()
                }
                if (divs.isEmpty()) {
                    val bad = JSONObject().apply {
                        put("generated_at", SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date()))
                        put("capital", opts.capital)
                        put("n_pool", items.size)
                        put("n_hit", 0)
                        put("source", "apk_highdiv")
                        put("div_source_ok", false)
                        put("div_error", "东财分红接口返回空（RPT_SHAREBONUS_DET）")
                        put("rows", JSONArray())
                    }
                    try { File(ctx.filesDir, OUT_HIGH_DIV).writeText(bad.toString()) } catch (_: Exception) {}
                    return@withContext bad
                }
                val quotes = try { GlobalMarketCollector.fetchAQuotes(codes) } catch (_: Exception) { emptyMap() }
                val cutoff12 = sdf().format(Date(System.currentTimeMillis() - 365L * 24 * 3600 * 1000))
                val db = StockDatabase.getInstance(ctx)
                val idx = IndexBeta.series(ctx)   // 上证指数序列（叠加上证算高低点）
                val rows = ArrayList<JSONObject>()
                var noDiv = 0; var lowYield = 0; var lowYears = 0
                var highDebt = 0; var highPos = 0; var lowOcf = 0
                for ((code, sector) in items) {
                    val bs = bars(ctx, code)
                    val bare = if (code.length > 6) code.substring(2) else code
                    val price = quotes[code]?.price?.takeIf { it > 0 } ?: bs.lastOrNull()?.close ?: 0.0
                    if (price <= 0) continue
                    val recs = divs[bare] ?: emptyList()
                    if (recs.isEmpty()) { noDiv++; continue }
                    val dps12 = recs.filter { it.first >= cutoff12 }.sumOf { it.second }
                    val years = recs.map { it.first.take(4) }.toSet().size
                    val divYield = dps12 / price * 100.0
                    val name = quotes[code]?.name?.takeIf { it.isNotBlank() } ?: code
                    if (name.uppercase().contains("ST")) continue
                    if (divYield < opts.minDivYield) { lowYield++; continue }
                    if (years < opts.minDivYears) { lowYears++; continue }
                    val snap = db.dailySnapshotDao().getByCode(code, 1).firstOrNull()
                    val debt = snap?.debtToAsset ?: -1.0
                    val payout = run { val pe = snap?.pe ?: 0.0; if (pe > 0) Math.round(divYield * pe * 10) / 10.0 else 0.0 }
                    val exempt = sector in listOf("银行", "保险")
                    if (!exempt && debt > 0 && debt > opts.maxDebt) { highDebt++; continue }
                    val ocf = snap?.operatingCashFlow ?: 0.0
                    if (opts.minOperatingCashFlow > 0 && ocf < opts.minOperatingCashFlow) { lowOcf++; continue }
                    val pos = posInRange(bs)
                    val dist = dist52w(bs)
                    // 叠加指数后的值：失败/缺指数则回退原始值
                    val adj = runCatching {
                        IndexBeta.compute(bs.map { IndexBeta.Bar(it.date, it.high, it.low, it.close) }, idx)
                    }.getOrNull()
                    val posUse = adj?.pos60Adj ?: pos
                    val distUse = adj?.dist52wAdj ?: dist
                    if (distUse != null && distUse > opts.maxDist52w) { highPos++; continue }
                    val score = scoreRow(divYield, posUse, distUse, years)
                    // 2026-11-11：与 scan 同口径，评级/排序统一用综合分
                    val gradeScore = gradeScoreOf(divYield, posUse, distUse, years, sector, payout)
                    var grade = gradeOf(gradeScore)
                    if (divYield < BANK_DEPOSIT_YIELD && grade != "B") grade = "B"
                    val (expRet, expDays) = expectOf(posUse)
                    val amount = minOf(GRADE_AMOUNT[grade] ?: 0.0, opts.capital * 0.15)
                    rows.add(JSONObject().apply {
                        put("code", code); put("name", name); put("sector", sector)
                        put("price", Math.round(price * 100) / 100.0)
                        put("div_yield", Math.round(divYield * 100) / 100.0)
                        put("div_years", years)
                        put("payout", payout)
                        put("debt", Math.round(debt * 100) / 100.0)
                        put("ocf", ocf)
                        put("pos60", r3(pos))
                        put("dist52w", r3(dist))
                        put("pos60_adj", r3(adj?.pos60Adj))
                        put("dist52w_adj", r3(adj?.dist52wAdj))
                        put("high52_adj", r3(adj?.high52Adj))
                        put("low52_adj", r3(adj?.low52Adj))
                        put("idx_now", if (adj != null) Math.round(adj.idxNow * 100) / 100.0 else JSONObject.NULL)
                        put("score", score); put("grade_score", gradeScore)
                        put("payout_prob", payoutProbOf(years, payout))
                        put("sector_outlook", sectorOutlookOf(sector))
                        put("grade", grade)
                        put("state", stateOf(posUse, distUse))
                        put("suggest_amount", Math.round(amount))
                        put("exp_ret_pct", expRet); put("exp_days", expDays)
                        put("tt_hint", ttHint(posUse))
                        put("source", HIGH_DIV_SOURCE)
                    })
                }
                // 2026-11-11 用户需求⑥：按综合分降序（state 仅状态标签，不参与排序）
                rows.sortWith(compareByDescending<JSONObject> {
                    if (it.isNull("grade_score")) it.optDouble("score", 0.0)
                    else it.optDouble("grade_score", 0.0)
                }.thenByDescending { it.optDouble("div_yield", 0.0) })
                val kept = if (rows.size > opts.top) rows.subList(0, opts.top) else rows
                val doc = JSONObject().apply {
                    put("generated_at", SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date()))
                    put("capital", opts.capital)
                    put("n_pool", items.size)
                    put("n_hit", rows.size)
                    put("min_div_yield", opts.minDivYield)
                    put("min_div_years", opts.minDivYears)
                    put("max_debt", opts.maxDebt)
                    put("div_source_ok", true)
                    put("n_no_div", noDiv); put("n_low_yield", lowYield); put("n_low_years", lowYears)
                    put("n_high_debt", highDebt); put("n_high_pos", highPos); put("n_low_ocf", lowOcf)
                    put("source", "apk_highdiv")
                    put("rows", JSONArray().also { a -> kept.forEach { a.put(it) } })
                }
                try { File(ctx.filesDir, OUT_HIGH_DIV).writeText(doc.toString()) } catch (_: Exception) {}
                doc
            }

            /**
            * 将 [scanHighDiv] 结果写入「股票池中心」(user_watchlist, source=[HIGH_DIV_SOURCE])，
            * 形成独立的高股息池分区（自选页可按来源筛选）。返回写入条数。
            */
            suspend fun saveHighDivPool(ctx: Context, opts: HighDivOptions = HighDivOptions()): Int =
                withContext(Dispatchers.IO) {
                    val doc = scanHighDiv(ctx, opts)
                    writeHighDivPool(ctx, doc)
                }

            /**
             * 把已算好的严苛高股息池 [doc] 写入「股票池中心」(user_watchlist, source=[HIGH_DIV_SOURCE])。
             * 与 [saveHighDivPool] 共用，供 UI「精选」页在已持有 doc 时直接落库，避免重复联网。
             */
            internal suspend fun writeHighDivPool(ctx: Context, doc: JSONObject): Int =
                withContext(Dispatchers.IO) {
                    val rows = doc.optJSONArray("rows") ?: return@withContext 0
                    val db = StockDatabase.getInstance(ctx)
                    val today = sdf().format(Date())
                    val list = ArrayList<UserWatchlistEntity>()
                    for (i in 0 until rows.length()) {
                        val r = rows.getJSONObject(i)
                        list.add(UserWatchlistEntity(
                            stockCode = r.optString("code"),
                            stockName = r.optString("name"),
                            source = HIGH_DIV_SOURCE,
                            addedDate = today,
                            status = "WATCHING",
                            scoreAtAdd = r.optInt("score", 0),
                            notes = "严苛高股息池: 股息率${r.optDouble("div_yield")}% 连续${r.optInt("div_years")}年 负债${r.optDouble("debt")}%"
                        ))
                    }
                    // 清掉旧池（按 code 删），避免 stock_code 唯一索引冲突
                    val old = db.userWatchlistDao().getBySource(HIGH_DIV_SOURCE)
                    old.forEach { db.userWatchlistDao().deleteByCode(it.stockCode) }
                    db.userWatchlistDao().insertAll(list)
                    list.size
                }

            fun highDivFile(ctx: Context): File = File(ctx.filesDir, OUT_HIGH_DIV)
}
