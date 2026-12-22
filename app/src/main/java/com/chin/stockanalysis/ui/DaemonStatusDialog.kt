package com.chin.stockanalysis.ui

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.chin.stockanalysis.daemon.AutoPickRhythm
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.StockNameResolver
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** 盘段守护状态弹窗：格式化显示轮次/推送状态 + 当日候选明细，点股票进详情页。 */
object DaemonStatusDialog {

    /** 列表行携带的展示字段（落库列直接读取，不现算）。 */
    private data class Row(
        val code: String,
        val name: String,
        val source: String,
        val score: Int,
        val reason: String,
        val selectedDate: String,
        val createdAt: Long,
        val waveLevel: String = "",
        val dividendTier: String = "",
        val resonance: Int = 0,
        val resonanceStrength: Double = 0.0
    )

    private val TIME_FMT = DateTimeFormatter.ofPattern("HH:mm:ss")

    // 2026-12-17 死屏根治：单例持有 dialog + 加载 Job。
    // 常驻通知每点一次都投递新 Intent → 原来每次 show() 都 new 一个 AlertDialog 叠加，
    // 且每次都起一个绑 lifecycleScope 的协程（含新浪 HTTP）互不取消 → 多个模态窗 +
    // 多个挂起请求 → 看起来"点几次就死屏"。现在重复 show 先关旧窗、取消旧 Job。
    private var dlg: android.app.Dialog? = null
    private var loadJob: Job? = null

    private fun fmtTime(ms: Long): String = if (ms <= 0L) "—" else
        LocalDateTime.ofInstant(Instant.ofEpochMilli(ms), ZoneId.systemDefault())
            .format(TIME_FMT)

    private fun statusDetail(state: JSONObject): String {
        val sb = StringBuilder()
        val rounds = state.optJSONObject("rounds")
        val am = rounds?.optLong("am", 0L) ?: 0L
        val pm = rounds?.optLong("pm", 0L) ?: 0L
        sb.append("日期 ").append(state.optString("date", "—"))
            .append("  ·  轮次 ").append(state.optInt("total_rounds", 0))
        if (am > 0L || pm > 0L) {
            sb.append("\n段内  上午 ").append(fmtTime(am)).append("  ·  下午 ").append(fmtTime(pm))
        }
        val lastAt = state.optLong("last_round_at", 0L)
        sb.append("\n末轮 ").append(fmtTime(lastAt))
            .append("  ·  ").append(if (state.optBoolean("last_round_ok", false)) "成功" else "失败")
        val note = state.optString("last_round_note", "").trim()
        if (note.isNotBlank()) sb.append("  ·  ").append(note)
        // 2026-12-17：PC 推送与 APK 上行**分行显示**，不再挤在一行看不清
        val pushAt = state.optLong("push_at", 0L)
        val uploadAt = state.optLong("upload_at", 0L)
        val picksAt = state.optLong("upload_picks_at", 0L)
        if (pushAt > 0L || uploadAt > 0L || picksAt > 0L) {
            sb.append("\n🖥 PC推送 ").append(fmtTime(pushAt))
                .append("  ·  云包 ").append(fmtTime(uploadAt))
            sb.append("\n📱 APK上行 ").append(fmtTime(picksAt))
        }
        return sb.toString()
    }

    private fun sourceLabel(source: String): String = when {
        source.startsWith("auto_pc_", true) -> "PC主算"
        source.startsWith("auto_auction_", true) -> "竞价直达"
        source.startsWith("auto_local_", true) -> "本地兜底"
        source.contains("short", true) -> "短线"
        source.contains("mid", true) -> "中线"
        source.contains("long", true) -> "长线"
        source.contains("etf", true) -> "ETF"
        source.startsWith("agent", true) || source.startsWith("deep_", true) -> "AI推荐"
        source.isBlank() -> "—"
        else -> source
    }

    /** 2026-12-17：区分「PC 推送」与「APK 自选结果」两组展示。 */
    private fun isPcPush(source: String): Boolean =
        source.startsWith("auto_pc_", true) || source.startsWith("auto_auction_", true)

    /** 展示用 pipeline 标识：直接标注原始 source（最接近 pipeline id）。 */
    private fun pipelineLabel(source: String): String {
        if (source.isBlank()) return "—"
        val origin = if (isPcPush(source)) "PC" else "APK"
        return "$origin·${sourceLabel(source)} [$source]"
    }

    private fun sectionTitle(ctx: Context, text: String): TextView = TextView(ctx).apply {
        this.text = text
        textSize = 12f
        setTextColor(0xFF546E7A.toInt())
        setPadding(0, 14, 0, 6)
    }

    fun show(ctx: Context, scope: CoroutineScope, onOpenStock: (String, String) -> Unit) {
        val dens = ctx.resources.displayMetrics.density
        fun dp(v: Int): Int = (v * dens).toInt()
        val WRAP_CONTENT = ViewGroup.LayoutParams.WRAP_CONTENT
        // 先关旧窗、取消旧加载任务（死屏根治）
        loadJob?.cancel()
        dlg?.dismiss()
        dlg = null

        val status = runCatching { AutoPickRhythm.status(ctx) }
            .getOrDefault("守护状态未知（服务可能未启动）")
        val state = runCatching { AutoPickRhythm.snapshot(ctx) }
            .getOrDefault(JSONObject())

        val scroll = ScrollView(ctx).apply { setBackgroundColor(Color.WHITE) }
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(20, 16, 20, 16)
        }
        scroll.addView(box, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        // 2026-12-17：自定义标题行（含 全屏/还原/关闭），不再用 AlertDialog 的 title/button bar
        // —— Material3 的 ContentFrameLayout padding + title/button bar 让 MATCH_PARENT 也满不了屏。
        val header = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(8))
        }
        header.addView(TextView(ctx).apply {
            text = "盘段守护状态"
            textSize = 16f
            setTypeface(null, Typeface.BOLD)
            setTextColor(0xFF212121.toInt())
            layoutParams = LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f)
        })
        fun headerBtn(label: String): TextView = TextView(ctx).apply {
            text = label; textSize = 12f; setTextColor(0xFF1565C0.toInt())
            setPadding(dp(10), dp(4), dp(10), dp(4)); isClickable = true
            layoutParams = LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT)
        }
        val fullBtn = headerBtn("还原")
        val closeBtn = headerBtn("关闭")
        header.addView(fullBtn)
        header.addView(closeBtn)
        box.addView(header)

        box.addView(TextView(ctx).apply {
            text = status + "\n" + statusDetail(state)
            textSize = 12f
            setTextColor(0xFF263238.toInt())
            background = GradientDrawable().apply {
                setColor(0xFFECEFF1.toInt())
                cornerRadius = 8f
            }
            setPadding(14, 12, 14, 12)
        }, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        box.addView(sectionTitle(ctx, "候选明细（点击进详情页，返回后仍在本页）"))
        val listBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val loading = TextView(ctx).apply {
            text = "读取本次候选..."
            textSize = 12f
            setTextColor(0xFF78909C.toInt())
            setPadding(0, 10, 0, 10)
        }
        listBox.addView(loading)
        box.addView(listBox, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        // 2026-12-17：弃用 AlertDialog.Builder（Material3 的 title/padding 让 setLayout
        // MATCH_PARENT 也满不了屏）。改自定义 Dialog：默认**真全屏** + decorView padding 清零。
        val dialog = android.app.Dialog(ctx, android.R.style.Theme_Translucent_NoTitleBar)
        dialog.setContentView(scroll)
        dialog.setOnDismissListener { dlg = null; loadJob?.cancel() }
        dlg = dialog
        dialog.show()
        dialog.window?.apply {
            setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
            decorView.setBackgroundColor(Color.WHITE)
            decorView.setOnApplyWindowInsetsListener { v, insets ->
                v.setPadding(0, 0, 0, 0)
                insets
            }
        }
        val dm = ctx.resources.displayMetrics
        val normalW = (dm.widthPixels * 0.94f).toInt()
        val normalH = (dm.heightPixels * 0.72f).toInt()
        var expanded = true   // 默认全屏
        fullBtn.setOnClickListener {
            expanded = !expanded
            dialog.window?.setLayout(
                if (expanded) ViewGroup.LayoutParams.MATCH_PARENT else normalW,
                if (expanded) ViewGroup.LayoutParams.MATCH_PARENT else normalH)
            fullBtn.text = if (expanded) "还原" else "全屏"
        }
        closeBtn.setOnClickListener { dialog.dismiss() }

        loadJob = scope.launch(Dispatchers.IO) {
            val rows = runCatching {
                val today = LocalDate.now().format(DateTimeFormatter.ISO_LOCAL_DATE)
                val minDate = LocalDate.now().minusDays(3).format(DateTimeFormatter.ISO_LOCAL_DATE)
                val db = StockDatabase.getInstance(ctx.applicationContext)
                val all = db.aiSelectedStockDao().getRecentDays(minDate)
                val batchDate = all.map { it.selectedDate }.distinct().sorted().lastOrNull()
                val sourceRows = all.filter { it.selectedDate == today || it.selectedDate == batchDate }
                val picked = (if (sourceRows.isNotEmpty()) sourceRows else all)
                    .sortedByDescending { it.createdAt }
                    .distinctBy { it.stockCode }
                    .take(30)
                // 历史落库时被写成代码的「伪名称」，打开弹窗时再补一次中文名
                val needName = picked.filter {
                    StockNameResolver.looksLikeCodeName(it.stockName, it.stockCode)
                }
                val nameMap = if (needName.isEmpty()) emptyMap()
                else StockNameResolver.resolveBatch(ctx.applicationContext, needName.map { it.stockCode })
                picked.map { e ->
                    val resolved = nameMap[e.stockCode]
                        ?: nameMap[e.stockCode.removePrefix("sh").removePrefix("sz").removePrefix("bj")]
                    val name = resolved?.takeIf {
                        !StockNameResolver.looksLikeCodeName(it, e.stockCode)
                    } ?: e.stockName
                    Row(
                        code = e.stockCode, name = name,
                        source = e.source, score = e.score,
                        reason = e.reason, selectedDate = e.selectedDate, createdAt = e.createdAt,
                        waveLevel = e.waveLevel, dividendTier = e.dividendTier,
                        resonance = e.resonance, resonanceStrength = e.resonanceStrength
                    )
                }
            }.getOrDefault(emptyList())
            withContext(Dispatchers.Main) {
                // dialog 可能已被 dismiss（用户连点/关闭），不再操作已脱离窗口的 view
                if (dlg !== dialog || !dialog.isShowing) return@withContext
                listBox.removeAllViews()
                if (rows.isEmpty()) {
                    listBox.addView(TextView(ctx).apply {
                        text = "本交易日暂无候选明细"
                        textSize = 12f
                        setTextColor(0xFF90A4AE.toInt())
                        setPadding(0, 12, 0, 12)
                    })
                    return@withContext
                }
                // PC 推送 / APK 自选**分开显示**，各自带 pipeline 来源标注
                val pcRows = rows.filter { isPcPush(it.source) }
                val apkRows = rows.filter { !isPcPush(it.source) }
                fun addGroup(title: String, group: List<Row>) {
                    if (group.isEmpty()) return
                    listBox.addView(sectionTitle(ctx, "$title（${group.size} 只）"))
                    var lastDate = ""
                    group.forEach { row ->
                        if (row.selectedDate != lastDate) {
                            lastDate = row.selectedDate
                            listBox.addView(TextView(ctx).apply {
                                text = "  ── 日期 $lastDate"
                                textSize = 11f
                                setTextColor(0xFF607D8B.toInt())
                                setPadding(0, 8, 0, 2)
                            })
                        }
                        addRow(ctx, listBox, row, onOpenStock)
                    }
                }
                addGroup("🖥 PC 推送结果", pcRows)
                addGroup("📱 APK 自选结果", apkRows)
            }
        }
    }

    /** 单只候选行：meta 带 pipeline 来源标注；点击进详情但**保留弹窗**（返回即回到状态页）。 */
    private fun addRow(
        ctx: Context, listBox: LinearLayout, row: Row,
        onOpenStock: (String, String) -> Unit
    ) {
        val displayName = if (StockNameResolver.looksLikeCodeName(row.name, row.code)) "" else row.name
        val title = if (displayName.isBlank()) row.code.takeLast(6)
        else "$displayName  ${row.code.takeLast(6)}"
        val tags = mutableListOf<String>()
        if (row.waveLevel.isNotBlank()) tags.add("波谷${row.waveLevel}")
        if (row.dividendTier.isNotBlank()) tags.add("股息${row.dividendTier}")
        if (row.resonance == 1) {
            tags.add(if (row.resonanceStrength > 0) "共振×${row.resonanceStrength.toInt()}" else "共振")
        }
        val meta = buildString {
            append(pipelineLabel(row.source))
            append("  ·  评分 ").append(row.score)
            append("  ·  ").append(fmtTime(row.createdAt))
            if (tags.isNotEmpty()) append("  ·  ").append(tags.joinToString(" "))
        }
        val reason = row.reason.trim().replace(Regex("\\s+"), " ")
            .let { if (it.length > 90) it.take(90) + "…" else it }
        val rowView = TextView(ctx).apply {
            text = buildString {
                append("• ").append(title).append('\n')
                append("   ").append(meta)
                if (reason.isNotBlank()) append("\n   理由：").append(reason)
            }
            textSize = 12f
            setTextColor(0xFF0D47A1.toInt())
            setPadding(12, 8, 12, 8)
            isClickable = true
            setOnClickListener {
                // 不再 dismiss —— 点股票进详情，按返回后弹窗仍在
                onOpenStock(row.code, row.name)
            }
        }
        listBox.addView(rowView, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
    }
}
