package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.os.Bundle
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.cloud.CloudSyncManager
import com.chin.stockanalysis.stock.database.DailyRhythmEngine
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

/**
 * 工作台「📝 复盘」页（mode 11）—— 2026-10-27 重构为「双源合并」。
 *
 * ## 两个按钮（用户 2026-10-27 口径）
 * - **⟳ 刷新**：本地直接刷新，展示
 *   ① **APK 端自算**复盘表 —— `DailyRhythmEngine.reviewTables(ctx)`（板块判定对错 / 当日选股 /
 *      近5日信号票巡诊 / 实仓镜像，设备端零网络即可算）；
 *   ② **PC 端历史推送** —— `filesDir/review_history.json`（PC `_review_bundle.py` 每天归档、
 *      合并近 10 天）+ `filesDir/review_latest.json`（今日最新包）。
 * - **☁ 云同步**：先把 PC 端数据拉下来（`CloudSyncManager.downloadReview` /
 *   `downloadReviewHistory`），拉完自动走一次「⟳ 刷新」。
 *
 * 口径一致：PC 的 `_review_tools.py` 与本页 `DailyRhythmEngine` 各算各的，但表结构都用
 * header/rows，所以能并排展示；数字口径以 PC 为准时看「☁」开头的页签。
 */
class ReviewFragment : Fragment() {

    private var p = QuantUiKit.DARK
    private lateinit var rootScroll: ScrollView
    private lateinit var inner: LinearLayout
    private lateinit var statusTv: TextView
    private lateinit var chipRow: LinearLayout
    private lateinit var tableHost: LinearLayout

    /** 一个表格块（header + rows），一个页签可由多个块组成。 */
    private data class Block(
        val title: String,
        val header: List<String>,
        val rows: List<List<String>>,
        val note: String = ""
    )

    /** 一个页签（chip）。 */
    private data class Sec(val chip: String, val blocks: List<Block>)

    private var secs: List<Sec> = emptyList()
    private var activeIdx = 0

    /** PC 今日包的页签顺序（也是显示顺序）。 */
    private val order = listOf("pick", "signal", "holdings", "fedhike", "ambush")
    private val labels = mapOf(
        "pick" to "📋 选股复盘",
        "signal" to "🩺 信号票巡诊",
        "holdings" to "💼 实仓扫描",
        "fedhike" to "🏛 加息影响表",
        "ambush" to "🎯 埋伏扫描"
    )

    override fun onCreateView(
        inflater: android.view.LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        p = QuantUiKit.DARK
        rootScroll = ScrollView(ctx).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
            setBackgroundColor(Color.parseColor(p.bg))
            isFillViewport = true
        }
        inner = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(10), dp(10), dp(24))
        }
        rootScroll.addView(inner)

        val titleRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        titleRow.addView(TextView(ctx).apply {
            text = "📝 复盘（APK 自算 + PC 推送）"
            textSize = 15f
            setTextColor(Color.parseColor(p.title))
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        })
        titleRow.addView(Button(ctx).apply {
            text = "⟳ 刷新"
            textSize = 12f
            setOnClickListener { refresh() }
        })
        titleRow.addView(Button(ctx).apply {
            text = "☁ 云同步"
            textSize = 12f
            setOnClickListener { cloudSync() }
        })
        inner.addView(titleRow)

        statusTv = TextView(ctx).apply {
            textSize = 10.5f
            setTextColor(Color.parseColor(p.subText))
            setPadding(0, dp(2), 0, dp(4))
        }
        inner.addView(statusTv)

        chipRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(2), 0, dp(6))
        }
        inner.addView(chipRow)

        tableHost = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        inner.addView(tableHost)

        inner.addView(QuantUiKit.note(
            ctx, p,
            "「⟳ 刷新」= 本机自算（DailyRhythmEngine，零网络）+ 本地 PC 包；" +
                "「☁ 云同步」= 先从 COS 拉 PC 最新/历史复盘包（review_latest / review_history）再刷新。" +
                "PC 侧每日 15:20 复盘会顺带打包上传（python smalltools/_review_bundle.py --upload）。",
            textSize = 10f, colorHex = p.tip
        ))

        refresh()
        return rootScroll
    }

    // ── 本地文件 ──
    private fun latestFile(): File = File(requireContext().filesDir, "review_latest.json")
    private fun historyFile(): File = File(requireContext().filesDir, "review_history.json")

    /** ⟳ 刷新：APK 自算 + 本地 PC 包（今日 + 历史）。 */
    private fun refresh() {
        statusTv.text = "正在刷新（本机自算 + 本地 PC 包）…"
        viewLifecycleOwner.lifecycleScope.launch {
            val ctx = requireContext()
            val list = ArrayList<Sec>()
            // ① APK 端自算
            try {
                val tables = withContext(Dispatchers.IO) { DailyRhythmEngine.reviewTables(ctx) }
                for ((title, pair) in tables) {
                    val header = pair.first
                    val rows = pair.second
                    if (header.isEmpty() && rows.isEmpty()) continue
                    list.add(Sec("📱 ${short(title)}", listOf(
                        Block(title, header, rows))))
                }
            } catch (e: Exception) {
                Log.w(TAG, "APK 自算复盘失败: ${e.message}")
            }
            // ② PC 今日包
            val latest = readJson(latestFile())
            if (latest != null) {
                val items = latest.optJSONObject("items") ?: JSONObject()
                for (k in order) {
                    val it = items.optJSONObject(k) ?: continue
                    val blk = blockOf(it, labels[k] ?: k)
                    if (blk != null) list.add(Sec("☁ ${short(labels[k] ?: k)}", listOf(blk)))
                }
            }
            // ③ PC 历史包（按天一个页签，块=当天各类表）
            val hist = readJson(historyFile())
            if (hist != null) {
                val days = hist.optJSONArray("days")
                if (days != null) {
                    for (i in days.length() - 1 downTo 0) {
                        val d = days.optJSONObject(i) ?: continue
                        val date = d.optString("date")
                        val items = d.optJSONObject("items") ?: JSONObject()
                        val blocks = ArrayList<Block>()
                        for (k in order) {
                            val it = items.optJSONObject(k) ?: continue
                            val blk = blockOf(it, labels[k] ?: k) ?: continue
                            blocks.add(blk)
                        }
                        if (blocks.isNotEmpty()) {
                            list.add(Sec("📚 ${date.takeLast(5)}", blocks))
                        }
                    }
                }
            }
            secs = list
            if (list.isEmpty()) {
                chipRow.removeAllViews()
                tableHost.removeAllViews()
                statusTv.text = "本机无任何复盘数据"
                tableHost.addView(QuantUiKit.emptyHint(
                    ctx, p,
                    "「⟳ 刷新」会先算 APK 端复盘（需 device 端有日线快照）；" +
                        "「☁ 云同步」可从 PC 拉最新/历史复盘包。"
                ))
                return@launch
            }
            if (activeIdx >= list.size) activeIdx = 0
            val apkCnt = list.count { it.chip.startsWith("📱") }
            val pcCnt = list.count { it.chip.startsWith("☁") }
            val histCnt = list.count { it.chip.startsWith("📚") }
            statusTv.text = "共 %d 个页签：APK 自算 %d ／ PC 今日 %d ／ PC 历史 %d 天"
                .format(list.size, apkCnt, pcCnt, histCnt)
            buildChips()
            render(activeIdx)
        }
    }

    private fun readJson(f: File): JSONObject? {
        if (!f.exists() || f.length() < 4) return null
        return try {
            JSONObject(f.readText())
        } catch (e: Exception) {
            Log.w(TAG, "解析失败 ${f.name}: ${e.message}")
            null
        }
    }

    private fun blockOf(item: JSONObject, fallbackTitle: String): Block? {
        if (!item.optBoolean("ok", true)) {
            return Block(
                item.optString("title", fallbackTitle), listOf("状态"),
                listOf(listOf("生成失败：" + item.optString("error"))),
                item.optString("note")
            )
        }
        val header = item.optJSONArray("header")
        val rows = item.optJSONArray("rows")
        val cols = ArrayList<String>()
        if (header != null) for (i in 0 until header.length()) cols.add(header.optString(i))
        val body = ArrayList<List<String>>()
        if (rows != null) {
            for (i in 0 until rows.length()) {
                val arr = rows.optJSONArray(i) ?: continue
                val vals = ArrayList<String>(cols.size)
                for (c in 0 until maxOf(cols.size, arr.length())) vals.add(arr.optString(c, ""))
                body.add(vals)
            }
        }
        if (cols.isEmpty() && body.isEmpty()) return null
        return Block(item.optString("title", fallbackTitle), cols, body, item.optString("note"))
    }

    // ── 渲染 ──
    private fun buildChips() {
        chipRow.removeAllViews()
        val ctx = requireContext()
        for ((i, s) in secs.withIndex()) {
            val on = i == activeIdx
            chipRow.addView(TextView(ctx).apply {
                text = s.chip
                textSize = 11.5f
                setTextColor(if (on) Color.WHITE else Color.parseColor(p.subText))
                setBackgroundColor(Color.parseColor(if (on) p.accent else p.card))
                setPadding(dp(9), dp(5), dp(9), dp(5))
                isClickable = true
                setOnClickListener {
                    activeIdx = i
                    buildChips()
                    render(i)
                }
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
                ).apply { rightMargin = dp(6) }
            })
        }
    }

    private fun render(idx: Int) {
        tableHost.removeAllViews()
        val sec = secs.getOrNull(idx) ?: return
        for ((n, blk) in sec.blocks.withIndex()) {
            if (sec.blocks.size > 1) {
                tableHost.addView(TextView(requireContext()).apply {
                    text = blk.title
                    textSize = 12f
                    setTextColor(Color.parseColor(p.title))
                    setTypeface(typeface, android.graphics.Typeface.BOLD)
                    setPadding(0, if (n == 0) dp(2) else dp(10), 0, dp(3))
                })
            }
            if (blk.header.isEmpty()) {
                tableHost.addView(QuantUiKit.emptyHint(requireContext(), p, "（${blk.title} 无表格数据）"))
            } else {
                val widths = IntArray(blk.header.size) { i -> if (i == 0) 82 else 66 }
                val table = QuantUiKit.table(requireContext(), p, blk.header, widths, tableHost)
                for (row in blk.rows) {
                    table.addView(QuantUiKit.row(
                        requireContext(), p, row, widths,
                        colorOf = { _, v -> pctColor(v) }
                    ))
                }
                if (blk.rows.isEmpty()) {
                    tableHost.addView(QuantUiKit.emptyHint(requireContext(), p, "（0 行）"))
                }
            }
            if (blk.note.isNotBlank() && sec.blocks.size == 1) {
                tableHost.addView(TextView(requireContext()).apply {
                    text = blk.note.take(1500)
                    textSize = 10.5f
                    setTextColor(Color.parseColor(p.subText))
                    setPadding(dp(2), dp(6), dp(2), 0)
                })
            }
        }
    }

    /** 单元格里若是 ±x% 数值，红涨绿跌上色（A 股习惯）。 */
    private fun pctColor(v: String): Int? {
        val s = v.trim().removeSuffix("%")
        val d = s.toDoubleOrNull() ?: return null
        if (!v.contains("%")) return null
        return when {
            d > 0 -> Color.parseColor(p.up)
            d < 0 -> Color.parseColor(p.down)
            else -> null
        }
    }

    // ── ☁ 云同步 ──
    private fun cloudSync() {
        val ctx = requireContext()
        statusTv.text = "☁ 正在同步 PC 端复盘数据…"
        viewLifecycleOwner.lifecycleScope.launch {
            val manager = CloudSyncManager(ctx)
            val cfg = manager.loadConfig()
            if (!manager.isConfigured(cfg)) {
                statusTv.text = "云端未配置（app_config.json 的 cloud_sync）"
                return@launch
            }
            var ok = 0
            val r1 = manager.downloadReview(cfg) { s ->
                requireActivity().runOnUiThread { statusTv.text = s }
            }
            if (r1.isSuccess) ok++
            val r2 = manager.downloadReviewHistory(cfg) { s ->
                requireActivity().runOnUiThread { statusTv.text = s }
            }
            if (r2.isSuccess) ok++
            if (ok == 0) {
                statusTv.text = "同步失败：${r1.exceptionOrNull()?.message ?: r2.exceptionOrNull()?.message}"
                return@launch
            }
            refresh()
        }
    }

    private fun short(t: String): String {
        val s = t.replace("📋", "").replace("🩺", "").replace("💼", "")
            .replace("🏛", "").replace("🎯", "").trim()
        return if (s.length > 7) s.take(7) else s
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    companion object {
        private const val TAG = "ReviewFragment"
    }
}
