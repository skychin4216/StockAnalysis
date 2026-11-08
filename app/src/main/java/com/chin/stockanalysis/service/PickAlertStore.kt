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
 * 2026-11-08 用户口径：
 *  - **优先 PC 实时推送**：`push_latest.json` 的 `generated_at` 必须是当日且 10 分钟内
 *    （[PUSH_FRESH_MIN]），才算实时；此时选股段直接读 PC 19 列主表。
 *  - PC 拿不到最新的（未配置 / 断网 / 包过期 / 非交易日 PC 没推）→ APK 自己跑一轮选股，
 *    结果落 `local_picks_latest.json`（[saveLocalPicks]），浮窗显示本机结果。
 *  - 时间一律带分钟：`yyyy-MM-dd HH:mm`；做T段始终读 PC 包的 `items.tplan`（T-1 计划，
 *    本来就不是实时的，不参与新鲜度判断）。
 *
 * 2026-11-08 修「做T计划名称显示代码」：PC `_push_bundle.tplan_section()` 在
 * data/t_plans 下的计划 JSON 没有 name 字段时，会把 6 位代码填进「名称」列，
 * 这里用 PC 包里 `picks / monitor / daily` 段的「代码→名称」索引回填（[nameIndex]）。
 */
object PickAlertStore {
    private const val PREFS = "pick_alert_overlay"
    private const val KEY_ENABLED = "enabled"
    private const val LOCAL_PICKS = "local_picks_latest.json"
    private const val PUSH_BUNDLE = "push_latest.json"

    /** PC 推送包「实时」判定窗口（分钟）。PC 守护 10 分钟一轮，故取 10。 */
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
        val generatedAt: String,
        val asOf: String,
        val header: List<String>,
        val rows: List<List<String>>,
        val tplanHeader: List<String>,
        val tplanRows: List<List<String>>,
        val marquee: String,
        /** "PC 实时" / "本机重跑" / "PC 缓存"，展示用，方便一眼看出数据来源。 */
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
     * 返回本轮候选数。即使本轮没有产出候选也会刷新时间戳，避免一直显示隔日 asof。
     */
    suspend fun saveLocalPicks(c: Context): Int {
        val now = LocalDateTime.now().format(TS_MIN)
        val today = LocalDate.now().toString()
        val list = runCatching {
            StockDatabase.getInstance(c.applicationContext).aiSelectedStockDao()
                .getByDate(today).filter { it.source.startsWith("auto_") }
        }.getOrDefault(emptyList())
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
        val empty = Data("", "", emptyList(), emptyList(), emptyList(), emptyList(), "")
        val push = readJson(File(c.filesDir, PUSH_BUNDLE))
        val local = readJson(File(c.filesDir, LOCAL_PICKS))
        val pushFresh = pushIsFresh(c)
        // ① PC 实时 → 直接用 PC 主表；② 否则本机重跑结果；③ 都没数据才回落旧 PC 包
        val pickRoot = (if (pushFresh) push else (local ?: push)) ?: return empty
        val source = if (pushFresh) "PC 实时" else if (local != null) "本机重跑" else "PC 缓存(非实时)"
        val names = nameIndex(push)

        fun section(root: JSONObject?, key: String, wanted: List<String>, limit: Int):
                Pair<List<String>, List<List<String>>> {
            val sec = root?.optJSONObject("items")?.optJSONObject(key)
                ?: return Pair(emptyList(), emptyList())
            val hdr = sec.optJSONArray("header") ?: return Pair(emptyList(), emptyList())
            val idx = HashMap<String, Int>()
            for (i in 0 until hdr.length()) idx[hdr.optString(i)] = i
            val cols = wanted.filter { idx.containsKey(it) }
            val ci = cols.map { idx[it] ?: 0 }
            val codeIdx = idx["代码"]
            val rowsArr = sec.optJSONArray("rows") ?: return cols to emptyList()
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
            return cols to out
        }

        val (ph, pr) = section(pickRoot, "picks", PICK_COLS, 12)
        val (th, tr) = section(push, "tplan", TPLAN_COLS, 12)
        val picksSec = pickRoot.optJSONObject("items")?.optJSONObject("picks")
        val rowsArr = picksSec?.optJSONArray("rows")
        // marquee 读的是**原始行**，必须用原始 header 的索引，不能用投影后 ph 的索引
        val rawHdr = picksSec?.optJSONArray("header")
        val rawIdx = HashMap<String, Int>()
        if (rawHdr != null) for (i in 0 until rawHdr.length()) rawIdx[rawHdr.optString(i)] = i
        val ni = rawIdx["名称"] ?: 0
        val ci = rawIdx["代码"] ?: 1
        val marquee = if (rowsArr == null || rowsArr.length() == 0) {
            "本轮暂无候选 · 点开查看  |  "
        } else {
            (0 until minOf(rowsArr.length(), 8)).joinToString("   |   ") { i ->
                val r = rowsArr.optJSONArray(i) ?: return@joinToString ""
                val name = if (ni >= 0) r.optString(ni) else r.optString(0)
                val code = if (ci >= 0) r.optString(ci) else ""
                "$name($code)"
            } + "   |   "
        }
        // 统一到「分钟」口径（PC 写的是 yyyy-MM-dd HH:mm:ss，本机写的是 HH:mm）
        val gen = minuteOf(pickRoot.optString("generated_at"))
        val asOf = minuteOf(pickRoot.optString("asof").ifBlank { pickRoot.optString("generated_at") })
        return Data(gen, asOf, ph, pr, th, tr, marquee, source)
    }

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
