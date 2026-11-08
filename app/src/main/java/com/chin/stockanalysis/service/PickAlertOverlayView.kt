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
 * 悬浮提醒视图（纯代码构建，无 XML）。
 *
 * 小浮窗：单行 marquee 滚动选股代码，点一下展开；
 * 展开面板：当日选股主表 + 持仓做T计划两张紧凑表格，含【🔄 更新】【收起】【✕ 关闭】；
 * 可拖拽（位移超过 SLOP_DP 视为拖拽，否则视为点击）。
 *
 * 2026-11-08 新增（用户需求）：
 *  ① 展开面板底部【⇲ 拖动调整大小】手柄，手动拉伸宽高，尺寸落 SharedPreferences；
 *  ② 在浮窗上左右快滑 -> 收缩到屏幕左/右侧边栏：宽高减小、只留一行 marquee 滚动显示；
 *  ③ 侧边栏点一下恢复滑动前形态；侧边栏拖动只改 y（贴边不跑偏）。
 */
@SuppressLint("ViewConstructor")
class PickAlertOverlayView(
    private val ctx: Context,
    private val onUpdate: () -> Unit,
    private val onClose: () -> Unit
) {
    companion object {
        private const val SLOP_DP = 8
        private const val SWIPE_DP = 56
        private const val TEAL = "#00796B"
        private const val DARK = "#263238"
        private const val GRAY = "#757575"
        private const val BLUE = "#0288D1"
        private const val PREFS = "pick_alert_overlay"
        private const val KEY_W = "panel_w"
        private const val KEY_H = "panel_h"
        private const val DEF_W_DP = 310
        private const val DEF_H_DP = 340
        private const val MIN_W_DP = 210
        private const val MIN_H_DP = 170
        private const val SMALL_W_DP = 240
        private const val SIDE_W_DP = 132
        private const val SIDE_H_DP = 26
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
    private val resizeHandle: TextView

    private var expanded = false
    private var sidebar = false
    private var expandedBeforeSidebar = false
    private var panelW = 0
    private var panelH = 0
    private var normalX = 0
    private var normalY = 0

    private var downRawX = 0f
    private var downRawY = 0f
    private var startX = 0
    private var startY = 0
    private var dragging = false
    private var swipeArmed = false
    private var resizing = false
    private var rsRawX = 0f
    private var rsRawY = 0f
    private var rsStartW = 0
    private var rsStartH = 0

    init {
        val slop = dp(SLOP_DP)
        val swipe = dp(SWIPE_DP)
        val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        panelW = prefs.getInt(KEY_W, dp(DEF_W_DP)).coerceAtLeast(dp(MIN_W_DP))
        panelH = prefs.getInt(KEY_H, dp(DEF_H_DP)).coerceAtLeast(dp(MIN_H_DP))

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
            setOnClickListener {
                if (sidebar) exitSidebar() else setExpanded(true)
            }
        }

        updateBtn = flatButton("🔄 更新", BLUE).apply { setOnClickListener { onUpdate() } }
        val collapseBtn = flatButton("收起", GRAY).apply { setOnClickListener { setExpanded(false) } }
        val closeBtn = flatButton("✕", GRAY).apply { setOnClickListener { onClose() } }
        val headRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(4))
            addView(TextView(ctx).apply {
                text = "⚠ 选股 / 做T 悬浮提醒"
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
        resizeHandle = TextView(ctx).apply {
            text = "⇲ 拖动调整大小"
            textSize = 8.5f
            gravity = Gravity.END or Gravity.CENTER_VERTICAL
            setTextColor(Color.parseColor("#90A4AE"))
            setPadding(dp(8), dp(2), dp(10), dp(4))
            setOnTouchListener { _, e -> onResizeTouch(e) }
        }
        expandedCard = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg(DARK, "#FFFFFF", 8)
            addView(headRow)
            addView(btnRow)
            addView(bodyScroll)
            addView(resizeHandle)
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
            width = dp(SMALL_W_DP)
        }
        normalX = params.x
        normalY = params.y
        applyBodyHeight()

        root.setOnTouchListener { _, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> {
                    downRawX = e.rawX; downRawY = e.rawY
                    startX = params.x; startY = params.y
                    dragging = false; swipeArmed = false
                    false
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = e.rawX - downRawX
                    val dy = e.rawY - downRawY
                    if (!dragging && (abs(dx) > slop || abs(dy) > slop)) dragging = true
                    if (dragging && !resizing) {
                        if (sidebar) {
                            params.y = (startY + dy.toInt())
                                .coerceIn(0, (screenH() - dp(SIDE_H_DP)).coerceAtLeast(0))
                        } else {
                            if (abs(dx) > swipe && abs(dx) > abs(dy) * 1.2f) swipeArmed = true
                            params.x = startX + dx.toInt()
                            params.y = startY + dy.toInt()
                        }
                        sync()
                        true
                    } else false
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    // ⚠ 拉伸手柄自己要收 ACTION_UP（落盘尺寸），父级绝不能在这里消费掉
                    if (resizing) {
                        dragging = false; swipeArmed = false
                        return@setOnTouchListener false
                    }
                    if (swipeArmed && !sidebar && e.action == MotionEvent.ACTION_UP) {
                        enterSidebar(e.rawX - downRawX > 0)
                    }
                    val was = dragging || swipeArmed
                    dragging = false; swipeArmed = false
                    was
                }
                else -> false
            }
        }
    }

    /** 手柄拖拽：改面板宽高（不改位置），松手时落盘。 */
    private fun onResizeTouch(e: MotionEvent): Boolean {
        when (e.action) {
            MotionEvent.ACTION_DOWN -> {
                rsRawX = e.rawX; rsRawY = e.rawY
                rsStartW = panelW; rsStartH = panelH
                resizing = true
                return true
            }
            MotionEvent.ACTION_MOVE -> {
                if (!resizing) return false
                panelW = (rsStartW + (e.rawX - rsRawX).toInt())
                    .coerceIn(dp(MIN_W_DP), (screenW() - dp(8)).coerceAtLeast(dp(MIN_W_DP)))
                panelH = (rsStartH + (e.rawY - rsRawY).toInt())
                    .coerceIn(dp(MIN_H_DP), (screenH() - dp(8)).coerceAtLeast(dp(MIN_H_DP)))
                if (expanded && !sidebar) {
                    params.width = panelW
                    params.height = panelH
                    applyBodyHeight()
                    sync()
                }
                return true
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                resizing = false
                ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                    .edit().putInt(KEY_W, panelW).putInt(KEY_H, panelH).apply()
                return true
            }
        }
        return false
    }

    /** 左右滑动 -> 收缩到侧边栏（宽高减小 + 贴边 + 单行滚动）。 */
    private fun enterSidebar(toRight: Boolean) {
        normalX = params.x
        normalY = params.y
        expandedBeforeSidebar = expanded
        sidebar = true
        expanded = false
        collapsedCard.visibility = View.VISIBLE
        expandedCard.visibility = View.GONE
        updatedTv.visibility = View.GONE
        marqueeTv.setPadding(dp(6), dp(3), dp(6), dp(3))
        marqueeTv.textSize = 9.5f
        marqueeTv.isSelected = true
        params.width = dp(SIDE_W_DP)
        params.height = dp(SIDE_H_DP)
        params.x = if (toRight) (screenW() - dp(SIDE_W_DP)).coerceAtLeast(0) else 0
        params.y = normalY.coerceIn(0, (screenH() - dp(SIDE_H_DP)).coerceAtLeast(0))
        sync()
    }

    private fun exitSidebar() {
        sidebar = false
        updatedTv.visibility = View.VISIBLE
        marqueeTv.setPadding(dp(10), dp(7), dp(10), dp(7))
        marqueeTv.textSize = 11f
        params.x = normalX
        params.y = normalY
        setExpanded(expandedBeforeSidebar)
    }

    private fun setExpanded(expand: Boolean) {
        expanded = expand
        collapsedCard.visibility = if (expand) View.GONE else View.VISIBLE
        expandedCard.visibility = if (expand) View.VISIBLE else View.GONE
        if (expand) {
            params.width = panelW
            params.height = panelH
            applyBodyHeight()
        } else {
            params.width = dp(SMALL_W_DP)
            params.height = WindowManager.LayoutParams.WRAP_CONTENT
        }
        sync()
    }

    private fun applyBodyHeight() {
        val lp = (bodyScroll.layoutParams as? LinearLayout.LayoutParams
            ?: LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT))
        lp.width = LinearLayout.LayoutParams.MATCH_PARENT
        lp.height = (panelH - dp(84)).coerceAtLeast(dp(60))
        bodyScroll.layoutParams = lp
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

    /** 主线程调用。 */
    fun render(d: PickAlertStore.Data) {
        marqueeTv.text = if (d.marquee.isBlank()) "暂无选股数据 · 点开查看  |  " else d.marquee
        updatedTv.text = "选股 ${d.rows.size} 只 · 做T ${d.tplanRows.size} 行 · " +
            (d.generatedAt.ifBlank { "尚未更新" })
        listBox.removeAllViews()
        if (d.rows.isEmpty() && d.tplanRows.isEmpty()) {
            listBox.addView(TextView(ctx).apply {
                text = "本机还没有产生选股结果，点【🔄 更新】重新执行一轮选股。"
                textSize = 10f
                setTextColor(Color.parseColor("#B0BEC5"))
                setPadding(dp(8), dp(6), dp(8), dp(6))
            })
        }
        if (d.header.isNotEmpty() && d.rows.isNotEmpty()) {
            sectionTitle("📊 当日选股结果（${d.sourceLabel} · asof ${d.asOf}）")
            tableRow(d.header, header = true)
            d.rows.forEach { tableRow(it, header = false) }
        }
        if (d.tplanHeader.isNotEmpty() && d.tplanRows.isNotEmpty()) {
            sectionTitle("⏱ 持仓做T计划")
            tableRow(d.tplanHeader, header = true)
            d.tplanRows.forEach { tableRow(it, header = false) }
        }
        listBox.addView(TextView(ctx).apply {
            text = "选股 = 本机重跑结果（带分钟）· 做T = PC 推送计划 · 仅提示，不构成投资建议"
            textSize = 8.5f
            setTextColor(Color.parseColor("#B0BEC5"))
            setPadding(dp(6), dp(4), dp(6), dp(6))
        })
        applyBodyHeight()
        if (expanded && !sidebar) sync()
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

    private fun screenW(): Int = ctx.resources.displayMetrics.widthPixels
    private fun screenH(): Int = ctx.resources.displayMetrics.heightPixels
    private fun sync() {
        runCatching { wm?.updateViewLayout(root, params) }
    }
    private fun dp(v: Int): Int = (v * ctx.resources.displayMetrics.density + 0.5f).toInt()
}
