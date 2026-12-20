package com.chin.stockanalysis.strategy.trade.ui

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.TableLayout
import android.widget.TableRow
import android.widget.TextView
import com.chin.stockanalysis.strategy.trade.QuantWorkbenchState

/**
 * ## 工作台统一 UI 构件（公共类 · 2026-09-10 抽取）
 *
 * 背景：短/中/长三周期页（浅色 #F5F6FA，见 QuantFragmentBase）与 ETF 页（深色 #0E1116，
 * 见 EtfDipFragment）此前各写一份「标题行 / 状态条 / 横滑表格 / 按钮行 / 空态提示」，
 * 同一件事两处实现 → 改一边忘一边（如门控横幅、技术表列宽、状态配色）。
 *
 * 本类把这类**区块构造**收敛为一处：三周期与 ETF、以及后续所有新视图（如 ETF 思路实验室）
 * 都从这里取构件，只传 [QuantPalette] 区分深浅色主题，不再各写一套。
 *
 * 分层（不要互相替代）：
 *   - QuantUiKit    = 布局/区块「构造器」（标题、按钮、表格骨架、卡片、空态、折叠区）
 *   - PickTechTable = 11 列「技术假设」行的**内容渲染**（口径统一，见该类注释）
 *   - 各业务 Fragment = 数据 → 调本类构件
 *
 * 用法示例：
 * ```
 * val p = if (isDarkPage) QuantUiKit.DARK else QuantUiKit.LIGHT
 * container.addView(QuantUiKit.titleRow(ctx, p, "📊 当日选股 · 技术假设", "（3 只）"))
 * val t = QuantUiKit.table(ctx, p, cols, widths, container)
 * t.addView(QuantUiKit.row(ctx, p, values, widths, ...))
 * ```
 */

/** 工作台配色：深色（ETF 页）/ 浅色（三周期页）各一套，业务侧只依赖它，不硬编码颜色。 */
class QuantPalette(
    val dark: Boolean,
    val bg: String,
    val card: String,
    val headerBg: String,
    val cellBg: String,
    val title: String,
    val text: String,
    val subText: String,
    val accent: String,
    val up: String,
    val down: String,
    val ok: String,
    val warn: String,
    val bad: String,
    val tip: String
)

object QuantUiKit {

    /**
     * 2026-11-29 用户口径：所有「等级/分档」展示统一为 [分类枚举] + 当前级标红加粗。
     * 单一来源，StockDetailFragment / FactorInsightFragment 等共用（禁止各页手搓）。
     * levels 可传任意等级列表（如 [S,A,B,C] / [强势区,中性区,弱势区]），current 为当前级。
     */
    fun gradeBadge(levels: List<String>, current: String): android.text.SpannableString {
        val parts = levels.map { " $it " }
        val text = "[${parts.joinToString(",")}]"
        val sp = android.text.SpannableString(text)
        var pos = 1
        for (i in levels.indices) {
            val seg = parts[i]
            if (levels[i] == current) {
                sp.setSpan(android.text.style.ForegroundColorSpan(Color.parseColor("#FF5252")),
                    pos, pos + seg.length, android.text.Spannable.SPAN_EXCLUSIVE_EXCLUSIVE)
                sp.setSpan(android.text.style.StyleSpan(Typeface.BOLD),
                    pos, pos + seg.length, android.text.Spannable.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
            pos += seg.length + 1
        }
        return sp
    }

    /**
     * 2026-11-09 用户需求③：下拉刷新推广到所有列表页（雷达/抄底/ETF/高息/因子/指标…）。
     * 把页面滚动容器包进 SwipeRefreshLayout；刷新回调触发后 2.5s 自动收起指示器
     *（各页刷新多为异步重算，统一超时收起比逐页挂完成回调简单可靠）。
     */
    fun swipeWrap(
        ctx: android.content.Context,
        content: android.view.View,
        onRefresh: () -> Unit
    ): androidx.swiperefreshlayout.widget.SwipeRefreshLayout =
        androidx.swiperefreshlayout.widget.SwipeRefreshLayout(ctx).apply {
            layoutParams = android.view.ViewGroup.LayoutParams(
                android.view.ViewGroup.LayoutParams.MATCH_PARENT,
                android.view.ViewGroup.LayoutParams.MATCH_PARENT
            )
            // 2026-12-19 用户口径：雷达/扫描等页「稍微一拉就刷新太烦」，改为**用力下拉**才触发。
            // 默认触发距离约 64dp，这里放大到 190dp（约 3 倍），配合 setSlingshotDistance 让指示器
            // 也要拉到位才显示；切页/轻扫不再误触发重算。所有走 swipeWrap 的页统一生效（单一来源）。
            setDistanceToTriggerSync(dp(ctx, 190))
            setSlingshotDistance(dp(ctx, 210))
            addView(content, android.view.ViewGroup.LayoutParams(
                android.view.ViewGroup.LayoutParams.MATCH_PARENT,
                android.view.ViewGroup.LayoutParams.MATCH_PARENT
            ))
            setOnRefreshListener {
                runCatching { onRefresh() }
                    .onFailure { android.util.Log.w("QuantUiKit", "下拉刷新失败: ${it.message}") }
                postDelayed({ isRefreshing = false }, 2500)
            }
        }

    /**
     * 2026-12-13 用户口径：埋伏类页面统一「先显示上次结果，用户用力下拉才重算」。
     *
     * 各页只需一行：
     *   root = QuantUiKit.attachLazyRefresh(ctx, content, onRefresh = { reload() })
     * 行为：
     *   ① 首次进入**不自动重算**（页面各自先渲染本地缓存/上次结果）；
     *   ② 下拉才算一次刷新，调用 onRefresh，并在结束后收起指示器；
     *   ③ 若页面确实没有缓存（firstRun=true），才自动跑一次。
     */
    fun attachLazyRefresh(
        ctx: android.content.Context,
        content: android.view.View,
        firstRun: Boolean = false,
        onRefresh: () -> Unit
    ): androidx.swiperefreshlayout.widget.SwipeRefreshLayout {
        val sw = swipeWrap(ctx, content) { onRefresh() }
        if (firstRun) {
            sw.post { if (!sw.isRefreshing) { sw.isRefreshing = true; onRefresh() } }
        }
        return sw
    }

    /**
     * 通用「本次进程内只自动跑一次」判据（2026-12-13 用户口径）。
     *
     * 用法：页面里把开屏的自动加载改成
     *   if (QuantUiKit.shouldAutoRefresh("ambush")) refresh()
     * 效果：第一次进入自动跑（或页面本来就没数据）；之后切回来**直接显示上次结果**，
     *       只有用户下拉（attachLazyRefresh 的 onRefresh）才重算。
     */
    private val autoDone = java.util.Collections.synchronizedSet(mutableSetOf<String>())

    /**
     * 2026-12-13 用户口径：**没有数据才自动跑一次**；有上次结果就直接显示，等用户下拉。
     * 返回 true 表示「这次应该自动加载」。
     */
    fun shouldAutoRefresh(key: String, hasData: Boolean): Boolean {
        if (hasData) { autoDone.add(key); return false }
        return autoDone.add(key)
    }

    /** 兼容旧调用（等价于 hasData=false）。 */
    fun shouldAutoRefresh(key: String): Boolean = shouldAutoRefresh(key, false)

    fun resetAutoRefresh(key: String) { autoDone.remove(key) }

    /** 与 attachLazyRefresh 等价的显式停止刷新（长任务结束时调）。 */
    fun stopRefresh(sw: androidx.swiperefreshlayout.widget.SwipeRefreshLayout?) {
        sw?.post { sw.isRefreshing = false }
    }

    /** ETF 页：深色底（#0E1116），红涨绿跌沿用 A 股盘面习惯。 */
    val DARK = QuantPalette(
        dark = true,
        bg = "#0E1116", card = "#141A24", headerBg = "#3B5B92", cellBg = "#171E28",
        title = "#FF8A50", text = "#E0E0E0", subText = "#8A8F98", accent = "#64B5F6",
        up = "#FF8A80", down = "#64B5F6", ok = "#69F0AE", warn = "#FFD54F",
        bad = "#E57373", tip = "#6E7683"
    )

    /** 三周期页：浅色底（#F5F6FA）。 */
    val LIGHT = QuantPalette(
        dark = false,
        bg = "#F5F6FA", card = "#FFFFFF", headerBg = "#3B5B92", cellBg = "#FFFFFF",
        title = "#1A1A2E", text = "#37474F", subText = "#999999", accent = "#1976D2",
        up = "#D32F2F", down = "#1976D2", ok = "#2E7D32", warn = "#EF6C00",
        bad = "#C62828", tip = "#999999"
    )

    fun dp(ctx: Context, v: Int): Int = (v * ctx.resources.displayMetrics.density).toInt()

    fun color(hex: String): Int = try {
        Color.parseColor(hex)
    } catch (_: Exception) {
        Color.BLACK
    }

    // ══════════════════ 基础：卡片 / 分隔线 ══════════════════

    /** 圆角卡片背景（深色页用半透明淡色、浅色页用白底+描边感）。 */
    fun cardBackground(p: QuantPalette, radiusDp: Int = 10, fill: Int? = null): GradientDrawable =
        GradientDrawable().apply {
            setColor(fill ?: color(p.card))
            cornerRadius = radiusDp.toFloat()
        }

    /** 淡色圆角卡片（用于强调块，如策略卡/提示卡）。 */
    fun tintedBackground(colorHex: String, radiusDp: Int = 8): GradientDrawable =
        GradientDrawable().apply {
            setColor(color(colorHex))
            cornerRadius = radiusDp.toFloat()
        }

    fun divider(ctx: Context, p: QuantPalette, topMarginDp: Int = 6): View = View(ctx).apply {
        setBackgroundColor(color(if (p.dark) "#232B36" else "#DDDDDD"))
        layoutParams = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, dp(ctx, 1)
        ).apply { topMargin = dp(ctx, topMarginDp) }
    }

    // ══════════════════ 区块标题行 ══════════════════

    /**
     * 区块标题行：`📊 标题  副标题 ............ 尾部动作`。
     * @param trailing 右侧小动作（如「🔄」清理、「展开」），点击回调可用 [onTrailing]
     */
    fun titleRow(
        ctx: Context,
        p: QuantPalette,
        title: String,
        subtitle: String? = null,
        trailing: String? = null,
        trailingColor: String? = null,
        titleColorHex: String? = null,
        textSize: Float = 13f,
        topPaddingDp: Int = 6,
        onTrailing: (() -> Unit)? = null
    ): LinearLayout {
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(ctx, topPaddingDp), 0, dp(ctx, 2))
        }
        row.addView(TextView(ctx).apply {
            text = title
            this.textSize = textSize
            setTextColor(color(titleColorHex ?: p.title))
            setTypeface(typeface, Typeface.BOLD)
        })
        if (!subtitle.isNullOrBlank()) {
            row.addView(TextView(ctx).apply {
                text = subtitle
                this.textSize = 10f
                setTextColor(color(p.subText))
                setPadding(dp(ctx, 6), 0, 0, 0)
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            })
        } else {
            row.addView(View(ctx), LinearLayout.LayoutParams(0, 1, 1f))
        }
        if (!trailing.isNullOrBlank()) {
            row.addView(TextView(ctx).apply {
                text = trailing
                this.textSize = 12f
                setTextColor(color(trailingColor ?: p.accent))
                setPadding(dp(ctx, 8), 0, dp(ctx, 2), 0)
                if (onTrailing != null) {
                    isClickable = true
                    isFocusable = true
                    setOnClickListener { onTrailing() }
                }
            })
        }
        return row
    }

    // ══════════════════ 文字 / 指标 ══════════════════

    /** 普通说明文字（可等宽，用于日志/JSON 片段）。 */
    fun note(
        ctx: Context,
        p: QuantPalette,
        text: String,
        mono: Boolean = false,
        colorHex: String? = null,
        textSize: Float = 11f,
        topPaddingDp: Int = 2
    ): TextView = TextView(ctx).apply {
        this.text = text
        this.textSize = textSize
        setTextColor(color(colorHex ?: p.subText))
        if (mono) setTypeface(Typeface.MONOSPACE)
        setLineSpacing(2f, 1.0f)
        setPadding(0, dp(ctx, topPaddingDp), 0, dp(ctx, 2))
    }

    /** 键值行：`标签 ............. 值`（值可着色）。 */
    fun kvRow(
        ctx: Context,
        p: QuantPalette,
        label: String,
        value: String,
        valueColor: String? = null,
        labelSize: Float = 11.5f,
        valueSize: Float = 11.5f
    ): LinearLayout = LinearLayout(ctx).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        setPadding(0, dp(ctx, 1), 0, dp(ctx, 1))
        addView(TextView(ctx).apply {
            text = label
            textSize = labelSize
            setTextColor(color(p.subText))
        })
        addView(View(ctx), LinearLayout.LayoutParams(0, 1, 1f))
        addView(TextView(ctx).apply {
            text = value
            textSize = valueSize
            setTextColor(color(valueColor ?: p.text))
            setTypeface(typeface, Typeface.BOLD)
        })
    }

    /** 状态徽标：ok=true 绿 / false 红（深色底用亮色、浅色底用深色，由调色板决定）。 */
    fun chip(ctx: Context, p: QuantPalette, text: String, ok: Boolean): TextView = TextView(ctx).apply {
        this.text = text
        textSize = 10.5f
        setTextColor(color(if (p.dark) { if (ok) p.ok else p.bad } else p.text))
        gravity = Gravity.CENTER
        setPadding(dp(ctx, 8), dp(ctx, 2), dp(ctx, 8), dp(ctx, 2))
        background = if (ok) tintedBackground(if (p.dark) "#1D3A2A" else "#E8F5E9", 6)
        else tintedBackground(if (p.dark) "#3A1D1D" else "#FDECEA", 6)
    }

    // ══════════════════ 按钮 ══════════════════

    /** 小尺寸按钮（ETF 页与三周期按钮行同规格：高 22dp、字号 10、白字彩底）。 */
    fun button(
        ctx: Context,
        text: String,
        colorHex: String,
        weight: Float = 1f,
        textSize: Float = 10f,
        onClick: () -> Unit
    ): Button = Button(ctx).apply {
        this.text = text
        this.textSize = textSize
        setTextColor(Color.WHITE)
        setBackgroundColor(color(colorHex))
        setPadding(dp(ctx, 4), dp(ctx, 1), dp(ctx, 4), dp(ctx, 1))
        setMinWidth(0)
        setMinimumWidth(0)
        layoutParams = LinearLayout.LayoutParams(0, dp(ctx, 22), weight).apply {
            marginEnd = dp(ctx, 1)
        }
        setOnClickListener { onClick() }
    }

    /** 空按钮行容器（业务侧逐个 addView(button(...))）。 */
    fun buttonRow(ctx: Context, p: QuantPalette): LinearLayout = LinearLayout(ctx).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        setBackgroundColor(color(p.bg))
        setPadding(dp(ctx, 4), dp(ctx, 1), dp(ctx, 4), dp(ctx, 1))
    }

    // ══════════════════ 横滑表格 ══════════════════

    /**
     * 建一张「横滑 + 表头」的空表，返回 TableLayout 供追加 [row]。
     * 列宽语义与 ETF 页一致：minimumWidth=dp(width)，内容自适应并支持左右滑动。
     */
    fun table(
        ctx: Context,
        p: QuantPalette,
        cols: List<String>,
        widths: IntArray,
        host: LinearLayout,
        tip: String? = null,
        withHeader: Boolean = true
    ): TableLayout {
        if (!tip.isNullOrBlank()) {
            host.addView(note(ctx, p, tip, textSize = 10.5f, colorHex = p.tip))
        }
        val hsv = HorizontalScrollView(ctx).apply {
            isFillViewport = false
            isHorizontalScrollBarEnabled = true
            setPadding(0, 0, 0, dp(ctx, 8))
        }
        val table = TableLayout(ctx).apply {
            setBackgroundColor(color(p.card))
            setStretchAllColumns(false)
            setPadding(dp(ctx, 1), dp(ctx, 1), dp(ctx, 1), dp(ctx, 1))
        }
        hsv.addView(
            table,
            ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            )
        )
        host.addView(
            hsv,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            )
        )
        if (withHeader) table.addView(headerRow(ctx, p, cols, widths))
        return table
    }

    /** 表头行：深蓝底白字（与推送选股图 / ETF 页一致）。 */
    fun headerRow(
        ctx: Context,
        p: QuantPalette,
        cols: List<String>,
        widths: IntArray
    ): TableRow = TableRow(ctx).apply {
        for ((idx, c) in cols.withIndex()) {
            addView(TextView(ctx).apply {
                text = c
                textSize = 12f
                setTextColor(Color.WHITE)
                setTypeface(typeface, Typeface.BOLD)
                gravity = Gravity.CENTER
                setBackgroundColor(color(p.headerBg))
                setPadding(dp(ctx, 4), dp(ctx, 6), dp(ctx, 4), dp(ctx, 6))
                minimumWidth = dp(ctx, widths.getOrElse(idx) { 60 })
            })
        }
    }

    /**
     * 数据行。
     * @param aligns 每格对齐（Gravity.*），缺省居中；数值列通常 Gravity.END
     * @param colorOf (列下标, 值) -> 颜色 hex，返回 null 用默认正文色
     * @param boldFirst 首列加粗（标的名）
     */
    fun row(
        ctx: Context,
        p: QuantPalette,
        values: List<String>,
        widths: IntArray,
        aligns: IntArray? = null,
        colorOf: ((Int, String) -> Int?)? = null,
        boldFirst: Boolean = true,
        bgHex: String? = null,
        onClick: (() -> Unit)? = null,
        padV: Int = 6,
        gap: Int = 1
    ): TableRow = TableRow(ctx).apply {
        for ((idx, v) in values.withIndex()) {
            val tv = TextView(ctx).apply {
                text = v
                textSize = 11.5f
                gravity = aligns?.getOrNull(idx) ?: Gravity.CENTER
                setTextColor(colorOf?.invoke(idx, v) ?: color(p.text))
                if (idx == 0 && boldFirst) setTypeface(typeface, Typeface.BOLD)
                setBackgroundColor(color(bgHex ?: p.cellBg))
                setPadding(dp(ctx, 4), dp(ctx, padV), dp(ctx, 4), dp(ctx, padV))
                minimumWidth = dp(ctx, widths.getOrElse(idx) { 60 })
            }
            val lp = TableRow.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            )
            if (gap > 0) lp.bottomMargin = dp(ctx, gap)
            addView(tv, lp)
        }
        if (onClick != null) {
            isClickable = true
            setOnClickListener { onClick() }
        }
    }

    /** 表格内空态行（跨列提示）。 */
    fun emptyHint(ctx: Context, p: QuantPalette, text: String): TextView = TextView(ctx).apply {
        this.text = text
        textSize = 12f
        setTextColor(color(p.subText))
        setPadding(dp(ctx, 8), dp(ctx, 6), dp(ctx, 8), dp(ctx, 6))
    }

    // ══════════════════ 折叠区块 ══════════════════

    /**
     * 可折叠区块：点标题行展开/收起。
     * ```
     * val c = QuantUiKit.collapsible(ctx, p, "⚙️ 拟合（网格搜索）", expanded = false)
     * host.addView(c.view)
     * c.body.addView(...)
     * ```
     */
    class Collapsible(val view: LinearLayout, val body: LinearLayout, val titleView: TextView) {
        var expanded = false
            private set

        fun toggle() = setExpanded(!expanded)

        fun setExpanded(e: Boolean) {
            expanded = e
            body.visibility = if (e) View.VISIBLE else View.GONE
            titleView.text = titleView.text.toString().let { t ->
                val core = t.removePrefix("▾ ").removePrefix("▸ ")
                if (e) "▾ $core" else "▸ $core"
            }
        }
    }

    fun collapsible(
        ctx: Context,
        p: QuantPalette,
        title: String,
        expanded: Boolean = false,
        onToggle: ((Boolean) -> Unit)? = null
    ): Collapsible {
        val header = titleRow(ctx, p, title, textSize = 12f, topPaddingDp = 8)
        val body = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 2), 0, dp(ctx, 2), dp(ctx, 4))
            visibility = View.GONE
        }
        val holder = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            addView(header)
            addView(body)
        }
        val titleView = header.getChildAt(0) as TextView
        val c = Collapsible(holder, body, titleView)
        header.isClickable = true
        header.isFocusable = true
        header.setOnClickListener {
            c.toggle()
            onToggle?.invoke(c.expanded)
        }
        c.setExpanded(expanded)
        return c
    }

    // ══════════════════ 行1 公共控制条 ══════════════════

    /** [topBar] 的返回值：业务侧改日期用 [dateView]。 */
    class TopBar(
        val root: LinearLayout,
        val mainSwitch: android.widget.Switch,
        val dateView: TextView,
        val refreshBtn: TextView
    )

    /**
     * 行1 公共控制条：**仅主板 | 日期 | spacer | 刷新**（2026-11-04 抽出，五页统一）。
     *
     * ⚠ 调用方请**显式**给高度：`host.addView(tb.root, LinearLayout.LayoutParams(MATCH, WRAP))`。
     * 实测直接 `addView(tb.root)` 复用它自带 lp 时，在 ScrollView(fillViewport) 里会被量成整页高，
     * 把后面的 tab 行/内容区挤成 0 高（2026-11-05 实测 h=1599px）。
     */
    fun topBar(
        ctx: Context,
        dateText: String = java.time.LocalDate.now().toString(),
        onlyMain: Boolean = true,
        labelColor: String = "#90A4AE",
        onOnlyMain: (Boolean) -> Unit = {},
        onRefresh: () -> Unit = {}
    ): TopBar {
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(ctx, 6))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            )
        }
        val sw = android.widget.Switch(ctx).apply {
            text = "仅主板"; textSize = 11f
            setTextColor(color(labelColor))
        }
        QuantWorkbenchState.bindMainBoardSwitch(sw) { c -> onOnlyMain(c) }
        val dateTv = TextView(ctx).apply {
            text = dateText; textSize = 11f; setTextColor(color(labelColor))
            setPadding(dp(ctx, 8), 0, 0, 0)
        }
        val refresh = TextView(ctx).apply {
            text = "刷新"; textSize = 13f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(dp(ctx, 14), dp(ctx, 3), dp(ctx, 14), dp(ctx, 3)); isClickable = true
            background = GradientDrawable().apply {
                setColor(color("#1565C0")); cornerRadius = dp(ctx, 8).toFloat()
            }
            setOnClickListener { onRefresh() }
        }
        row.addView(sw)
        row.addView(dateTv)
        row.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        })
        row.addView(refresh)
        return TopBar(row, sw, dateTv, refresh)
    }

    // ══════════════════ 雷达各子页统一控制条（2026-11-08 用户定稿） ══════════════════

    /**
     * 雷达（雷达top10 / 抄底 / ETF / 高息 / 因子 / 指标）共用控制条。**禁止各页手写**。
     *
     * ```
     * ┌───────────────────────────────────────────────────────┐
     * │ 持仓成分  仅主板 ●   pos120 ●   🔍   埋伏      [刷新]  │  行1（32dp）
     * ├───────────────────────────────────────────────────────┤
     * │ 精选   分红操作                     ← 仅高息传 actions │  行2（26dp，可选）
     * ├───────────────────────────────────────────────────────┤
     * │ [ 代码/名称/拼音 · 模糊搜索 ]                          │  搜索条（默认隐藏）
     * └───────────────────────────────────────────────────────┘
     * ```
     *
     * · 时间/日期**不显示**（2026-11-08 用户口径：删掉，第一行不放日期以免挤动其它控件）
     * · `pos120` 开关：开 = 只保留 pos120 < 0.5 的票（剔高位），关 = 不过滤
     * · `持仓成分 / 埋伏` 是一组互斥 tab（一左一右）
     */
    class RadarBar(
        val root: LinearLayout,
        val holdTab: TextView,
        val ambushTab: TextView,
        val mainSwitch: TextView,
        val pos120Pill: TextView,
        val searchPill: TextView,
        val actionRow: LinearLayout,
        val actionViews: List<TextView>,
        val searchBar: LinearLayout,
        val searchEdit: android.widget.EditText
    ) {
        /** 2026-12-19：「埋伏」当前是否高亮，供按钮二段点击（取消）判据。 */
        var ambushSelected: Boolean = false
            internal set

        /** 高亮「持仓成分」(true) 或「埋伏」(false)。同步维护 ambushSelected。 */
        fun setSelected(hold: Boolean) {
            ambushSelected = !hold
            paintSeg(holdTab, hold)
            paintSeg(ambushTab, !hold)
        }

        /** 两个 tab 都不亮（第二行「精选」这类第三态被选中时用）。 */
        fun setNone() {
            ambushSelected = false
            paintSeg(holdTab, false)
            paintSeg(ambushTab, false)
        }

        /**
         * 高亮第二行第 index 个动作（-1 = 都不亮）。
         * 2026-11-08：动作按钮点击**不再由本类自动点亮**，改由页面在业务回调里决定
         * （高息页「精选」是第三态要亮，「分红操作」只是弹窗不该亮）。
         */
        fun setActionSelected(index: Int) {
            actionViews.forEachIndexed { i, tv -> paintSeg(tv, i == index) }
        }

        /** 清空搜索框文本（不触发文字变化回调，避免与页面 filterQuery 互相写回）。 */
        fun clearSearch() {
            searchEdit.setText("")
        }
    }

    private fun paintSeg(tv: TextView, on: Boolean) {
        val ctx = tv.context
        tv.setTextColor(if (on) Color.WHITE else color("#90A4AE"))
        tv.background = GradientDrawable().apply {
            setColor(color(if (on) "#6A1B9A" else "#37474F"))
            cornerRadius = dp(ctx, 15).toFloat()   // 2026-11-26：与 pillToggle 30dp高统一圆角
        }
    }

    private fun segBtn(ctx: Context, label: String, onClick: () -> Unit): TextView =
        TextView(ctx).apply {
            text = label
            textSize = 12f
            gravity = Gravity.CENTER_VERTICAL   // 2026-11-26：文字垂直居中，不再偏上
            setPadding(dp(ctx, 10), 0, dp(ctx, 10), 0)
            isClickable = true
            // 2026-11-26：与 pillToggle 同高 30dp，四个控件视觉统一
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(ctx, 30)
            ).apply { leftMargin = dp(ctx, 4) }
            setOnClickListener { onClick() }
        }

    fun radarBar(
        ctx: Context,
        onlyMain: Boolean,
        onOnlyMain: (Boolean) -> Unit,
        holdSelected: Boolean,
        onHold: () -> Unit,
        onAmbush: () -> Unit,
        /** 2026-12-19：「埋伏」已高亮时再点一次 → 取消（回到全部/无过滤）。不传则退化为重复 onAmbush。 */
        onAmbushCancel: (() -> Unit)? = null,
        onSearchText: (String) -> Unit,
        /** 回车/搜索键单独回调（ETF 页要「跳聊天问 AI」）；不传则与 [onSearchText] 同。 */
        onSubmitText: ((String) -> Unit)? = null,
        searchHint: String = "代码/名称/拼音 · 模糊搜索",
        labelHold: String = "持仓成分",
        labelAmbush: String = "埋伏",
        actions: List<Pair<String, () -> Unit>> = emptyList(),
        actionSelected: Int = -1,
        onPos120: (Boolean) -> Unit = {}
    ): RadarBar {
        // 2026-11-12：板块索引在公共控制条里统一加载一次（六个雷达子页共用），
        // 之后 StockSearch 才能按「消费 / 光通信」等板块名搜出成分股。
        com.chin.stockanalysis.util.BoardIndex.ensure(ctx.applicationContext)
        val root = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }

        // ── 行1：持仓成分 · 仅主板 · pos120 · 🔍 · 埋伏 · …… · 刷新 ──
        val row1 = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, 0)
        }
        var self: RadarBar? = null
        val holdTab = segBtn(ctx, labelHold) { self?.setSelected(true); onHold() }
        val ambushTab = segBtn(ctx, labelAmbush) {
            // 2026-12-19：埋伏已高亮时再点 → 若有 onAmbushCancel 则取消（二段 toggle）。
            // 未提供 cancel 的页维持旧行为（重复选中），避免 tab 取消高亮但页面模式没变。
            if (onAmbushCancel != null && self?.ambushSelected == true) {
                self?.setNone()
                onAmbushCancel.invoke()
            } else {
                self?.setSelected(false)
                onAmbush()
            }
        }
        // 2026-11-08 用户口径：「仅主板」不再是 Switch 图标，改成与 pos120 同款胶囊开关，
        // 显示「仅主板 开」/「仅主板 关」，点一次翻转；字段名保留 mainSwitch（各页只用它的显隐）。
        // 2026-11-12 用户口径：「仅主板 开/关」这一颗开关要作用到所有「仅主板」的地方。
        // 状态源 = QuantWorkbenchState.mainBoardOnly（全局单例）；任一页切换会广播，
        // 这里用 WeakReference + detach 注销把本胶囊也同步重绘，避免多页状态走形。
        val sw = pillToggle(ctx, "仅主板", QuantWorkbenchState.mainBoardOnly, "#E0E0E0", "clear") { on ->
            QuantWorkbenchState.mainBoardOnly = on
            onOnlyMain(on)
        }
        val swRef = java.lang.ref.WeakReference(sw)
        val unregPill = QuantWorkbenchState.observeMainBoard { on ->
            swRef.get()?.let { paintPill(it, on, "仅主板", "#E0E0E0", "clear") }
        }
        sw.addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(v: View) {}
            override fun onViewDetachedFromWindow(v: View) { unregPill() }
        })
        val posOn = com.chin.stockanalysis.strategy.gate.BoardPosGate.on(ctx)
        val posPill = pillToggle(ctx, "pos120", posOn, "#E0E0E0", "clear") { on ->
            com.chin.stockanalysis.strategy.gate.BoardPosGate.setOn(ctx, on)
            onPos120(on)
        }
        val searchPill = TextView(ctx).apply {
            text = "🔍"; textSize = 12f; gravity = Gravity.CENTER
            setPadding(dp(ctx, 10), dp(ctx, 5), dp(ctx, 10), dp(ctx, 5))
            isClickable = true
            setTextColor(Color.WHITE)
            background = GradientDrawable().apply {
                setColor(color("#37474F")); cornerRadius = dp(ctx, 14).toFloat()
            }
        }
        // 2026-11-24 用户纠正：埋伏 tab 必须与下方「👀观察中」文字左边缘对齐。
        // 观察区左边缘 = box padding 8dp + 标题 padding 4dp = 12dp（ResonanceAmbushKit.buildPanel）。
        row1.addView(ambushTab, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = dp(ctx, 5) })
        row1.addView(holdTab, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = dp(ctx, 6) })
        row1.addView(sw, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = dp(ctx, 6) })
        row1.addView(posPill, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = dp(ctx, 6) })
        // ⚠ 弹簧占位必须给**固定高度**（2026-11-14 实测）：父容器高度已确定时（如 Fragment root
        // 是 MATCH_PARENT），LinearLayout 传给子项的是 AT_MOST(父高)，而 View.onMeasure →
        // getDefaultSize() 对 AT_MOST 直接返回 specSize → 弹簧被量成整整一屏（实测 1737px），
        // 整行被拉满，控制条跑到屏幕中间、下面内容全被挤出。雷达页没暴露是因为父容器是
        // ScrollView 里的 WRAP_CONTENT（传 AT_MOST 的是小值）。
        row1.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(0, dp(ctx, 1), 1f)
        })
        row1.addView(searchPill, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = dp(ctx, 6) })
        root.addView(row1, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))

        // ── 行2（可选 actions，仅高息：精选 / 分红操作）──
        val actionRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(ctx, 4), 0, 0)
        }
        val actionViews = actions.mapIndexed { i, (label, cb) ->
            segBtn(ctx, label) { cb() }.also {
                actionRow.addView(it)
                it.layoutParams = (it.layoutParams as LinearLayout.LayoutParams).apply {
                    leftMargin = if (i == 0) 0 else dp(ctx, 4)
                }
            }
        }
        if (actionViews.isNotEmpty()) root.addView(actionRow)

        // ── 搜索条（默认隐藏，点 🔍 展开）──
        val et = searchEditText(ctx, searchHint)
        // 2026-11-12：命中板块提示行 —— 公共 UI 单一来源，六个雷达子页输入「消费」/
        // 「光通信」都会看到「板块：消费电子(10) · …」，而不是「无结果」。
        val sectorHintTv = TextView(ctx).apply {
            textSize = 11f
            setTextColor(color("#FFB74D"))
            setPadding(dp(ctx, 2), dp(ctx, 2), dp(ctx, 2), dp(ctx, 2))
            visibility = View.GONE
        }
        fun showSectorHint(q: String) {
            val h = com.chin.stockanalysis.util.StockSearch.sectorHint(q)
            sectorHintTv.text = h
            sectorHintTv.visibility = if (h.isBlank()) View.GONE else View.VISIBLE
        }
        val bar = wrapSearchBar(
            ctx, et,
            onSubmit = {
                val t = et.text.toString()
                showSectorHint(t)
                if (onSubmitText != null) onSubmitText.invoke(t) else onSearchText(t)
            },
            onTextChanged = { q -> showSectorHint(q); onSearchText(q) }
        )
        bar.visibility = View.GONE
        root.addView(bar)
        root.addView(sectorHintTv)
        searchPill.setOnClickListener {
            val show = bar.visibility != View.VISIBLE
            bar.visibility = if (show) View.VISIBLE else View.GONE
            if (show) et.requestFocus() else {
                et.setText(""); showSectorHint(""); onSearchText("")
            }
        }

        val rb = RadarBar(root, holdTab, ambushTab, sw, posPill, searchPill, actionRow, actionViews, bar, et)
        self = rb
        rb.setSelected(holdSelected)
        return rb
    }

    // ══════════════════ 胶囊开关（2026-11-08） ══════════════════

    /**
     * 通用**胶囊开关**（不是 Switch）—— 与 tab 胶囊同一套配色：
     * 选中 `#1565C0` / 未选 `#37474F`，字永远白，圆角 14dp，点击即切换。
     *
     * 用户 2026-11-08 口径：控制条上新增的开关（如「板块位置」）一律用胶囊，
     * 尺寸只包住文字（横向 padding 10dp、纵向 6dp），不要用 Switch 撑高一行。
     * 2026-11-08 二次（用户报「备选池 板块位置 关的时候是黑色的」）：[offBg] 传
     * `"clear"`/`"transparent"` 时，关闭态改为**透明 + 1dp 淡边框**（浅色页面上不再是一块黑）。
     */
    fun pillToggle(
        ctx: Context,
        text: String,
        on: Boolean,
        labelColor: String = "#E0E0E0",
        offBg: String = "#37474F",
        onChange: (Boolean) -> Unit
    ): TextView {
        val tv = TextView(ctx).apply {
            this.text = if (on) "$text 开" else "$text 关"
            textSize = 12f
            gravity = Gravity.CENTER_VERTICAL   // 2026-11-26：文字垂直居中
            setPadding(dp(ctx, 10), 0, dp(ctx, 10), 0)
            isClickable = true
            setTextColor(if (on) Color.WHITE else color(labelColor))
            background = pillBg(ctx, on, offBg)
            tag = on
            // 2026-11-26：与 segBtn 同高 30dp，埋伏/持仓成分/仅主板/pos120 四控件对齐
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(ctx, 30)
            ).apply { leftMargin = dp(ctx, 8) }
        }
        tv.setOnClickListener {
            val now = !(tv.tag as? Boolean ?: false)
            tv.tag = now
            paintPill(tv, now, text, labelColor, offBg)
            onChange(now)
        }
        return tv
    }

    /** 胶囊底：开=实心 `#1565C0`；关= [offBg]（`clear`/`transparent` → 透明 + 1dp 淡边框）。 */
    private fun pillBg(ctx: Context, on: Boolean, offBg: String): GradientDrawable =
        GradientDrawable().apply {
            cornerRadius = dp(ctx, 14).toFloat()
            when {
                on -> setColor(color("#1565C0"))
                offBg.equals("clear", true) || offBg.equals("transparent", true) -> {
                    setColor(Color.TRANSPARENT)
                    setStroke(dp(ctx, 1), color("#90A4AE"))
                }
                else -> setColor(color(offBg))
            }
        }

    /** 重绘胶囊开关（外部改了状态时用，例如从设置页改过偏好）。 */
    fun paintPill(
        tv: TextView,
        on: Boolean,
        text: String,
        labelColor: String = "#E0E0E0",
        offBg: String = "#37474F"
    ) {
        val ctx = tv.context
        tv.text = if (on) "$text 开" else "$text 关"
        tv.setTextColor(if (on) Color.WHITE else color(labelColor))
        tv.background = pillBg(ctx, on, offBg)
        tv.tag = on
    }

    // ══════════════════ 子页三行控制条（2026-11-08 用户口径） ══════════════════

    /**
     * [controlBar] 返回值 —— 与 ETF 页第一行完全同款的三行：
     *   行1 仅主板 | 日期 | spacer | 刷新
     *   行2 tab1 | tab2 | … | spacer | 🔍搜索
     *   行3 搜索行（默认 GONE）：`输入股票代码/名称` + 输入框 + 🔍
     */
    class ControlBar(
        val row1: LinearLayout,
        val row2: LinearLayout,
        val searchBar: LinearLayout,
        val mainSwitch: android.widget.Switch,
        val dateView: TextView,
        val tabViews: List<TextView>,
        val searchEt: android.widget.EditText,
        /** 2026-11-08：「🧭板块位置」胶囊（调用方未要求时为 null）。 */
        val boardPosView: TextView? = null
    ) {
        /** tab 高亮（ETF 胶囊口径：选中 #1565C0 / 未选 #37474F，字永远白）。 */
        fun selectTab(index: Int) {
            tabViews.forEachIndexed { i, tv ->
                tv.setTextColor(Color.WHITE)
                tv.background = GradientDrawable().apply {
                    setColor(color(if (i == index) "#1565C0" else "#37474F"))
                    cornerRadius = dp(tv.context, 14).toFloat()
                }
            }
        }

        fun toggleSearch() {
            searchBar.visibility =
                if (searchBar.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        }

        fun hideSearch() { searchBar.visibility = View.GONE }

        /** 把行2末尾的「🔍搜索」按钮绑到 [toggleSearch]（builder 内部已自动调用）。 */
        fun wireSearch() {
            val btn = if (row2.childCount > 0) row2.getChildAt(row2.childCount - 1) else null
            (btn as? TextView)?.setOnClickListener { toggleSearch() }
        }
    }

    /**
     * 子页公共三行控制条（2026-11-08 用户需求：雷达 TOP10 要与 ETF 页第一行一致）。
     *
     * ⚠ 只返回**三个独立的行**，调用方逐个 `addView(row)`，**不要**把某行的 root 直接塞进
     *   `ScrollView(isFillViewport=true)`（会被量成整页高，把 tab 行/表格挤成 0 高，
     *   参见 apk-ui-style §7.2）。本函数内部已给每行显式 `MATCH_PARENT × WRAP_CONTENT`。
     *
     * 深色底专项：`Switch` 的文字在 DayNight 主题下默认是深色，黑底上完全看不见
     * （用户 2026-11-08 报「仅主板这几个字看不到」）→ 这里显式给 [labelColor]，
     * 深色页传默认 `#E0E0E0`，浅色页传 `#37474F`。
     */
    fun controlBar(
        ctx: Context,
        tabs: List<String>,
        dateText: String = "—",
        onlyMain: Boolean = false,
        labelColor: String = "#E0E0E0",
        onOnlyMain: (Boolean) -> Unit = {},
        onRefresh: () -> Unit = {},
        onTab: (Int) -> Unit = {},
        onSubmit: (String) -> Unit = {},
        onTextChanged: ((String) -> Unit)? = null,
        searchHint: String = "代码/名称 · 输入即筛选",
        // 2026-11-08：行1 加「板块位置」胶囊。传 onBoardPos 才会出现（默认不出现=零影响）。
        boardPosOn: Boolean = false,
        boardPosText: String = "板块位置",
        boardPosOffBg: String = "#37474F",
        onBoardPos: ((Boolean) -> Unit)? = null
    ): ControlBar {
        // ── 行1：仅主板 | 日期 | spacer | 刷新 ──
        val row1 = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(ctx, 6))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            )
        }
        val sw = android.widget.Switch(ctx).apply {
            text = "仅主板"; textSize = 11f
            setTextColor(color(labelColor))
        }
        QuantWorkbenchState.bindMainBoardSwitch(sw) { c -> onOnlyMain(c) }
        val dateTv = TextView(ctx).apply {
            text = dateText; textSize = 11f; setTextColor(color(labelColor))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { leftMargin = dp(ctx, 8) }
        }
        row1.addView(sw)
        row1.addView(dateTv)
        // 2026-11-08：板块位置 胶囊（只在调用方要的时候出现）
        val pill = if (onBoardPos != null) {
            pillToggle(ctx, boardPosText, boardPosOn, labelColor, boardPosOffBg) { on ->
                onBoardPos.invoke(on)
            }.also { row1.addView(it) }
        } else null
        // ⚠ 同 radarBar：弹簧必须是固定高度，WRAP_CONTENT 在高度已确定的父容器里会被
        // getDefaultSize() 量成父高，把整行拉满（2026-11-14）
        row1.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(0, dp(ctx, 1), 1f)
        })
        row1.addView(TextView(ctx).apply {
            text = "刷新"; textSize = 13f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(dp(ctx, 14), dp(ctx, 3), dp(ctx, 14), dp(ctx, 3)); isClickable = true
            background = GradientDrawable().apply {
                setColor(color("#1565C0")); cornerRadius = dp(ctx, 8).toFloat()
            }
            setOnClickListener { onRefresh() }
        })

        // ── 行2：tab… | spacer | 🔍搜索 ──
        val row2 = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(ctx, 6))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            )
        }
        val tvs = tabs.mapIndexed { i, label ->
            TextView(ctx).apply {
                text = label; textSize = 12f; gravity = Gravity.CENTER
                setPadding(dp(ctx, 10), dp(ctx, 6), dp(ctx, 10), dp(ctx, 6))
                isClickable = true
                setTextColor(Color.WHITE)
                background = GradientDrawable().apply {
                    setColor(color("#37474F")); cornerRadius = dp(ctx, 14).toFloat()
                }
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
                ).apply { if (i > 0) leftMargin = dp(ctx, 6) }
                setOnClickListener { onTab(i) }
            }
        }
        tvs.forEach { row2.addView(it) }
        row2.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        })
        row2.addView(TextView(ctx).apply {
            text = "🔍搜索"; textSize = 12f; gravity = Gravity.CENTER
            setPadding(dp(ctx, 10), dp(ctx, 6), dp(ctx, 10), dp(ctx, 6)); setTextColor(Color.WHITE)
            background = GradientDrawable().apply {
                setColor(color("#37474F")); cornerRadius = dp(ctx, 14).toFloat()
            }
            isClickable = true
        })

        // ── 行3：搜索行（默认 GONE）──
        val et = searchEditText(ctx, searchHint)
        val bar = wrapSearchBar(ctx, et, onSubmit, onTextChanged)

        val cb = ControlBar(row1, row2, bar, sw, dateTv, tvs, et, pill)
        cb.wireSearch()
        return cb
    }

    /**
     * 雷达子页**统一搜索输入框**（2026-11-06）。
     *
     * ⚠ 程序化 `new EditText(ctx)` 在 DayNight 主题下会继承系统默认前景色，
     *   深色页（#0E1116）上就是「黑底黑字看不清」——因子页曾因此完全不可读。
     *   所有子页一律走这里：显式深底 + 浅字 + 可见 hint，不再各写一套颜色。
     */
    fun searchEditText(
        ctx: Context, hintText: String, textSizeSp: Float = 12f
    ): android.widget.EditText = android.widget.EditText(ctx).apply {
        hint = hintText
        textSize = textSizeSp
        setTextColor(color("#E0E0E0"))
        setHintTextColor(color("#78909C"))
        setBackgroundColor(color("#1B2430"))
        setPadding(dp(ctx, 10), dp(ctx, 6), dp(ctx, 10), dp(ctx, 6))
        setSingleLine(true)
    }

    /**
     * 统一搜索行（2026-11-07 抽出，抄底/高息/因子/指标 全部复用，与 ETF 页逐字一致）：
     * `输入股票代码/名称` 标签 + 输入框 + 🔍 按钮，默认隐藏（GONE），由业务侧 [toggleSearch] 切换可见。
     *
     * 各页把已有的 [et] 传进来（复用本页已有 EditText 引用，不再各 new 一个），再传：
     *  - [onSubmit]      ：点 🔍 或键盘「搜索」键时回调（参数为当前输入文本）
     *  - [onTextChanged] ：输入实时回调（用于边输入边过滤；不需要传 null）
     *
     * 视觉与 [EtfHoldingsFragment] 完全一致，杜绝「每页各写一套搜索框」再次走形。
     */
    fun wrapSearchBar(
        ctx: Context,
        et: android.widget.EditText,
        onSubmit: (String) -> Unit,
        onTextChanged: ((String) -> Unit)? = null
    ): LinearLayout {
        val bar = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            setPadding(0, 0, 0, dp(ctx, 6))
        }
        bar.addView(TextView(ctx).apply {
            text = "输入股票代码/名称"
            textSize = 11f
            setTextColor(color("#90A4AE"))
        })
        et.imeOptions = android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH
        et.layoutParams = LinearLayout.LayoutParams(
            0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f
        ).apply { leftMargin = dp(ctx, 6) }
        et.setOnEditorActionListener { _, actionId, _ ->
            if (actionId == android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH ||
                actionId == android.view.inputmethod.EditorInfo.IME_ACTION_DONE
            ) {
                onSubmit(et.text.toString().trim()); true
            } else false
        }
        if (onTextChanged != null) {
            et.addTextChangedListener(object : android.text.TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
                override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
                override fun afterTextChanged(s: android.text.Editable?) {
                    onTextChanged.invoke(s?.toString()?.trim() ?: "")
                }
            })
        }
        bar.addView(et)
        bar.addView(TextView(ctx).apply {
            text = "🔍"; textSize = 14f; gravity = Gravity.CENTER; setTextColor(Color.WHITE)
            setPadding(dp(ctx, 12), dp(ctx, 6), dp(ctx, 12), dp(ctx, 6))
            setBackgroundColor(color("#1565C0"))
            isClickable = true
            setOnClickListener { onSubmit(et.text.toString().trim()) }
        })
        return bar
    }
}
