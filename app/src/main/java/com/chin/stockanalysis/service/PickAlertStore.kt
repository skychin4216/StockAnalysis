package com.chin.stockanalysis.service

import android.content.Context
import org.json.JSONObject

/**
 * 后台悬浮提醒的数据与开关（2026-11-07）。
 *
 * 设计移植自 `origin/maosheng` 的 `service/SsaAlertOverlayService.kt` +
 * `SsaAlertOverlayView.kt`（授权自检 / 小浮窗 marquee / 展开表格 / 可拖拽 /
 * 交易时段定时重算 / 前台服务）。dev 端没有 SSA 奇异谱体系，所以浮窗内容换成
 * **PC 主算结果**：`filesDir/push_latest.json` 的 `items.picks`（19 列当日选股主表）
 * 与 `items.tplan`（持仓做T计划），由 `PushBundleIngest.ingest()` 落盘。
 */
object PickAlertStore {
    private const val PREFS = "pick_alert_overlay"
    private const val KEY_ENABLED = "enabled"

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
        val marquee: String
    ) {
        fun isEmpty(): Boolean = rows.isEmpty() && tplanRows.isEmpty()
    }

    private val PICK_COLS = listOf("名称", "代码", "周期", "入选价", "低吸", "高抛", "仓位建议/止损")
    private val TPLAN_COLS = listOf("名称", "代码", "昨收", "低吸", "高抛", "振幅%")

    /** 只读本地缓存，必须在 IO 线程调用；渲染回主线程。 */
    fun load(c: Context): Data {
        val empty = Data("", "", emptyList(), emptyList(), emptyList(), emptyList(), "")
        val f = java.io.File(c.filesDir, "push_latest.json")
        if (!f.isFile) return empty
        return try {
            val root = JSONObject(f.readText())
            val items = root.optJSONObject("items")

            fun section(key: String, wanted: List<String>, limit: Int): Pair<List<String>, List<List<String>>> {
                val sec = items?.optJSONObject(key)
                    ?: return Pair(emptyList(), emptyList())
                val hdr = sec.optJSONArray("header")
                    ?: return Pair(emptyList(), emptyList())
                val idx = HashMap<String, Int>()
                for (i in 0 until hdr.length()) idx[hdr.optString(i)] = i
                val cols = wanted.filter { idx.containsKey(it) }
                val ci = cols.map { idx[it] ?: 0 }
                val rowsArr = sec.optJSONArray("rows") ?: return cols to emptyList()
                val out = ArrayList<List<String>>()
                for (i in 0 until minOf(rowsArr.length(), limit)) {
                    val r = rowsArr.optJSONArray(i) ?: continue
                    out.add(ci.map { j -> r.optString(j).ifBlank { "—" } })
                }
                return cols to out
            }

            val (ph, pr) = section("picks", PICK_COLS, 12)
            val (th, tr) = section("tplan", TPLAN_COLS, 12)
            val picksSec = items?.optJSONObject("picks")
            val rowsArr = picksSec?.optJSONArray("rows")
            // marquee 读的是**原始 19 列行**，必须用原始 header 的索引，
            // 不能用筛选后 ph 的索引（列缺失时会错位把价格当名称）。
            val rawHdr = picksSec?.optJSONArray("header")
            val rawIdx = HashMap<String, Int>()
            if (rawHdr != null) for (i in 0 until rawHdr.length()) rawIdx[rawHdr.optString(i)] = i
            val ni = rawIdx["名称"] ?: 0
            val ci = rawIdx["代码"] ?: 1
            val marquee = if (rowsArr == null || rowsArr.length() == 0) {
                "PC 精选暂无候选 · 点开查看  |  "
            } else {
                (0 until minOf(rowsArr.length(), 8)).joinToString("   |   ") { i ->
                    val r = rowsArr.optJSONArray(i) ?: return@joinToString ""
                    val name = if (ni >= 0) r.optString(ni) else r.optString(0)
                    val code = if (ci >= 0) r.optString(ci) else ""
                    "$name($code)"
                } + "   |   "
            }
            Data(root.optString("generated_at"), root.optString("asof"),
                ph, pr, th, tr, marquee)
        } catch (e: Exception) {
            empty
        }
    }
}
