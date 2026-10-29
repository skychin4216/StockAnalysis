package com.chin.stockanalysis.strategy.data

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.GlobalMarketCollector
import com.chin.stockanalysis.stock.database.StockDatabase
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
    private const val CACHE_NAME = "dividend_div_cache.json"
    private const val OUT_NAME = "dividend_local.json"
    private const val TTL_HOURS = 12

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
 * 股息率两条线（2026-10-29 用户口径·修订版；高息线 2026-10-29 二次上调 4.0→**5.0**）：
 * · **MIN_DIV_YIELD = 2.0** = 入池底线，取「银行定存利率 2%」作参考（低于它不值得当收息票）
 * · **HIGH_DIV_YIELD = 5.0** = 高息线 / 表格分隔线：≥5.0% 排上方（可给 S/A 级与建议买入金额），
 *   2.0%~5.0% 排分隔线下方，只作参考/机会仓（最高只给 B 级）
 * PC 端 `_dividend_watch.MIN_DIV_YIELD / HIGH_DIV_YIELD` 同值，改一处必须同步另一端。
 */
const val MIN_DIV_YIELD = 2.0
const val HIGH_DIV_YIELD = 5.0
const val BANK_DEPOSIT_YIELD = 2.0

private val GRADE_AMOUNT = mapOf("S" to 15000.0, "A" to 10000.0, "B" to 5000.0)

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

    /** 东财分红（近 4 年），12h 文件缓存。返回 bare6 → [{date, dps}]。 */
    private suspend fun fetchDividends(
        ctx: Context,
        codes: List<String>,
        ttlHours: Int = TTL_HOURS
    ): Map<String, List<Pair<String, Double>>> = withContext(Dispatchers.IO) {
        val cacheFile = File(ctx.filesDir, CACHE_NAME)
        val now = System.currentTimeMillis()
        if (cacheFile.isFile) {
            try {
                val c = JSONObject(cacheFile.readText())
                val ts = c.optLong("_ts", 0L)
                val data = c.optJSONObject("data")
                if (ts > 0 && now - ts < ttlHours * 3600_000L && data != null) {
                    return@withContext decodeDivs(data)
                }
            } catch (e: Exception) {
                Log.w(TAG, "分红缓存损坏: ${e.message}")
            }
        }
        val out = JSONObject()
        val bares = codes.map { if (it.length > 6) it.substring(2) else it }
        val cutoff = sdf().format(Date(now - 1500L * 24 * 3600 * 1000))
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
            val body = httpGet(
                "https://datacenter-web.eastmoney.com/api/data/v1/get?$qs",
                mapOf("Referer" to "https://data.eastmoney.com/")
            ) ?: continue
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

    // ── 打分（与 PC 同权重）──

    private fun scoreRow(divYield: Double, pos: Double?, dist: Double?, divYears: Int): Double {
        var s = 0.0
        when {
            divYield >= 6 -> s += 35
            divYield >= 5 -> s += 30
            divYield >= 4 -> s += 24
            divYield >= 3 -> s += 15
            divYield >= 2 -> s += 6
        }
        if (pos != null) {
            s += when {
                pos <= 0.20 -> 40.0
                pos <= 0.35 -> 33.0
                pos <= 0.45 -> 24.0
                pos <= 0.60 -> 13.0
                pos <= 0.80 -> 5.0
                else -> 0.0
            }
        }
        if (dist != null) {
            s += when {
                dist <= -0.40 -> 15.0
                dist <= -0.30 -> 11.0
                dist <= -0.20 -> 6.0
                else -> 0.0
            }
        }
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

    private fun ttHint(pos: Double?): String = when {
        pos == null -> "—"
        pos <= 0.45 -> "底仓不动吃趋势（回测：埋伏段做T是负贡献）"
        pos >= 0.80 -> "高位可分批减 1/3（pos≥0.8），回落 pos≤0.4 再接"
        else -> "小仓可做T（区间见做T页），别动底仓"
    }

    // ── 主扫描 ──

    /** 与 PC `scan()` 同口径；返回结构也相同，可直接被 PC 复用/上传 COS。 */
    suspend fun scan(ctx: Context, capital: Double = 100000.0, top: Int = 20): JSONObject =
        withContext(Dispatchers.IO) {
            val items = pool()
            val codes = items.map { it.first }
            val divs = fetchDividends(ctx, codes)
            val quotes = try {
                GlobalMarketCollector.fetchAQuotes(codes)
            } catch (e: Exception) {
                Log.w(TAG, "实时行情失败（回落到日线收盘）: ${e.message}")
                emptyMap()
            }
            val cutoff12 = sdf().format(Date(System.currentTimeMillis() - 365L * 24 * 3600 * 1000))
            val rows = ArrayList<JSONObject>()
            var skippedNoBars = 0
            for ((code, sector) in items) {
                val bs = bars(ctx, code)
                val bare = if (code.length > 6) code.substring(2) else code
                // 2026-10-30 用户口径修正：原要求本机有 ≥80 根日线才入池，而 APK 只有部分票
                // （主要是做过的持仓/自选）日线够深度 → 格力/海尔/神华这类 ≥5% 高息票被整片筛掉，
                // 表里只剩兖矿能源。现改为「有实时价就能算股息率」，pos60/距52周高 在根数不足时按「—」展示。
                val price = quotes[code]?.price?.takeIf { it > 0 }
                    ?: bs.lastOrNull()?.close ?: 0.0
                if (price <= 0) {
                    skippedNoBars++
                    continue
                }
                val recs = divs[bare] ?: emptyList()
                val dps12 = recs.filter { it.first >= cutoff12 }.sumOf { it.second }
                val years = recs.map { it.first.take(4) }.toSet().size
                val divYield = dps12 / price * 100.0
                val name = quotes[code]?.name?.takeIf { it.isNotBlank() } ?: code
                if (name.uppercase().contains("ST")) continue     // 风险警示直接排除
                if (divYield < MIN_DIV_YIELD) continue             // 低于 2%（银行定存参考线）不值当收息票
                val pos = posInRange(bs)
                val dist = dist52w(bs)
                val score = scoreRow(divYield, pos, dist, years)
                var grade = gradeOf(score)
                // 未过高息线(5%) 的只给 B 级（位置再好也只算参考/机会仓）
                if (divYield < HIGH_DIV_YIELD && (grade == "S" || grade == "A")) grade = "B"
                val (expRet, expDays) = expectOf(pos)
                val amount = minOf(GRADE_AMOUNT[grade] ?: 0.0, capital * 0.15)
                rows.add(JSONObject().apply {
                    put("code", code)
                    put("name", name)
                    put("sector", sector)
                    put("price", Math.round(price * 100) / 100.0)
                    put("div_yield", Math.round(divYield * 100) / 100.0)
                    put("div_years", years)
                    put("pos60", if (pos == null) JSONObject.NULL else Math.round(pos * 1000) / 1000.0)
                    put("dist52w", if (dist == null) JSONObject.NULL else Math.round(dist * 1000) / 1000.0)
                    put("ma20", ma(bs, 20)?.let { Math.round(it * 100) / 100.0 } ?: JSONObject.NULL)
                    put("score", score)
                    put("grade", grade)
                    put("state", stateOf(pos, dist))
                    put("suggest_amount", Math.round(amount))
                    put("exp_ret_pct", expRet)
                    put("exp_days", expDays)
                    put("tt_hint", ttHint(pos))
                    put("source", "apk")
                })
            }
            // 2026-10-29 用户口径（二次修正）：先按「高息线 5.0%」分组（≥5.0% 在上，2%~5.0% 在下），
            // **组内按股息率从高到低排**（原来按得分排，会出现 5.67% 排在 4.x% 下面的错觉）。
            rows.sortWith(compareBy(
                { if (it.optDouble("div_yield", 0.0) >= HIGH_DIV_YIELD) 0 else 1 },
                { -(it.optDouble("div_yield", 0.0)) },
                { -(it.optDouble("score", 0.0)) }
            ))
            val kept = if (rows.size > top) rows.subList(0, top) else rows
            val doc = JSONObject().apply {
                put("generated_at", SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA)
                    .format(Date()))
                put("capital", capital)
                put("n_pool", items.size)
                put("n_hit", rows.size)
                put("skipped_no_bars", skippedNoBars)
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
}
