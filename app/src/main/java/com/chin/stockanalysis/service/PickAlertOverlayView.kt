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
 * 收缩态：**两行且只显示两行** —— 第一行数据生成时间 `yyyy-MM-dd HH:mm`，
 * 第二行 `选股 x 只 · 做T y 行`（x/y 用真实总行数，不是截断后的展示行数）；
 * 宽高按内容自适应（WRAP_CONTENT），不再固定 240dp 大卡片。
 * 展开态：第一行同样显示数据生成时间 + 来源，下面选股主表 + 持仓做T计划。
 *
 * 2026-11-08 本轮交互修订：
 *  ① 拖拽逻辑从 `root.setOnTouchListener` 改到 `OverlayRoot.onInterceptTouchEvent`
 *     —— 旧写法下子 View（卡片/按钮）先消费 ACTION_DOWN，父级收不到 MOVE/UP，
 *     导致「收缩/侧边栏时无法移动」；现在水平拖动一定拦截，表格纵向滚动仍交给 ScrollView。
 *  ② 侧边栏（左右快滑贴边）也能拖动：x 可移动、松手吸附到最近的一侧，y 可上下拖。
 *  ③ 展开后单击（标题/空白区）可收缩；表格区点击被 ScrollView 吞掉，不会误收。
 *  ④ 展开态宽高按内容列数/行数计算，除非用户手动拉伸过（尺寸落 SharedPreferences）。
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
        private const val KEY_USER_SIZED = "panel_user_sized"
        private const val MIN_W_DP = 210
        private const val MIN_H_DP = 170
        private const val SIDE_W_DP = 132
        private const val SIDE_H_DP = 40
        private const val COL_W_DP = 54
        private const val HEAD_H_DP = 76
        private const val FOOT_H_DP = 40
        private const val ROW_H_DP = 20
        private const val SECTION_H_DP = 20
    }

    val root: View
    val params: WindowManager.LayoutParams

    private val wm = ctx.getSystemService(Context.WINDOW_SERVICE) as? WindowManager
    private val collapsedCard: LinearLayout
    private val expandedCard: LinearLayout
    private val timeTv: TextView
    private val countTv: TextView
    private val headTimeTv: TextView
    private val listBox: LinearLayout
    private val bodyScroll: ScrollView
    private val updateBtn: Button
    private val resizeHandle: TextView

    private var expanded = false
    private var sidebar = false
    private var expandedBeforeSidebar = false
    private var userSized = false
    private var panelW = 0
    private var panelH = 0
    private var normalX = 0
    private var normalY = 0

    private var contentCols = 6
    private var contentRows = 0
    private var contentSections = 0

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
    private var slopPx = 0
    private var swipePx = 0

    init {
        slopPx = dp(SLOP_DP)
        swipePx = dp(SWIPE_DP)
        val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        panelW = prefs.getInt(KEY_W, 0)
        panelH = prefs.getInt(KEY_H, 0)
        userSized = prefs.getBoolean(KEY_USER_SIZED, false) && panelW > 0 && panelH > 0
        if (!userSized) {
            panelW = dp(MIN_W_DP)
            panelH = dp(MIN_H_DP)
        }

        timeTv = TextView(ctx).apply {
            text = "—"
            textSize = 11f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Color.WHITE)
            setSingleLine(true)
            ellipsize = TextUtils.TruncateAt.END
            setPadding(dp(10), dp(6), dp(10), 0)
        }
        countTv = TextView(ctx).apply {
            text = "选股 0 只 · 做T 0 行"
            textSize = 10f
            setTextColor(Color.parseColor("#B2EBF2"))
            setSingleLine(true)
            ellipsize = TextUtils.TruncateAt.END
            setPadding(dp(10), dp(2), dp(10), dp(6))
        }
        collapsedCard = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg(TEAL, "#FFFFFF", 8)
            addView(timeTv)
            addView(countTv)
            setOnClickListener {
                if (sidebar) exitSidebar() else setExpanded(true)
            }
        }

        headTimeTv = TextView(ctx).apply {
            text = "数据生成 —"
            textSize = 10.5f
            setTextColor(Color.parseColor("#B2EBF2"))
            setSingleLine(true)
            ellipsize = TextUtils.TruncateAt.END
            setPadding(dp(8), dp(5), dp(8), 0)
        }
        updateBtn = flatButton("🔄 更新", BLUE).apply { setOnClickListener { onUpdate() } }
        val collapseBtn = flatButton("收起", GRAY).apply { setOnClickListener { setExpanded(false) } }
        val closeBtn = flatButton("✕", GRAY).apply { setOnClickListener { onClose() } }
        val headRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(8), dp(3), dp(8), dp(2))
            addView(TextView(ctx).apply {
                text = "⚠ 选股 / 做T 悬浮提醒"
                textSize = 12f
                setTypeface(typeface, Typeface.BOLD)
                setTextColor(Color.WHITE)
            }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }
        val btnRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(8), dp(2), dp(8), dp(2))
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
            // 表格区点击自己吞掉，避免冒泡到 expandedCard 触发「点一下就收起」
            isClickable = true
            setOnClickListener { }
        }
        resizeHandle = TextView(ctx).apply {
            text = "⇲ 拖动调整大小"
            textSize = 8.5f
            gravity = Gravity.END or Gravity.CENTER_VERTICAL
            setTextColor(Color.parseColor("#90A4AE"))
            setPadding(dp(8), dp(2), dp(10), dp(3))
            setOnTouchListener { _, e -> onResizeTouch(e) }
        }
        expandedCard = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg(DARK, "#FFFFFF", 8)
            addView(headTimeTv)
            addView(headRow)
            addView(btnRow)
            addView(bodyScroll)
            addView(resizeHandle)
            visibility = View.GONE
            // 展开后单击（标题 / 时间行 / 空白区）即可收缩
            setOnClickListener { setExpanded(false) }
        }

        root = OverlayRoot(ctx).apply {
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
        normalX = params.x
        normalY = params.y
        applyBodyHeight()
    }

    /**
     * 触摸统一由 root 拦截：子 View（卡片 / 按钮）会先消费 ACTION_DOWN，
     * 旧版 `setOnTouchListener` 因此收不到 MOVE/UP，收缩态根本拖不动。
     * 表格区以纵向为主的滑动不拦截，保留 ScrollView 滚动；横向快滑一律拦截。
     */
    private inner class OverlayRoot(c: Context) : LinearLayout(c) {
        override fun onInterceptTouchEvent(ev: MotionEvent): Boolean {
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    beginTouch(ev)
                    return false
                }
                MotionEvent.ACTION_MOVE -> {
                    if (resizing) return false
                    val dx = ev.rawX - downRawX
                    val dy = ev.rawY - downRawY
                    if (abs(dx) <= slopPx && abs(dy) <= slopPx) return false
                    val inTable = expanded && !sidebar &&
                        ev.y >= bodyScroll.top && ev.y <= bodyScroll.bottom
                    if (inTable && abs(dy) > abs(dx)) return false
                    return true
                }
            }
            return false
        }

        @SuppressLint("ClickableViewAccessibility")
        override fun onTouchEvent(ev: MotionEvent): Boolean = handleDrag(ev)
    }

    private fun beginTouch(e: MotionEvent) {
        downRawX = e.rawX
        downRawY = e.rawY
        startX = params.x
        startY = params.y
        dragging = false
        swipeArmed = false
    }

    private fun handleDrag(e: MotionEvent): Boolean {
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                beginTouch(e)
                return true
            }
            MotionEvent.ACTION_MOVE -> {
                val dx = e.rawX - downRawX
                val dy = e.rawY - downRawY
                if (!dragging && (abs(dx) > slopPx || abs(dy) > slopPx)) dragging = true
                if (!dragging || resizing) return true
                if (sidebar) {
                    // 侧边栏也能移动：x 拖到另一侧、y 上下拖，松手吸附最近边
                    params.x = (startX + dx.toInt())
                        .coerceIn(0, (screenW() - dp(SIDE_W_DP)).coerceAtLeast(0))
                    params.y = (startY + dy.toInt())
                        .coerceIn(0, (screenH() - dp(SIDE_H_DP)).coerceAtLeast(0))
                } else {
                    if (abs(dx) > swipePx && abs(dx) > abs(dy) * 1.2f) swipeArmed = true
                    params.x = startX + dx.toInt()
                    params.y = startY + dy.toInt()
                }
                sync()
                return true
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (resizing) {
                    dragging = false
                    swipeArmed = false
                    return false
                }
                if (e.actionMasked == MotionEvent.ACTION_UP) {
                    if (swipeArmed && !sidebar) {
                        enterSidebar(e.rawX - downRawX > 0)
                    } else if (sidebar) {
                        params.x = if (params.x + dp(SIDE_W_DP) / 2 > screenW() / 2) {
                            (screenW() - dp(SIDE_W_DP)).coerceAtLeast(0)
                        } else 0
                        sync()
                    }
                }
                val was = dragging || swipeArmed
                dragging = false
                swipeArmed = false
                return was
            }
        }
        return false
    }

    /** 手柄拖拽：改面板宽高（不改位置），松手时落盘并标记「用户手动调整过」。 */
    private fun onResizeTouch(e: MotionEvent): Boolean {
        when (e.action) {
            MotionEvent.ACTION_DOWN -> {
                rsRawX = e.rawX
                rsRawY = e.rawY
                rsStartW = panelW
                rsStartH = panelH
                resizing = true
                userSized = true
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
                    .edit()
                    .putInt(KEY_W, panelW)
                    .putInt(KEY_H, panelH)
                    .putBoolean(KEY_USER_SIZED, true)
                    .apply()
                return true
            }
        }
        return false
    }

    /** 左右快滑 -> 收缩到侧边栏：宽度减小，两行小字，第二行滚动显示。 */
    private fun enterSidebar(toRight: Boolean) {
        normalX = params.x
        normalY = params.y
        expandedBeforeSidebar = expanded
        sidebar = true
        expanded = false
        collapsedCard.visibility = View.VISIBLE
        expandedCard.visibility = View.GONE
        timeTv.setPadding(dp(6), dp(2), dp(6), 0)
        countTv.setPadding(dp(6), dp(1), dp(6), dp(2))
        timeTv.textSize = 9f
        countTv.textSize = 9f
        countTv.ellipsize = TextUtils.TruncateAt.MARQUEE
        countTv.marqueeRepeatLimit = -1
        countTv.isSelected = true
        timeTv.isSelected = true
        params.width = dp(SIDE_W_DP)
        params.height = WindowManager.LayoutParams.WRAP_CONTENT
        params.x = if (toRight) (screenW() - dp(SIDE_W_DP)).coerceAtLeast(0) else 0
        params.y = normalY.coerceIn(0, (screenH() - dp(SIDE_H_DP)).coerceAtLeast(0))
        sync()
    }

    private fun exitSidebar() {
        sidebar = false
        restoreCollapsedStyle()
        params.x = normalX
        params.y = normalY
        setExpanded(expandedBeforeSidebar)
    }

    private fun restoreCollapsedStyle() {
        timeTv.setPadding(dp(10), dp(6), dp(10), 0)
        countTv.setPadding(dp(10), dp(2), dp(10), dp(6))
        timeTv.textSize = 11f
        countTv.textSize = 10f
        countTv.ellipsize = TextUtils.TruncateAt.END
        countTv.isSelected = false
        timeTv.isSelected = false
    }

    private fun setExpanded(expand: Boolean) {
        expanded = expand
        sidebar = false
        collapsedCard.visibility = if (expand) View.GONE else View.VISIBLE
        expandedCard.visibility = if (expand) View.VISIBLE else View.GONE
        restoreCollapsedStyle()
        if (expand) {
            autoSize()
            params.width = panelW
            params.height = panelH
            applyBodyHeight()
        } else {
            // 收缩态宽高按内容自适应，不再固定 240dp 宽卡片
            params.width = WindowManager.LayoutParams.WRAP_CONTENT
            params.height = WindowManager.LayoutParams.WRAP_CONTENT
        }
        sync()
    }

    /** 展开态尺寸 = 列数 × 每列宽 / 行数 × 行高；用户手动拉伸过则完全听用户的。 */
    private fun autoSize() {
        val maxW = (screenW() - dp(16)).coerceAtLeast(dp(MIN_W_DP))
        val maxH = (screenH() - dp(32)).coerceAtLeast(dp(MIN_H_DP))
        val w = (dp(COL_W_DP) * contentCols.coerceAtLeast(2) + dp(12))
            .coerceIn(dp(MIN_W_DP), maxW)
        val h = (dp(HEAD_H_DP) + dp(SECTION_H_DP) * contentSections * 2 +
                dp(ROW_H_DP) * contentRows + dp(FOOT_H_DP))
            .coerceIn(dp(MIN_H_DP), maxH)
        if (!userSized) {
            panelW = w
            panelH = h
        }
    }

    private fun applyBodyHeight() {
        val lp = (bodyScroll.layoutParams as? LinearLayout.LayoutParams
            ?: LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT))
        lp.width = LinearLayout.LayoutParams.MATCH_PARENT
        lp.height = (panelH - dp(HEAD_H_DP) - dp(FOOT_H_DP)).coerceAtLeast(dp(30))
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

    /** 主线程调用。时间 = 数据生成时间，计数 = 真实总行数。 */
    fun render(d: PickAlertStore.Data) {
        val time = d.generatedAt.ifBlank { "—" }
        timeTv.text = time
        countTv.text = "选股 ${d.pickTotal} 只 · 做T ${d.tplanTotal} 行"
        headTimeTv.text = "数据生成 $time" +
            (if (d.sourceLabel.isNotBlank()) " · ${d.sourceLabel}" else "")
        listBox.removeAllViews()
        contentCols = maxOf(d.header.size, d.tplanHeader.size, 6)
        contentSections = 0
        contentRows = 0
        if (d.rows.isEmpty() && d.tplanRows.isEmpty()) {
            listBox.addView(TextView(ctx).apply {
                text = "暂无选股 / 做T 数据 · 点【🔄 更新】获取"
                textSize = 10f
                setTextColor(Color.parseColor("#B0BEC5"))
                setPadding(dp(8), dp(6), dp(8), dp(6))
            })
        }
        if (d.header.isNotEmpty() && d.rows.isNotEmpty()) {
            contentSections++
            sectionTitle("📊 当日选股结果（${d.sourceLabel}）")
            tableRow(d.header, header = true)
            d.rows.forEach { tableRow(it, header = false) }
            contentRows += d.rows.size
        }
        if (d.tplanHeader.isNotEmpty() && d.tplanRows.isNotEmpty()) {
            contentSections++
            sectionTitle("⏱ 持仓做T计划")
            tableRow(d.tplanHeader, header = true)
            d.tplanRows.forEach { tableRow(it, header = false) }
            contentRows += d.tplanRows.size
        }
        listBox.addView(TextView(ctx).apply {
            text = "时间 = 数据生成时间 · 点标题收起 · 拖动可移动 / 快滑贴边"
            textSize = 8.5f
            setTextColor(Color.parseColor("#B0BEC5"))
            setPadding(dp(6), dp(4), dp(6), dp(6))
        })
        if (expanded && !sidebar) {
            autoSize()
            params.width = panelW
            params.height = panelH
            applyBodyHeight()
        }
        sync()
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
