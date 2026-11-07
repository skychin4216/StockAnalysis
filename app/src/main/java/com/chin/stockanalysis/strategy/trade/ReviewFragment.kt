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
 *   ① **APK 端自算**复盘表 —— `DailyRhythmEngine.reviewTables(ctx)`（板块判定对错 /
 *      APK 当日精选 + 信号巡诊 D+1~D+5（近 5 日轨迹，6 列紧凑表）/ 实仓镜像，设备端零网络即可算）；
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
            text = "📝 复盘（本机自算 + 云端包）"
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
        // 2026-10-28 用户口径：工作台不再放云同步按钮 —— 复盘包下载统一走「远程 → 📥 同步 → 复盘包 + 历史」。
        // cloudSync() 保留供远程页/内部复用。
        inner.addView(titleRow)

        statusTv = TextView(ctx).apply {
            textSize = 10.5f
            setTextColor(Color.parseColor(p.subText))
            setPadding(0, dp(2), 0, dp(4))
        }
        inner.addView(statusTv)

        chipRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(2), 0, dp(4))
        }
        inner.addView(chipRow)

        tableHost = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        inner.addView(tableHost)

        inner.addView(QuantUiKit.note(
            ctx, p,
            "「⟳ 刷新」= 本机自算（DailyRhythmEngine，零网络）+ 已下载到本机的复盘包；" +
                "复盘包从 远程 → 📥 下载 → 「复盘包 + 历史」获取（每日收盘后自动更新）。",
            textSize = 10f, colorHex = p.tip
        ))

        refresh()
        return rootScroll
    }

    // ── 本地文件 ──
    private fun latestFile(): File = File(requireContext().filesDir, "review_latest.json")
    private fun historyFile(): File = File(requireContext().filesDir, "review_history.json")

    /**
     * ⟳ 刷新：APK 自算 + 本地 PC 包（今日 + 历史）。
     *
     * 2026-10-29 用户口径：页签精简成固定 4 段（顺序固定，不再按数据源散成一堆）：
     *   ① 📱 APK 精选 —— APK 自算：板块判定 + 当日/近5交易日入选票（6 列紧凑表）
     *   ② ☁ PC 精选   —— PC 包 pick（按日 T+1/T+3 胜率表）
     *   ③ 💼 实仓镜像 —— APK 自算实仓（用户自己录的持仓；PC 复盘包无此项，PC 端不显示）
     *   ④ 🩺 信号巡诊 —— PC 包 signal（逐票 D+1~D+5 区间）
     * 其余 PC 表（🏛 加息 / 🎯 埋伏）与历史归档依次排在后面。
     */
    /**
     * 🎯 埋伏段（2026-10-29）：**ETF 持仓 + 高股息 + 低吸** 合成一张 6 列表，
     * 数据全部来自本机已下载的 JSON（远程 → 📥 下载），缺失哪类就空着，不造假数据。
     */
    private fun ambushBlock(ctx: android.content.Context): Block? {
        val rows = ArrayList<List<String>>()
        fun file(vararg names: String): java.io.File? {
            for (n in names) {
                val f = java.io.File(ctx.filesDir, n)
                if (f.exists() && f.length() > 0) return f
            }
            return null
        }
        // ① 高息（下载页「高息扫描」落 dividend_watch.json；10-29 由「高股息」更名）
        file("dividend_watch.json", "_dividend_watch.json")?.let { f ->
            runCatching {
                val j = JSONObject(f.readText())
                val arr = j.optJSONArray("rows") ?: j.optJSONArray("hits") ?: j.optJSONArray("list")
                if (arr != null) for (i in 0 until arr.length()) {
                    val o = arr.optJSONObject(i) ?: continue
                    val g = o.optString("grade")
                    val st = o.optString("state")
                    if (g != "S" && g != "A" && !st.contains("入场")) continue
                    val pr = o.optDouble("price", 0.0)
                    rows += listOf(
                        "高息", o.optString("name"), o.optString("code").takeLast(6),
                        if (pr > 0) "%.2f".format(pr) else "—",
                        "股息%.2f%% 得分%.0f %s".format(
                            o.optDouble("div_yield", 0.0), o.optDouble("score", 0.0), st),
                        "分批低吸"
                    )
                }
            }
        }
        // ② ETF 持仓（成分里 pos60 ≤ -25% 的低位票）
        file("etf_holdings.json", "_etf_holdings.json")?.let { f ->
            runCatching {
                val j = JSONObject(f.readText())
                val stocks = j.optJSONObject("stocks") ?: return@runCatching
                for (code in stocks.keys().asSequence().toList()) {
                    val o = stocks.optJSONObject(code) ?: continue
                    val pos60 = o.optDouble("pos60", 0.0)
                    if (pos60 > -25) continue
                    rows += listOf(
                        "ETF持仓", o.optString("name"), code.takeLast(6), "—",
                        "距60高%.1f%% n=%d 合计%.1f%%".format(
                            pos60, o.optInt("n", 0), o.optDouble("sum_ratio", 0.0)),
                        "低位·等企稳"
                    )
                }
            }
        }
        // ③ 低吸（ETF dip_buy 名单：今日信号 + 观察池）
        file("etf_live_picks.json", "_etf_live_picks.json")?.let { f ->
            runCatching {
                val j = JSONObject(f.readText())
                val sig = j.optJSONArray("signal_today")
                if (sig != null) for (i in 0 until minOf(sig.length(), 20)) {
                    val o = sig.optJSONObject(i) ?: continue
                    rows += listOf(
                        "低吸·信号", o.optString("name"), o.optString("code").takeLast(6),
                        "%.3f".format(o.optDouble("close", 0.0)),
                        "回撤60日%.1f%% RSI6=%.1f".format(
                            o.optDouble("dd60", 0.0), o.optDouble("rsi6", 0.0)),
                        "次日开盘可低吸·+2%/-6%/30日"
                    )
                }
                val ap = j.optJSONArray("approach")
                if (ap != null) for (i in 0 until minOf(ap.length(), 15)) {
                    val o = ap.optJSONObject(i) ?: continue
                    rows += listOf(
                        "低吸·观察", o.optString("name"), o.optString("code").takeLast(6),
                        "%.3f".format(o.optDouble("close", 0.0)),
                        "回撤60日%.1f%% RSI6=%.1f".format(
                            o.optDouble("dd60", 0.0), o.optDouble("rsi6", 0.0)),
                        "接近低吸区·跟踪"
                    )
                }
            }
        }
        if (rows.isEmpty()) return null
        return Block("🎯 埋伏（ETF持仓 + 高息 + 低吸）",
            listOf("分类", "名称", "代码", "现价", "依据", "建议"), rows)
    }

    private fun refresh() {
        statusTv.text = "正在刷新（本机自算 + 本地复盘包）…"
        viewLifecycleOwner.lifecycleScope.launch {
            val ctx = requireContext()
            val list = ArrayList<Sec>()
            // ① APK 自算：a/b 段 → APK 精选；c 段（实仓镜像）单独一段
            val apkBlocks = ArrayList<Block>()
            val posBlocks = ArrayList<Block>()
            try {
                val tables = withContext(Dispatchers.IO) { DailyRhythmEngine.reviewTables(ctx) }
                for ((title, pair) in tables) {
                    if (pair.first.isEmpty() && pair.second.isEmpty()) continue
                    val blk = Block(title, pair.first, pair.second)
                    if (title.startsWith("c.")) posBlocks.add(blk) else apkBlocks.add(blk)
                }
            } catch (e: Exception) {
                Log.w(TAG, "APK 自算复盘失败: ${e.message}")
            }
            // ② PC 今日包：按用途归类（pick / signal / 其它）
            val pcPick = ArrayList<Block>()
            val pcSignal = ArrayList<Block>()
            val pcOther = ArrayList<Block>()
            readJson(latestFile())?.optJSONObject("items")?.let { items ->
                for (k in order) {
                    val it = items.optJSONObject(k) ?: continue
                    val blk = blockOf(it, labels[k] ?: k) ?: continue
                    when (k) {
                        "pick" -> pcPick.add(blk)
                        "signal" -> pcSignal.add(blk)
                        else -> pcOther.add(blk)
                    }
                }
            }
            // 2026-10-30 修 bug：PC 精选（PC 选股结果）并入「📱 APK 精选」段。
            // 用户反馈「选股里选到的股票没更新到 APK 精选」——PC 包 pick 就是 PC 选股，
            // 之前被单列成「☁ 云端精选」，与用户认知的「精选」不是一个页签。
            // 现在统一并进精选段，PC 来源的块标题加 ☁ 前缀区分。
            for (b in pcPick) apkBlocks.add(Block("☁ " + b.title, b.header, b.rows, b.note))
            // ③ 固定 4 段（只加有数据的，避免空页签噪音）
            if (apkBlocks.isNotEmpty()) list.add(Sec("📱 APK 精选", apkBlocks))
            if (posBlocks.isNotEmpty()) list.add(Sec("💼 实仓镜像", posBlocks))
            if (pcSignal.isNotEmpty()) list.add(Sec("🩺 信号巡诊", pcSignal))
            // 2026-10-29 用户口径：第 5 段「🎯 埋伏」= ETF持仓 + 高股息 + 低吸（全读本机已下载数据）
            val ambush = withContext(Dispatchers.IO) { ambushBlock(ctx) }
            if (ambush != null) list.add(Sec("🎯 埋伏", listOf(ambush)))
            for (b in pcOther) list.add(Sec("☁ " + short(b.title), listOf(b)))
            // ④ PC 历史包：合并成一个「📚 历史」页签，块标题带上日期
            val histBlocks = ArrayList<Block>()
            readJson(historyFile())?.optJSONArray("days")?.let { days ->
                for (i in days.length() - 1 downTo 0) {
                    val d = days.optJSONObject(i) ?: continue
                    val date = d.optString("date")
                    val items = d.optJSONObject("items") ?: JSONObject()
                    for (k in order) {
                        val it = items.optJSONObject(k) ?: continue
                        val blk = blockOf(it, labels[k] ?: k) ?: continue
                        histBlocks.add(Block("$date · ${blk.title}", blk.header, blk.rows, blk.note))
                    }
                }
            }
            if (histBlocks.isNotEmpty()) list.add(Sec("📚 历史", histBlocks))

            secs = list
            if (list.isEmpty()) {
                chipRow.removeAllViews()
                tableHost.removeAllViews()
                statusTv.text = "本机无任何复盘数据"
                tableHost.addView(QuantUiKit.emptyHint(
                    ctx, p,
                    "「⟳ 刷新」会先算本机复盘（需 device 端有日线快照）；" +
                        "复盘包请到 远程 → 📥 下载 → 「复盘包 + 历史」，再回本页刷新。"
                ))
                return@launch
            }
            if (activeIdx >= list.size) activeIdx = 0
            statusTv.text = "共 %d 段 ｜ %s".format(
                list.size, list.joinToString("  ") { it.chip }
            )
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
        // §37 A 软标注：PC 复盘包下发的连板提示，追加到本段 note 展示（不改表格数据）。
        val streak = item.optString("streak_hint", "")
        val note = listOf(item.optString("note"), streak).filter { it.isNotBlank() }.joinToString(" ｜ ")
        return Block(item.optString("title", fallbackTitle), cols, body, note)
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
                    // 2026-10-29：块间距收紧（原 10dp 显得整页都是空隙）
                    setPadding(0, if (n == 0) dp(2) else dp(5), 0, dp(2))
                })
            }
            if (blk.header.isEmpty()) {
                tableHost.addView(QuantUiKit.emptyHint(requireContext(), p, "（${blk.title} 无表格数据）"))
            } else {
                // 2026-10-29 用户口径：复盘表要紧凑 —— 列宽收窄（6 列以内不再 66dp）、行内不留空隙
                val colN = blk.header.size
                val widths = IntArray(colN) { i ->
                    when {
                        i == 0 -> if (colN <= 6) 74 else 82
                        colN <= 6 -> 52
                        else -> 66
                    }
                }
                val table = QuantUiKit.table(requireContext(), p, blk.header, widths, tableHost)
                for (row in blk.rows) {
                    table.addView(QuantUiKit.row(
                        requireContext(), p, row, widths,
                        colorOf = { _, v -> pctColor(v) },
                        padV = 3, gap = 0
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
        statusTv.text = "☁ 正在同步云端复盘数据…"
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
