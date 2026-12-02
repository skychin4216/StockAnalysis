package com.chin.stockanalysis.ui

import android.content.Context
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import com.chin.stockanalysis.daemon.AutoPickRhythm
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.StockNameResolver
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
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
        val pushAt = state.optLong("push_at", 0L)
        val uploadAt = state.optLong("upload_at", 0L)
        val picksAt = state.optLong("upload_picks_at", 0L)
        if (pushAt > 0L || uploadAt > 0L || picksAt > 0L) {
            sb.append("\n推送 ").append(fmtTime(pushAt))
                .append("  ·  云包 ").append(fmtTime(uploadAt))
                .append("  ·  APK上行 ").append(fmtTime(picksAt))
        }
        return sb.toString()
    }

    private fun sourceLabel(source: String): String = when {
        source.startsWith("auto_pc_") -> "PC主算"
        source.startsWith("auto_auction_") -> "竞价直达"
        source.startsWith("auto_local_") -> "本地兜底"
        source.contains("short", true) -> "短线"
        source.contains("mid", true) -> "中线"
        source.contains("long", true) -> "长线"
        source.contains("etf", true) -> "ETF"
        source.startsWith("agent", true) || source.startsWith("deep_") -> "AI推荐"
        source.isBlank() -> "—"
        else -> source
    }

    private fun sectionTitle(ctx: Context, text: String): TextView = TextView(ctx).apply {
        this.text = text
        textSize = 12f
        setTextColor(0xFF546E7A.toInt())
        setPadding(0, 14, 0, 6)
    }

    fun show(ctx: Context, scope: CoroutineScope, onOpenStock: (String, String) -> Unit) {
        val status = runCatching { AutoPickRhythm.status(ctx) }
            .getOrDefault("守护状态未知（服务可能未启动）")
        val state = runCatching { AutoPickRhythm.snapshot(ctx) }
            .getOrDefault(JSONObject())

        val scroll = ScrollView(ctx)
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(20, 16, 20, 16)
        }
        scroll.addView(box, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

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

        box.addView(sectionTitle(ctx, "候选明细（点击进详情页）"))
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

        val dlg = AlertDialog.Builder(ctx).setTitle("盘段守护状态")
            .setView(scroll)
            .setNeutralButton("放大", null)
            .setPositiveButton("关闭", null).create()
        dlg.show()

        val dm = ctx.resources.displayMetrics
        val normalW = (dm.widthPixels * 0.94f).toInt()
        val normalH = (dm.heightPixels * 0.72f).toInt()
        val largeW = (dm.widthPixels * 0.98f).toInt()
        val largeH = (dm.heightPixels * 0.92f).toInt()
        var expanded = false
        dlg.window?.setLayout(normalW, normalH)
        dlg.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener {
            expanded = !expanded
            dlg.window?.setLayout(if (expanded) largeW else normalW, if (expanded) largeH else normalH)
            (it as? TextView)?.text = if (expanded) "还原" else "放大"
        }

        scope.launch(Dispatchers.IO) {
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
                var lastDate = ""
                rows.forEach { row ->
                    if (row.selectedDate != lastDate) {
                        lastDate = row.selectedDate
                        listBox.addView(TextView(ctx).apply {
                            text = "日期 $lastDate"
                            textSize = 12f
                            setTextColor(0xFF37474F.toInt())
                            setPadding(0, 10, 0, 2)
                        })
                    }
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
                        append(sourceLabel(row.source))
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
                            dlg.dismiss()
                            onOpenStock(row.code, row.name)
                        }
                    }
                    listBox.addView(rowView, LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                }
            }
        }
    }
}
