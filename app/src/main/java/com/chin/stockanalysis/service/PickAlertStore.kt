package com.chin.stockanalysis.service

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale

/**
 * 后台悬浮提醒的数据与开关（2026-11-07）。
 *
 * ## 2026-11-08 用户口径（本轮修订，覆盖此前「PC 实时优先」的判定）
 * 1. **刚打开只读缓存，绝不自动跑选股**（由 `PickAlertOverlayService.ACTION_START` 保证）。
 * 2. 选股段**优先 PC 推送包** `items.picks`；只有当 APK 本机结果
 *    `local_picks_latest.json` 的 `generated_at` **比 PC 包更新且非空**时才切到 APK 显示。
 *    ⚠ 旧版用「PC 包是否 10 分钟内实时」决定选源，非交易日本机选股 0 条会把
 *    PC 的选股结果盖掉 → 浮窗只剩做T计划、「选股 0 只」，本轮已修。
 * 3. 点【🔄 更新】才去拉 PC / 跑 APK 选股（同样 PC 优先）；做T段始终读 PC 包的
 *    `items.tplan`（T-1 计划，不参与选源比较）。
 * 4. 时间 = **数据生成时间**（`generated_at`），不是当前时间，格式 `yyyy-MM-dd HH:mm`
 *    （日期 + 小时 + 分钟）。浮窗收缩态与展开态第一行都要显示。
 *
 * 另修「做T计划名称显示代码」：PC `_push_bundle.tplan_section()` 在计划 JSON 缺 name
 * 时会把 6 位代码填进「名称」列，这里用 PC 包 `picks/monitor/daily` 段的代码→名称索引回填。
 */
object PickAlertStore {
    private const val PREFS = "pick_alert_overlay"
    private const val KEY_ENABLED = "enabled"
    private const val LOCAL_PICKS = "local_picks_latest.json"
    private const val PUSH_BUNDLE = "push_latest.json"

    /** PC 推送包「实时」判定窗口（分钟）；仅用于决定点更新时要不要跑本机选股。 */
    private const val PUSH_FRESH_MIN = 10L
    private val TS_MIN = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm", Locale.CHINA)
    private val TS_SEC = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss", Locale.CHINA)

    fun isEnabled(c: Context): Boolean =
        c.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY_ENABLED, false)

    fun setEnabled(c: Context, v: Boolean) {
        c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .edit().putBoolean(KEY_ENABLED, v).apply()
    }

    data class Data(
        /** 数据生成时间 `yyyy-MM-dd HH:mm`（不是当前时间）。 */
        val generatedAt: String,
        val asOf: String,
        val header: List<String>,
        val rows: List<List<String>>,
        val tplanHeader: List<String>,
        val tplanRows: List<List<String>>,
        /** 选股/做T 的**真实总行数**（rows 展示会截断到 12 行，计数不能用 rows.size）。 */
        val pickTotal: Int = 0,
        val tplanTotal: Int = 0,
        /** "PC 选股" / "本机选股" / "PC 缓存"，展示用。 */
        val sourceLabel: String = ""
    ) {
        fun isEmpty(): Boolean = rows.isEmpty() && tplanRows.isEmpty()
    }

    // 前 7 列 = PC 19 列主表的投影口径；后 2 列是本机 Room 结果才有，追加在末尾不影响 PC 列序
    private val PICK_COLS = listOf(
        "名称", "代码", "周期", "入选价", "低吸", "高抛", "仓位建议/止损", "评分", "来源"
    )
    private val TPLAN_COLS = listOf("名称", "代码", "昨收", "低吸", "高抛", "振幅%")

    /** PC 推送包是否「实时」：当日生成 + 距当前不超过 [PUSH_FRESH_MIN] 分钟。 */
    fun pushIsFresh(c: Context): Boolean {
        val root = readJson(File(c.filesDir, PUSH_BUNDLE)) ?: return false
        val ts = parseTs(root.optString("generated_at")) ?: return false
        val mins = ChronoUnit.MINUTES.between(ts, LocalDateTime.now())
        return mins in 0..PUSH_FRESH_MIN
    }

    private fun parseTs(s: String): LocalDateTime? {
        if (s.isBlank()) return null
        for (f in listOf(TS_SEC, TS_MIN)) {
            runCatching { return LocalDateTime.parse(s, f) }
        }
        return null
    }

    private fun minuteOf(s: String): String =
        parseTs(s)?.format(TS_MIN) ?: s.take(16)

    /**
     * 本机重跑选股后调用（IO 线程 / suspend）：把当日 Room `auto_*` 结果写成浮窗数据源。
     * ⚠ 本轮 0 候选时**不覆盖**已有本机文件，避免用「更新时间戳但空表」把 PC 选股结果顶掉。
     * 返回本轮候选数。
     */
    suspend fun saveLocalPicks(c: Context): Int {
        val now = LocalDateTime.now().format(TS_MIN)
        val today = LocalDate.now().toString()
        val list = runCatching {
            StockDatabase.getInstance(c.applicationContext).aiSelectedStockDao()
                .getByDate(today).filter { it.source.startsWith("auto_") }
        }.getOrDefault(emptyList())
        if (list.isEmpty()) return 0
        val header = listOf("名称", "代码", "周期", "入选价", "评分", "来源")
        val rows = JSONArray()
        for (e in list.take(20)) {
            rows.put(JSONArray().apply {
                put(e.stockName)
                put(e.stockCode)
                put(periodOf(e.source))
                put(if (e.buyPrice > 0) String.format(Locale.US, "%.2f", e.buyPrice) else "—")
                put(e.score.toString())
                put(sourceLabelOf(e.source))
            })
        }
        val doc = JSONObject().apply {
            put("generated_at", now)
            put("asof", now)
            put("source", "apk_local")
            put("items", JSONObject().put("picks", JSONObject()
                .put("header", JSONArray(header))
                .put("rows", rows)))
        }
        runCatching { File(c.filesDir, LOCAL_PICKS).writeText(doc.toString()) }
        return list.size
    }

    private fun periodOf(s: String): String = when {
        s.contains("short") -> "短线"
        s.contains("mid") -> "中线"
        s.contains("long") -> "长线"
        s.contains("auction") -> "竞价"
        else -> "—"
    }

    private fun sourceLabelOf(s: String): String = when {
        s.startsWith("auto_pc") -> "PC主算"
        s.startsWith("auto_auction") -> "竞价直达"
        s.startsWith("auto_local") -> "本机DAG"
        else -> "本机"
    }

    /** 只读本地缓存，必须在 IO 线程调用；渲染回主线程。 */
    fun load(c: Context): Data {
        val empty = Data("", "", emptyList(), emptyList(), emptyList(), emptyList())
        val push = readJson(File(c.filesDir, PUSH_BUNDLE))
        val local = readJson(File(c.filesDir, LOCAL_PICKS))

        val pushRows = picksCount(push)
        val localRows = picksCount(local)
        val pushTs = parseTs(push?.optString("generated_at").orEmpty())
        val localTs = parseTs(local?.optString("generated_at").orEmpty())
        val apkNewer = pushTs != null && localTs != null && localTs.isAfter(pushTs)

        // ① PC 有选股结果 → 优先用；② APK 结果更晚且非空 → 换成 APK；
        // ③ 只有一方有数据 → 用那一方；④ 都空 → 仍给 PC 的 header，不编造当前时间。
        val pickRoot: JSONObject?
        val source: String
        when {
            localRows > 0 && (pushRows == 0 || apkNewer) -> {
                pickRoot = local; source = "本机选股"
            }
            pushRows > 0 -> {
                pickRoot = push; source = "PC 选股"
            }
            localRows > 0 -> {
                pickRoot = local; source = "本机选股"
            }
            else -> {
                pickRoot = push ?: local
                source = if (push != null) "PC 缓存" else "暂无数据"
            }
        }
        if (pickRoot == null) return empty
        val names = nameIndex(push)

        /** 返回 (展示列, 展示行(截断), 真实总行数)。 */
        fun section(root: JSONObject?, key: String, wanted: List<String>, limit: Int):
                Triple<List<String>, List<List<String>>, Int> {
            val sec = root?.optJSONObject("items")?.optJSONObject(key)
                ?: return Triple(emptyList(), emptyList(), 0)
            val hdr = sec.optJSONArray("header")
                ?: return Triple(emptyList(), emptyList(), 0)
            val idx = HashMap<String, Int>()
            for (i in 0 until hdr.length()) idx[hdr.optString(i)] = i
            val cols = wanted.filter { idx.containsKey(it) }
            val ci = cols.map { idx[it] ?: 0 }
            val codeIdx = idx["代码"]
            val rowsArr = sec.optJSONArray("rows")
                ?: return Triple(cols, emptyList(), 0)
            val out = ArrayList<List<String>>()
            for (i in 0 until minOf(rowsArr.length(), limit)) {
                val r = rowsArr.optJSONArray(i) ?: continue
                out.add(ci.mapIndexed { k, j ->
                    val raw = r.optString(j).ifBlank { "—" }
                    // 做T计划「名称」列被 PC 填成了 6 位代码 → 用 PC 包里的名称索引回填
                    if (key == "tplan" && cols[k] == "名称" && isCodeLike(raw) && codeIdx != null) {
                        names[r.optString(codeIdx).takeLast(6)] ?: raw
                    } else raw
                })
            }
            return Triple(cols, out, rowsArr.length())
        }

        val (ph, pr, pTotal) = section(pickRoot, "picks", PICK_COLS, 12)
        val (th, tr, tTotal) = section(push, "tplan", TPLAN_COLS, 12)
        // 时间 = 选股段数据的生成时间；PC 写 yyyy-MM-dd HH:mm:ss，本机写 HH:mm，统一到分钟
        val gen = minuteOf(pickRoot.optString("generated_at"))
        val asOf = minuteOf(pickRoot.optString("asof").ifBlank { pickRoot.optString("generated_at") })
        return Data(gen, asOf, ph, pr, th, tr, pTotal, tTotal, source)
    }

    private fun picksCount(root: JSONObject?): Int =
        root?.optJSONObject("items")?.optJSONObject("picks")
            ?.optJSONArray("rows")?.length() ?: 0

    /** 代码 → 名称索引：从 PC 包的 picks / monitor / daily 段按列名抓，兼容各段列序不同。 */
    private fun nameIndex(root: JSONObject?): Map<String, String> {
        val m = HashMap<String, String>()
        val items = root?.optJSONObject("items") ?: return m
        for (key in listOf("picks", "monitor", "daily", "holdings")) {
            val sec = items.optJSONObject(key) ?: continue
            val hdr = sec.optJSONArray("header") ?: continue
            val rows = sec.optJSONArray("rows") ?: continue
            val idx = HashMap<String, Int>()
            for (i in 0 until hdr.length()) idx[hdr.optString(i)] = i
            val ni = idx["名称"] ?: continue
            val ci = idx["代码"] ?: continue
            for (i in 0 until rows.length()) {
                val r = rows.optJSONArray(i) ?: continue
                val code = r.optString(ci).takeLast(6)
                val name = r.optString(ni)
                if (code.length == 6 && name.isNotBlank() && !isCodeLike(name)) m[code] = name
            }
        }
        return m
    }

    /** 6 位裸码 / sh600141 这类都算「代码」，中文名不算。 */
    private fun isCodeLike(s: String): Boolean =
        s.matches(Regex("^(sh|sz|bj)?[0-9]{6}$", RegexOption.IGNORE_CASE))

    private fun readJson(f: File): JSONObject? = try {
        if (f.isFile && f.length() >= 4) JSONObject(f.readText()) else null
    } catch (_: Exception) {
        null
    }
}
