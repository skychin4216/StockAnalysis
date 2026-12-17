package com.chin.stockanalysis.service

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.TextUtils
import android.view.GestureDetector
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.FrameLayout
import com.chin.stockanalysis.ui.MainActivity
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
        private const val KEY_ZOOM = "panel_zoom"
        private const val MIN_W_DP = 210
        private const val MIN_H_DP = 170
        // 缩放后的窗口下限：必须低于 autoSize 下限，否则「-」按钮被 coerceAtLeast 拉回原尺寸
        private const val ZOOM_MIN_W_DP = 120
        private const val ZOOM_MIN_H_DP = 96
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
    private lateinit var bodyScroll: ScrollView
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
    // 2026-11-11 悬浮框实时滚动：展开态内容自动循环滚动，单击暂停/继续
    private var autoScroll = true
    private var userTouching = false   // 2026-12-17：用户正在手动拖内容（暂停自动滚动）
    private val scrollHandler = Handler(Looper.getMainLooper())
    private val scrollRunnable by lazy { object : Runnable {
        override fun run() {
            if (!expanded || sidebar || !autoScroll || userTouching) return
            val sv = bodyScroll
            val max = sv.getChildAt(0)?.height ?: 0
            val bottom = sv.scrollY + sv.height
            when {
                max <= sv.height -> { /* 内容不够长，无需滚动 */ }
                bottom >= max - 2 -> sv.scrollTo(0, 0)
                else -> sv.smoothScrollBy(0, 1)
            }
            scrollHandler.postDelayed(this, 80)
        }
    }
    }

    // 2026-11-11 缩放控件：右上角 -/▢ 常驻；上边缘中点放大 / 下边缘中点缩小
    private var zoom = 1.0f
    private val MIN_ZOOM = 0.6f
    private val MAX_ZOOM = 1.8f
    private lateinit var inner: OverlayRoot
    private lateinit var gdCard: GestureDetector
    private lateinit var gdScroll: GestureDetector
    private var tapDownX = 0f
    private var tapDownY = 0f
    private var tapView: View? = null

    init {
        slopPx = dp(SLOP_DP)
        swipePx = dp(SWIPE_DP)
        val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        panelW = prefs.getInt(KEY_W, 0)
        panelH = prefs.getInt(KEY_H, 0)
        userSized = prefs.getBoolean(KEY_USER_SIZED, false) && panelW > 0 && panelH > 0
        zoom = prefs.getFloat(KEY_ZOOM, 1.0f).coerceIn(MIN_ZOOM, MAX_ZOOM)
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
        }
        // 2026-11-12：单击展开/收起；**双击直接打开 App**（MainActivity 前台）；
        // 卡片上/下边缘中点单击 = 放大/缩小。缩放判定放在 onSingleTapConfirmed 里，
        // 这样双击任意区域（含边缘中点、右上角按钮）都只走 onDoubleTap 打开 App，
        // 不会先缩放两次——满足「所有区域点两次 = 打开 App 不变」。
        gdCard = GestureDetector(ctx, object : GestureDetector.SimpleOnGestureListener() {
            override fun onDown(e: MotionEvent): Boolean = true
            override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
                if (edgeZoom(e)) return true
                if (sidebar) exitSidebar() else setExpanded(!expanded)
                return true
            }
            override fun onDoubleTap(e: MotionEvent): Boolean {
                openApp()
                return true
            }
        })
        gdScroll = GestureDetector(ctx, object : GestureDetector.SimpleOnGestureListener() {
            override fun onDown(e: MotionEvent): Boolean = true
            override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
                if (edgeZoom(e)) return true
                autoScroll = !autoScroll
                if (autoScroll) scrollHandler.post(scrollRunnable)
                return true
            }
            override fun onDoubleTap(e: MotionEvent): Boolean {
                openApp()
                return true
            }
        })
        collapsedCard.setOnTouchListener { v, e -> cardTouch(v, e, gdCard) }

        headTimeTv = TextView(ctx).apply {
            text = "数据生成 —"
            textSize = 10.5f
            setTextColor(Color.parseColor("#B2EBF2"))
            setSingleLine(true)
            ellipsize = TextUtils.TruncateAt.END
            setPadding(dp(8), dp(5), dp(8), 0)
        }
        // 2026-11-12：右上角内嵌 4 图标（更新 / 缩小 / 放大 / 关闭），去掉外部缩放条与内部文字 x 按钮，不溢出。
        updateBtn = iconBtn("↻", BLUE) { onUpdate() }
        val minusIco = iconBtn("－", GRAY) { zoomBy(0.85f) }
        val maxIco = iconBtn("▢", GRAY) { zoomBy(1.15f) }
        val closeIco = iconBtn("✕", GRAY) { onClose() }
        val topBar = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END or Gravity.CENTER_VERTICAL
            setPadding(dp(2), dp(1), dp(2), dp(1))
            addView(updateBtn)
            addView(minusIco)
            addView(maxIco)
            addView(closeIco)
        }
        val titleRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(8), dp(4), dp(4), 0)
            addView(headTimeTv, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(topBar)
        }
        listBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        bodyScroll = ScrollView(ctx).apply {
            isVerticalScrollBarEnabled = true
            addView(listBox, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT))
            // 表格区点击自己吞掉，避免冒泡到 expandedCard 触发「点一下就收起」
            isClickable = true
            // 展开态单击内容区 = 暂停/继续实时滚动；双击 = 打开 App；上/下边缘中点单击 = 缩小/放大
            // 2026-12-17：允许手动上下拖内容 —— 纵向拖动时暂停自动滚动并把事件交回
            // ScrollView（返回 false 让它自己滚），单击/双击仍交 GestureDetector。
            setOnTouchListener { v, e ->
                when (e.actionMasked) {
                    MotionEvent.ACTION_DOWN -> { userTouching = true; scrollHandler.removeCallbacks(scrollRunnable) }
                    MotionEvent.ACTION_MOVE -> {
                        // 纵向位移占优 → 交回 ScrollView 滚动
                        if (bodyScroll.scrollY >= 0 && kotlin.math.abs(e.y - tapDownY) > 4f) {
                            userTouching = false
                            return@setOnTouchListener false
                        }
                    }
                    MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                        userTouching = false
                        if (autoScroll) scrollHandler.postDelayed(scrollRunnable, 1500)
                    }
                }
                cardTouch(v, e, gdScroll)
            }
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
            addView(titleRow)
            addView(bodyScroll)
            addView(resizeHandle)
            visibility = View.GONE
            // 展开后单击（标题 / 时间行 / 空白区）即可收缩；双击 = 打开 App；边缘中点 = 缩放
            setOnTouchListener { v, e -> cardTouch(v, e, gdCard) }
        }

        inner = OverlayRoot(ctx).apply {
            orientation = LinearLayout.VERTICAL
            addView(collapsedCard)
            addView(expandedCard)
        }
        root = FrameLayout(ctx).apply {
            addView(inner, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.TOP or Gravity.START).apply { topMargin = dp(28) })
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
                    applySize()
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
            applySize()
            autoScroll = true
            scrollHandler.post(scrollRunnable)
        } else {
            scrollHandler.removeCallbacks(scrollRunnable)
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
        } else {
            // 已手动调过尺寸：只在内容比当前面板能容纳的更多时才撑开，
            // 避免刷新把手动尺寸弹回 / 内容被裁切（解决「拉伸到一定程度才出现数据」）。
            if (w > panelW) panelW = w
            if (h > panelH) panelH = h
        }
    }

    /** 应用当前 zoom 倍率到面板尺寸（仅展开态；收缩/侧边栏保持 WRAP_CONTENT 不被撑成固定尺寸） */
    private fun applySize() {
        if (sidebar || !expanded) return
        params.width = (panelW * zoom).toInt().coerceAtLeast(dp(ZOOM_MIN_W_DP))
        params.height = (panelH * zoom).toInt().coerceAtLeast(dp(ZOOM_MIN_H_DP))
        applyBodyHeight()
        wm?.updateViewLayout(root, params)
    }

    private fun zoomBy(factor: Float) {
        zoom = (zoom * factor).coerceIn(MIN_ZOOM, MAX_ZOOM)
        runCatching {
            ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putFloat(KEY_ZOOM, zoom).apply()
        }
        applySize()
    }

    /** 上/下边缘中间 40% 宽区域单击 = 放大/缩小；只在 onSingleTapConfirmed 调用，
     *  双击不会走到这里（GestureDetector 已判定双击 → onDoubleTap 打开 App）。 */
    private fun edgeZoom(e: MotionEvent): Boolean {
        val v = tapView ?: return false
        val w = v.width
        val h = v.height
        if (w <= 0 || h <= 0) return false
        if (e.x in w * 0.30f..w * 0.70f) {
            if (e.y <= h * 0.12f) { zoomBy(1.15f); return true }
            if (e.y >= h * 0.88f) { zoomBy(0.85f); return true }
        }
        return false
    }

    /** 卡片触摸：只记录当前 View，单击/双击/边缘缩放全部交给 GestureDetector 判定。 */
    private fun cardTouch(v: View, e: MotionEvent, gd: GestureDetector): Boolean {
        if (e.action == MotionEvent.ACTION_DOWN) {
            tapDownX = e.x
            tapDownY = e.y
            tapView = v
        }
        return gd.onTouchEvent(e)
    }

    private fun applyBodyHeight() {
        val lp = (bodyScroll.layoutParams as? LinearLayout.LayoutParams
            ?: LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT))
        lp.width = LinearLayout.LayoutParams.MATCH_PARENT
        lp.height = ((panelH * zoom).toInt() - dp(HEAD_H_DP) - dp(FOOT_H_DP)).coerceAtLeast(dp(30))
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

    /** 悬浮框内嵌小图标按钮（无文字，仅 glyph），点击直接执行动作，不触发卡片收起/双击开 App。 */
    private fun iconBtn(glyph: String, bg: String, onClick: () -> Unit): Button = Button(ctx).apply {
        text = glyph
        textSize = 12f
        isAllCaps = false
        minHeight = 0
        minimumHeight = 0
        minWidth = 0
        minimumWidth = 0
        setTextColor(Color.WHITE)
        setBackgroundColor(Color.parseColor(bg))
        setPadding(dp(6), dp(1), dp(6), dp(1))
        setOnClickListener { onClick() }
    }

    fun attach() {
        runCatching { wm?.addView(root, params) }
    }

    fun detach() {
        runCatching { wm?.takeIf { root.parent != null }?.removeView(root) }
    }

    fun setUpdating(updating: Boolean) {
        updateBtn.isEnabled = !updating
        updateBtn.alpha = if (updating) 0.5f else 1.0f
        updateBtn.text = if (updating) "⏳" else "↻"
    }

    /** 主线程调用。时间 = 数据生成时间，计数 = 真实总行数。 */
    fun render(d: PickAlertStore.Data, shock: MarketShockStore.Card? = null) {
        val time = d.generatedAt.ifBlank { "—" }
        val shockNote = shock?.let { " · 异动${it.direction}" }.orEmpty()
        timeTv.text = time
        countTv.text = "PC选股 ${d.pickTotal} · APK本机 ${d.apkTotal} · 做T ${d.tplanTotal}行$shockNote"
        // 2026-11-12：按用户要求去掉「· 本机选股」等来源后缀，只留数据生成时间
        headTimeTv.text = shock?.let { "数据生成 $time · 异动 ${it.generatedAt}" } ?: "数据生成 $time"
        // 重渲染前记录滚动位置（展开态自动滚动中），避免 removeAllViews 把内容拉回顶部造成画面抖动
        val savedScrollY = if (expanded) bodyScroll.scrollY else 0
        listBox.removeAllViews()
        contentCols = maxOf(d.header.size, d.tplanHeader.size, 6)
        contentSections = 0
        contentRows = 0
        if (shock != null) {
            contentSections++
            sectionTitle("大盘异动")
            val shockLines = ArrayList<String>()
            shockLines.add(shock.title)
            shockLines.add("数据生成 ${shock.generatedAt}")
            shockLines.addAll(shock.lines)
            shockLines.forEach { shockLine(it) }
            // 异动正文会自动换行，按两行高度预留，避免展开态高度突然塌陷。
            contentRows += shockLines.size * 2
        }
        if (d.rows.isEmpty() && d.tplanRows.isEmpty() && shock == null) {
            listBox.addView(TextView(ctx).apply {
                text = "暂无选股 / 做T 数据 · 点【🔄 更新】获取"
                textSize = 10f
                setTextColor(Color.parseColor("#B0BEC5"))
                setPadding(dp(8), dp(6), dp(8), dp(6))
            })
        }
        if (d.header.isNotEmpty() && d.rows.isNotEmpty()) {
            contentSections++
            sectionTitle("☁ PC 独立计算（主算推送）")
            tableRow(d.header, header = true)
            d.rows.forEach { tableRow(it, header = false) }
            contentRows += d.rows.size
        }
        // PC 与 APK 两段之间分隔（用户 2026-11-12：两段都要、中间分隔、数据要真）
        divider()
        contentSections++
        sectionTitle("📱 APK 本机独立计算（auto_local_*）")
        if (d.apkRows.isNotEmpty()) {
            tableRow(d.apkHeader, header = true)
            d.apkRows.forEach { tableRow(it, header = false) }
            contentRows += d.apkRows.size
        } else {
            listBox.addView(TextView(ctx).apply {
                text = "（本机今日未独立计算，仅消费 PC 推送）"
                textSize = 9.5f
                setTextColor(Color.parseColor("#B0BEC5"))
                setPadding(dp(8), dp(4), dp(8), dp(4))
            })
            contentRows += 1
        }
        if (d.tplanHeader.isNotEmpty() && d.tplanRows.isNotEmpty()) {
            contentSections++
            sectionTitle("⏱ 持仓做T计划")
            tableRow(d.tplanHeader, header = true)
            d.tplanRows.forEach { tableRow(it, header = false) }
            contentRows += d.tplanRows.size
        }
        listBox.addView(TextView(ctx).apply {
            text = "点卡片收起/展开 · 双击打开 App · 拖动移动 / 快滑贴边 · ↻刷新 －缩小 ▢放大 ✕关闭"
            textSize = 8.5f
            setTextColor(Color.parseColor("#B0BEC5"))
            setPadding(dp(6), dp(4), dp(6), dp(6))
        })
        if (expanded && !sidebar) {
            if (!userSized) autoSize()   // 用户已手动调过尺寸则完全听用户的，禁止自动回弹
            applySize()
        } else {
            sync()
        }
        // 重渲染后恢复自动滚动位置（与 autoSize 解耦）：只在展开态、且内容可滚动时还原，
        // 避免每次刷新把下滑的列表猛拉回顶部 → 画面周期性跳动/抖动。
        if (expanded && !sidebar) {
            bodyScroll.post {
                val child = bodyScroll.getChildAt(0)
                val maxY = if (child != null) (child.bottom - bodyScroll.height).coerceAtLeast(0) else 0
                bodyScroll.scrollTo(0, savedScrollY.coerceAtLeast(0).coerceAtMost(maxY))
            }
        }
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

    /** PC 段与 APK 段之间的分隔线（2026-11-12 用户要求两段「中间分隔」）。 */
    private fun divider() {
        listBox.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(1)
            ).apply { setMargins(0, dp(4), 0, dp(4)) }
            setBackgroundColor(Color.parseColor("#37474F"))
        })
    }

    /** 大盘异动正文行：允许换行，不撑高按钮、不加 emoji。 */
    private fun shockLine(text: String) {
        listBox.addView(TextView(ctx).apply {
            this.text = text
            textSize = 9.5f
            setTextColor(Color.parseColor("#ECEFF1"))
            setPadding(dp(6), dp(2), dp(6), dp(1))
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
    /** 双击悬浮框 → 拉起主 App（前台单例）。 */
    private fun openApp() {
        try {
            val i = Intent(ctx, MainActivity::class.java).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            }
            ctx.startActivity(i)
        } catch (_: Exception) {
            Log.w("PickAlertOverlayView", "双击打开 App 失败")
        }
    }

    private fun dp(v: Int): Int = (v * ctx.resources.displayMetrics.density + 0.5f).toInt()
}
