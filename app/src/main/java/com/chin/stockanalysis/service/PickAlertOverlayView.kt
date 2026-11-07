package com.chin.stockanalysis.service

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.TextUtils
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlin.math.abs

/**
 * 悬浮提醒视图（纯代码构建，无 XML）——移植 `origin/maosheng` 的
 * `SsaAlertOverlayView.kt` 双形态 + 拖拽设计。
 *
 * - 小浮窗：单行 marquee 滚动 PC 精选代码，点一下展开；
 * - 展开面板：当日选股主表 + 持仓做T计划两张紧凑表格，含【🔄 更新】【收起】【✕ 关闭】；
 * - 可拖拽（位移超过 SLOP_DP 视为拖拽，否则视为点击）。
 *
 * 控件尺寸遵循项目 UI 规范：刚好包住文字、压掉 Button 默认 minHeight/minWidth。
 */
@SuppressLint("ViewConstructor")
class PickAlertOverlayView(
    private val ctx: Context,
    private val onUpdate: () -> Unit,
    private val onClose: () -> Unit
) {
    companion object {
        private const val SLOP_DP = 8
        private const val TEAL = "#00796B"
        private const val DARK = "#263238"
        private const val GRAY = "#757575"
        private const val BLUE = "#0288D1"
    }

    val root: View
    val params: WindowManager.LayoutParams

    private val wm = ctx.getSystemService(Context.WINDOW_SERVICE) as? WindowManager
    private val collapsedCard: LinearLayout
    private val expandedCard: LinearLayout
    private val marqueeTv: TextView
    private val updatedTv: TextView
    private val listBox: LinearLayout
    private val bodyScroll: ScrollView
    private val updateBtn: Button

    private var expanded = false
    private var downRawX = 0f
    private var downRawY = 0f
    private var startX = 0
    private var startY = 0
    private var dragging = false

    init {
        val slop = dp(SLOP_DP)
        marqueeTv = TextView(ctx).apply {
            textSize = 11f
            setTextColor(Color.WHITE)
            setSingleLine(true)
            ellipsize = TextUtils.TruncateAt.MARQUEE
            marqueeRepeatLimit = -1
            isSelected = true
            setPadding(dp(10), dp(7), dp(10), dp(7))
        }
        updatedTv = TextView(ctx).apply {
            textSize = 9f
            setTextColor(Color.parseColor("#B2EBF2"))
            setPadding(dp(10), 0, dp(10), dp(6))
        }
        collapsedCard = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg(TEAL, "#FFFFFF", 8)
            addView(marqueeTv)
            addView(updatedTv)
            setOnClickListener { setExpanded(true) }
        }

        updateBtn = flatButton("🔄 更新", BLUE).apply { setOnClickListener { onUpdate() } }
        val collapseBtn = flatButton("收起", GRAY).apply { setOnClickListener { setExpanded(false) } }
        val closeBtn = flatButton("✕", GRAY).apply { setOnClickListener { onClose() } }
        val headRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(4))
            addView(TextView(ctx).apply {
                text = "⚠ PC 精选 / 做T 悬浮提醒"
                textSize = 12f
                setTypeface(typeface, Typeface.BOLD)
                setTextColor(Color.WHITE)
            }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }
        val btnRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(8), dp(2), dp(8), dp(4))
            addView(updateBtn)
            addView(collapseBtn)
            addView(closeBtn)
        }
        listBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        bodyScroll = ScrollView(ctx).apply {
            isVerticalScrollBarEnabled = true
            addView(listBox, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT))
        }
        expandedCard = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg(DARK, "#FFFFFF", 8)
            addView(headRow)
            addView(btnRow)
            addView(bodyScroll)
            visibility = View.GONE
        }

        root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            addView(collapsedCard)
            addView(expandedCard)
        }
        params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = dp(8)
            y = dp(120)
        }

        root.setOnTouchListener { _, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> {
                    downRawX = e.rawX; downRawY = e.rawY
                    startX = params.x; startY = params.y
                    dragging = false
                    false
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = e.rawX - downRawX
                    val dy = e.rawY - downRawY
                    if (!dragging && (abs(dx) > slop || abs(dy) > slop)) dragging = true
                    if (dragging) {
                        params.x = startX + dx.toInt()
                        params.y = startY + dy.toInt()
                        runCatching { wm?.updateViewLayout(root, params) }
                        true
                    } else false
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    val was = dragging
                    dragging = false
                    was
                }
                else -> false
            }
        }
    }

    private fun flatButton(text: String, bg: String): Button = Button(ctx).apply {
        this.text = text
        textSize = 11f
        isAllCaps = false
        minHeight = 0
        minimumHeight = 0
        minWidth = 0
        minimumWidth = 0
        setTextColor(Color.WHITE)
        setBackgroundColor(Color.parseColor(bg))
        setPadding(dp(8), dp(3), dp(8), dp(3))
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            LinearLayout.LayoutParams.WRAP_CONTENT
        )
    }

    fun attach() {
        runCatching { wm?.addView(root, params) }
    }

    fun detach() {
        runCatching { wm?.takeIf { root.parent != null }?.removeView(root) }
    }

    fun setUpdating(updating: Boolean) {
        updateBtn.isEnabled = !updating
        updateBtn.text = if (updating) "更新中…" else "🔄 更新"
    }

    private fun setExpanded(expand: Boolean) {
        expanded = expand
        collapsedCard.visibility = if (expand) View.GONE else View.VISIBLE
        expandedCard.visibility = if (expand) View.VISIBLE else View.GONE
        params.width = if (expand) dp(310) else WindowManager.LayoutParams.WRAP_CONTENT
        params.height = WindowManager.LayoutParams.WRAP_CONTENT
        runCatching { wm?.updateViewLayout(root, params) }
    }

    /** 主线程调用。 */
    fun render(d: PickAlertStore.Data) {
        marqueeTv.text = if (d.marquee.isBlank()) "暂无推送数据 · 点开查看  |  " else d.marquee
        updatedTv.text = "PC 精选 ${d.rows.size} 只 · 做T ${d.tplanRows.size} 行 · " +
            (d.generatedAt.ifBlank { "尚无推送" })
        listBox.removeAllViews()
        if (d.rows.isEmpty() && d.tplanRows.isEmpty()) {
            listBox.addView(TextView(ctx).apply {
                text = "本机还没有 push_latest.json。请在「远程」页下载一次，或等待后台 15 秒轮询。"
                textSize = 10f
                setTextColor(Color.parseColor("#B0BEC5"))
                setPadding(dp(8), dp(6), dp(8), dp(6))
            })
        }
        if (d.header.isNotEmpty() && d.rows.isNotEmpty()) {
            sectionTitle("📊 当日选股主表（asof ${d.asOf}）")
            tableRow(d.header, header = true)
            d.rows.forEach { tableRow(it, header = false) }
        }
        if (d.tplanHeader.isNotEmpty() && d.tplanRows.isNotEmpty()) {
            sectionTitle("⏱ 持仓做T计划")
            tableRow(d.tplanHeader, header = true)
            d.tplanRows.forEach { tableRow(it, header = false) }
        }
        listBox.addView(TextView(ctx).apply {
            text = "口径：PC 主算 push_latest.json（APK 端跟随者）· 仅提示，不构成投资建议"
            textSize = 8.5f
            setTextColor(Color.parseColor("#B0BEC5"))
            setPadding(dp(6), dp(4), dp(6), dp(6))
        })
        val need = (d.rows.size + d.tplanRows.size + 4) * dp(21) + dp(12)
        bodyScroll.layoutParams = (bodyScroll.layoutParams as? LinearLayout.LayoutParams
            ?: LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT)).apply {
            height = need.coerceAtMost(dp(300))
        }
        if (expanded) runCatching { wm?.updateViewLayout(root, params) }
    }

    private fun sectionTitle(text: String) {
        listBox.addView(TextView(ctx).apply {
            this.text = text
            textSize = 10.5f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Color.parseColor("#FFB74D"))
            setPadding(dp(6), dp(5), dp(6), dp(3))
        })
    }

    private fun tableRow(cells: List<String>, header: Boolean) {
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(4), dp(3), dp(4), dp(3))
            if (header) setBackgroundColor(Color.parseColor("#37474F"))
        }
        cells.forEach { txt ->
            row.addView(TextView(ctx).apply {
                text = txt
                textSize = 9.5f
                setSingleLine(true)
                ellipsize = TextUtils.TruncateAt.END
                setTextColor(if (header) Color.WHITE else Color.parseColor("#ECEFF1"))
                gravity = Gravity.CENTER_VERTICAL
            }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }
        listBox.addView(row)
    }

    private fun roundedBg(fill: String, stroke: String, radius: Int): GradientDrawable =
        GradientDrawable().apply {
            setColor(Color.parseColor(fill))
            setStroke(dp(1), Color.parseColor(stroke))
            cornerRadius = dp(radius).toFloat()
        }

    private fun dp(v: Int): Int = (v * ctx.resources.displayMetrics.density + 0.5f).toInt()
}
