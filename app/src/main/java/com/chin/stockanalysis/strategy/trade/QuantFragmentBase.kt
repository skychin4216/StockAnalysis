package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.util.Log
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.FrameLayout
import android.widget.PopupMenu
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.DataExportImport
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.data.StockDataSourceFactory
import com.chin.stockanalysis.config.DataModes
import com.chin.stockanalysis.strategy.HoldingPeriod
import com.chin.stockanalysis.strategy.Strategy
import com.chin.stockanalysis.strategy.StrategyEngine
import com.chin.stockanalysis.strategy.topology.core.StockFlowRecord
import com.chin.stockanalysis.strategy.topology.core.orderTypePeriod
import com.chin.stockanalysis.strategy.topology.ui.PipelineFlowChart
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import android.text.TextUtils
import com.chin.stockanalysis.ui.TradingDayPickerView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit

/**
 * ## 量化交易 Fragment 基类
 *
 * 为中线量化（MidTermQuant）和短线量化（ShortTermQuant）提供共用功能：
 * - 统一按钮行：建仓 → 持仓 → 回溯 → 拟合 → 卖出 → 数据
 * - 卖出评估与执行（使用 AutoSellEngine）
 * - 数据管理与清除
 * - 持仓刷新与显示
 */
abstract class QuantFragmentBase : Fragment() {

    // ═══════════════════════════════════════════════════
    // 子类可覆写的配置
    // ═══════════════════════════════════════════════════

    /** 是否显示多日价格列（子类可覆写） */
    protected open val showMultiDayPrices: Boolean = true

    /** 持仓标题前缀（如 "短线量化" / "中线量化"） */
    protected open val positionTitlePrefix: String = ""

    /** 2026-11-27 用户口径：选股页的「量化持仓」改叫「量化入选」；
     *  只有「工作台 → 持仓」页保留「持仓」二字。内部 sectionTitle 逻辑不变，仅显示层替换。 */
    private fun displaySection(s: String): String = if (s == "持仓") "入选" else s

    // ═══════════════════════════════════════════════════
    // UI 组件
    // ═══════════════════════════════════════════════════

    /** 根布局 */
    protected lateinit var rootLayout: LinearLayout

    /** 状态文字 */
    protected lateinit var statusTv: TextView

    /** 滚动执行日志视图（四周期 UI 实时展示 pipeline 执行步骤，含公共 pipeline） */
    protected lateinit var pipelineLogView: TextView

    /**
     * 执行日志缓冲上限（条）。
     * 2026-09-13：300 → 1000。节点输入/输出股票改为“完整列出、每 8 只换行”后，
     * 单个节点就可能占几十行，300 条会把早先的阶段标题/节点行挤掉，故放大缓冲。
     */
    private val LOG_BUFFER_MAX = 1000

    /** 执行日志缓冲（最多保留 [LOG_BUFFER_MAX] 条） */
    private val logBuffer = ArrayDeque<String>()

    // ── 可折叠执行日志面板（进度条 + 状态文字 + 日志合并，可收起/展开） ──
    protected lateinit var execLogPanel: LinearLayout
    protected lateinit var execLogHeader: LinearLayout
    protected lateinit var execLogToggle: TextView
    protected lateinit var execLogContent: LinearLayout
    protected var logExpanded: Boolean = false

    /** 阶段标题序号（公共研判→公共选股→周期专属 递增） */
    private var stageCounter = 0
    private var lastPipelineName = ""
    /** 节点日志在缓冲中的索引（key = pipelineName::nodeName，onNodeDone 时原位替换；多 Map 避免并行节点交错覆盖） */
    private val nodeLogIndexes = mutableMapOf<String, Int>()

    // ── 一键建仓并行模式：由工作台设置、onBuildClick 读取的待用参数（均在主线程读写） ──
    @Volatile protected var pendingSeedStageOutputs: Map<String, Any?> = emptyMap()
    @Volatile protected var pendingUseCaseId: String? = null
    @Volatile protected var pendingParallelMode: Boolean = false

    /** 日志颜色分级前缀（refreshLogView 按行前缀着色） */
    private val COLOR_STAGE = 0xFFFFD54F.toInt()   // 阶段标题:黄
    private val COLOR_NODE = 0xFF9FB8C9.toInt()    // 节点:灰蓝
    private val COLOR_DONE = 0xFF7AE582.toInt()    // 完成:绿
    private val COLOR_ERR = 0xFFFF7A7A.toInt()     // 错误:红
    private val COLOR_CMD = 0xFF64B5F6.toInt()     // 指令:蓝
    private val COLOR_NORMAL = 0xFFD0D6E0.toInt()  // 普通:浅灰

    /** 进度条 */
    protected lateinit var progressBar: ProgressBar

    /** 持仓容器 */
    protected lateinit var positionContainer: LinearLayout

    /** 建仓按钮 */
    protected lateinit var buildBtn: Button

    /** 子类判断建仓按钮是否可用：`::lateinit.isInitialized` 的 backing field 在子类不可直接访问。
     *  2026-11-10 供 ShortTermQuantFragment / FundQuantFragment 覆写 autoRunPipeline 使用。 */
    protected fun buildBtnReady(): Boolean = ::buildBtn.isInitialized && buildBtn.isEnabled

    /** 清除按钮 */
    protected lateinit var clearBtn: Button

    /** 做T按钮（显示待处理推荐数） */
    protected lateinit var tTradeBtn: Button

    // ═══════════════════════════════════════════════════
    // 引擎与数据
    // ═══════════════════════════════════════════════════

    protected var engine: StrategyEngine? = null

    /**
     * 浏览交易日（公共参数）：
     * 直接读取工作台共享状态 QuantWorkbenchState.tradeDate，
     * 周期页无需等工作台推送，执行时即取到最新值。
     */
    protected var browsingDate: LocalDate
        get() = QuantWorkbenchState.tradeDate
        set(value) { QuantWorkbenchState.tradeDate = value }

    /** 卖出决策缓存 */
    protected var sellDecisionsCache: List<AutoSellEngine.SellDecision> = emptyList()

    /** 清除模式标记 */
    protected var clearMode: Boolean = false
    protected var selectedDateForClear: String? = null

    /** 当前展示的评估对话框（弹新框前先关闭旧的，避免叠加） */
    private var activeEvalDialog: android.app.Dialog? = null

    /** 关闭当前评估对话框（防叠加） */
    protected fun dismissActiveEvalDialog() {
        try { activeEvalDialog?.dismiss() } catch (_: Exception) {}
        activeEvalDialog = null
    }

    /** 最近一次 Pipeline 选股结果（用于非交易时间显示「选股」区块） */
    protected var lastPickStocks: List<Triple<String, String, Int>> = emptyList()

    /** 2026-09-26：把本周期 / ETF 选股结果转成模拟精选候选（按选股得分排序） */
    protected fun getLastPickCandidates(): List<SimulatedPickEngine.SimCandidate> {
        val base = lastPickStocks.map { (code, name, score) ->
            SimulatedPickEngine.SimCandidate(code = code, name = name, score = score)
        }
        if (base.isNotEmpty()) return base
        // 2026-11-08 用户需求（基金）：基金链 etf_five_condition 没有 generate_orders 节点时
        // selectedStocks 可能为空，只有「技术假设」表（PickTechRow）有票 → 用它兜底，
        // 否则 refine 拿到空候选就直接 return，基金永远建不了仓。
        return lastPickTechRows
            .distinctBy { it.code }
            .map { SimulatedPickEngine.SimCandidate(code = it.code, name = it.name, score = 60) }
    }
    /**
     * 最近一次选股的「技术假设」11 列表数据（与工作台·ETF 页共用同一公共组件 [PickTechTable]）。
     * Pipeline 完成后取 [OrderGenerationResult.pickTechRows]；重启 App 后从 user_watchlist 恢复
     * 选股时按 DB 日K重建（见 refreshPositions），保证结果区常驻可见且口径与 ETF 页一致。
     */
    protected var lastPickTechRows: List<PickTechRow> = emptyList()

    /**
     * 2026-11-08 用户需求：结果区「信号巡诊」数据 —— 该周期窗口内选到的票 + 入选后实际走势。
     * 短线 10 个交易日 / 中线 1~6 个月 / 长线 6~24 个月 / 基金 20 个交易日。
     */
    protected var lastReviewRows: List<PickSignalReview.Row> = emptyList()
    protected var lastReviewWindow: Pair<Int, String> = 10 to "近 10 个交易日"
    /** 执行日志面板顶部的「选股结果」摘要卡（标题 + 仅买入订单生成的股票），null 表示未生成 */
    private var pickResultCard: LinearLayout? = null
    /** 选股中的股票代码集合（从持仓区排除，避免重叠） */
    protected var pickStockCodes: Set<String> = emptySet()

    /** 上次刷新时的数据哈希，用于判断是否需要重新渲染 */
    protected var lastRefreshHash: Int = 0

    /** Pipeline 节点详情容器（renderPositions 后需重新插入） */
    protected var pipelineDetailsWrapper: android.view.View? = null

    companion object {
        val DATE_FMT: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd")
        private const val TAG = "QuantFragmentBase"

        /**
         * 统一「持仓明细」数据载体（三周期 / 实仓 / ETF 共用同一套表格渲染）。
         * stockCode 统一「带前缀」口径（sh/sz/bj），与 priceMap / getRealtime 全链路对齐。
         * ref 透传原始实体（StrategyTradeOrderEntity / RealPositionEntity），供 sellAction 区分处理。
         */
        data class HoldingRow(
            val stockCode: String,
            val stockName: String,
            val buyDate: String,
            val buyPrice: Double,
            val quantity: Int,
            val ref: Any? = null
        )

        private fun mkHoldingCell(
            ctx: Context, text: String, widthDp: Int, colorHex: String,
            fontSize: Float, bold: Boolean = false
        ): TextView = TextView(ctx).apply {
            this.text = text
            textSize = fontSize
            setTextColor(Color.parseColor(colorHex))
            gravity = Gravity.CENTER
            layoutParams = LinearLayout.LayoutParams(
                (widthDp * ctx.resources.displayMetrics.density + 0.5f).toInt(),
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
            setPadding(2, 4, 2, 4)
            if (bold) setTypeface(null, Typeface.BOLD)
        }

        /**
         * 统一持仓明细表（与实仓「真实持仓」表 100% 同 UI：股票/买入日/成本/持仓[X股/Y天]/操作[卖出]/逐日涨跌幅）。
         * 三周期 + 实仓 + ETF 全部走这里，杜绝并行两套实现导致观感割裂。
         *
         * @param orders   持仓行（HoldingRow）
         * @param dates    逐日列（升序，最多展示末 10 个交易日）
         * @param priceMap code → date → 收盘价
         * @param sellAction 点击「卖出」单元回调（三周期→showSellConfirmDialog；实仓/ETF→各自编辑清仓表单）
         * @param clearAction 点击「清空」回调
         * @param refreshAction 点击「🔄」回调
         * @param showClear 是否显示「清空」（ETF 弹窗无整体清空，置 false）
         * @param onNameClick 点击股票名回调（默认 null 不可点）
         */
        fun buildHoldingTable(
            ctx: Context,
            orders: List<HoldingRow>,
            dates: List<String>,
            priceMap: Map<String, Map<String, Double>>,
            sellAction: (HoldingRow) -> Unit,
            clearAction: () -> Unit,
            refreshAction: () -> Unit,
            titleColor: String = "#1A1A2E",
            sectionTitle: String = "持仓",
            showClear: Boolean = true,
            onNameClick: ((HoldingRow) -> Unit)? = null,
            buyAction: ((HoldingRow) -> Unit)? = null,
            clearOneAction: ((HoldingRow) -> Unit)? = null,
            refreshTAction: ((HoldingRow) -> Unit)? = null
        ): View {
            val container = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }

            // ── 总盈亏（末日收盘价计） ──
            val lastDate = dates.lastOrNull() ?: LocalDate.now().format(DATE_FMT)
            var totalCost = 0.0; var totalValue = 0.0
            for (o in orders) {
                totalCost += o.buyPrice * o.quantity
                val lastPrice = priceMap[o.stockCode]?.get(lastDate) ?: o.buyPrice
                totalValue += lastPrice * o.quantity
            }
            val totalPnl = totalValue - totalCost
            val totalPnlPct = if (totalCost > 0) totalPnl / totalCost * 100 else 0.0
            val pnlColor = if (totalPnl >= 0) "#D32F2F" else "#2E7D32"
            val pnlStr = "${if (totalPnl >= 0) "+" else ""}¥${"%.0f".format(totalPnl)} (${"%.2f".format(totalPnlPct)}%)"

            // ── 盈亏比（2026-11-09 用户需求④：盈利单均额 / |亏损单均额|；无亏损单=∞）──
            val pnls = orders.map { o ->
                val lastPrice = priceMap[o.stockCode]?.get(lastDate) ?: o.buyPrice
                (lastPrice - o.buyPrice) * o.quantity
            }
            val wins = pnls.filter { it > 0 }
            val losses = pnls.filter { it < 0 }
            val plRatioStr = when {
                orders.isEmpty() -> "--"
                losses.isEmpty() && wins.isEmpty() -> "--"
                losses.isEmpty() -> "∞"
                else -> "%.2f".format(wins.sum() / wins.size / (-losses.sum() / losses.size))
            }

            // ── 标题行 ──
            val titleRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(0, 2, 0, 2)
            }
            titleRow.addView(TextView(ctx).apply {
                text = "📌 ${if (sectionTitle == "持仓") "入选" else sectionTitle}"
                textSize = 12f; setTextColor(Color.parseColor(titleColor))
                setTypeface(null, Typeface.BOLD)
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
            titleRow.addView(TextView(ctx).apply {
                text = "总持仓 ${orders.size} 只"; textSize = 10f
                setTextColor(Color.parseColor("#666666")); setPadding(0, 0, 6, 0)
            })
            // 2026-11-09 用户口径：删「清空」控件（clearAction 参数保留兼容旧调用，不再渲染）
            titleRow.addView(TextView(ctx).apply {
                text = "盈亏比 $plRatioStr"; textSize = 10f
                setTextColor(Color.parseColor("#E65100")); setPadding(0, 0, 6, 0)
                setTypeface(null, Typeface.BOLD)
            })
            titleRow.addView(TextView(ctx).apply {
                text = "总盈亏 $pnlStr"; textSize = 10f
                setTextColor(Color.parseColor(pnlColor)); setPadding(0, 0, 4, 0)
            })
            titleRow.addView(TextView(ctx).apply {
                text = "🔄"; textSize = 14f; setTextColor(Color.parseColor("#1976D2"))
                isClickable = true; setOnClickListener { refreshAction() }
            })
            container.addView(titleRow)

            // ── 表格 ──
            val scroll = HorizontalScrollView(ctx).apply {
                isHorizontalScrollBarEnabled = true
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
                )
            }
            val table = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
            val headerRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; setPadding(0, 2, 0, 4)
                setBackgroundColor(Color.parseColor("#EEEEEE"))
            }
            headerRow.addView(mkHoldingCell(ctx, "股票", 60, "#666666", 10f, bold = true))
            headerRow.addView(mkHoldingCell(ctx, "买入日", 60, "#666666", 10f, bold = true))
            headerRow.addView(mkHoldingCell(ctx, "成本", 60, "#666666", 10f, bold = true))
            headerRow.addView(mkHoldingCell(ctx, "持仓", 58, "#666666", 9f, bold = true))
            headerRow.addView(mkHoldingCell(ctx, "操作", 100, "#666666", 9f, bold = true))
            for (date in dates) headerRow.addView(mkHoldingCell(ctx, date.takeLast(5), 72, "#666666", 10f, bold = true))
            table.addView(headerRow)

            for (o in orders) {
                val row = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL; setPadding(0, 2, 0, 2)
                }
                // 股票名/代码
                val nameCell = LinearLayout(ctx).apply {
                    orientation = LinearLayout.VERTICAL
                    layoutParams = LinearLayout.LayoutParams(
                        (60 * ctx.resources.displayMetrics.density + 0.5f).toInt(),
                        LinearLayout.LayoutParams.WRAP_CONTENT
                    )
                    gravity = Gravity.CENTER
                }
                nameCell.addView(TextView(ctx).apply {
                    text = o.stockName; textSize = 9f; setTextColor(Color.parseColor("#1A1A2E"))
                    maxLines = 1; isSingleLine = true
                })
                nameCell.addView(TextView(ctx).apply {
                    text = o.stockCode.takeLast(6); textSize = 8f; setTextColor(Color.parseColor("#999999"))
                })
                if (onNameClick != null) {
                    nameCell.isClickable = true
                    nameCell.setOnClickListener { onNameClick(o) }
                }
                row.addView(nameCell)
                // 买入日
                row.addView(mkHoldingCell(ctx, o.buyDate.takeLast(5), 60, "#333333", 9f))
                // 成本（2026-09-26 用户需求：股票价格保留 3 位小数）
                row.addView(mkHoldingCell(ctx, "¥${"%.3f".format(o.buyPrice)}", 64, "#333333", 9f))
                // 持仓：数量 + 天数
                val buyDate = try { LocalDate.parse(o.buyDate) } catch (_: Exception) { LocalDate.now() }
                val daysHeld = ChronoUnit.DAYS.between(buyDate, LocalDate.now()).toInt().coerceAtLeast(0)
                row.addView(mkHoldingCell(ctx, "${o.quantity}股/${daysHeld}天", 58, "#333333", 9f))
                // 操作（2026-09-26 用户需求）：＋ 买入/加仓 · － 卖出/减仓 · × 清仓
                // 三个小圆形控件，比原来的单个「卖出」文字格好点也好按
                val opCell = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER
                    layoutParams = LinearLayout.LayoutParams(
                        (100 * ctx.resources.displayMetrics.density + 0.5f).toInt(),
                        LinearLayout.LayoutParams.WRAP_CONTENT
                    )
                }
                val gap = com.chin.stockanalysis.ui.CircleIconButton.gap(ctx)
                if (buyAction != null) {
                    opCell.addView(com.chin.stockanalysis.ui.CircleIconButton.create(
                        ctx, "＋", "#2E7D32", 10, 7f
                    ) { buyAction(o) })
                }
                opCell.addView(com.chin.stockanalysis.ui.CircleIconButton.create(
                    ctx, "－", "#C62828", 10, 7f
                ) { sellAction(o) }.apply {
                    (layoutParams as LinearLayout.LayoutParams).marginStart =
                        if (opCell.childCount > 0) gap else 0
                })
                if (clearOneAction != null) {
                    opCell.addView(com.chin.stockanalysis.ui.CircleIconButton.create(
                        ctx, "×", "#616161", 10, 7f
                    ) { clearOneAction(o) }.apply {
                        (layoutParams as LinearLayout.LayoutParams).marginStart = gap
                    })
                }
                // 2026-09-27 用户需求：逐行「刷新」钮（↻），点击重新执行做T pipeline
                if (refreshTAction != null) {
                    opCell.addView(com.chin.stockanalysis.ui.CircleIconButton.create(
                        ctx, "↻", "#1976D2", 10, 7f
                    ) { refreshTAction(o) }.apply {
                        (layoutParams as LinearLayout.LayoutParams).marginStart = gap
                    })
                }
                row.addView(opCell)
                // 逐日涨跌幅（首列显示收盘价，其余显示相对前一日涨跌）
                for (date in dates) {
                    val price = priceMap[o.stockCode]?.get(date)
                    val prevIdx = dates.indexOf(date) - 1
                    val prevPrice = if (prevIdx >= 0) priceMap[o.stockCode]?.get(dates[prevIdx]) else null
                    val (txt, color) = if (price == null) {
                        "-" to "#999999"
                    } else if (prevPrice == null) {
                        "¥${"%.1f".format(price)}" to "#333333"
                    } else {
                        val chg = (price - prevPrice) / prevPrice * 100
                        "${if (chg >= 0) "+" else ""}${"%.1f".format(chg)}%" to
                            (if (price > prevPrice) "#D32F2F" else "#2E7D32")
                    }
                    row.addView(mkHoldingCell(ctx, txt, 72, color, 9f))
                }
                table.addView(row)
            }
            scroll.addView(table)
            container.addView(scroll)
            return container
        }
    }

    // ═══════════════════════════════════════════════════
    // 生命周期
    // ═══════════════════════════════════════════════════

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        rootLayout = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F6FA"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.MATCH_PARENT
            )
        }
        initEngine()
        buildUI()
        updateBuildButtonText()
        refreshPositions()
        return rootLayout
    }

    protected open fun initEngine() {
        val ctx = requireContext().applicationContext
        com.chin.stockanalysis.strategy.StrategyEngineHolder.init(ctx)
        engine = com.chin.stockanalysis.strategy.StrategyEngineHolder.get()
    }

    protected abstract fun buildUI()

    // ═══════════════════════════════════════════════════
    // 抽象方法（子类必须实现）
    // ═══════════════════════════════════════════════════

    /** 返回量化类型："ShortTermQuant" 或 "MidTermQuant" */
    /** 多账号：当前片段所属账户（持仓页按账户过滤做T信号；选股页为空=全局） */
    protected open var accountId: String = ""

    abstract fun getQuantType(): String

    /** 返回 watchlist 中的 source 值（与 runDagPipeline 的 orderType 参数一致） */
    protected fun getWatchlistSource(): String = when (getQuantType()) {
        "ShortTermQuant" -> "shortterm"
        "MidTermQuant" -> "midterm"
        "LongTermQuant" -> "long_term"
        "FundQuant" -> "etf_five_condition"  // 2026-11-06：与 DagTradeExecutor 写入的 user_watchlist.source 对齐
        else -> getQuantType()
    }

    /**
     * 2026-11-04 已撤回「四相/DAG 双标签」：DAG 是**共用执行引擎**，状态行统一 `[DAG]`。
     * 想区分这一轮跑的是新链还是三态，看 pipeline/usecase 名字即可：
     *   四相 = `phase_a_prior → b_screen → c_score → d_veto → e_exec`（`phase_*_usecase`）；
     *   三态 = `short/mid/long_term_{bullish,oscillation,bearish}_pipeline`。
     */

    /** 建仓按钮点击 — 各子类实现自己的选股逻辑
     *  @param saveAsAiOnly 非交易时间一键建仓「仅选股」：跳过下单/持仓合并/换仓，仅保存 AI 精选 */
    abstract fun onBuildClick(saveAsAiOnly: Boolean = false)

    /** 拟合按钮点击 */
    abstract fun onFittingClick()

    /** 回溯按钮点击 */
    abstract fun onBacktrackClick()

    /** 清除按钮点击 */
    abstract fun onClearClick()

    /** 加载持仓（默认调用 refreshPositions，子类可覆写） */
    open fun loadPositions() = refreshPositions()

    /** 供外部统一调用的自动触发 Pipeline（建仓/选股）：工作台「四周期统一管理」入口
     *  @param saveAsAiOnly 非交易时间一键建仓「仅选股」：透传给 onBuildClick，跳过下单/持仓合并/换仓 */
    open fun autoRunPipeline(saveAsAiOnly: Boolean = false) {
        if (::buildBtn.isInitialized && buildBtn.isEnabled) {
            // 清空一键建仓残留参数，走完整 usecase（含公共研判）
            pendingSeedStageOutputs = emptyMap()
            pendingUseCaseId = null
            pendingParallelMode = false
            onBuildClick(saveAsAiOnly)
        }
    }

    /**
     * 一键建仓并行触发：以公共研判 stageOutputs 播种，执行周期专属 pipeline（不含 common）。
     * 由 QuantWorkbenchFragment 在主线程对四个周期 Tab 依次调用，各自提交并行调度器立即并发执行。
     */
    open fun runParallelBuild(useCaseId: String, saveAsAiOnly: Boolean, seedStageOutputs: Map<String, Any?>) {
        if (!::buildBtn.isInitialized || !buildBtn.isEnabled) {
            Log.w("QuantFragmentBase", "runParallelBuild 忽略: buildBtn 未就绪或不可用")
            return
        }
        pendingSeedStageOutputs = seedStageOutputs
        pendingUseCaseId = useCaseId
        pendingParallelMode = true
        onBuildClick(saveAsAiOnly)
    }

    /**
     * 实仓新增股票后补齐日K快照：做T引擎要求 daily_snapshot ≥10 天，
     * 而手工添加的股票往往不在系统扫描池内、没有历史快照，导致 generateSignals 直接无信号。
     * 补拉成功后回到主线程再次刷新持仓，触发做T自动检测。
     */
    protected fun ensureRealPositionDailyData(code: String, name: String) {
        val ctx = requireContext().applicationContext
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val fetcher = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(ctx)
                val end = java.time.LocalDate.now()
                val start = end.minusDays(60)
                val (records, source) = fetcher.fetchOneStock(code, start, end)
                if (records.isNotEmpty()) {
                    StockDatabase.getInstance(ctx).dailySnapshotDao().insertAll(records)
                    Log.i(TAG, "实仓 $name($code) 已补齐日K ${records.size} 条 (source=$source)")
                } else {
                    Log.w(TAG, "实仓 $name($code) 补拉日K无数据")
                }
            } catch (e: Exception) {
                Log.w(TAG, "实仓 $name($code) 补拉日K失败: ${e.message}")
            } finally {
                withContext(Dispatchers.Main) {
                    if (isAdded) refreshPositions()
                }
            }
        }
    }

    /**
     * 一键建仓公共研判阶段：在周期 Tab 上统一执行 market_rotation + stock_picking_common，
     * 完成后通过回调把 stageOutputs 交给工作台，播种给四周期并行 pipeline（IO 线程回调）。
     */
    open fun runCommonPipeline(onStageOutputs: (Map<String, Any?>) -> Unit) {
        val eng = engine
        if (eng == null) {
            // 引擎未就绪：立即回传空结果，避免工作台 CountDownLatch 长时间阻塞
            Log.w(TAG, "runCommonPipeline: engine 未就绪，跳过公共研判")
            onStageOutputs(emptyMap())
            return
        }
        // 一键建仓由工作台在 IO 线程触发（runQuickBuild），开头 UI 段必须先切回主线程，
        // 否则 buildBtn.isEnabled 触发 StateListAnimator 报 Animators may only be run on Looper threads。
        lifecycleScope.launch(Dispatchers.Main) {
            if (isAdded && ::buildBtn.isInitialized) {
                buildBtn.isEnabled = false; buildBtn.text = "⏳ 公共研判..."
            }
            if (isAdded) {
                progressBar.visibility = View.VISIBLE
                statusTv.text = "🔄 [DAG] 市场公共研判执行中..."
                clearPipelineLog()
            }
            stageCounter = 0
            lastPipelineName = ""
            appendLog("🚀 批量执行（建仓/刷新）：先执行市场公共研判 → 选股公共数据准备")
            appendLog("📅 交易日=${TradingDayPickerView.recentTradingDay().format(DATE_FMT)}")
            appendLog("  流程: 市场公共研判（大盘→风格→板块）→ 选股公共数据准备")
        }

        val ctx = requireContext()
        com.chin.stockanalysis.service.QuantTaskScheduler.submitParallel(ctx, "市场公共研判") {
            try {
                // 预热板块/名称缓存，公共研判节点日志同样按“板块 → 股票”分组展示
                try { DagDetailLogger.ensureCached(ctx) } catch (e: Exception) {}
                val effectiveTradeDate = TradingDayPickerView.recentTradingDay(browsingDate).format(DATE_FMT)
                val strategies = eng.getEnabledStrategiesByPeriod(HoldingPeriod.SHORT)
                com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.init(ctx, strategies)
                val r = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run(
                    "common", effectiveTradeDate,
                    onNodeProgress = { pipelineName, nodeName ->
                        lifecycleScope.launch(Dispatchers.Main) {
                            if (isAdded) {
                                statusTv.text = "🔄 [DAG] ${pipelineName} ${nodeName} 执行中..."
                                if (pipelineName != lastPipelineName) {
                                    lastPipelineName = pipelineName
                                    appendLog(stageTitleFor(pipelineName))
                                }
                                appendNodeLog("   ├─ $nodeName", "$pipelineName::$nodeName")
                            }
                        }
                    },
                    onNodeDone = { pipelineName, nodeName, output, flow ->
                        lifecycleScope.launch(Dispatchers.Main) {
                            if (isAdded) {
                                // 先显示板块、再显示具体股票：输出为股票集合时按板块分行
                                val codes = try { DagDetailLogger.extractStockCodes(output) } catch (e: Exception) { emptyList() }
                                val secLines = if (codes.isNotEmpty())
                                    try { DagDetailLogger.formatStockBySector(codes) } catch (e: Exception) { emptyList() }
                                else emptyList()
                                val base = "   ├─ $nodeName  ✅ ${formatFlowText(flow)}"
                                val nodeLine = if (secLines.isNotEmpty())
                                    base + "\n" + secLines.joinToString("\n")
                                else
                                    base + summarizeOutput(output)
                                replaceLastNodeLog(nodeLine, "$pipelineName::$nodeName")
                                // 2026-09-17 用户需求：月内机构买入检测命中 → view log
                                // 红色标注（🚨 前缀 → refreshLogView 红色；即使最终没买入也标注）
                                try {
                                    val ibrHits = (output as? org.json.JSONObject)?.optJSONArray("instBuyHits")
                                    if (ibrHits != null) {
                                        for (i in 0 until ibrHits.length()) {
                                            val h = ibrHits.optJSONObject(i) ?: continue
                                            val chg = h.optDouble("chg_ratio", 0.0)
                                            appendLog("🚨 [月内机构买入] ${h.optString("name")}(${h.optString("code")}) " +
                                                    "${h.optString("kind")}·${h.optString("holder")} 增持${if (chg >= 0) "+" else ""}%.1f%%（${h.optString("notice_date")}披露）"
                                                .format(chg))
                                        }
                                    }
                                } catch (_: Exception) {
                                }
                            }
                        }
                    }
                )
                withContext(Dispatchers.Main) {
                    if (isAdded) {
                        statusTv.text = if (r.success)
                            "✅ 市场公共研判完成，正在并行触发四周期建仓..."
                        else
                            "❌ 公共研判失败，各周期回退完整流程"
                        appendLog(if (r.success)
                            "✅ 市场公共研判 + 选股公共数据准备完成，进入四周期并行建仓"
                        else
                            "⚠️ 公共研判执行失败，各周期将回退完整流程（含公共阶段）")
                        progressBar.visibility = View.GONE
                    }
                }
                onStageOutputs(if (r.success) r.stageOutputs else emptyMap())
            } catch (e: Exception) {
                Log.e("QuantFragmentBase", "[DAG] 市场公共研判异常", e)
                withContext(Dispatchers.Main) {
                    if (isAdded) {
                        appendLog("❌ 市场公共研判异常：${e.message?.take(80)}")
                        statusTv.text = "❌ [DAG] 市场公共研判异常"
                        progressBar.visibility = View.GONE
                    }
                }
                onStageOutputs(emptyMap())
            } finally {
                withContext(Dispatchers.Main) {
                    if (isAdded && ::buildBtn.isInitialized) {
                        buildBtn.isEnabled = true
                        updateBuildButtonText()
                    }
                }
            }
        }
    }

    // ═══════════════════════════════════════════════════
    // 工作台公共配置同步（日期/仅主板/周期 已上移到工作台顶部统一管理）
    // ═══════════════════════════════════════════════════

    /** 应用公共交易日（写入共享状态；周期页读取 browsingDate 即为最新值） */
    open fun applyPublicDate(date: LocalDate) {
        browsingDate = date
    }

    /** 应用公共「仅主板」开关状态（子类覆写，如中线回溯需要） */
    open fun applyMainBoardOnly(checked: Boolean) {}

    /** 应用公共周期选择（子类覆写：短线/中线） */
    open fun applySelectedPeriod(period: Int) {}

    /** 当前选中的周期（供工作台公共周期行恢复选中状态；-1 = 无周期选择） */
    open fun getSelectedPeriod(): Int = -1

    /** 周期提示文字（工作台公共「交易日」行尾部展示，随当前 Tab 变化） */
    open fun getPeriodTipText(): String = ""

    /** 周期选项列表（工作台公共「周期」行展示；空 = 该周期无周期选择，隐藏选项行） */
    open fun getPeriodOptions(): List<Pair<Int, String>> = emptyList()

    /** 周期行标签（工作台公共「周期」行左侧；默认 "📊 周期:"） */
    open fun getPeriodRowLabel(): String = "📊 周期:"

    // ═══════════════════════════════════════════════════
    // UI 辅助方法
    // ═══════════════════════════════════════════════════

    /**
     * 统一按钮行（v15）：📈建仓 | 🔀Pipeline | 💰买卖评估 ▾ | 📦持仓 | 📊报告
     * 宽度规则：1汉字=2单位，1英文=1单位，▾=1单位。emoji 不计入宽度。
     * 原「数据」多级菜单拆分为「持仓」和「报告」两个直达按钮。
     */
    protected fun createButtonRow(): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(4, 1, 4, 1)
        }

        // ── 1. 📈选股（2026-11-11 用户口径：选股模块不再需要独立「选股」按钮，
        //    选股由下拉刷新 / 顶部「⟳ 刷新」触发（createContentScrollArea 已接 DAG）。
        //    保留 buildBtn 初始化（工作台 runParallelBuild / autoRunPipeline 依赖 isInitialized 守卫），
        //    但不挂入布局，避免误导用户还有「建仓/选股」入口。）──
        buildBtn = Button(requireContext()).apply {
            text = "选股"
            textSize = 10f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#E65100"))
            setPadding(4, 1, 4, 1)
            setMinWidth(0); setMinimumWidth(0)
            layoutParams = LinearLayout.LayoutParams(0, dpToPx(22), 4.0f).apply { marginEnd = 1 }
            setOnClickListener { onBuildClick(true) }
        }
        // row.addView(buildBtn)  // 2026-11-11：选股钮移出布局，改由下拉/刷新触发选股

        // ── 2. 🔀Pipeline（8英文=8单位，视觉偏长故降至5） ──
        val pipelineBtn = Button(requireContext()).apply {
            text = "🔀Pipeline"
            textSize = 10f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#6A1B9A"))
            setPadding(4, 1, 4, 1)
            setMinWidth(0); setMinimumWidth(0)
            layoutParams = LinearLayout.LayoutParams(0, dpToPx(22), 5.0f).apply { marginEnd = 1 }
            setOnClickListener { openPipelineEditor() }
        }
        row.addView(pipelineBtn)

        // ── 3. 💰买卖评估 ▾（4汉字+▾=9单位，权重5） ──
        tTradeBtn = Button(requireContext()).apply {
            text = getString(com.chin.stockanalysis.R.string.btn_trade_eval)
            textSize = 10f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#BF360C"))
            setPadding(4, 1, 4, 1)
            setMinWidth(0); setMinimumWidth(0)
            layoutParams = LinearLayout.LayoutParams(0, dpToPx(22), 5.0f).apply { marginEnd = 1 }
            setOnClickListener { showTradeEvaluationMenu(it) }
        }
        // 2026-11-11 用户口径：移除选股模块里的「买卖评估」（属于持仓页职责），
        // 不再加入周期页按钮行（变量仍赋值，仅不挂入布局，避免 lateinit 未初始化）。
        // row.addView(tTradeBtn)

        // ── 4. 📦持仓（2汉字=4单位，权重4） ──
        val holdingBtn = Button(requireContext()).apply {
            text = getString(com.chin.stockanalysis.R.string.btn_holdings_label)
            textSize = 10f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#1565C0"))
            setPadding(4, 1, 4, 1)
            setMinWidth(0); setMinimumWidth(0)
            layoutParams = LinearLayout.LayoutParams(0, dpToPx(22), 4.0f).apply { marginEnd = 1 }
            setOnClickListener { showHoldingMenu() }
        }
        // 2026-11-11 用户口径：移除选股模块里的「持仓」展示（与持仓页重复），不再挂入布局。
        // row.addView(holdingBtn)

        // ── 5. 📊报告（2汉字=4单位，权重4） ──
        val reportBtn = Button(requireContext()).apply {
            text = getString(com.chin.stockanalysis.R.string.btn_report_label)
            textSize = 10f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#455A64"))
            setPadding(4, 1, 4, 1)
            setMinWidth(0); setMinimumWidth(0)
            layoutParams = LinearLayout.LayoutParams(0, dpToPx(22), 4.0f)
            setOnClickListener { showReportMenu() }
        }
        row.addView(reportBtn)

        return row
    }

    /** 根据 A 股交易时段更新建仓按钮文字（交易时间=建仓，非交易时间=选股） */
    /**
     * 2026-11-14（用户需求 9）：选股完成后按**科创50 趋势**给一次闸门提示。
     * 依据 `phase_gate` 回测：科创50 空头排列时个股 20 日 −7.63%、胜率 16.7% → 一律不新开仓。
     * 只在「下」时弹 Toast，其余状态静默（不打扰）。
     */
    private fun notifyGateHint() {
        if (!isAdded) return
        val ctx = requireContext()
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val label = runCatching {
                val bars = StockDatabase.getInstance(ctx).dailySnapshotDao()
                    .getByCode("sh000688", 90).sortedBy { it.date }
                    .map {
                        com.chin.stockanalysis.strategy.topology.nodes.PhaseAlgo.Bar(
                            date = it.date,
                            open = it.open.toDouble(), high = it.high.toDouble(),
                            low = it.low.toDouble(), close = it.close.toDouble(),
                            volume = it.volume.toDouble(), turnover = 0.0, marketCap = 0.0
                        )
                    }
                if (bars.size < 60) ""
                else com.chin.stockanalysis.strategy.topology.nodes.PhaseAlgo.trend3(bars).label
            }.getOrDefault("")
            if (label != "下") return@launch
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                Toast.makeText(
                    ctx,
                    "⚠ 科创50 空头排列：今日不建议新开仓（历史该状态 20 日 −7.6%、胜率 16.7%）",
                    Toast.LENGTH_LONG
                ).show()
            }
        }
    }

    protected fun updateBuildButtonText() {
        // 2026-09-26 用户需求：原先「交易中=📈建仓 / 非交易=📈选股」双文案，
        // 现统一为「📈建仓」（非交易时间点它同样走 DAG pipeline，只是 saveAsAiOnly 跳过下单落库）。
        // 对应地，工作台顶部那颗同位置按钮由「建仓」改名为「选股」，两处语义区分开。
        // 2026-11-03 修复：buildBtn 是 lateinit，未初始化时 `?.` 挡不住（会直接抛
        // UninitializedPropertyAccessException，持仓→账户曾因此在 onCreateView 崩溃）。
        // 某些子类（如账户概览页）不建大按钮行 → 这里必须用 isInitialized 保护。
        if (::buildBtn.isInitialized) {
            // 2026-11-11 用户口径：选股模块只跑 pipeline + 报告（点击恒 saveAsAiOnly=true），
            // 文案统一为「选股」，不再出现「建仓」语义。
            buildBtn.text = "选股"
        }
    }

    override fun onResume() {
        super.onResume()
        updateBuildButtonText()
    }

    /** 持仓菜单（合并原「持仓与交易」+「设置与维护」） */
    protected open fun showHoldingMenu() {
        val items = arrayOf(
            "✏️ 编辑持仓",
            "💰 卖出/减仓",
            "📋 查看交易记录",
            "💰 查看持仓详情",
            "🧠 市场记忆设置",
            "🧹 清空持仓"
        )
        AlertDialog.Builder(requireContext())
            .setTitle("📦 持仓管理 — ${getQuantType()}")
            .setItems(items) { _, which ->
                when (which) {
                    0 -> showEditRealPositionDialog()
                    1 -> showSellRealPositionDialog()
                    2 -> showTradeHistory()
                    3 -> loadPositions()
                    4 -> showMarketMemoryDialog()
                    5 -> confirmAndClearPositions()
                }
            }
            .setNegativeButton("关闭", null)
            .show()
    }

    /** 报告菜单（原「报告与分析」全部条目） */
    protected open fun showReportMenu() {
        val periodLabel = getQuantType()
        val items = arrayOf(
            "📊 全周期报告",
            "📊 ${periodLabel}量化报告",
            "📊 查看精选池",
            "💰 持有收益历史",
            "📅 月度热点前瞻",
            "🔥 查看热门板块报告",
            "📋 查看策略报告",
            "📈 回溯测试",
            "🔧 拟合调优",
            "🔄 全周期拟合",
            "🧹 清空报告"
        )
        AlertDialog.Builder(requireContext())
            .setTitle("📊 报告中心 — $periodLabel")
            .setItems(items) { _, which ->
                when (which) {
                    0 -> showTradeReportsHistory()
                    1 -> showPeriodReportHistory()
                    2 -> showFinalPool()
                    3 -> showHoldingProfitHistory()
                    4 -> showMonthlyForecast()
                    5 -> exportHotSectors()
                    6 -> exportStrategyReport()
                    7 -> onBacktrackClick()
                    8 -> onFittingClick()
                    9 -> runCrossPeriodFitting()
                    10 -> confirmAndClearReports()
                }
            }
            .setNegativeButton("关闭", null)
            .show()
    }

    /**
     * 打开 Pipeline：竖屏分层流程图（参考新版 UI 显示方式），可进入拓扑编辑器。
     *
     * 2026-11-04 修：原来猜 `usecases/{useCaseId}_pipeline.xml`，长线（该文件随四相迁移已删）
     * 与基金（本来就只有 usecase）都会提示「未找到 DAG Pipeline 配置」；短/中线打开的
     * 还是 legacy 基线而不是实际在跑的三态变体。改为按 usecase 的 steps 取真实链路，
     * 多段时先弹「选相/选步骤」。
     */
    protected open fun openPipelineEditor() {
        val ctx = requireContext()
        val useCaseId = getDefaultUseCaseId()
        PipelineFlowChart.showChainPicker(
            context = ctx,
            useCaseId = useCaseId,
            onOpenEditor = { launchTopologyEditor() }
        )
    }

    /** 启动拓扑编辑器 Activity */
    private fun launchTopologyEditor() {
        val ctx = requireContext()
        val useCaseId = PipelineFlowChart.primaryUseCaseId(ctx, getDefaultUseCaseId())
        val intent = android.content.Intent(ctx, com.chin.stockanalysis.strategy.topology.ui.TopologyEditorActivity::class.java)
        intent.putExtra("usecase_id", useCaseId)
        startActivity(intent)
    }

    /** 子类覆盖以指定预加载的 UseCase ID */
    protected open fun getDefaultUseCaseId(): String = "mid_term"

    /**
     * 创建进度条行
     */
    protected fun createProgressRow(): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(16, 4, 16, 4)
        }

        progressBar = ProgressBar(requireContext()).apply {
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { marginEnd = 8 }
        }
        row.addView(progressBar)

        statusTv = TextView(requireContext()).apply {
            text = "就绪"
            textSize = 12f
            setTextColor(Color.parseColor("#AAAAAA"))
        }
        row.addView(statusTv)

        return row
    }

    /**
     * 创建「可折叠执行日志面板」：进度条 + 状态文字 + 执行日志合并为一个可收起的 view。
     *
     * 设计目标（对应一键建仓体验重构）：
     * - 进度条/状态文字与日志不再各占一行，统一收纳到面板头部；
     * - 默认收起（不占空间），执行时首次写日志自动展开，点击头部可随时收起/展开；
     * - 日志区支持「上下滚动 + 左右滚动」（长行不会被截断）；
     * - 日志按行前缀着色：▶=阶段标题(黄)、✅=完成(绿)、❌=错误(红)、🚀=指令(蓝)、├└=节点(灰蓝)。
     *
     * 四个周期 Tab 与持仓页布局中，用本方法替代原来的 createProgressRow() + createPipelineLogView()。
     */
    protected fun createExecLogPanel(): LinearLayout {
        val panel = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(0x0F2A6BBF.toInt())
                cornerRadius = dpToPx(10).toFloat()
            }
            setPadding(dpToPx(2), dpToPx(2), dpToPx(2), dpToPx(2))
        }

        // ── 头部：进度条 + 状态文字 + 折叠箭头（整行可点击收起/展开） ──
        execLogHeader = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dpToPx(10), dpToPx(6), dpToPx(10), dpToPx(6))
            isClickable = true
            isFocusable = true
            setOnClickListener {
                if (::execLogContent.isInitialized) {
                    logExpanded = !logExpanded
                    refreshLogPanelVisibility()
                }
            }
        }
        progressBar = ProgressBar(requireContext(), null, android.R.attr.progressBarStyleSmall).apply {
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(dpToPx(20), dpToPx(20)).apply {
                marginEnd = dpToPx(8)
            }
        }
        execLogHeader.addView(progressBar)
        statusTv = TextView(requireContext()).apply {
            text = "📋 执行日志（点击展开/收起）"
            textSize = 13f
            setTextColor(Color.parseColor("#8A94A6"))
            setSingleLine(true)
            ellipsize = TextUtils.TruncateAt.END
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        execLogHeader.addView(statusTv)
        execLogToggle = TextView(requireContext()).apply {
            text = "▾"
            textSize = 14f
            setTextColor(Color.parseColor("#8A94A6"))
            setPadding(dpToPx(8), 0, dpToPx(4), 0)
        }
        execLogHeader.addView(execLogToggle)
        panel.addView(execLogHeader)

        // ── 内容区：垂直滚动(ScrollView) + 水平滚动(HorizontalScrollView) ──
        execLogContent = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        val logScroll = ScrollView(requireContext()).apply {
            isVerticalScrollBarEnabled = true
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                dpToPx(210)
            )
        }
        val logHScroll = HorizontalScrollView(requireContext()).apply {
            isHorizontalScrollBarEnabled = true
            isFillViewport = true
        }
        pipelineLogView = TextView(requireContext()).apply {
            text = "📋 执行日志（此处实时显示 pipeline 步骤）"
            textSize = 12f
            setTextColor(Color.parseColor("#D0D6E0"))
            setLineSpacing(3f, 1.0f)
            setTypeface(Typeface.MONOSPACE)
            setPadding(dpToPx(8), dpToPx(6), dpToPx(8), dpToPx(6))
            setBackgroundColor(Color.parseColor("#101820"))
        }
        logHScroll.addView(
            pipelineLogView,
            ViewGroup.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        )
        logScroll.addView(
            logHScroll,
            ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        )
        execLogContent.addView(logScroll)
        panel.addView(execLogContent)

        // 预载本机历史执行日志（跨页面持久化）：持仓页等未跑 pipeline 时面板不再空白，
        // 显示本机近期建仓/选股/拟合等执行步骤（PC 守护端日志不在设备端，不在此显示）。
        if (logBuffer.isEmpty()) {
            try {
                val f = java.io.File(requireContext().filesDir, "exec_log.txt")
                if (f.exists()) {
                    f.readLines().takeLast(LOG_BUFFER_MAX).forEach { logBuffer.addLast(it) }
                    refreshLogView()
                }
            } catch (_: Exception) {}
        }
        execLogPanel = panel
        refreshLogPanelVisibility()
        return panel
    }

    /** 刷新面板可见性（内容区展开/收起 + 箭头图标切换） */
    protected fun refreshLogPanelVisibility() {
        if (!::execLogContent.isInitialized) return
        execLogContent.visibility = if (logExpanded) View.VISIBLE else View.GONE
        if (::execLogToggle.isInitialized) execLogToggle.text = if (logExpanded) "▾" else "▶"
    }

    /** 确保日志面板展开（写日志时自动展开） */
    protected fun ensureLogExpanded() {
        if (!logExpanded) {
            logExpanded = true
            refreshLogPanelVisibility()
        }
    }

    /** 手动收起/展开日志面板 */
    protected fun toggleLogPanel() {
        logExpanded = !logExpanded
        refreshLogPanelVisibility()
    }

    /**
     * 追加一行执行日志（主线程安全，自动滚动到底部，首次追加自动展开面板）。
     * 用于一键建仓/回溯/拟合过程中实时反馈四周期执行步骤。
     */
    protected fun appendLog(text: String) {
        if (!::pipelineLogView.isInitialized) return
        val ts = java.time.LocalTime.now().format(java.time.format.DateTimeFormatter.ofPattern("HH:mm:ss"))
        logBuffer.addLast("[$ts] $text")
        while (logBuffer.size > LOG_BUFFER_MAX) logBuffer.removeFirst()
        // 持久化到本机文件：跨页面/跨会话保留执行日志，避免持仓页等未跑 pipeline 时面板空白
        try {
            java.io.File(requireContext().filesDir, "exec_log.txt").appendText("[$ts] $text\n")
        } catch (_: Exception) {}
        lifecycleScope.launch(Dispatchers.Main) {
            if (!isAdded || !::pipelineLogView.isInitialized) return@launch
            ensureLogExpanded()
            refreshLogView()
        }
    }

    /**
     * 🚨 趋势形态匹配：对选中股票做 K 线经典/复杂形态检测（CandlePatternDetector，30+ 根），
     * 命中强度≥3 的形态用红色字体在日志区高亮（refreshLogView 中 🚨/形态匹配 前缀着红色）。
     */
    private fun logTrendPatternMatches(stocks: List<Pair<String, String>>) {
        if (stocks.isEmpty()) return
        val ctx = requireContext()
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
                var hitCount = 0
                for ((code, name) in stocks) {
                    val candles = dao.getByCode(code, 60)
                    if (candles.size < 30) continue
                    val pats = com.chin.stockanalysis.strategy.analysis.CandlePatternDetector.detect(candles)
                    pats.filter { it.kStrength >= 3 }.forEach { p ->
                        hitCount++
                        appendLog("🚨 形态匹配 [${p.patternName}·${p.direction.label}] $name($code): ${p.description}")
                    }
                }
                if (hitCount > 0) appendLog("🚨 本次共命中 ${hitCount} 个趋势形态（红色为形态匹配）")
            } catch (e: Exception) {
                Log.w(TAG, "趋势形态匹配失败: ${e.message}")
            }
        }
    }

    /** 追加一行节点日志（记录缓冲索引 key，供 onNodeDone 原位替换为"节点名 + 结果"） */
    private fun appendNodeLog(text: String, logKey: String = lastPipelineName) {
        if (!::pipelineLogView.isInitialized) return
        logBuffer.addLast(text)
        while (logBuffer.size > LOG_BUFFER_MAX) logBuffer.removeFirst()
        nodeLogIndexes[logKey] = logBuffer.size - 1
        lifecycleScope.launch(Dispatchers.Main) {
            if (!isAdded || !::pipelineLogView.isInitialized) return@launch
            ensureLogExpanded()
            refreshLogView()
        }
    }

    /** 节点完成后原位替换对应节点行（显示结果摘要） */
    private fun replaceLastNodeLog(text: String, logKey: String = lastPipelineName) {
        if (!::pipelineLogView.isInitialized || logBuffer.isEmpty()) return
        val lastIdx = nodeLogIndexes[logKey] ?: logBuffer.size - 1
        val idx = if (lastIdx in 0 until logBuffer.size) lastIdx else logBuffer.size - 1
        logBuffer[idx] = text
        lifecycleScope.launch(Dispatchers.Main) {
            if (!isAdded || !::pipelineLogView.isInitialized) return@launch
            refreshLogView()
        }
    }

    /** 重绘日志区（合并缓冲为 Spannable，按行内容着色） */
    private fun refreshLogView() {
        if (!::pipelineLogView.isInitialized) return
        val sb = android.text.SpannableStringBuilder()
        for (l in logBuffer) {
            val s = android.text.SpannableString(l)
            val color = when {
                l.contains("❌") || l.contains("✖") || l.contains("🚨") || l.contains("形态匹配") -> COLOR_ERR
                l.contains("✅") || l.contains("✔") -> COLOR_DONE
                l.contains("🚀") -> COLOR_CMD
                l.contains("▶ ") -> COLOR_STAGE
                l.contains("├─") || l.contains("└─") -> COLOR_NODE
                else -> COLOR_NORMAL
            }
            s.setSpan(android.text.style.ForegroundColorSpan(color), 0, s.length,
                android.text.Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            sb.append(s).append('\n')
        }
        pipelineLogView.text = sb
        pipelineLogView.post {
            val scroll = (pipelineLogView.parent as? HorizontalScrollView)?.parent as? ScrollView
            scroll?.fullScroll(View.FOCUS_DOWN)
        }
    }

    /** 清空执行日志 */
    protected fun clearPipelineLog() {
        logBuffer.clear()
        nodeLogIndexes.clear()
        if (::pipelineLogView.isInitialized) {
            lifecycleScope.launch(Dispatchers.Main) {
                if (isAdded) pipelineLogView.text = ""
            }
        }
    }

    /** 生成阶段标题（公共研判/公共选股/周期专属 自动编号，对应进度条阶段信息） */
    private fun stageTitleFor(pipelineName: String): String {
        stageCounter++
        val num = when (stageCounter) {
            1 -> "①"; 2 -> "②"; 3 -> "③"; 4 -> "④"; 5 -> "⑤"; 6 -> "⑥"
            else -> "(${stageCounter})"
        }
        return "▶ $num $pipelineName"
    }

    /** 节点输出摘要（股票类输出打印具体股票代码+名称；非股票类输出保持简短） */
    private fun summarizeOutput(output: Any?): String {
        return when (output) {
            null -> ""
            is String -> if (output.length > 48) output.take(48) + "..." else output
            is Number, is Boolean -> output.toString()
            is com.chin.stockanalysis.strategy.topology.core.StockPool ->
                summarizeStocks(output.stocks)
            is Map<*, *> -> {
                // 若 map 中含股票列表（pool/candidates/orders/leaders 等），打印具体股票
                val listKey = output.keys.filterIsInstance<String>()
                    .firstOrNull { it.contains("pool") || it.contains("stock") || it.contains("candidate") || it.contains("order") || it.contains("leader") }
                if (listKey != null) {
                    val lst = output[listKey]
                    if (lst is Collection<*>) summarizeStocks(lst.toList())
                    else listKey
                } else {
                    val msg = listOf("message", "summary", "direction", "text", "mode", "styleLabel")
                        .firstNotNullOfOrNull { k -> output[k] }
                    if (msg is String && msg.isNotBlank() && msg.length <= 60) msg
                    else "已完成 (${output.size} 项)"
                }
            }
            is Collection<*> -> summarizeStocks(output.toList())
            else -> {
                // data class 等自定义对象:提取 styleLabel=均衡震荡 这类短属性
                val s = output.toString()
                if (s.length <= 60) s
                else {
                    val pairs = Regex("(\\w+)=([^,)]{1,20})").findAll(s)
                        .map { "${it.groupValues[1]}=${it.groupValues[2]}" }
                        .filter { !it.contains("[") && !it.contains("(") }
                        .take(3).joinToString(", ")
                    if (pairs.isNotEmpty()) pairs else "已完成"
                }
            }
        }
    }

    /**
     * 把节点的股票流动明细 [StockFlowRecord] 格式化为「输入→过滤→输出」摘要。
     * 例：`输入12只→过滤4只(未入围Top10)→输出8只 [600123 大同煤业, ...] `
     */
    private fun formatFlowText(flow: StockFlowRecord?): String {
        if (flow == null) return ""
        val inN = flow.inputCount
        val outN = flow.outputCount
        var filtered = flow.filterCount
        if (filtered <= 0 && inN > outN && outN >= 0) filtered = inN - outN
        val reason = flow.filterReason
        val sb = StringBuilder()
        if (inN > 0) sb.append("输入${inN}只")
        if (filtered > 0) sb.append("→过滤${filtered}只${if (reason.isNotBlank()) "($reason)" else ""}")
        if (outN > 0) sb.append("→输出${outN}只")
        val outCodes = flow.outputCodes.take(5).joinToString(",")
        if (outCodes.isNotBlank()) sb.append(" [$outCodes]")
        return if (sb.isNotEmpty()) "$sb " else ""
    }

    /** 把股票列表转成 "code name" 文本（全部打印；超过 30 只时省略中间，末尾标注总数） */
    private fun summarizeStocks(items: List<*>): String {
        if (items.isEmpty()) return "空"
        val lines = items.mapNotNull { item ->
            when (item) {
                is com.chin.stockanalysis.stock.StockRealtime ->
                    "${item.code} ${item.name}"
                is Map<*, *> -> {
                    val code = item["code"] ?: item["stockCode"] ?: item["symbol"]
                    val name = item["name"] ?: item["stockName"]
                    if (code != null) "$code ${name ?: ""}".trim()
                    else null
                }
                is String -> item
                else -> Regex("(\\d{6})").find(item.toString())?.value ?: item.toString().take(20)
            }
        }
        return if (lines.size > 30) {
            lines.take(15).joinToString(", ") + " ... 共 ${items.size} 条"
        } else {
            lines.joinToString(", ")
        }
    }

    /**
     * 一键建仓指令已接收（工作台点击后立即回调，不等行情刷新先给出反馈）。
     * 由 QuantWorkbenchFragment.runQuickBuild 在点击瞬间对四个周期 Tab 同步调用。
     */
    open fun onQuickBuildReceived() {
        if (!::execLogPanel.isInitialized) return
        lifecycleScope.launch(Dispatchers.Main) {
            if (!isAdded) return@launch
            clearPipelineLog()
            stageCounter = 0
            lastPipelineName = ""
            appendLog("🚀 建仓指令已接收，正在准备行情数据...")
            appendLog("📅 交易日=${TradingDayPickerView.recentTradingDay().format(DATE_FMT)}")
            statusTv.text = "🔄 行情刷新中，任务排队中..."
            progressBar.visibility = View.VISIBLE
            ensureLogExpanded()
        }
    }

    /**
     * 创建标准单元格
     */
    protected fun createCell(
        text: String,
        widthDp: Int,
        colorHex: String,
        fontSize: Float,
        bold: Boolean = false
    ): TextView = TextView(requireContext()).apply {
        this.text = text
        textSize = fontSize
        setTextColor(Color.parseColor(colorHex))
        gravity = Gravity.CENTER
        layoutParams = LinearLayout.LayoutParams(dpToPx(widthDp), LinearLayout.LayoutParams.WRAP_CONTENT)
        setPadding(2, 4, 2, 4)
        if (bold) setTypeface(null, Typeface.BOLD)
    }

    /**
     * dp 转 px
     */
    protected fun dpToPx(dp: Int): Int =
        (dp * resources.displayMetrics.density + 0.5f).toInt()

    // ═══════════════════════════════════════════════════
    // 通用模板方法（子类可直接调用，消除重复代码）
    // ═══════════════════════════════════════════════════

    /**
     * 创建日期选择器行（日期标签 + 交易日选择器 + 仅主板开关 + 提示文字）
     * @param tipText 提示标签文字（如 "⚡ 持仓1天 | 最多3只"）
     * @param tipColor 提示文字颜色（默认橙色）
     * @param mainBoardDefault 仅主板开关默认值
     * @return Triple(行Layout, TradingDayPickerView, Switch)
     */
    protected fun createDatePickerRow(
        tipText: String,
        tipColor: String = "#E65100",
        mainBoardDefault: Boolean = true
    ): Triple<LinearLayout, TradingDayPickerView, android.widget.TextView> {
        val ctx = requireContext()
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(8, 6, 8, 6); setBackgroundColor(Color.WHITE)
        }
        val dateLabelTv = TextView(ctx).apply {
            text = "📅 交易日:"; textSize = 12f
            setTextColor(Color.parseColor("#333333")); setTypeface(null, Typeface.BOLD)
        }
        row.addView(dateLabelTv)
        val datePicker = TradingDayPickerView(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { marginStart = 4; marginEnd = 6 }
            onDateChanged = { d ->
                browsingDate = d
                val isNonTrading = d.dayOfWeek == java.time.DayOfWeek.SATURDAY ||
                    d.dayOfWeek == java.time.DayOfWeek.SUNDAY ||
                    d in TradingDayPickerView.CHINESE_HOLIDAYS
                dateLabelTv.text = if (isNonTrading) "📅 非交易日:" else "📅 交易日:"
            }
        }
        row.addView(datePicker)
        // 2026-11-13 用户口径：仅主板 由 Switch 改为与雷达一致的胶囊「仅主板 开/关」
        val mainBoardPill = com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.pillToggle(
            ctx, "仅主板", mainBoardDefault, "#37474F", "clear"
        ) { on -> applyMainBoardOnly(on) }
        val mainBoardPillRef = java.lang.ref.WeakReference(mainBoardPill)
        val unregPill = QuantWorkbenchState.observeMainBoard { on ->
            mainBoardPillRef.get()?.let {
                com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.paintPill(it, on, "仅主板", "#37474F", "clear")
            }
        }
        mainBoardPill.addOnAttachStateChangeListener(object : android.view.View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(v: android.view.View) {}
            override fun onViewDetachedFromWindow(v: android.view.View) { unregPill() }
        })
        row.addView(mainBoardPill)
        if (tipText.isNotBlank()) {
            row.addView(TextView(ctx).apply {
                text = tipText; textSize = 10f
                setTextColor(Color.parseColor(tipColor)); setPadding(8, 0, 0, 0)
            })
        }
        return Triple(row, datePicker, mainBoardPill)
    }

    /** 下拉刷新指示器（2026-11-09 用户需求③：股池各周期页统一 SwipeRefresh） */
    protected var swipeRefresh: androidx.swiperefreshlayout.widget.SwipeRefreshLayout? = null

    /**
     * 创建持仓显示区（SwipeRefresh + ScrollView + positionContainer）。
     * 2026-11-11 用户需求①：下拉 = 真正跑一次选股 DAG（与顶部「⟳ 刷新」同一条路径），
     * 而不是只重画持仓。切换页签本身绝不触发选股。
     */
    protected fun createContentScrollArea(): android.view.View {
        positionContainer = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setPadding(8, 4, 8, 4)
        }
        val sv = ScrollView(requireContext()).apply {
            isFillViewport = true
            isVerticalScrollBarEnabled = true
            addView(positionContainer)
        }
        val sr = androidx.swiperefreshlayout.widget.SwipeRefreshLayout(requireContext()).apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f)
            addView(sv, ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            setOnRefreshListener {
                // 下拉优先交给工作台统一调度四个周期；不在工作台内（如独立页）才退回刷持仓
                val handled = runCatching {
                    (parentFragment as? QuantWorkbenchFragment)?.onPullRefreshFromTab() ?: false
                }.getOrElse {
                    android.util.Log.w("QuantFragmentBase", "下拉刷新失败: ${it.message}")
                    false
                }
                if (!handled) {
                    runCatching { refreshPositions() }
                        .onFailure { android.util.Log.w("QuantFragmentBase", "下拉刷新失败: ${it.message}") }
                    postDelayed({ isRefreshing = false }, 1500)
                } else {
                    // DAG 正常完成由工作台 finishPullRefresh() 主动收起；异常时 20s 强制兜底
                    postDelayed({ isRefreshing = false }, 20_000)
                }
            }
        }
        swipeRefresh = sr
        return sr
    }

    /** 供工作台在选股 DAG 结束后收起本页下拉指示器（protected 字段跨类不可见，故开方法）。 */
    fun finishPullRefresh() {
        runCatching { swipeRefresh?.isRefreshing = false }
    }

    /** 添加分隔线 */
    protected fun addSeparator(topMargin: Int = 8) {
        rootLayout.addView(View(requireContext()).apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 1)
                .apply { this.topMargin = topMargin }
            setBackgroundColor(Color.parseColor("#DDDDDD"))
        })
    }

    /** 添加标题行 */
    protected fun addTitleRow(text: String, textSize: Float = 14f, textColor: String = "#1A1A2E") {
        rootLayout.addView(TextView(requireContext()).apply {
            this.text = text; this.textSize = textSize
            setTextColor(Color.parseColor(textColor)); setTypeface(null, Typeface.BOLD)
            setPadding(16, 12, 16, 6)
        })
    }

    /**
     * 标题 + 右侧按钮行（同一行）：标题居左，pipeline/报告 等按钮居右。
     * 2026-11-11 用户口径：pipeline 与 报告 应位于标题右侧，不要单独另起一行。
     */
    protected fun addTitleRowWithButtons(text: String, buttonRow: LinearLayout,
                                         textSize: Float = 14f, textColor: String = "#1A1A2E") {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dpToPx(16), dpToPx(10), dpToPx(8), dpToPx(6))
        }
        val title = TextView(requireContext()).apply {
            this.text = text; this.textSize = textSize
            setTextColor(Color.parseColor(textColor)); setTypeface(null, Typeface.BOLD)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        }
        row.addView(title)
        row.addView(buttonRow, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
            marginStart = dpToPx(8)
        })
        rootLayout.addView(row)
    }

    /**
     * ═══ 通用 DAG Pipeline 执行模板 ═══
     *
     * 短线/长线共用此方法，只需传入不同参数。
     *
     * @param holdingPeriod 持仓周期
     * @param useCaseId DAG useCase ID (如 "short_term", "short_term", "long_term")
     * @param orderType 订单类型 (如 "short_term", "shortterm", "long_term")
     * @param importDays 导入天数
     * @param titlePrefix 标题前缀 (如 "短线", "短线", "长线")
     * @param onComplete 完成后回调（如短线的 T+1 检查）
     * @param saveAsAiOnly 非交易时间一键建仓「仅选股」：跳过下单/持仓合并/换仓/拟合，仅保存 AI 精选
     */
    protected fun runDagPipeline(
        holdingPeriod: HoldingPeriod,
        useCaseId: String,
        orderType: String,
        importDays: Int,
        titlePrefix: String,
        onComplete: (() -> Unit)? = null,
        saveAsAiOnly: Boolean = false,
        seedStageOutputs: Map<String, Any?> = emptyMap(),
        parallelMode: Boolean = false
    ) {
        val eng = engine ?: return
        buildBtn.isEnabled = false; buildBtn.text = "⏳ 排队中..."
        progressBar.visibility = View.VISIBLE
        statusTv.text = "🔄 [DAG] ${titlePrefix} 等待执行..."

        // 一键建仓触发：清空旧日志，立即显示本次执行步骤
        clearPipelineLog()
        appendLog("🚀 ${titlePrefix} 建仓指令已接收，开始执行 DAG Pipeline...")
        // 交易日独立一行,随后打印各阶段 pipeline（公共研判 → 公共选股 → 周期专属 / 周期专属）
        appendLog("📅 交易日=${com.chin.stockanalysis.ui.TradingDayPickerView.recentTradingDay().format(DATE_FMT)}")
        appendLog(
            if (parallelMode) "  流程: 周期专属（市场公共研判已由工作台统一执行完成）"
            else "  流程: 公共研判 → 公共选股 → 周期专属"
        )

        val ctx = requireContext()
        // 挂接 DAG 节点详细日志：进入/退出每个 Node 时按板块打印输入/输出/被过滤股票（logcat）
        DagDetailLogger.ensureAttached(ctx)
        val body: suspend kotlinx.coroutines.CoroutineScope.() -> Unit = {
            val t0 = System.currentTimeMillis()
            // 预热板块/名称缓存，保证节点日志能按“板块 → 股票”分组展示
            try { DagDetailLogger.ensureCached(ctx) } catch (e: Exception) {}
            try {
                val today = TradingDayPickerView.recentTradingDay().format(DATE_FMT)
                val effectiveTradeDate = TradingDayPickerView.recentTradingDay(browsingDate).format(DATE_FMT)
                val strategies = eng.getEnabledStrategiesByPeriod(holdingPeriod)

                withContext(Dispatchers.Main) {
                    if (isAdded) {
                        statusTv.text = "🔄 [DAG] ${titlePrefix} Pipeline 执行中..."
                        buildBtn.text = "⏳ 执行中..."
                    }
                }

                val r = com.chin.stockanalysis.strategy.topology.xml.DagTradeExecutor.execute(
                    context = ctx,
                    useCaseId = useCaseId,
                    tradeDate = effectiveTradeDate,
                    today = today,
                    strategies = strategies,
                    orderType = orderType,
                    importDays = importDays,
                    onNodeProgress = { pipelineName, nodeName ->
                        lifecycleScope.launch(Dispatchers.Main) {
                            if (isAdded) {
                                statusTv.text = "🔄 [DAG] ${pipelineName} ${nodeName} 执行中..."
                                // 阶段标题：pipeline 切换时输出（公共研判 → 公共选股 → 周期专属），衔接流程
                                if (pipelineName != lastPipelineName) {
                                    lastPipelineName = pipelineName
                                    appendLog(stageTitleFor(pipelineName))
                                }
                                appendNodeLog("   ├─ $nodeName", "$pipelineName::$nodeName")
                            }
                        }
                    },
                    onNodeDone = { pipelineName, nodeName, output, flow ->
                        lifecycleScope.launch(Dispatchers.Main) {
                            if (isAdded) {
                                // 先显示板块、再显示具体股票：输出为股票集合时按板块分行
                                val codes = try { DagDetailLogger.extractStockCodes(output) } catch (e: Exception) { emptyList() }
                                val secLines = if (codes.isNotEmpty())
                                    try { DagDetailLogger.formatStockBySector(codes) } catch (e: Exception) { emptyList() }
                                else emptyList()
                                val base = "   ├─ $nodeName  ✅ ${formatFlowText(flow)}"
                                val nodeLine = if (secLines.isNotEmpty())
                                    base + "\n" + secLines.joinToString("\n")
                                else
                                    base + summarizeOutput(output)
                                replaceLastNodeLog(nodeLine, "$pipelineName::$nodeName")
                                // 2026-09-17 用户需求：月内机构买入检测命中 → view log
                                // 红色标注（🚨 前缀 → refreshLogView 红色；即使最终没买入也标注）
                                try {
                                    val ibrHits = (output as? org.json.JSONObject)?.optJSONArray("instBuyHits")
                                    if (ibrHits != null) {
                                        for (i in 0 until ibrHits.length()) {
                                            val h = ibrHits.optJSONObject(i) ?: continue
                                            val chg = h.optDouble("chg_ratio", 0.0)
                                            appendLog("🚨 [月内机构买入] ${h.optString("name")}(${h.optString("code")}) " +
                                                    "${h.optString("kind")}·${h.optString("holder")} 增持${if (chg >= 0) "+" else ""}%.1f%%（${h.optString("notice_date")}披露）"
                                                .format(chg))
                                        }
                                    }
                                } catch (_: Exception) {
                                }
                            }
                        }
                    },
                    saveAsAiOnly = saveAsAiOnly,
                    seedStageOutputs = seedStageOutputs
                )
                // 批量解析节点股票的本地名称（stock_basics），供节点详情展示 "名称(代码)"
                val allNodeCodes = r.nodeFlowDetails
                    .flatMap { it.inputCodes + it.outputCodes }
                    .distinct()
                val stockNameMap = if (allNodeCodes.isEmpty()) emptyMap()
                    else com.chin.stockanalysis.stock.database.StockDataCenter.getStockNames(allNodeCodes)
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    android.util.Log.i("QuantFragmentBase", "Pipeline 完成: selectedStocks=${r.selectedStocks.size} 只")
                    lastPickStocks = r.selectedStocks
                    // 结果区数据先落地（refine 的候选兜底会读它，基金链 selectedStocks 可能为空）
                    lastPickTechRows = r.pickTechRows
                    // 2026-09-26：APK 选股完成 → 自动精炼写入「apk 精选」(main) 账户
                    // （三周期 + ETF全行业 + ETF top10 的并集，按得分取前 3 / 最多 5 日 / 同票不重复）
                    try {
                        val cands = getLastPickCandidates()
                        if (cands.isNotEmpty()) {
                            // 周期/账户隔离：落到当前 fragment 的 accountId（周期页=ShortTermQuant 等；
                            // 空则回退 main，保持 ETF/埋伏等旧行为）。三周期各自的模拟买入不再混入持仓 tab。
                            //
                            // 2026-11-08 用户需求（基金）：这里原来是 fire-and-forget 的 IO 协程，
                            // 而下面 1542 行**立刻** refreshPositions() 读库 → 写库还没落地，
                            // 账户区（基金量化持仓）就渲染成空表。改成同步等待，写完再刷 UI。
                            withContext(Dispatchers.IO) {
                                SimulatedPickEngine.refine(ctx, accountId.ifEmpty { "main" }, "apk", cands)
                            }
                        }
                    } catch (e: Exception) {
                        android.util.Log.w("QuantFragmentBase", "apk 精选精炼失败: ${e.message}")
                    }
                    // 结果区「技术假设」表数据（Pipeline 已算好，UI 直接用；重启后按 DB 重建）
                    lastPickTechRows = r.pickTechRows
                    pickStockCodes = if (r.selectedStocks.isNotEmpty())
                        r.selectedStocks.map { it.first }.toSet() else emptySet()
                    android.util.Log.i("QuantFragmentBase", "lastPickStocks=${lastPickStocks.size}, pickStockCodes=$pickStockCodes")

                    // 2026-09-09：引擎已全量 DAG 化，标题去掉 [DAG] 前缀，避免与旧版/页签名重复造成“两套选股”观感
                    val dialogTitle = if (saveAsAiOnly) {
                        "${titlePrefix} 非交易时间选股结果（已保存 AI 精选）"
                    } else {
                        "${titlePrefix} DAG 流程"
                    }
                    showPipelineNodeDetails(dialogTitle, r, stockNameMap)
                    showPickResultSummary(dialogTitle, r, stockNameMap)

                    appendLog(
                        if (parallelMode)
                            "✅ ${titlePrefix} 周期专属 Pipeline 完成：选中 ${r.selectedStocks.size} 只"
                        else
                            "✅ ${titlePrefix} Pipeline 完成：选中 ${r.selectedStocks.size} 只 | 公共+周期 pipeline 执行结束"
                    )
                    // 🚨 趋势形态匹配：对选中股票做经典/复杂 K 线形态检测，命中红色高亮
                    logTrendPatternMatches(r.selectedStocks.map { it.first to it.second })
                    appendLog("⏱ ${titlePrefix} 总耗时: ${(System.currentTimeMillis() - t0) / 1000.0} 秒")
                    buildBtn.isEnabled = true; updateBuildButtonText()
                    progressBar.visibility = View.GONE
                    refreshPositions()
                    // 2026-11-14 用户需求：选股完成后提示当前闸门（科创50 空头 → 不建议新开仓）
                    notifyGateHint()
                }
                // 一键建仓批量会话：上报本周期选中结果（非批量期间 no-op）
                QuantWorkbenchState.onPeriodDone(titlePrefix, r.selectedStocks)
                onComplete?.invoke()
            } catch (e: Exception) {
                Log.e("QuantFragmentBase", "[DAG] ${titlePrefix} 执行异常", e)
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    val errorDetail = buildString {
                        appendLine("❌ Pipeline 执行异常")
                        appendLine("异常类型: ${e.javaClass.simpleName}")
                        appendLine("异常信息: ${e.message}")
                        val cause = e.cause
                        if (cause != null) {
                            appendLine("根因: ${cause.javaClass.simpleName}: ${cause.message}")
                        }
                        appendLine()
                        appendLine("可能原因：")
                        appendLine("  1. 数据不完整或格式异常")
                        appendLine("  2. 策略配置错误")
                        appendLine("  3. 内存不足")
                        appendLine()
                        appendLine("详细堆栈：")
                        appendLine(e.stackTraceToString().take(500))
                    }
                    showDialog("${titlePrefix} Pipeline 异常", errorDetail)
                    statusTv.text = "❌ [DAG] ${e.message?.take(40)}"
                    appendLog("❌ ${titlePrefix} Pipeline 异常：${e.message?.take(80)}")
                    appendLog("⏱ ${titlePrefix} 失败总耗时: ${(System.currentTimeMillis() - t0) / 1000.0} 秒")
                    buildBtn.isEnabled = true; updateBuildButtonText()
                    progressBar.visibility = View.GONE
                    // 一键建仓批量会话：失败也算该周期完成（避免聚合窗永远等不到）
                    QuantWorkbenchState.onPeriodDone(titlePrefix, emptyList())
                }
            }
        }
        if (parallelMode) {
            com.chin.stockanalysis.service.QuantTaskScheduler.submitParallel(ctx, titlePrefix, body)
        } else {
            com.chin.stockanalysis.service.QuantTaskScheduler.submit(ctx, titlePrefix, body)
        }
    }

    /**
     * ═══ 通用历史回溯测试模板 ═══
     *
     * 短线/长线共用此方法。
     *
     * @param holdingPeriod 持仓周期（null 表示使用所有启用策略）
     * @param tradingDays 回测天数
     * @param titlePrefix 标题前缀
     * @param extraInfo 额外信息行（如 "持仓: 1天 | 止损: -2%"）
     * @param periodKey 落库周期键（null 时按 holdingPeriod 推导：ShortTermQuant/MidTermQuant/LongTermQuant）
     */
    protected fun runHistoricalBacktrack(
        holdingPeriod: HoldingPeriod?,
        tradingDays: Int,
        titlePrefix: String,
        extraInfo: String = "",
        periodKey: String? = null
    ) {
        val eng = engine ?: return
        buildBtn.isEnabled = false; buildBtn.text = "⏳ 回溯中..."
        progressBar.visibility = View.VISIBLE
        statusTv.text = "${titlePrefix}回溯测试中..."
        appendLog("🔍 ${titlePrefix} 回溯测试开始（${tradingDays} 交易日）...")

        lifecycleScope.launch(Dispatchers.IO) {
            val t0 = System.currentTimeMillis()
            try {
                val strategies = if (holdingPeriod != null) {
                    eng.getEnabledStrategiesByPeriod(holdingPeriod)
                } else {
                    eng.getStrategies().filter { eng.isEnabled(it.id) }
                }
                if (strategies.isEmpty()) {
                    withContext(Dispatchers.Main) {
                        statusTv.text = "⚠️ 无${titlePrefix}策略可回测"
                        buildBtn.isEnabled = true; updateBuildButtonText()
                        progressBar.visibility = View.GONE
                    }
                    return@launch
                }

                val backtestEngine = com.chin.stockanalysis.strategy.backtest.HistoricalBacktestEngine(requireContext())
                val report = backtestEngine.runHistoricalBacktest(strategies, tradingDays = tradingDays)

                // P0: 回溯结果落库（按周期分别保存，供工作台统一对比 / Agent 跨周期分析）
                try {
                    val resolvedPeriodKey = periodKey ?: when (holdingPeriod) {
                        HoldingPeriod.SHORT -> "ShortTermQuant"
                        HoldingPeriod.MID -> "MidTermQuant"
                        HoldingPeriod.LONG -> "LongTermQuant"
                        null -> "ShortTermQuant"
                    }
                    val today = java.time.LocalDate.now().toString()
                    val entities = report.strategyReports.map { r ->
                        com.chin.stockanalysis.strategy.trade.StrategyTradeBacktestEntity(
                            periodKey = resolvedPeriodKey,
                            strategyId = r.strategyId,
                            strategyName = r.strategyName,
                            tradeDate = today,
                            totalDays = r.totalDays,
                            signalCount = r.totalBuys,
                            correctCount = r.correctBuys,
                            accuracy = r.buyAccuracy.toDouble(),
                            avgReturn = r.avgReturn,
                            maxGain = r.maxGain,
                            maxLoss = r.maxLoss
                        )
                    }
                    StockDatabase.getInstance(requireContext()).strategyTradeBacktestDao()
                        .insertAll(entities)
                    Log.i("QuantFragmentBase", "✅ ${titlePrefix}回溯结果已落库 ${entities.size} 条 (periodKey=$resolvedPeriodKey, date=$today)")
                } catch (e: Exception) {
                    Log.w("QuantFragmentBase", "${titlePrefix}回溯结果落库失败: ${e.message}")
                }

                val sb = StringBuilder()
                sb.appendLine("${titlePrefix}回溯测试报告 (${tradingDays}交易日)")
                if (extraInfo.isNotBlank()) sb.appendLine(extraInfo)
                sb.appendLine("期间: ${report.dateRange}")
                sb.appendLine()
                for (r in report.strategyReports) {
                    sb.appendLine("📋 ${r.strategyName}")
                    sb.appendLine("  交易日: ${r.totalDays} 天 | 买入信号: ${r.totalBuys} 次")
                    sb.appendLine("  买入准确率: ${"%.1f".format(r.buyAccuracy * 100)}% (${r.correctBuys}/${r.totalBuys})")
                    sb.appendLine("  平均净收益: ${"%.2f".format(r.avgReturn)}%（已扣交易成本0.3%）")
                    sb.appendLine("  最大盈利: ${"%.2f".format(r.maxGain)}% | 最大亏损: ${"%.2f".format(r.maxLoss)}%")
                    val distinct = r.dayDetails.flatMap { it.stocks }.toSet()
                    if (distinct.isNotEmpty()) {
                        sb.appendLine("  精选个股(去重 ${distinct.size} 只): ${distinct.joinToString(" / ")}")
                        sb.appendLine("  逐日明细:")
                        for (d in r.dayDetails) {
                            if (d.stocks.isNotEmpty())
                                sb.appendLine("    ${d.date}: ${d.stocks.joinToString(" ")}")
                        }
                    }
                    sb.appendLine()
                }

                withContext(Dispatchers.Main) {
                    showDialog("${titlePrefix}回溯报告", sb.toString())
                    statusTv.text = "✅ ${titlePrefix}回测完成"
                    appendLog("✅ ${titlePrefix} 回溯完成：${report.strategyReports.size} 个策略，结果已落库")
                    appendLog("⏱ ${titlePrefix} 回溯总耗时: ${(System.currentTimeMillis() - t0) / 1000.0} 秒")
                    buildBtn.isEnabled = true; updateBuildButtonText()
                    progressBar.visibility = View.GONE
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    statusTv.text = "❌ 回测失败: ${e.message?.take(40)}"
                    appendLog("❌ ${titlePrefix} 回溯失败：${e.message?.take(80)}")
                    appendLog("⏱ ${titlePrefix} 失败总耗时: ${(System.currentTimeMillis() - t0) / 1000.0} 秒")
                    buildBtn.isEnabled = true; updateBuildButtonText()
                    progressBar.visibility = View.GONE
                }
            }
        }
    }

    /**
     * ═══ 通用拟合参数报告模板 ═══
     *
     * 短线/中线共用此方法展示拟合参数报告。
     *
     * @param titlePrefix 标题前缀 (如 "短线", "中线")
     * @param periodLabel 周期标签 (如 "3日", 可选)
     */
    protected fun showFittingParamsReport(
        titlePrefix: String,
        periodLabel: String = ""
    ) {
        val eng = engine ?: return
        buildBtn.isEnabled = false; buildBtn.text = "⏳ 拟合中"
        progressBar.visibility = View.VISIBLE
        statusTv.text = "🔧 ${titlePrefix}拟合调优中${if (periodLabel.isNotBlank()) "（周期: $periodLabel）" else ""}..."

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                accountRows = try { loadAccountRows(db) } catch (_: Exception) { emptyList() }
                val te = StrategyFittingEngine(requireContext())
                val strategies = eng.getStrategies().filter { eng.isEnabled(it.id) }
                val recentDates = db.dailySnapshotDao().getAvailableDates(30).sorted()

                if (strategies.isNotEmpty() && recentDates.size >= 2) {
                    try {
                        te.autoFit(strategies, recentDates)
                    } catch (e: Exception) {
                        Log.w("QuantFragmentBase", "${titlePrefix}拟合失败（仍显示已有数据）: ${e.message}")
                    }
                }

                val sb = StringBuilder()
                sb.appendLine("🔧 ${titlePrefix}拟合参数${if (periodLabel.isNotBlank()) "（当前周期: $periodLabel）" else ""}")
                sb.appendLine()
                for (strategy in strategies) {
                    sb.appendLine("【${strategy.name}】")
                    val params = db.strategyTradeFittingParamDao().getRecentByStrategy(strategy.id, 50)
                    if (params.isEmpty()) {
                        sb.appendLine("  暂无拟合数据")
                    } else {
                        val byPeriod = params.groupBy { it.periodDays }
                        for ((period, items) in byPeriod) {
                            val best = items.maxByOrNull { it.accuracy }
                            val worst = items.minByOrNull { it.accuracy }
                            sb.appendLine("  [${period}日] ${items.size}条")
                            if (best != null) sb.appendLine("    最佳: 准确率${"%.2f".format(best.accuracy * 100)}% 平均收益${"%.2f".format(best.avgReturn)}%")
                            if (worst != null) sb.appendLine("    最差: 准确率${"%.2f".format(worst.accuracy * 100)}% 平均收益${"%.2f".format(worst.avgReturn)}%")
                        }
                    }
                    sb.appendLine()
                }
                withContext(Dispatchers.Main) {
                    showDialog("${titlePrefix}拟合参数", sb.toString())
                    statusTv.text = "✅ 拟合完成: ${strategies.size} 个策略"
                    buildBtn.isEnabled = true; updateBuildButtonText()
                    progressBar.visibility = View.GONE
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    statusTv.text = "❌ 拟合失败: ${e.message?.take(30)}"
                    buildBtn.isEnabled = true; updateBuildButtonText()
                    progressBar.visibility = View.GONE
                }
            }
        }
    }

    // ═══════════════════════════════════════════════════
    // ═══════════════════════════════════════════════════
    // 买卖评估（整合做T + 卖出）
    // ═══════════════════════════════════════════════════

    /** 子类可在"基本面检查"后插入额外菜单项（保持菜单结构统一） */
    protected open fun getExtraEvalMenuItems(): List<Pair<String, () -> Unit>> = emptyList()

    /**
     * 外部入口（账户页工具条「💰买卖评估」，2026-11-01）：弹出同一个评估菜单。
     * 内部一律走子类的 showTradeEvaluationMenu，保证与选股工作台口径一致。
     */
    fun openTradeEvalMenu(anchor: View) {
        try {
            showTradeEvaluationMenu(anchor)
        } catch (e: Exception) {
            android.util.Log.w("QuantBase", "买卖评估菜单打开失败: ${e.message}")
            android.widget.Toast.makeText(requireContext(), "买卖评估打开失败: ${e.message}",
                android.widget.Toast.LENGTH_SHORT).show()
        }
    }

    /** 买卖评估菜单：统一选项 + 基本面检查 + AI 咨询（居中 Dialog） */
    protected open fun showTradeEvaluationMenu(anchor: View) {
        // 2026-10-10 用户需求「彻底干脆」：做T信号/卖出评估 已提升为工作台顶部全局按钮，
        // 从周期页买卖评估菜单移除（不再重复）；买入评估/解套方案 仍留本菜单。
        val items = mutableListOf(
            "🔓 解套方案",
            "📈 买入评估",
            "💎 基本面检查",
            "🤖 AI 咨询"
        )
        val handlers = mutableListOf<() -> Unit>(
            { showUnwindPlan() },
            { showBuyEvaluation() },
            { checkFundamentalHealth() },
            { askAiForTradeAdvice() }
        )
        // 子类扩展项（如短线的 T+1 卖出检查）
        getExtraEvalMenuItems().forEach { (label, action) ->
            items.add(label); handlers.add(action)
        }
        items.add("📊 卖出绩效"); handlers.add({ showSellPerformance() })
        items.add("⚡ 执行卖出"); handlers.add({ executeAutoSell() })

        val titleView = buildEvalTitleView("💰 买卖评估")
        AlertDialog.Builder(requireContext())
            .setCustomTitle(titleView)
            .setItems(items.toTypedArray()) { _, which ->
                handlers.getOrNull(which)?.invoke()
            }
            .setNegativeButton("关闭", null)
            .show()
    }

    /**
     * 跳转 AI 对话并自动拼接当前周期持仓+选股指令模板（UI-P1-3）：
     * 异步加载当前周期持仓与最近选股，生成"帮我分析..."指令后经
     * MainActivity.switchToChatAndSend 发送，减少用户手动输入股票代码。
     */
    protected fun askAiForTradeAdvice() {
        val act = activity
        // 2026-12-17：对话改弹窗，任意 FragmentActivity 都能弹（不再限定 MainActivity）
        if (act !is androidx.fragment.app.FragmentActivity) {
            Toast.makeText(requireContext(), "当前页面无法打开 AI 咨询", Toast.LENGTH_SHORT).show()
            return
        }
        val periodTitle = if (positionTitlePrefix.isNotEmpty()) positionTitlePrefix else getQuantType()
        progressBar.visibility = View.VISIBLE
        statusTv.text = "🤖 正在生成 AI 咨询指令..."
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val period = orderTypePeriod(getQuantType())
                val holdings = db.strategyTradeOrderDao().getRecent(500)
                    .filter {
                        orderTypePeriod(it.orderType) == period &&
                            (it.status == "BUYING" || it.status == "PENDING")
                    }
                    .sortedByDescending { it.tradeDate }
                    .take(10)

                val prompt = buildString {
                    append("请帮我分析当前$periodTitle 持仓与选股情况：")
                    appendLine()
                    if (holdings.isNotEmpty()) {
                        appendLine("【持仓】")
                        holdings.forEach {
                            appendLine("- ${it.stockName}(${it.stockCode}) 成本${it.buyPrice} 数量${it.quantity}")
                        }
                    } else {
                        appendLine("【持仓】当前无持仓")
                    }
                    if (lastPickStocks.isNotEmpty()) {
                        appendLine("【今日选股】")
                        lastPickStocks.take(10).forEach { (code, name, score) ->
                            appendLine("- $name($code) 评分$score")
                        }
                    }
                    append("请结合实时行情给出加仓、减仓、做T操作建议。")
                }

                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    progressBar.visibility = View.GONE
                    statusTv.text = "✅ AI 指令已发送"
                    com.chin.stockanalysis.ui.AiChatLauncher.open(act, prompt)
                }
            } catch (e: Exception) {
                Log.w(TAG, "askAiForTradeAdvice 失败: ${e.message}")
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    progressBar.visibility = View.GONE
                    statusTv.text = "❌ AI 指令生成失败: ${e.message?.take(30)}"
                    Toast.makeText(requireContext(), "AI 咨询失败: ${e.message?.take(30)}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    /** 构建标题视图：标题文字 + 🔄 刷新按钮 */
    private fun buildEvalTitleView(title: String): android.view.View {
        val layout = android.widget.LinearLayout(requireContext()).apply {
            orientation = android.widget.LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(48, 32, 48, 16)
        }
        layout.addView(android.widget.TextView(requireContext()).apply {
            text = title; textSize = 18f
            setTextColor(Color.parseColor("#222222"))
            setTypeface(null, android.graphics.Typeface.BOLD)
            layoutParams = android.widget.LinearLayout.LayoutParams(
                0, android.widget.LinearLayout.LayoutParams.WRAP_CONTENT, 1f
            )
        })
        layout.addView(android.widget.TextView(requireContext()).apply {
            text = "🔄"; textSize = 20f
            setPadding(16, 0, 0, 0)
            isClickable = true; isFocusable = true
            setOnClickListener { runAllEvaluations() }
        })
        return layout
    }

    /** 一键执行所有评估功能 */
    protected fun runAllEvaluations() {
        progressBar.visibility = View.VISIBLE
        statusTv.text = "🚀 一键执行全部评估..."
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                // 1. 做T信号
                withContext(Dispatchers.Main) { statusTv.text = "🔄 正在生成做T信号..." }
                try { showTTradeMenu() } catch (_: Exception) {}

                // 2. 卖出评估
                withContext(Dispatchers.Main) { statusTv.text = "💰 正在卖出评估..." }
                delay(500)
                try { runAutoSellEvaluation() } catch (_: Exception) {}

                // 3. 买入评估
                withContext(Dispatchers.Main) { statusTv.text = "📈 正在买入评估..." }
                delay(500)
                try { showBuyEvaluation() } catch (_: Exception) {}

                // 4. 基本面检查
                withContext(Dispatchers.Main) { statusTv.text = "💎 正在基本面检查..." }
                delay(500)
                try { checkFundamentalHealth() } catch (_: Exception) {}

                withContext(Dispatchers.Main) {
                    statusTv.text = "✅ 全部评估完成"
                    progressBar.visibility = View.GONE
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    statusTv.text = "❌ 评估失败: ${e.message?.take(30)}"
                    progressBar.visibility = View.GONE
                }
            }
        }
    }

    /** 综合评估数据载体：做T信号 + 统计 + 被套解套方案（2026-10-10） */
    private data class TTradeEvalData(
        val signals: List<TTradeSignal>,
        val stats: TTradeStats,
        val recStats: RecommendationStats,
        val unwindPlans: List<Pair<RealPositionEntity, PositionUnwindAnalyzer.UnwindPlan>>
    )

    /** 是否交易日（周一到周五；简化不含法定节假日）。非交易日解套用离线价 pos.currentPrice。 */
    private fun isTradingDay(): Boolean {
        val d = java.util.Calendar.getInstance().get(java.util.Calendar.DAY_OF_WEEK)
        return d != java.util.Calendar.SATURDAY && d != java.util.Calendar.SUNDAY
    }

    /** 取单只实时价（仅交易日调用；非交易日返回 null → 走离线 pos.currentPrice）。 */
    // 2026-10-10 解套取价统一走 DataModes.resolveRealtime（LIVE=券商实时价, BACKTEST=最新K收盘）
    private suspend fun fetchRealtimeFor(code: String): com.chin.stockanalysis.stock.StockRealtime? =
        withContext(Dispatchers.IO) {
            runCatching {
                val latest = StockDatabase.getInstance(requireContext())
                    .dailySnapshotDao().getByCode(code, 1).sortedBy { it.date }.lastOrNull()
                DataModes.resolveRealtime(code, latest?.close ?: 0.0, latest?.volume ?: 0L)
            }.getOrNull()
        }

    /** 解套方案：扫描所有活跃实仓，对被套持仓跑 PositionUnwindAnalyzer 并汇总（2026-10-10） */
    protected fun showUnwindPlan() {
        val db = StockDatabase.getInstance(requireContext())
        progressBar.visibility = View.VISIBLE
        statusTv.text = "🔓 正在分析被套持仓解套方案..."
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val ctx = requireContext().applicationContext
                val positions = db.realPositionDao().getAllActive()
                    .filter {
                        it.quantity > 0 && it.avgBuyPrice > 0 &&
                            it.avgBuyPrice > (it.currentPrice.takeIf { p -> p > 0 } ?: 0.0)
                    }
                val plans = mutableListOf<Pair<RealPositionEntity, PositionUnwindAnalyzer.UnwindPlan>>()
                for (pos in positions) {
                    try {
                        val snaps = db.dailySnapshotDao().getByCode(pos.stockCode, 60).sortedBy { it.date }
                        val rt = if (isTradingDay()) fetchRealtimeFor(pos.stockCode) else null
                        val plan = PositionUnwindAnalyzer.analyze(ctx, pos, snaps, rt)
                        if (plan != null) plans.add(pos to plan)
                    } catch (_: Exception) { /* 单票失败跳过 */ }
                }
                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    if (plans.isEmpty()) {
                        statusTv.text = "✅ 无被套持仓，无需解套"
                        showDialog(
                            "🔓 解套方案",
                            "当前没有处于被套状态的持仓，无需解套方案。\n（若刚买入即被套但现价未刷新，请先刷新行情）"
                        )
                        return@withContext
                    }
                    val sb = StringBuilder()
                    sb.appendLine("🔓 解套方案（被套 ${plans.size} 只）")
                    sb.appendLine("原则：下跌途中禁止补仓，止跌后才补仓/做T降成本")
                    sb.appendLine()
                    for ((pos, plan) in plans) {
                        sb.appendLine("• ${pos.stockName}(${pos.stockCode}) ${plan.state}")
                        sb.appendLine("  套牢${"%.1f".format(plan.lossPct)}% | 支撑${"%.2f".format(plan.support)}")
                        sb.appendLine("  ${plan.summary}")
                        sb.appendLine()
                    }
                    statusTv.text = "🔓 解套方案: ${plans.size} 只被套"
                    showDialog("🔓 解套方案", sb.toString())
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "❌ 解套分析失败: ${e.message?.take(40)}"
                }
            }
        }
    }

    /** 综合评估对话框：同时显示做T信号和卖出评估 */
    protected fun showTradeEvaluationDialog() {
        val periodType = getQuantType()
        val eng = engine ?: return
        progressBar.visibility = View.VISIBLE
        statusTv.text = "正在载入综合评估..."

        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val tEngine = TTradeEngine(requireContext())
                val appCtx = requireContext().applicationContext

                // ═══ 并行载入做T信号和卖出评估 ═══
                val tTradeDeferred = async {
                    try {
                        val holdingOrders = db.strategyTradeOrderDao().getRecent(500)
                            .filter { (it.status == "BUYING" || it.status == "PENDING") && it.orderType == periodType }
                        val allSignals = mutableListOf<TTradeSignal>()
                        for (order in holdingOrders) {
                            allSignals.addAll(tEngine.generateSignals(order.stockCode, order.quantity, periodType))
                        }
                        val realPositions = db.realPositionDao().getAllActive()
                        for (pos in realPositions) {
                            if (pos.quantity <= 0) continue
                            allSignals.addAll(tEngine.generateSignals(pos.stockCode, pos.quantity, "RealPosition"))
                        }
                        // ── 被套持仓解套方案：挂接到做T信号（2026-10-10）──
                        val unwindPlans = mutableListOf<Pair<RealPositionEntity, PositionUnwindAnalyzer.UnwindPlan>>()
                        val ctxUnwind = requireContext().applicationContext
                        for (pos in realPositions) {
                            if (pos.quantity <= 0 || pos.avgBuyPrice <= 0) continue
                            if (pos.avgBuyPrice <= (pos.currentPrice.takeIf { it > 0 } ?: continue)) continue
                            try {
                                val snaps = db.dailySnapshotDao().getByCode(pos.stockCode, 60).sortedBy { it.date }
                                val rt = if (isTradingDay()) fetchRealtimeFor(pos.stockCode) else null
                                val plan = PositionUnwindAnalyzer.analyze(ctxUnwind, pos, snaps, rt)
                                if (plan != null) unwindPlans.add(pos to plan)
                            } catch (_: Exception) { /* 单票解套失败不阻塞整体 */ }
                        }
                        val stats = tEngine.getTTradeStats(periodType)
                        val recStats = tEngine.getRecommendationStats()
                        TTradeEvalData(allSignals, stats, recStats, unwindPlans)
                    } catch (e: Exception) {
                        Log.w("QuantBase", "做T数据载入失败: ${e.message}")
                        null
                    }
                }

                val sellDeferred = async {
                    try {
                        val strategies = eng.getStrategies().filter { eng.isEnabled(it.id) }
                        val sellEngine = AutoSellEngine(appCtx)
                        sellEngine.evaluateAll(strategies, buildFittedSellConfig(appCtx, browsingDate.format(DATE_FMT)))
                            .filter { it.order.orderType == getQuantType() }
                    } catch (e: Exception) {
                        Log.w("QuantBase", "卖出评估载入失败: ${e.message}")
                        null
                    }
                }

                val tTradeData = tTradeDeferred.await()
                val sellDecisions = sellDeferred.await()
                sellDecisionsCache = sellDecisions ?: emptyList()

                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "📈 评估载入完成"
                    buildEvaluationTabbedDialog(tTradeData, sellDecisions)
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "❌ 评估载入失败: ${e.message?.take(40)}"
                    android.widget.Toast.makeText(requireContext(), "评估载入失败: ${e.message}", android.widget.Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    /** 构建综合评估 Tabbed 对话框 */
    private fun buildEvaluationTabbedDialog(
        tTradeData: TTradeEvalData?,
        sellDecisions: List<AutoSellEngine.SellDecision>?
    ) {
        val dialog = android.app.AlertDialog.Builder(requireContext())
            .setTitle("📈 买卖综合评估")
            .create()

        val container = android.widget.LinearLayout(requireContext()).apply {
            orientation = android.widget.LinearLayout.VERTICAL
            setPadding(16, 8, 16, 8)
        }

        // ── Tab 按钮行 ──
        val tabRow = android.widget.LinearLayout(requireContext()).apply {
            orientation = android.widget.LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
        }
        val contentFrame = android.widget.FrameLayout(requireContext())

        val tTabBtn = android.widget.Button(requireContext()).apply {
            text = "🔄 做T信号"
            textSize = 12f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#BF360C"))
            setMinWidth(0); setMinimumWidth(0)
            layoutParams = android.widget.LinearLayout.LayoutParams(0, dpToPx(30), 1f).apply { marginEnd = 4 }
        }
        val sTabBtn = android.widget.Button(requireContext()).apply {
            text = "💰 卖出评估"
            textSize = 12f
            setTextColor(Color.parseColor("#BF360C"))
            setBackgroundColor(Color.parseColor("#E0E0E0"))
            setMinWidth(0); setMinimumWidth(0)
            layoutParams = android.widget.LinearLayout.LayoutParams(0, dpToPx(30), 1f)
        }
        tabRow.addView(tTabBtn)
        tabRow.addView(sTabBtn)
        container.addView(tabRow)
        container.addView(contentFrame)

        // ── 做T Tab 内容 ──
        val tScroll = android.widget.ScrollView(requireContext())
        val tContent = android.widget.LinearLayout(requireContext()).apply {
            orientation = android.widget.LinearLayout.VERTICAL
            setPadding(0, 8, 0, 8)
        }
        tScroll.addView(tContent)

        if (tTradeData != null) {
            val (signals, stats, recStats, unwindPlans) = tTradeData
            // 统计摘要
            tContent.addView(makeInfoCard("做T统计", buildString {
                appendLine("总盈亏: ${"%.2f".format(stats.totalProfit)}  |  胜率: ${"%.1f".format(stats.winRate * 100)}%")
                appendLine("完成交易: ${stats.totalTrades}  |  待处理: ${recStats.todayPending}")
            }))
            // 信号列表
            if (signals.isEmpty()) {
                tContent.addView(makeInfoCard("提示", "暂无做T信号。系统会根据支撑/阻力位+RSI+量能+K线形态自动生成建议。"))
            } else {
                // 趋势预警
                val rising = signals.filter { it.trendDirection.contains("上升") || it.trendDirection.contains("准备上升") }
                val falling = signals.filter { it.trendDirection.contains("下跌") || it.trendDirection.contains("准备下跌") }
                if (rising.isNotEmpty() || falling.isNotEmpty()) {
                    val alertText = buildString {
                        if (rising.isNotEmpty()) appendLine("⚡ 准备上升: ${rising.joinToString { it.stockCode }}")
                        if (falling.isNotEmpty()) appendLine("⚡ 准备下跌: ${falling.joinToString { it.stockCode }}")
                    }
                    tContent.addView(makeInfoCard("趋势预警", alertText.trim()))
                }
                for (signal in signals.take(10)) {
                    val trendIcon = when {
                        signal.trendDirection.contains("上升") -> "📈"
                        signal.trendDirection.contains("下跌") -> "📉"
                        else -> "➡️"
                    }
                    val trendInfo = if (signal.trendDirection.isNotEmpty())
                        "$trendIcon ${signal.trendDirection} | 置信度${signal.confidence}%\n" else ""
                    val rsiInfo = if (signal.rsi != 50.0 || signal.volumeRatio != 1.0)
                        "RSI:${"%.0f".format(signal.rsi)} 量比:${"%.1f".format(signal.volumeRatio)}" +
                        if (signal.patternName.isNotEmpty()) " 形态:${signal.patternName}" else ""
                        else ""
                    val rsiFull = if (rsiInfo.isNotEmpty()) "$rsiInfo\n" else ""

                    tContent.addView(makeInfoCard(
                        "${signal.signalType.label} ${signal.stockCode}",
                        "${trendInfo}${rsiFull}建议价: ${"%.2f".format(signal.suggestedPrice)} → 目标: ${"%.2f".format(signal.targetPrice)}\n" +
                        "数量: ${signal.quantity}股  |  预期收益: ${"%.2f".format(signal.expectedProfitPct)}%\n${signal.reason}"
                    ))
                }
                // ── 解套方案（被套持仓）──
                if (unwindPlans.isNotEmpty()) {
                    tContent.addView(makeInfoCard(
                        "🔓 解套方案（被套 ${unwindPlans.size} 只）",
                        "下跌中禁止补仓，止跌后才设计补仓/做T降成本方案"
                    ))
                    for ((pos, plan) in unwindPlans) {
                        tContent.addView(makeInfoCard(
                            "🔓 ${pos.stockName}(${pos.stockCode}) ${plan.state}",
                            "套牢${"%.1f".format(plan.lossPct)}% | 支撑${"%.2f".format(plan.support)}\n${plan.summary}"
                        ))
                    }
                }
            }
        } else {
            tContent.addView(makeInfoCard("错误", "做T数据载入失败"))
        }

        // ── 卖出 Tab 内容 ──
        val sScroll = android.widget.ScrollView(requireContext())
        val sContent = android.widget.LinearLayout(requireContext()).apply {
            orientation = android.widget.LinearLayout.VERTICAL
            setPadding(0, 8, 0, 8)
        }
        sScroll.addView(sContent)

        if (sellDecisions != null) {
            val shouldSell = sellDecisions.filter { it.shouldSell }
            val holding = sellDecisions.filter { !it.shouldSell }
            sContent.addView(makeInfoCard("卖出摘要", "持仓: ${sellDecisions.size}  |  触发卖出: ${shouldSell.size}  |  继续持有: ${holding.size}"))

            if (shouldSell.isEmpty()) {
                sContent.addView(makeInfoCard("✅ 好消息", "所有持仓暂无卖出信号，建议继续持有。"))
            } else {
                for (d in shouldSell.sortedByDescending { it.urgency }) {
                    val emoji = if (d.urgency >= 9) "🚨" else if (d.urgency >= 7) "⚠️" else "📢"
                    sContent.addView(makeInfoCard(
                        "$emoji ${d.order.stockCode} — ${d.strategy}",
                        "盈亏: ${"%.2f".format(d.profitPct)}%  |  卖出比例: ${"%.0f".format(d.sellRatio * 100)}%\n" +
                        "紧急度: ${d.urgency}/10  |  ${d.reason}"
                    ))
                }
            }
            for (d in holding.take(5)) {
                sContent.addView(makeInfoCard(
                    "✅ 持有 ${d.order.stockCode}",
                    "盈亏: ${"%.2f".format(d.profitPct)}%  |  ${d.reason}"
                ))
            }
        } else {
            sContent.addView(makeInfoCard("错误", "卖出评估数据载入失败"))
        }

        // ── Tab 切换逻辑 ──
        fun showTTab() {
            tTabBtn.setTextColor(Color.WHITE); tTabBtn.setBackgroundColor(Color.parseColor("#BF360C"))
            sTabBtn.setTextColor(Color.parseColor("#BF360C")); sTabBtn.setBackgroundColor(Color.parseColor("#E0E0E0"))
            contentFrame.removeAllViews()
            contentFrame.addView(tScroll)
        }
        fun showSTab() {
            sTabBtn.setTextColor(Color.WHITE); sTabBtn.setBackgroundColor(Color.parseColor("#00897B"))
            tTabBtn.setTextColor(Color.parseColor("#00897B")); tTabBtn.setBackgroundColor(Color.parseColor("#E0E0E0"))
            contentFrame.removeAllViews()
            contentFrame.addView(sScroll)
        }
        tTabBtn.setOnClickListener { showTTab() }
        sTabBtn.setOnClickListener { showSTab() }
        showTTab() // 默认显示做T

        dialog.setView(container)
        dialog.setButton(android.app.AlertDialog.BUTTON_NEUTRAL, "关闭") { _, _ -> }
        dialog.show()
    }

    /**
     * 工作台「买卖」视图内联渲染：复用综合评估（做T信号 + 卖出评估 + 解套）计算，
     * 结果直接绘入 container（不弹窗），2026-10-10。
     * 用户点「买卖」切到该视图时立即调用，自动运行并在 view 内显示。
     */
    fun renderTradeEvaluationInline(container: ViewGroup) {
        val periodType = getQuantType()
        container.removeAllViews()
        container.addView(TextView(requireContext()).apply {
            text = "⏳ 正在计算做T信号 / 卖出评估 / 解套..."; textSize = 12f
            setTextColor(Color.parseColor("#666666")); setPadding(16, 16, 16, 16)
        })
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val tEngine = TTradeEngine(requireContext())
                val appCtx = requireContext().applicationContext
                val tTradeDeferred = async {
                    try {
                        val holdingOrders = db.strategyTradeOrderDao().getRecent(500)
                            .filter { (it.status == "BUYING" || it.status == "PENDING") && it.orderType == periodType }
                        val allSignals = mutableListOf<TTradeSignal>()
                        for (order in holdingOrders) {
                            allSignals.addAll(tEngine.generateSignals(order.stockCode, order.quantity, periodType))
                        }
                        val realPositions = db.realPositionDao().getAllActive()
                        for (pos in realPositions) {
                            if (pos.quantity <= 0) continue
                            allSignals.addAll(tEngine.generateSignals(pos.stockCode, pos.quantity, "RealPosition"))
                        }
                        val unwindPlans = mutableListOf<Pair<RealPositionEntity, PositionUnwindAnalyzer.UnwindPlan>>()
                        val ctxUnwind = requireContext().applicationContext
                        for (pos in realPositions) {
                            if (pos.quantity <= 0 || pos.avgBuyPrice <= 0) continue
                            if (pos.avgBuyPrice <= (pos.currentPrice.takeIf { it > 0 } ?: continue)) continue
                            try {
                                val snaps = db.dailySnapshotDao().getByCode(pos.stockCode, 60).sortedBy { it.date }
                                val rt = if (isTradingDay()) fetchRealtimeFor(pos.stockCode) else null
                                val plan = PositionUnwindAnalyzer.analyze(ctxUnwind, pos, snaps, rt)
                                if (plan != null) unwindPlans.add(pos to plan)
                            } catch (_: Exception) { /* 单票解套失败不阻塞整体 */ }
                        }
                        val stats = tEngine.getTTradeStats(periodType)
                        val recStats = tEngine.getRecommendationStats()
                        TTradeEvalData(allSignals, stats, recStats, unwindPlans)
                    } catch (e: Exception) {
                        Log.w("QuantBase", "做T数据载入失败: ${e.message}")
                        null
                    }
                }
                val sellDeferred = async {
                    try {
                        val strategies = engine?.getStrategies()?.filter { engine!!.isEnabled(it.id) } ?: emptyList()
                        val sellEngine = AutoSellEngine(appCtx)
                        sellEngine.evaluateAll(strategies, buildFittedSellConfig(appCtx, browsingDate.format(DATE_FMT)))
                            .filter { it.order.orderType == getQuantType() }
                    } catch (e: Exception) {
                        Log.w("QuantBase", "卖出评估载入失败: ${e.message}")
                        null
                    }
                }
                val tTradeData = tTradeDeferred.await()
                val sellDecisions = sellDeferred.await()
                withContext(Dispatchers.Main) {
                    populateInlineEvaluation(container, tTradeData, sellDecisions, drawUnwind = false)
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    container.removeAllViews()
                    container.addView(TextView(requireContext()).apply {
                        text = "❌ 评估失败: ${e.message?.take(40)}"; textSize = 12f
                        setTextColor(Color.parseColor("#C62828")); setPadding(16, 16, 16, 16)
                    })
                }
            }
        }
    }

    /**
     * 工作台「解套」视图内联渲染：仅计算并展示被套持仓解套方案（2026-10-11，从买卖视图拆分）。
     */
    fun renderUnwindInline(container: ViewGroup) {
        container.removeAllViews()
        // 2026-10-11 用户需求：解套视图增加「重新执行」按钮（与做T 视图一致，可单独重跑解套分析）
        val header = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(16, 8, 16, 8)
        }
        header.addView(TextView(requireContext()).apply {
            text = "🔄 重新执行"; textSize = 12f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(dp(14), dp(8), dp(14), dp(8))
            background = GradientDrawable().apply { setColor(Color.parseColor("#00838F")); cornerRadius = dp(6).toFloat() }
            isClickable = true
            setOnClickListener { renderUnwindInline(container) }
        })
        container.addView(header)
        val content = FrameLayout(requireContext()).apply { id = View.generateViewId() }
        container.addView(content, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        content.addView(TextView(requireContext()).apply {
            text = "⏳ 正在分析被套持仓解套方案..."; textSize = 12f
            setTextColor(Color.parseColor("#666666")); setPadding(16, 16, 16, 16)
        })
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val tEngine = TTradeEngine(requireContext())
                val appCtx = requireContext().applicationContext
                val realPositions = db.realPositionDao().getAllActive()
                val unwindPlans = mutableListOf<Pair<RealPositionEntity, PositionUnwindAnalyzer.UnwindPlan>>()
                for (pos in realPositions) {
                    if (pos.quantity <= 0 || pos.avgBuyPrice <= 0) continue
                    if (pos.avgBuyPrice <= (pos.currentPrice.takeIf { it > 0 } ?: continue)) continue
                    try {
                        val snaps = db.dailySnapshotDao().getByCode(pos.stockCode, 60).sortedBy { it.date }
                        val rt = if (isTradingDay()) fetchRealtimeFor(pos.stockCode) else null
                        val plan = PositionUnwindAnalyzer.analyze(appCtx, pos, snaps, rt)
                        if (plan != null) unwindPlans.add(pos to plan)
                    } catch (_: Exception) { /* 单票解套失败不阻塞整体 */ }
                }
                val stats = tEngine.getTTradeStats(getQuantType())
                val recStats = tEngine.getRecommendationStats()
                val data = TTradeEvalData(emptyList(), stats, recStats, unwindPlans)
                withContext(Dispatchers.Main) {
                    content.removeAllViews()
                    populateInlineEvaluation(content, data, null, drawT = false, drawSell = false, drawUnwind = true)
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    content.removeAllViews()
                    content.addView(TextView(requireContext()).apply {
                        text = "❌ 解套分析失败: ${e.message?.take(40)}"; textSize = 12f
                        setTextColor(Color.parseColor("#C62828")); setPadding(16, 16, 16, 16)
                    })
                }
            }
        }
    }

    /**
     * 做T tab 的「模拟跟随」卡片（2026-10-11）：按当前做T信号记账（不改变真实持仓），次日点「结算」统计盈亏。
     */
    private fun dp(v: Int): Int = (v * resources.displayMetrics.density + 0.5f).toInt()

    private fun buildSimFollowCard(tTradeData: TTradeEvalData?): LinearLayout {
        val ctx = requireContext()
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F3E5F5"))
            setPadding(dp(10), dp(8), dp(10), dp(8))
            val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            lp.setMargins(0, dp(8), 0, 0); layoutParams = lp
        }
        val summary = TextView(ctx).apply {
            text = "🤖 模拟跟随：按当前做T信号记账（不改变真实持仓），次日点「结算」统计盈亏。"
            textSize = 11f; setTextColor(Color.parseColor("#555555")); setPadding(0, 0, 0, dp(4))
        }
        card.addView(summary)
        val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        val followBtn = TextView(ctx).apply {
            text = "🤖 模拟跟随"; textSize = 11f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(dp(12), dp(6), dp(12), dp(6))
            background = android.graphics.drawable.GradientDrawable().apply { setColor(Color.parseColor("#6A1B9A")); cornerRadius = dp(6).toFloat() }
            isClickable = true
        }
        val settleBtn = TextView(ctx).apply {
            text = "📊 结算模拟"; textSize = 11f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(dp(12), dp(6), dp(12), dp(6))
            background = android.graphics.drawable.GradientDrawable().apply { setColor(Color.parseColor("#00838F")); cornerRadius = dp(6).toFloat() }
            isClickable = true
        }
        row.addView(followBtn, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { rightMargin = dp(8) })
        row.addView(settleBtn)
        card.addView(row)
        val engine = TTradeEngine(ctx)
        followBtn.setOnClickListener {
            val sigs = tTradeData?.signals ?: emptyList()
            if (sigs.isEmpty()) { summary.text = "当前无做T信号可跟随。"; return@setOnClickListener }
            viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                var n = 0
                for (s in sigs) if (engine.simulateFollowTTrade(s) > 0) n++
                val txt = engine.getSimSummary()
                withContext(Dispatchers.Main) { summary.text = "已记录 $n 条模拟跟随腿。\n$txt" }
            }
        }
        settleBtn.setOnClickListener {
            viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                val (cnt, pct) = engine.settleSimFollows()
                val txt = engine.getSimSummary()
                withContext(Dispatchers.Main) { summary.text = "结算 $cnt 笔（本次虚拟盈亏 ${"%.2f".format(pct)}%）。\n$txt" }
            }
        }
        return card
    }

    /** 把综合评估结果绘入 container（做T信号 / 卖出评估 / 解套 三个分区，不弹窗）
     *  drawT/drawSell/drawUnwind 控制各分区是否绘制（2026-10-11：「做T」tab 只绘前两者、「解套」tab 只绘解套）。 */
    private fun populateInlineEvaluation(
        container: ViewGroup,
        tTradeData: TTradeEvalData?,
        sellDecisions: List<AutoSellEngine.SellDecision>?,
        drawT: Boolean = true,
        drawSell: Boolean = true,
        drawUnwind: Boolean = true
    ) {
        container.removeAllViews()
        val scroll = ScrollView(requireContext())
        val content = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(10, 8, 10, 8)
        }
        scroll.addView(content)

        content.addView(TextView(requireContext()).apply {
            text = "💰 买卖评估（做T信号 · 卖出评估 · 解套）"
            textSize = 14f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100")); setPadding(0, 0, 0, dpToPx(6))
        })

        // ── 做T信号 ──
        if (drawT) {
        content.addView(makeSectionHeader("🔄 做T信号"))
        if (tTradeData != null) {
            val (signals, stats, recStats, unwindPlans) = tTradeData
            content.addView(makeInfoCard("做T统计", buildString {
                appendLine("总盈亏: ${"%.2f".format(stats.totalProfit)}  |  胜率: ${"%.1f".format(stats.winRate * 100)}%")
                appendLine("完成交易: ${stats.totalTrades}  |  待处理: ${recStats.todayPending}")
            }))
            if (signals.isEmpty()) {
                content.addView(makeInfoCard("提示", "暂无做T信号。系统会根据支撑/阻力位+RSI+量能+K线形态自动生成建议。"))
            } else {
                val rising = signals.filter { it.trendDirection.contains("上升") || it.trendDirection.contains("准备上升") }
                val falling = signals.filter { it.trendDirection.contains("下跌") || it.trendDirection.contains("准备下跌") }
                if (rising.isNotEmpty() || falling.isNotEmpty()) {
                    val alertText = buildString {
                        if (rising.isNotEmpty()) appendLine("⚡ 准备上升: ${rising.joinToString { it.stockCode }}")
                        if (falling.isNotEmpty()) appendLine("⚡ 准备下跌: ${falling.joinToString { it.stockCode }}")
                    }
                    content.addView(makeInfoCard("趋势预警", alertText.trim()))
                }
                for (signal in signals.take(10)) {
                    val trendIcon = when {
                        signal.trendDirection.contains("上升") -> "📈"
                        signal.trendDirection.contains("下跌") -> "📉"
                        else -> "➡️"
                    }
                    val trendInfo = if (signal.trendDirection.isNotEmpty())
                        "$trendIcon ${signal.trendDirection} | 置信度${signal.confidence}%\n" else ""
                    val rsiInfo = if (signal.rsi != 50.0 || signal.volumeRatio != 1.0)
                        "RSI:${"%.0f".format(signal.rsi)} 量比:${"%.1f".format(signal.volumeRatio)}" +
                        if (signal.patternName.isNotEmpty()) " 形态:${signal.patternName}" else ""
                    else ""
                    val rsiFull = if (rsiInfo.isNotEmpty()) "$rsiInfo\n" else ""
                    content.addView(makeInfoCard(
                        "${signal.signalType.label} ${signal.stockCode}",
                        "${trendInfo}${rsiFull}建议价: ${"%.2f".format(signal.suggestedPrice)} → 目标: ${"%.2f".format(signal.targetPrice)}\n" +
                        "数量: ${signal.quantity}股  |  预期收益: ${"%.2f".format(signal.expectedProfitPct)}%\n${signal.reason}"
                    ))
                }
            }
        } else {
            content.addView(makeInfoCard("错误", "做T数据载入失败"))
        }
            // ── 模拟跟随（2026-10-11，不动真实持仓）──
            content.addView(buildSimFollowCard(tTradeData))
        }

        // ── 卖出评估 ──
        if (drawSell) {
        content.addView(makeSectionHeader("💰 卖出评估"))
        if (sellDecisions != null) {
            val shouldSell = sellDecisions.filter { it.shouldSell }
            val holding = sellDecisions.filter { !it.shouldSell }
            content.addView(makeInfoCard("卖出摘要", "持仓: ${sellDecisions.size}  |  触发卖出: ${shouldSell.size}  |  继续持有: ${holding.size}"))
            if (shouldSell.isEmpty()) {
                content.addView(makeInfoCard("✅ 好消息", "所有持仓暂无卖出信号，建议继续持有。"))
            } else {
                for (d in shouldSell.sortedByDescending { it.urgency }) {
                    val emoji = if (d.urgency >= 9) "🚨" else if (d.urgency >= 7) "⚠️" else "📢"
                    content.addView(makeInfoCard(
                        "$emoji ${d.order.stockCode} — ${d.strategy}",
                        "盈亏: ${"%.2f".format(d.profitPct)}%  |  卖出比例: ${"%.0f".format(d.sellRatio * 100)}%\n" +
                        "紧急度: ${d.urgency}/10  |  ${d.reason}"
                    ))
                }
            }
            for (d in holding.take(5)) {
                content.addView(makeInfoCard(
                    "✅ 持有 ${d.order.stockCode}",
                    "盈亏: ${"%.2f".format(d.profitPct)}%  |  ${d.reason}"
                ))
            }
        } else {
            content.addView(makeInfoCard("错误", "卖出评估数据载入失败"))
        }
        }

        // ── 解套 ──
        if (drawUnwind) {
        content.addView(makeSectionHeader("🔓 解套"))
        if (tTradeData != null && tTradeData.unwindPlans.isNotEmpty()) {
            val unwindPlans = tTradeData.unwindPlans
            content.addView(makeInfoCard(
                "🔓 解套方案（被套 ${unwindPlans.size} 只）",
                "下跌中禁止补仓，止跌后才设计补仓/做T降成本方案"
            ))
            for ((pos, plan) in unwindPlans) {
                content.addView(makeInfoCard(
                    "🔓 ${pos.stockName}(${pos.stockCode}) ${plan.state}",
                    "套牢${"%.1f".format(plan.lossPct)}% | 支撑${"%.2f".format(plan.support)}\n${plan.summary}"
                ))
            }
        } else {
            content.addView(makeInfoCard("提示", "当前没有处于被套状态的持仓，无需解套方案。"))
        }
        }

        container.addView(scroll)
    }

    private fun makeSectionHeader(text: String): TextView = TextView(requireContext()).apply {
        this.text = text; textSize = 13f; setTypeface(null, Typeface.BOLD)
        setTextColor(Color.parseColor("#1A237E")); setPadding(0, dpToPx(8), 0, dpToPx(2))
    }

    /** 构建简单的信息卡片 */
    private fun makeInfoCard(title: String, content: String): android.widget.LinearLayout {
        return android.widget.LinearLayout(requireContext()).apply {
            orientation = android.widget.LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F5F5"))
            setPadding(12, 8, 12, 8)
            layoutParams = android.widget.LinearLayout.LayoutParams(
                android.widget.LinearLayout.LayoutParams.MATCH_PARENT,
                android.widget.LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dpToPx(4) }
            addView(android.widget.TextView(requireContext()).apply {
                text = title; textSize = 13f; setTextColor(Color.parseColor("#333333"))
                typeface = android.graphics.Typeface.DEFAULT_BOLD
            })
            addView(android.widget.TextView(requireContext()).apply {
                text = content; textSize = 11f; setTextColor(Color.parseColor("#666666"))
                setPadding(0, 4, 0, 0)
            })
        }
    }

    // ═══════════════════════════════════════════════════
    // 卖出功能（保留原有独立方法，供菜单调用）
    // ═══════════════════════════════════════════════════

    /** 显示卖出下拉菜单 */
    protected open fun showSellMenu(anchor: View) {
        val popup = PopupMenu(requireContext(), anchor, Gravity.END)
        popup.menu.add(0, 1, 0, "💰 卖出评估")
        popup.menu.add(0, 2, 0, "📊 卖出绩效")
        popup.menu.add(0, 3, 0, "⚡ 执行卖出")
        popup.setOnMenuItemClickListener { item ->
            when (item.itemId) {
                1 -> runAutoSellEvaluation()
                2 -> showSellPerformance()
                3 -> executeAutoSell()
            }
            true
        }
        popup.show()
    }

    /** 当前周期 → sell_rules 中文键（PC 拟合参数键名） */
    protected open fun getSellRulePeriod(): String? = when (getQuantType()) {
        "ShortTermQuant" -> "短线"
        "MidTermQuant" -> "中线"
        "LongTermQuant" -> "长线"
        else -> null
    }

    /**
     * 构造套用 PC 拟合卖出参数的 AutoSellConfig：
     * 中/长线（style=hold）：单档止盈全卖 + 拟合硬止损 + 拟合最长持有天数；
     * 短线（style=nextday/streak）：仅覆盖最长持有天数，保留默认 4 级阶梯信号。
     * 无拟合数据或加载失败 → 降级为默认配置（硬编码 4 级信号）。
     */
    protected suspend fun buildFittedSellConfig(appCtx: android.content.Context, tradeDate: String): AutoSellEngine.AutoSellConfig {
        val periodCn = getSellRulePeriod()
        val base = AutoSellEngine.AutoSellConfig(tradeDate = tradeDate)
        if (periodCn == null) return base
        return try {
            com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.load(appCtx)
            val state = com.chin.stockanalysis.strategy.backtest.FullCycleBacktestEngine.detectCurrentState(appCtx)
            val fitted = com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.sellRule(periodCn, state)
            if (fitted == null) base
            else AutoSellEngine.AutoSellConfig(
                tradeDate = tradeDate,
                hardStopLossPct = fitted.stopLossPct,
                timeForceCloseDays = fitted.maxHoldDays,
                tpTiers = if (periodCn == "" || periodCn == "短线") base.tpTiers
                          else listOf(AutoSellEngine.TakeProfitTier(fitted.takeProfitPct, 1.0))
            )
        } catch (e: Exception) {
            Log.w("QuantBase", "构建拟合卖出配置失败: ${e.message}")
            base
        }
    }

    /** 执行卖出评估（仅评估，不执行） */
    protected fun runAutoSellEvaluation() {
        val eng = engine ?: return
        progressBar.visibility = View.VISIBLE
        statusTv.text = "正在评估卖出信号..."

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val strategies = eng.getStrategies().filter { eng.isEnabled(it.id) }
                val appCtx = requireContext().applicationContext
                val sellEngine = AutoSellEngine(appCtx)

                // 1. 评估持仓 (strategy_trade_order) —— 套用 PC 拟合卖出参数（增强点1）
                val holdingDecisions = sellEngine.evaluateAll(strategies, buildFittedSellConfig(appCtx, browsingDate.format(DATE_FMT)))
                    .filter { it.order.orderType == getQuantType() }
                    .toMutableList()

                // 2. 评估选股 (user_watchlist)
                val db = StockDatabase.getInstance(requireContext())
                val periodType = getQuantType()
                // 选股保存时用的是 getWatchlistSource()（小写），这里必须一致才能查得到
                val watchlistItems = db.userWatchlistDao().getBySource(getWatchlistSource())
                    .filter { it.status == "WATCHING" }

                val watchlistDecisions = mutableListOf<AutoSellEngine.SellDecision>()
                if (watchlistItems.isNotEmpty()) {
                    // 获取实时行情
                    val realtimeMap = try {
                        com.chin.stockanalysis.stock.data.StockDataSourceFactory
                            .createDefaultRepository(appCtx)
                            .getRealtime(watchlistItems.map { it.stockCode })
                    } catch (e: Exception) {
                        Log.w(TAG, "选股行情获取失败: ${e.message}"); emptyMap()
                    }

                    for (watch in watchlistItems) {
                        val snap = realtimeMap[watch.stockCode]
                        val currentPrice = snap?.price ?: watch.buyPrice
                        val pnlPct = if (watch.buyPrice > 0) {
                            (currentPrice - watch.buyPrice) / watch.buyPrice * 100
                        } else 0.0

                        // 简化评估：亏损超过5%或基本面恶化建议移除
                        var shouldRemove = false
                        var reason = ""
                        var urgency = 0

                        if (pnlPct <= -5.0) {
                            shouldRemove = true
                            reason = "亏损超过5%，建议移除观察"
                            urgency = 6
                        } else if (snap != null) {
                            // 检查基本面
                            if (snap.pe > 100 || snap.pb > 12) {
                                shouldRemove = true
                                reason = "估值过高 (PE=${"%.1f".format(snap.pe)}, PB=${"%.2f".format(snap.pb)})"
                                urgency = 5
                            } else if (snap.roeTTM > 0 && snap.roeTTM < 5.0) {
                                shouldRemove = true
                                reason = "ROE过低 (${ "%.1f".format(snap.roeTTM)}%)"
                                urgency = 4
                            }
                        }

                        // 转换为 SellDecision 格式
                        val order = StrategyTradeOrderEntity(
                            id = 0,
                            strategyId = "watchlist",
                            stockCode = watch.stockCode,
                            stockName = watch.stockName,
                            tradeDate = watch.addedDate,
                            buyPrice = watch.buyPrice,
                            buyTime = "09:30:00",
                            quantity = 100,
                            orderType = watch.source,
                            status = "WATCHING",
                            reason = "选股观察",
                            scoreAtBuy = watch.scoreAtAdd
                        )

                        watchlistDecisions.add(
                            AutoSellEngine.SellDecision(
                                order = order,
                                reason = if (reason.isNotEmpty()) reason else "观察中",
                                currentPrice = currentPrice,
                                profitPct = pnlPct,
                                shouldSell = shouldRemove,
                                strategy = "选股评估",
                                sellRatio = 1.0,
                                urgency = urgency,
                                technicalDetails = if (snap != null) mapOf(
                                    "pe" to "%.1f".format(snap.pe),
                                    "pb" to "%.2f".format(snap.pb),
                                    "roe" to "%.1f".format(snap.roeTTM)
                                ) else emptyMap()
                            )
                        )
                    }
                }

                // 3. 合并两个列表
                val allDecisions = holdingDecisions + watchlistDecisions
                sellDecisionsCache = allDecisions

                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    val holdingCount = holdingDecisions.size
                    val watchCount = watchlistDecisions.size
                    val shouldSellCount = allDecisions.count { it.shouldSell }
                    statusTv.text = "💰 卖出评估: $holdingCount 持仓(${holdingDecisions.count { it.shouldSell }}触发卖出) + $watchCount 选股观察, 共${allDecisions.count { it.shouldSell }}建议卖出"
                    showSellDecisionsDialog(allDecisions)
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "❌ 卖出评估失败: ${e.message?.take(40)}"
                }
            }
        }
    }

    /** 买入评估：运行当前周期策略，显示买入候选 */
    protected fun showBuyEvaluation() {
        val eng = engine ?: return
        progressBar.visibility = View.VISIBLE
        statusTv.text = "正在评估买入信号..."

        val periodType = getQuantType()
        val periodEnumMap = mapOf(
            "ShortTermQuant" to HoldingPeriod.SHORT,
            "MidTermQuant" to HoldingPeriod.MID,
            "LongTermQuant" to HoldingPeriod.LONG
        )
        val holdingPeriod = periodEnumMap[periodType] ?: HoldingPeriod.SHORT

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val strategies = eng.getEnabledStrategiesByPeriod(holdingPeriod)
                if (strategies.isEmpty()) {
                    withContext(Dispatchers.Main) {
                        progressBar.visibility = View.GONE
                        statusTv.text = "❌ 当前周期无启用的策略"
                    }
                    return@launch
                }

                // 先检查快取结果
                var allSignals = eng.getAllLastResults()
                    .flatMap { it.signals }
                    .filter { it.action == com.chin.stockanalysis.strategy.models.SignalAction.BUY }

                // 快取为空时即时运行策略
                if (allSignals.isEmpty()) {
                    val results = mutableListOf<com.chin.stockanalysis.strategy.models.ScreeningResult>()
                    val deferred = kotlinx.coroutines.CompletableDeferred<Unit>()
                    eng.runAll(
                        scope = lifecycleScope,
                        onProgress = { result -> results.add(result) },
                        onComplete = { deferred.complete(Unit) }
                    )
                    withTimeoutOrNull(60_000L) { deferred.await() }
                    allSignals = results.flatMap { it.signals }
                        .filter { it.action == com.chin.stockanalysis.strategy.models.SignalAction.BUY }
                }

                val sorted = allSignals.sortedByDescending { it.signalStrength }

                // ── 统一口径：每个候选再过一次本周期拟合严选管线（select_params 为 PC 拟合参数）──
                // 与建仓 DAG ①链的 StockEvaluationNode 同源（同一 StockCheckPipeline + applySelectOverrides）
                val db = StockDatabase.getInstance(requireContext())
                val periodPipeline = when (periodType) {
                    "ShortTermQuant" -> com.chin.stockanalysis.strategy.topology.pipelines.StockCheckPipeline.shortTermParams()
                    "MidTermQuant" -> com.chin.stockanalysis.strategy.topology.pipelines.StockCheckPipeline.midTermParams()
                    "LongTermQuant" -> com.chin.stockanalysis.strategy.topology.pipelines.StockCheckPipeline.longTermParams()
                    else -> com.chin.stockanalysis.strategy.topology.pipelines.StockCheckPipeline.midTermParams()
                }
                val evalMap = mutableMapOf<String, com.chin.stockanalysis.strategy.topology.nodes.StockEvaluationDetail>()
                for (sig in sorted) {
                    try {
                        val detail = com.chin.stockanalysis.strategy.topology.nodes.StockEvaluationChecker
                            .evaluate(sig.stockCode, db, periodPipeline)
                        if (detail.name != "数据不足" && detail.name != "异常") {
                            evalMap[sig.stockCode] = detail
                        }
                    } catch (_: Exception) { /* 单股评估失败不阻塞整体报告 */ }
                }
                val passCount = evalMap.values.count { it.allPassed }

                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "📈 买入评估: ${sorted.size} 候选 / 拟合严选通过 $passCount"
                    showBuyCandidatesDialog(sorted, periodType, strategies.size, evalMap, passCount)
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "❌ 买入评估失败: ${e.message?.take(40)}"
                }
            }
        }
    }

    private fun showBuyCandidatesDialog(
        signals: List<com.chin.stockanalysis.strategy.models.StrategySignal>,
        periodType: String,
        strategyCount: Int,
        evalMap: Map<String, com.chin.stockanalysis.strategy.topology.nodes.StockEvaluationDetail> = emptyMap(),
        evalPassCount: Int = 0
    ) {
        val sb = StringBuilder()
        sb.appendLine("📈 买入候选评估报告")
        sb.appendLine("周期: $periodType | 策略数: $strategyCount")
        sb.appendLine("交易日: ${browsingDate.format(DATE_FMT)}")
        if (evalMap.isNotEmpty()) {
            sb.appendLine("拟合严选: ${evalMap.size} 只已评估 / $evalPassCount 只通过")
        }
        sb.appendLine()

        if (signals.isEmpty()) {
            sb.appendLine("当前无买入信号，建议观望。")
        } else {
            sb.appendLine("共 ${signals.size} 个买入候选（按强度排序）:")
            sb.appendLine()
            for ((i, sig) in signals.withIndex()) {
                val emoji = when {
                    sig.signalStrength >= 80 -> "🔥"
                    sig.signalStrength >= 65 -> "⭐"
                    else -> "👀"
                }
                sb.appendLine("  ${i + 1}. $emoji ${sig.stockName}(${sig.stockCode.takeLast(6)})")
                sb.appendLine("    强度: ${sig.signalStrength} | 现价: ¥${"%.2f".format(sig.currentPrice)} | 涨幅: ${"%.2f".format(sig.changePercent)}%")
                sb.appendLine("    原因: ${sig.reason.take(100)}")
                if (sig.details.isNotEmpty()) {
                    val topDetails = sig.details.entries.take(4).joinToString(" ") { "${it.key}=${it.value}" }
                    sb.appendLine("    指标: $topDetails")
                }
                // 拟合严选口径（与建仓 DAG ①链一致）
                evalMap[sig.stockCode]?.let { d ->
                    if (d.allPassed) {
                        sb.appendLine("    ✅ 拟合严选通过 (${d.passCount}/${d.totalChecks})")
                    } else {
                        sb.appendLine("    ⚠️ 拟合严选未通过 (${d.passCount}/${d.totalChecks}) — 建议观望或移出建仓候选")
                    }
                }
                sb.appendLine()
            }
        }

        showDialog("买入评估报告", sb.toString())
    }

    /** 基本面健康检查：检查当前周期持仓的基本面是否恶化 */
    protected fun checkFundamentalHealth() {
        val periodType = getQuantType()
        val periodLabel = when (periodType) {
            "short_term" -> "短线"
            "mid_term" -> "中线"
            "long_term" -> "长线"
            else -> periodType
        }
        progressBar.visibility = View.VISIBLE
        statusTv.text = "💎 正在检查基本面..."

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())

                // 1. 查询持仓 (strategy_trade_order)
                val holdingOrders = db.strategyTradeOrderDao().getRecent(100)
                    .filter { it.orderType == periodType &&
                        (it.status == "BUYING" || it.status == "PENDING") }
                    .map { it to "持仓" }

                // 2. 查询选股 (user_watchlist) — source 用小写（getWatchlistSource），与保存时一致
                val watchlistOrders = db.userWatchlistDao().getBySource(getWatchlistSource())
                    .filter { it.status == "WATCHING" }
                    .map { watch ->
                        // 转换为 StrategyTradeOrderEntity 格式
                        val order = StrategyTradeOrderEntity(
                            id = 0,
                            strategyId = "watchlist",
                            stockCode = watch.stockCode,
                            stockName = watch.stockName,
                            tradeDate = watch.addedDate,
                            buyPrice = watch.buyPrice,
                            buyTime = "09:30:00",
                            quantity = 100,
                            orderType = watch.source,
                            status = "WATCHING",
                            reason = "选股观察",
                            scoreAtBuy = watch.scoreAtAdd
                        )
                        order to "选股"
                    }

                // 3. 合并两个列表
                val allOrders = holdingOrders + watchlistOrders

                if (allOrders.isEmpty()) {
                    withContext(Dispatchers.Main) {
                        progressBar.visibility = View.GONE
                        statusTv.text = "💎 无${periodLabel}持仓/选股"
                        showDialog("基本面检查", "暂无${periodLabel}持仓或选股，无需检查。")
                    }
                    return@launch
                }

                val allCodes = allOrders.map { it.first.stockCode }
                val realtimeMap = try {
                    com.chin.stockanalysis.stock.data.StockDataSourceFactory
                        .createDefaultRepository(requireContext().applicationContext)
                        .getRealtime(allCodes)
                } catch (e: Exception) {
                    Log.w(TAG, "实时行情获取失败: ${e.message}"); emptyMap()
                }

                val sb = StringBuilder()
                val holdingCount = holdingOrders.size
                val watchCount = watchlistOrders.size
                sb.appendLine("💎 ${periodLabel}基本面检查报告")
                sb.appendLine("持仓: $holdingCount 只 | 选股: $watchCount 只")
                sb.appendLine()

                // 4. 显示持仓部分
                if (holdingOrders.isNotEmpty()) {
                    sb.appendLine("══════ 持仓 ($holdingCount) ══════")
                    for ((order, _) in holdingOrders) {
                        appendStockFundamental(sb, order, realtimeMap, "[持仓]")
                    }
                }

                // 5. 显示选股部分
                if (watchlistOrders.isNotEmpty()) {
                    sb.appendLine("══════ 选股 ($watchCount) ══════")
                    for ((order, _) in watchlistOrders) {
                        appendStockFundamental(sb, order, realtimeMap, "[选股]")
                    }
                }

                sb.appendLine("💡 卖出信号：")
                sb.appendLine("  • PE > 80 或 PB > 10 → 估值过高")
                sb.appendLine("  • ROE < 8% 或连续下滑 → 基本面恶化")
                sb.appendLine("  • 负债率 > 60% → 财务风险增加")

                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "✅ 基本面检查完成 (${holdingCount}持仓 + ${watchCount}选股)"
                    showDialog("基本面检查报告", sb.toString())
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "❌ 基本面检查失败: ${e.message?.take(40)}"
                }
            }
        }
    }

    /** 辅助函数：输出单个股票的基本面信息 */
    private fun appendStockFundamental(
        sb: StringBuilder,
        order: StrategyTradeOrderEntity,
        realtimeMap: Map<String, com.chin.stockanalysis.stock.StockRealtime>,
        tag: String
    ) {
        sb.appendLine("$tag ${order.stockName} (${order.stockCode.takeLast(6)})")
        sb.appendLine("  建仓日: ${order.tradeDate} | 成本: ¥${"%.2f".format(order.buyPrice)}")

        val snap = realtimeMap[order.stockCode]
        val currentPrice = snap?.price ?: order.buyPrice
        val pnlPct = if (order.buyPrice > 0) {
            (currentPrice - order.buyPrice) / order.buyPrice * 100
        } else 0.0
        val pnlStr = if (pnlPct >= 0) "+${"%.2f".format(pnlPct)}%" else "${"%.2f".format(pnlPct)}%"
        sb.appendLine("  当前价: ¥${"%.2f".format(currentPrice)} | 盈亏: $pnlStr")

        if (snap != null) {
            sb.appendLine("  ── 基本面 ──")
            if (snap.pe > 0) {
                val peWarning = if (snap.pe > 80) " ⚠️ 估值过高" else ""
                sb.appendLine("  PE(TTM): ${"%.1f".format(snap.pe)}$peWarning")
            }
            if (snap.pb > 0) {
                val pbWarning = if (snap.pb > 10) " ⚠️ 估值过高" else ""
                sb.appendLine("  PB: ${"%.2f".format(snap.pb)}$pbWarning")
            }
            if (snap.roeTTM > 0) {
                val roeWarning = if (snap.roeTTM < 8.0) " ⚠️ ROE偏低" else " ✅"
                sb.appendLine("  ROE: ${"%.1f".format(snap.roeTTM)}%$roeWarning")
            }
            if (snap.debtToAsset > 0) {
                val debtWarning = if (snap.debtToAsset > 60.0) " ⚠️ 负债率偏高" else " ✅"
                sb.appendLine("  负债率: ${"%.1f".format(snap.debtToAsset)}%$debtWarning")
            }
            if (snap.grossMarginTTM > 0) {
                sb.appendLine("  毛利率: ${"%.1f".format(snap.grossMarginTTM)}%")
            }
            if (snap.pe <= 0 && snap.pb <= 0 && snap.roeTTM <= 0) {
                sb.appendLine("  ── 基本面数据缺失 ──")
            }
        } else {
            sb.appendLine("  ── 基本面数据缺失 ──")
        }
        sb.appendLine()
    }

    /** 执行卖出（使用缓存的决策） */
    protected fun executeAutoSell() {
        if (sellDecisionsCache.isEmpty()) {
            runAutoSellEvaluation()
            Toast.makeText(requireContext(), "请等待评估完成后再次点击「执行卖出」", Toast.LENGTH_SHORT).show()
            return
        }
        val shouldSell = sellDecisionsCache.filter { it.shouldSell }
        if (shouldSell.isEmpty()) {
            Toast.makeText(requireContext(), "当前没有需要卖出的持仓或选股", Toast.LENGTH_SHORT).show()
            return
        }

        // 分离持仓和选股
        val holdingToSell = shouldSell.filter { it.order.status != "WATCHING" }
        val watchlistToRemove = shouldSell.filter { it.order.status == "WATCHING" }

        progressBar.visibility = View.VISIBLE
        statusTv.text = "正在执行卖出..."

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val appCtx = requireContext().applicationContext
                var holdingSoldCount = 0
                var watchlistRemovedCount = 0

                // 1. 执行持仓卖出（只卖本周期已评估命中的持仓，避免跨周期误卖）
                if (holdingToSell.isNotEmpty()) {
                    val sellEngine = AutoSellEngine(appCtx)
                    sellEngine.executeSells(holdingToSell, browsingDate.format(DATE_FMT))
                    holdingSoldCount = holdingToSell.size
                }

                // 2. 移除选股 (从 user_watchlist 删除)
                if (watchlistToRemove.isNotEmpty()) {
                    val db = StockDatabase.getInstance(requireContext())
                    for (decision in watchlistToRemove) {
                        db.userWatchlistDao().deleteByCode(decision.order.stockCode)
                        watchlistRemovedCount++
                    }
                }

                val totalCount = holdingSoldCount + watchlistRemovedCount
                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "✅ 已执行 $totalCount 笔操作"
                    refreshPositions()
                    sellDecisionsCache = emptyList()

                    val msg = buildString {
                        if (holdingSoldCount > 0) append("卖出 $holdingSoldCount 笔持仓")
                        if (watchlistRemovedCount > 0) {
                            if (isNotEmpty()) append("，")
                            append("移除 $watchlistRemovedCount 只选股")
                        }
                    }
                    Toast.makeText(requireContext(), msg, Toast.LENGTH_SHORT).show()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "❌ 卖出执行失败: ${e.message?.take(40)}"
                }
            }
        }
    }

    /** 显示卖出决策对话框（真实持仓 与 选股观察 分开统计展示） */
    protected fun showSellDecisionsDialog(decisions: List<AutoSellEngine.SellDecision>) {
        val sb = StringBuilder()
        sb.appendLine("💰 智能卖出评估报告")
        sb.appendLine("交易日: ${browsingDate.format(DATE_FMT)}")
        sb.appendLine()

        // 区分真实持仓（strategy_trade_order）与选股观察（user_watchlist）
        val holdings = decisions.filter { it.order.strategyId != "watchlist" }
        val watchlist = decisions.filter { it.order.strategyId == "watchlist" }

        // ═══ 1. 真实持仓评估 ═══
        sb.appendLine("📦 真实持仓评估 (${holdings.size}只):")
        val sellList = holdings.filter { it.shouldSell }.sortedByDescending { it.urgency }
        val holdList = holdings.filter { !it.shouldSell }

        if (sellList.isNotEmpty()) {
            sb.appendLine("  🔴 卖出信号 (${sellList.size}个):")
            for (d in sellList) {
                val emoji = when {
                    d.urgency >= 9 -> "🚨"
                    d.urgency >= 7 -> "⚠️"
                    d.urgency >= 5 -> "📢"
                    else -> "🔔"
                }
                sb.appendLine("  $emoji ${d.order.stockName}(${d.order.stockCode.takeLast(6)})")
                sb.appendLine("    触发: ${d.strategy} | 盈亏: ${"%.2f".format(d.profitPct)}% | 卖出比例: ${(d.sellRatio * 100).toInt()}%")
                sb.appendLine("    原因: ${d.reason.take(80)}")
                if (d.technicalDetails.isNotEmpty())
                    d.technicalDetails.forEach { (k, v) -> sb.appendLine("    $k=$v") }
                sb.appendLine()
            }
        }

        if (holdList.isNotEmpty()) {
            sb.appendLine("  🟢 继续持有 (${holdList.size}个):")
            for (d in holdList) {
                sb.appendLine("  ✅ ${d.order.stockName}(${d.order.stockCode.takeLast(6)}) 盈亏: ${"%.2f".format(d.profitPct)}%")
                if (d.technicalDetails.isNotEmpty()) {
                    val tech = d.technicalDetails
                    sb.append("    MA5:${tech["ma5"] ?: "N/A"} MA20:${tech["ma20"] ?: "N/A"} RSI:${tech["rsi"] ?: "N/A"} ATR:${tech["atr"] ?: "N/A"}")
                    sb.appendLine()
                }
            }
        }

        if (holdings.isEmpty()) sb.appendLine("  （无持仓）")

        // ═══ 2. 选股观察评估（非持仓，仅提示是否移除观察） ═══
        if (watchlist.isNotEmpty()) {
            sb.appendLine()
            sb.appendLine("🔭 选股观察 (${watchlist.size}只, 非持仓):")
            val watchSell = watchlist.filter { it.shouldSell }
            val watchHold = watchlist.filter { !it.shouldSell }

            if (watchSell.isNotEmpty()) {
                sb.appendLine("  ⚠️ 建议移除 (${watchSell.size}个):")
                for (d in watchSell) {
                    sb.appendLine("    🔻 ${d.order.stockName}(${d.order.stockCode.takeLast(6)}) 盈亏: ${"%.2f".format(d.profitPct)}%")
                    sb.appendLine("      原因: ${d.reason.take(60)}")
                }
            }
            if (watchHold.isNotEmpty()) {
                sb.appendLine("  ✅ 继续观察 (${watchHold.size}个):")
                for (d in watchHold) {
                    sb.appendLine("    👀 ${d.order.stockName}(${d.order.stockCode.takeLast(6)}) 盈亏: ${"%.2f".format(d.profitPct)}%")
                }
            }
        }

        showDialog("卖出评估报告", sb.toString())
    }

    /** 查看卖出策略历史绩效 */
    protected fun showSellPerformance() {
        progressBar.visibility = View.VISIBLE
        statusTv.text = "正在统计卖出绩效..."

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val appCtx = requireContext().applicationContext
                val sellEngine = AutoSellEngine(appCtx)
                val stats = sellEngine.getSellPerformance(90)
                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "✅ 卖出绩效已加载"
                    if (stats.isEmpty()) {
                        showDialog("卖出绩效", "暂无卖出记录，无法统计绩效")
                        return@withContext
                    }
                    val sb = StringBuilder()
                    sb.appendLine("📊 卖出策略绩效统计 (最近90天)")
                    sb.appendLine()
                    sb.appendLine("策略            卖出数  均收益   胜率    最大赢   最大亏   均持仓")
                    sb.appendLine("──────────────────────────────────────────────────────")
                    for (s in stats) {
                        val name = when (s.strategyName) {
                            "HardStop" -> "硬止损"; "MaxDrawdown" -> "最大回撤"
                            "TimeForceClose" -> "时间强平"; "TimeNoProgress" -> "时间无进展"
                            "TieredTP" -> "阶梯止盈"; "ChandelierExit" -> "吊灯止损"
                            "TrailProfit" -> "移动止盈"; "MADeathCross" -> "MA死叉"
                            "VolumeClimax" -> "放量滞涨"; "RSIOverbought" -> "RSI超买"
                            "SectorWeakness" -> "板块弱势"; "TakeProfit" -> "目标止盈"
                            "ATRStop" -> "ATR止损"; "MomentumDecay" -> "动量衰竭"
                            "Other" -> "其他"; else -> s.strategyName.take(6)
                        }
                        sb.appendLine(
                            "${name.padEnd(10)} ${s.totalSells.toString().padEnd(6)} " +
                            "${"%.2f".format(s.avgProfitPct).padStart(7)}% " +
                            "${"%.0f".format(s.winRate * 100).padStart(5)}% " +
                            "${"%.2f".format(s.maxProfitPct).padStart(7)}% " +
                            "${"%.2f".format(s.maxLossPct).padStart(7)}% " +
                            "${"%.1f".format(s.avgDaysHeld).padStart(4)}天"
                        )
                    }
                    sb.appendLine()
                    sb.appendLine("💡 综合表现排名基于: 胜率 × 平均收益")
                    showDialog("卖出绩效", sb.toString())
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    progressBar.visibility = View.GONE
                    statusTv.text = "❌ 绩效统计失败: ${e.message?.take(40)}"
                }
            }
        }
    }

    // ═══════════════════════════════════════════════════
    // 真实持仓（手动导入券商持仓）
    // ═══════════════════════════════════════════════════

    /** 显示真实持仓管理菜单 */
    protected open fun showRealPositionMenu() {
        val items = arrayOf(
            "📋 查看真实持仓",
            "➕ 添加真实持仓",
            "✏️ 编辑持仓",
            "💰 卖出/减仓",
            "🔄 对真实持仓做T",
            "📊 真实持仓做T统计"
        )
        val builder = android.app.AlertDialog.Builder(requireContext())
            .setTitle("👤 真实持仓管理")
            .setItems(items) { _, which ->
                when (which) {
                    0 -> showRealPositionList()
                    1 -> showAddRealPositionDialog()
                    2 -> showEditRealPositionDialog()
                    3 -> showSellRealPositionDialog()
                    4 -> showRealPositionTSignals()
                    5 -> showRealPositionTStats()
                }
            }
        builder.show()
    }

    /** 显示真实持仓列表 */
    private fun showRealPositionList() {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext().applicationContext)
                val positions = db.realPositionDao().getAllActive()
                withContext(Dispatchers.Main) {
                    if (positions.isEmpty()) {
                        showDialog("真实持仓", "暂无真实持仓记录\n\n点击「添加真实持仓」录入您的券商持仓")
                        return@withContext
                    }

                    val sb = StringBuilder()
                    sb.appendLine("📊 真实持仓 (${positions.size} 只):")
                    sb.appendLine("─".repeat(50))
                    var totalCost = 0.0
                    for (p in positions) {
                        val cost = p.avgBuyPrice * p.quantity
                        totalCost += cost
                        sb.appendLine("▸ ${p.stockName}(${p.stockCode})")
                        sb.appendLine("  数量: ${p.quantity}股 | 均价: ${"%.2f".format(p.avgBuyPrice)} | 成本: ${"%.0f".format(cost)}")
                        if (p.periodType.isNotEmpty()) {
                            sb.appendLine("  分类: ${p.periodType}")
                        }
                        if (p.notes.isNotEmpty()) {
                            sb.appendLine("  备注: ${p.notes}")
                        }
                        sb.appendLine()
                    }
                    sb.appendLine("─".repeat(50))
                    sb.appendLine("💰 总成本: ${"%.0f".format(totalCost)}")
                    sb.appendLine()
                    sb.appendLine("💡 在券商APP查看持仓后，点击「添加真实持仓」录入")
                    sb.appendLine("💡 录入后可使用「对真实持仓做T」生成做T建议")
                    showDialog("真实持仓列表", sb.toString())
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    showDialog("真实持仓", "❌ 加载失败: ${e.message}")
                }
            }
        }
    }

    /** 添加真实持仓对话框 */
    private fun showAddRealPositionDialog() {
        val ctx = requireContext()
        val container = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(20, 10, 20, 10)
        }

        val codeEt = android.widget.EditText(ctx).apply {
            hint = "股票代码 (如 sh600519)"
            setSingleLine()
        }
        val nameEt = android.widget.EditText(ctx).apply {
            hint = "股票名称 (如 贵州茅台)"
            setSingleLine()
        }
        wireCodeNameAutoFill(codeEt, nameEt)
        val qtyEt = android.widget.EditText(ctx).apply {
            hint = "持有数量 (股)"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            setSingleLine()
        }
        val priceEt = android.widget.EditText(ctx).apply {
            hint = "买入均价"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER or android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL
            setSingleLine()
        }
        val dateEt = android.widget.EditText(ctx).apply {
            hint = "买入日期 (yyyy-MM-dd)"
            setSingleLine()
            // 2026-09-27 用户需求：默认显示「最近的交易日」而非当天
            setText(com.chin.stockanalysis.ui.TradingDayPickerView.recentTradingDay().format(DATE_FMT))
        }

        val periodSpinner = android.widget.ArrayAdapter<String>(
            ctx, android.R.layout.simple_spinner_dropdown_item,
            arrayOf("未分类", "短线 ShortTermQuant", "中线 MidTermQuant", "长线 LongTermQuant")
        )
        val periodSpinnerView = android.widget.Spinner(ctx).apply {
            adapter = periodSpinner
        }

        val notesEt = android.widget.EditText(ctx).apply {
            hint = "备注 (可选)"
            setSingleLine()
        }

        container.addView(codeEt)
        container.addView(nameEt)
        container.addView(qtyEt)
        container.addView(priceEt)
        container.addView(dateEt)
        container.addView(android.widget.TextView(ctx).apply {
            text = "持仓分类:"; textSize = 12f; setPadding(0, 8, 0, 4)
        })
        container.addView(periodSpinnerView)
        container.addView(notesEt)

        android.app.AlertDialog.Builder(ctx)
            .setTitle("➕ 添加真实持仓")
            .setView(container)
            .setPositiveButton("保存") { _, _ ->
                val rawInput = codeEt.text.toString().trim()
                // 解析中文名称 → 代码（如 "兆易创新" → "603986"）
                val resolvedInput = com.chin.stockanalysis.ai.StockEntityExtractor.resolveSync(rawInput) ?: rawInput
                val code = com.chin.stockanalysis.agent.stock.StockAnalysisAgent.normalizeStockCode(resolvedInput)
                val name = nameEt.text.toString().trim()
                val qty = qtyEt.text.toString().trim().toIntOrNull() ?: 0
                val price = priceEt.text.toString().trim().toDoubleOrNull() ?: 0.0
                val date = dateEt.text.toString().trim()
                val periodIdx = periodSpinnerView.selectedItemPosition
                val periodType = when (periodIdx) {
                    1 -> "ShortTermQuant"
                    2 -> "MidTermQuant"
                    3 -> "LongTermQuant"
                    else -> ""
                }
                val notes = notesEt.text.toString().trim()

                if (code.isEmpty()) {
                    android.widget.Toast.makeText(ctx, "请输入股票代码", android.widget.Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }

                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(ctx.applicationContext)
                        val nextId = db.realPositionDao().getMaxId() + 1
                        val rowId = db.realPositionDao().insert(
                            RealPositionEntity(
                                id = nextId,
                                stockCode = code,
                                stockName = name,
                                quantity = qty,
                                avgBuyPrice = price,
                                buyDate = date,
                                periodType = periodType,
                                notes = notes
                            )
                        )
                        // 名称为空时，异步用 StockNameResolver 补全
                        if (name.isEmpty()) {
                            try {
                                val resolved = com.chin.stockanalysis.stock.database.StockNameResolver
                                    .resolve(ctx.applicationContext, code)
                                if (resolved.isNotBlank() && resolved != code) {
                                    db.realPositionDao().updateStockName(rowId, resolved)
                                    Log.i(TAG, "✅ 真实持仓名称已补全: $code → $resolved")
                                }
                            } catch (_: Exception) {}
                        }
                        withContext(Dispatchers.Main) {
                            val label = if (name.isNotEmpty()) name else code
                            android.widget.Toast.makeText(ctx, "✅ 已添加 $label", android.widget.Toast.LENGTH_SHORT).show()
                            if (qty < 100) {
                                android.widget.Toast.makeText(ctx, "⚠️ 底仓不足 100 股，做T引擎可能无信号", android.widget.Toast.LENGTH_SHORT).show()
                            }
                            refreshPositions()
                        }
                        // 补齐该股日K快照（做T引擎要求 ≥10 天），完成后再次刷新触发做T检测
                        ensureRealPositionDailyData(code, if (name.isNotEmpty()) name else code)
                        // 持仓变更自动 force 上传云端（PC 盘中守护 ≤10 分钟感知；60s 节流/未配置静默跳过）
                        try {
                            com.chin.stockanalysis.cloud.CloudSyncManager(ctx.applicationContext)
                                .autoSyncAfterHoldingsEdit()
                        } catch (_: Exception) {}
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) {
                            android.widget.Toast.makeText(ctx, "❌ 添加失败: ${e.message}", android.widget.Toast.LENGTH_SHORT).show()
                        }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 编辑真实持仓（先列出活跃真仓供选择，再弹出编辑表单） */
    /** 按当前 accountId 过滤真实持仓：仅展示本账号的票（accountId 为空=周期页等则不过滤）。
     *  与 RealHoldingQuantFragment.positionsOfAccount 同口径：accountId 为空串归入 main。 */
    protected fun accountScopedPositions(
        all: List<RealPositionEntity>
    ): List<RealPositionEntity> {
        if (accountId.isEmpty()) return all
        return all.filter { it.accountId == accountId || (it.accountId.isBlank() && accountId == "main") }
    }

    /**
     * 持仓「代码/名称」双向自动补全（编辑 & 添加持仓共用）。
     *
     * 需求（2026-10-07）：
     * - 用户清空股票代码 → 用股票名称反查代码补全；
     * - 股票代码合法但名称错误，用户清空名称 → 用代码反查名称补全；
     * - 代码框里直接输入中文名称 → 自动解析为标准代码并补全名称
     *   （修复「东方电气」误填代码框导致做T信号无现价的问题）。
     */
    private fun wireCodeNameAutoFill(
        codeEt: android.widget.EditText,
        nameEt: android.widget.EditText
    ) {
        var programmatic = false
        val resolveNameAsync: (String) -> Unit = { code ->
            if (code.length == 6 && code.all { it.isDigit() }) {
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    val nm = runCatching {
                        com.chin.stockanalysis.stock.database.StockNameResolver
                            .resolve(requireContext().applicationContext, code)
                    }.getOrDefault("")
                    if (nm.isNotBlank() && nm != code) {
                        withContext(Dispatchers.Main) {
                            if (nameEt.text.toString().trim().isEmpty()) {
                                programmatic = true
                                nameEt.setText(nm)
                                programmatic = false
                            }
                        }
                    }
                }
            }
        }
        val fillCodeFromName: () -> Unit = {
            val nm = nameEt.text.toString().trim()
            if (nm.isNotBlank()) {
                val c = com.chin.stockanalysis.ai.StockEntityExtractor.resolveSync(nm)
                if (!c.isNullOrBlank()) {
                    programmatic = true
                    codeEt.setText(c)
                    programmatic = false
                    resolveNameAsync(c)
                }
            }
        }
        codeEt.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, st: Int, c: Int, a: Int) {}
            override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
            override fun afterTextChanged(s: android.text.Editable?) {
                if (programmatic) return
                val t = s.toString().trim()
                when {
                    t.isEmpty() -> fillCodeFromName()
                    t.length != 6 || !t.all { it.isDigit() } -> {
                        val c = com.chin.stockanalysis.ai.StockEntityExtractor.resolveSync(t)
                        if (!c.isNullOrBlank() && c != t) {
                            programmatic = true
                            codeEt.setText(c)
                            programmatic = false
                            resolveNameAsync(c)
                        }
                    }
                    else -> resolveNameAsync(t)
                }
            }
        })
        nameEt.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, st: Int, c: Int, a: Int) {}
            override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
            override fun afterTextChanged(s: android.text.Editable?) {
                if (programmatic) return
                val nm = s.toString().trim()
                when {
                    nm.isEmpty() -> {
                        val c = codeEt.text.toString().trim()
                        if (c.length == 6 && c.all { it.isDigit() }) resolveNameAsync(c)
                    }
                    codeEt.text.toString().trim().isEmpty() -> fillCodeFromName()
                    else -> { /* 名称与代码都非空：不强制覆盖，交给保存时解析 */ }
                }
            }
        })
        // 打开时先做一次修正：代码框里若填的是名称，或代码合法但名称缺失
        val initRaw = codeEt.text.toString().trim()
        if (initRaw.isNotBlank()) {
            val c = com.chin.stockanalysis.ai.StockEntityExtractor.resolveSync(initRaw)
            val finalCode = if (!c.isNullOrBlank() && c != initRaw) {
                programmatic = true; codeEt.setText(c); programmatic = false; c
            } else initRaw
            if (finalCode.length == 6 && finalCode.all { it.isDigit() }) {
                if (nameEt.text.toString().trim().isEmpty()) resolveNameAsync(finalCode)
            }
        } else if (nameEt.text.toString().trim().isNotBlank()) {
            fillCodeFromName()
        }
    }

    // ── 账户总资金上下文（2026-10-07）：做T计划 / 加仓减仓 考虑账户总资金 ──
    protected data class AccountCapitalInfo(
        val baseline: Double,     // 基准总资金（用户手动设置，固定锚；未设置=0）
        val capital: Double,      // 账户动态净值（元）= 基准 + 持仓浮动盈亏（市值随行情自动调整）
        val marketValue: Double,  // 当前持仓市值
        val available: Double     // 可用资金（隐含现金 = 基准 − 持仓成本，做T买回额度）
    )

    /**
     * 读取账户资金上下文。
     *
     * ## ★ 动态总资金（2026-10-08）
     * 总资金不再是固定值：净值 = 基准 + 持仓浮动盈亏 = 基准 + (市值 − 成本)。
     * 持仓市值一下跌，净值与可用资金随之自动下降；加仓/减仓改变成本基数也实时反映。
     * 满仓时 动态净值 ≈ 市值；半仓时 可用 = 基准 − 成本（隐含现金）。
     * 仅在用户设置过基准资金时启用动态；未设置则 capital=0（沿用「未设置」提示）。
     */
    protected suspend fun accountCapitalInfo(ctx: android.content.Context, accId: String): AccountCapitalInfo {
        val id = if (accId.isBlank()) "main" else accId
        val baseline = HoldingsAccountStore.getCapital(ctx, id)
        val db = StockDatabase.getInstance(ctx)
        val positions = db.realPositionDao().getAllActiveByAccount(id)
        var mv = 0.0
        var cost = 0.0
        for (p in positions) {
            val price = if (p.currentPrice > 0) p.currentPrice else p.avgBuyPrice
            mv += price * p.quantity
            cost += p.avgBuyPrice * p.quantity
        }
        val capital = if (baseline > 0) baseline + (mv - cost) else 0.0
        val available = if (capital > 0) (capital - mv).coerceAtLeast(0.0) else 0.0
        return AccountCapitalInfo(baseline, capital, mv, available)
    }

    /** 账户总资金汇总提示文案（做T/加仓减仓 上下文展示） */
    protected fun capitalHintText(info: AccountCapitalInfo, mvOfThis: Double = 0.0, btN: Int = 0): String {
        val f = { v: Double -> "¥%,.0f".format(v) }
        return if (info.baseline <= 0) {
            "💰 账户总资金未设置（长按顶部账号标签设置）"
        } else {
            val occ = info.marketValue / info.capital * 100
            val sb = StringBuilder()
            sb.append("💰 总资金(动态) ${f(info.capital)}（基准${f(info.baseline)}）｜ 持仓市值 ${f(info.marketValue)}（仓位${"%.1f".format(occ)}%）｜ 可用 ${f(info.available)}")
            if (mvOfThis > 0) {
                val z = mvOfThis / info.capital * 100
                sb.append(" ｜ 本票占${"%.1f".format(z)}%")
            }
            if (btN > 0) sb.append(" ｜ 回测n=$btN")
            sb.toString()
        }
    }

    protected fun showEditRealPositionDialog() {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext().applicationContext)
                val positions = accountScopedPositions(db.realPositionDao().getAllActive())
                withContext(Dispatchers.Main) {
                    if (positions.isEmpty()) {
                        showDialog("编辑持仓", "暂无真实持仓可编辑\n\n请先添加真实持仓")
                        return@withContext
                    }

                    val labels = positions.mapIndexed { i, p ->
                        val nameLabel = p.stockName.ifEmpty { "⚠️待完善" }
                        "${i + 1}. $nameLabel(${p.stockCode}) ${p.quantity}股 @ ${"%.2f".format(p.avgBuyPrice)}"
                    }.toTypedArray()

                    android.app.AlertDialog.Builder(requireContext())
                        .setTitle("✏️ 选择要编辑的持仓")
                        .setItems(labels) { _, which ->
                            showEditRealPositionForm(positions[which])
                        }
                        .setNegativeButton("取消", null)
                        .show()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    showDialog("编辑持仓", "❌ 加载失败: ${e.message}")
                }
            }
        }
    }

    /** 编辑真实持仓表单（预填现有数据）。protected：实仓页行内「编辑」按钮复用（2026-09-23）。 */
    protected fun showEditRealPositionForm(position: RealPositionEntity) {
        val ctx = requireContext()
        val container = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(20, 10, 20, 10)
        }

        // 2026-10-07：账户总资金上下文（加仓/减仓 考虑总资金）
        val capInfoEdit = kotlinx.coroutines.runBlocking(kotlinx.coroutines.Dispatchers.IO) { accountCapitalInfo(ctx, accountId) }
        container.addView(android.widget.TextView(ctx).apply {
            text = capitalHintText(capInfoEdit)
            textSize = 11f
            setTextColor(Color.parseColor("#8D6E63"))
            setPadding(0, 0, 0, 8)
        })

        val codeEt = android.widget.EditText(ctx).apply {
            setText(position.stockCode); setSingleLine()
            hint = "股票代码（如 600276；也可填名称自动识别）"
        }
        val nameEt = android.widget.EditText(ctx).apply {
            setText(position.stockName); setSingleLine()
            hint = "股票名称（可留空，自动补全）"
        }
        wireCodeNameAutoFill(codeEt, nameEt)
        val qtyEt = android.widget.EditText(ctx).apply {
            setText(position.quantity.toString()); setSingleLine()
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            hint = "持有数量 (股)"
        }
        val priceEt = android.widget.EditText(ctx).apply {
            setText(if (position.avgBuyPrice > 0) "%.2f".format(position.avgBuyPrice) else "")
            setSingleLine()
            inputType = android.text.InputType.TYPE_CLASS_NUMBER or android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL
            hint = "买入均价"
        }
        val sectorEt = android.widget.EditText(ctx).apply {
            setText(position.sector); setSingleLine()
            hint = "板块 (可选)"
        }
        val notesEt = android.widget.EditText(ctx).apply {
            setText(position.notes); setSingleLine()
            hint = "备注 (可选)"
        }

        fun addLabel(text: String) {
            container.addView(android.widget.TextView(ctx).apply {
                this.text = text; textSize = 12f; setPadding(0, 8, 0, 2)
            })
        }
        addLabel("股票代码:"); container.addView(codeEt)
        addLabel("股票名称:"); container.addView(nameEt)
        addLabel("数量:"); container.addView(qtyEt)
        addLabel("均价:"); container.addView(priceEt)
        addLabel("板块:"); container.addView(sectorEt)
        addLabel("备注:"); container.addView(notesEt)
        // 2026-12-19 用户口径：逐票操作方式 做T / 解套 / 波段；解套=滚动T+正金字塔小加→回本清仓，
        // 波段=趋势未走完持有·见顶分批清；替代旧固定做T仓位档位。
        val holdModeValues = listOf(HoldMode.MANUAL, HoldMode.TT, HoldMode.UN, HoldMode.SWING)
        val holdModeSpinner = android.widget.Spinner(ctx).apply {
            adapter = android.widget.ArrayAdapter(ctx, android.R.layout.simple_spinner_item,
                listOf("手动（不自动交易）", "做T（动态分仓滚动）", "解套（滚动T+小批加仓·回本清理）",
                    "波段（趋势持有·见顶分批清仓）")).also {
                it.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
            }
            setSelection(holdModeValues.indexOf(HoldMode.modeOf(ctx, position.stockCode)).coerceAtLeast(0))
        }
        addLabel("操作方式:")
        container.addView(holdModeSpinner)
        val liveCheck = android.widget.CheckBox(ctx).apply {
            text = "实盘操作（不是模拟）"
            isChecked = HoldMode.isLive(ctx, position.stockCode)
            textSize = 12f
            setTextColor(android.graphics.Color.parseColor("#C62828"))
        }
        container.addView(liveCheck)
        val coreCheck = android.widget.CheckBox(ctx).apply {
            text = "★ 核心仓（预期好，单票上限放宽至 50%）"
            isChecked = position.isCore
            textSize = 12f
            setTextColor(android.graphics.Color.parseColor("#B26A00"))
        }
        container.addView(coreCheck)

        android.app.AlertDialog.Builder(ctx)
            .setTitle("✏️ 编辑持仓")
            .setView(container)
            .setPositiveButton("保存") { _, _ ->
                val name = nameEt.text.toString().trim()
                val qty = qtyEt.text.toString().trim().toIntOrNull() ?: 0
                val price = priceEt.text.toString().trim().toDoubleOrNull() ?: 0.0
                val sector = sectorEt.text.toString().trim()
                val notes = notesEt.text.toString().trim()
                // 与"添加持仓"同口径：支持中文名称 → 代码 自动解析；解析后仍非法则拒绝保存
                val rawCode = codeEt.text.toString().trim()
                val resolvedCode = com.chin.stockanalysis.ai.StockEntityExtractor.resolveSync(rawCode) ?: rawCode
                val code = com.chin.stockanalysis.agent.stock.StockAnalysisAgent.normalizeStockCode(resolvedCode)
                if (code.isEmpty()) {
                    android.widget.Toast.makeText(ctx, "❌ 股票代码无效（请输入数字代码，或正确的股票名称）", android.widget.Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                HoldMode.setMode(ctx, code, holdModeValues[holdModeSpinner.selectedItemPosition])
                HoldMode.setLive(ctx, code, liveCheck.isChecked)

                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(ctx.applicationContext)
                        db.realPositionDao().updatePosition(
                            id = position.id,
                            quantity = qty,
                            avgBuyPrice = price,
                            name = name,
                            sector = sector,
                            notes = notes,
                            isCore = coreCheck.isChecked
                        )
                        db.realPositionDao().updatePositionCode(position.id, code)
                        // 若原名称为空、现在仍未填，则异步补全；若已补全也一并写入
                        if (name.isEmpty()) {
                            try {
                                val resolved = com.chin.stockanalysis.stock.database.StockNameResolver
                                    .resolve(ctx.applicationContext, code)
                                if (resolved.isNotBlank() && resolved != code) {
                                    db.realPositionDao().updateStockName(position.id, resolved)
                                    Log.i(TAG, "✅ 编辑后名称已补全: $code → $resolved")
                                }
                            } catch (_: Exception) {}
                        }
                        withContext(Dispatchers.Main) {
                            val label = if (name.isNotEmpty()) name else code
                            android.widget.Toast.makeText(ctx, "✅ 已更新 $label", android.widget.Toast.LENGTH_SHORT).show()
                            refreshPositions()
                        }
                        // 持仓编辑自动 force 上传云端（PC 盘中守护 ≤10 分钟感知；60s 节流/未配置静默跳过）
                        try {
                            com.chin.stockanalysis.cloud.CloudSyncManager(ctx.applicationContext)
                                .autoSyncAfterHoldingsEdit()
                        } catch (_: Exception) {}
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) {
                            android.widget.Toast.makeText(ctx, "❌ 更新失败: ${e.message}", android.widget.Toast.LENGTH_SHORT).show()
                        }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 卖出/减仓真实持仓（先列出活跃真仓供选择，再弹出卖出表单） */
    protected fun showSellRealPositionDialog() {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext().applicationContext)
                val positions = accountScopedPositions(db.realPositionDao().getAllActive())
                withContext(Dispatchers.Main) {
                    if (positions.isEmpty()) {
                        showDialog("卖出/减仓", "暂无真实持仓可卖出\n\n请先添加真实持仓")
                        return@withContext
                    }

                    val labels = positions.mapIndexed { i, p ->
                        val nameLabel = p.stockName.ifEmpty { "⚠️待完善" }
                        "${i + 1}. $nameLabel(${p.stockCode}) ${p.quantity}股 @ ${"%.2f".format(p.avgBuyPrice)}"
                    }.toTypedArray()

                    android.app.AlertDialog.Builder(requireContext())
                        .setTitle("💰 选择要卖出/减仓的持仓")
                        .setItems(labels) { _, which ->
                            showSellRealPositionForm(positions[which])
                        }
                        .setNegativeButton("取消", null)
                        .show()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    showDialog("卖出/减仓", "❌ 加载失败: ${e.message}")
                }
            }
        }
    }

    /** 卖出/减仓表单（输入卖出数量和卖出价格）。protected：实仓页行内「卖出」按钮复用（2026-09-23）。 */
    protected fun showSellRealPositionForm(position: RealPositionEntity) {
        val ctx = requireContext()
        val container = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(20, 10, 20, 10)
        }

        val nameLabel = position.stockName.ifEmpty { "⚠️待完善" }
        container.addView(android.widget.TextView(ctx).apply {
            text = "当前: $nameLabel(${position.stockCode})\n持有 ${position.quantity}股 均价 ${"%.2f".format(position.avgBuyPrice)}"
            textSize = 11f; setTextColor(Color.parseColor("#666666"))
            setPadding(0, 0, 0, 8)
        })
        // 2026-10-07：账户总资金上下文 + 减仓后仓位占用（实时）
        val capInfo = kotlinx.coroutines.runBlocking(kotlinx.coroutines.Dispatchers.IO) { accountCapitalInfo(ctx, accountId) }
        container.addView(android.widget.TextView(ctx).apply {
            text = capitalHintText(capInfo)
            textSize = 11f; setTextColor(Color.parseColor("#8D6E63"))
            setPadding(0, 0, 0, 6)
        })
        val afterSellTv = android.widget.TextView(ctx).apply {
            textSize = 11f; setTextColor(Color.parseColor("#8D6E63")); setPadding(0, 4, 0, 0)
        }

        val qtyEt = android.widget.EditText(ctx).apply {
            hint = "卖出数量 (股，最多 ${position.quantity})"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            setSingleLine()
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        // 全仓开关：开启即把卖出数量置为全部持仓（卖出=清仓，与「清空」等效）
        val allInSwitch = android.widget.Switch(ctx).apply {
            text = "全仓"
            textSize = 12f
            setSingleLine()
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { leftMargin = 12 }
        }
        allInSwitch.setOnCheckedChangeListener { _, checked ->
            if (checked) {
                qtyEt.setText(position.quantity.toString())
                qtyEt.isEnabled = false
            } else {
                qtyEt.setText("")
                qtyEt.isEnabled = true
            }
        }
        val qtyRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = android.view.Gravity.CENTER_VERTICAL
            addView(qtyEt)
            addView(allInSwitch)
        }
        val priceEt = android.widget.EditText(ctx).apply {
            hint = "卖出价格"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER or android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL
            setSingleLine()
        }
        container.addView(qtyRow)
        container.addView(priceEt)
        container.addView(afterSellTv)

        val basePx = if (position.currentPrice > 0) position.currentPrice else position.avgBuyPrice
        fun updateAfterSell() {
            val q = qtyEt.text.toString().toIntOrNull() ?: 0
            val qq = Math.min(q, position.quantity)
            val px = priceEt.text.toString().toDoubleOrNull()?.takeIf { it > 0 } ?: basePx
            if (capInfo.capital <= 0) { afterSellTv.text = ""; return }
            val afterMv = capInfo.marketValue - qq * px
            val occ = afterMv / capInfo.capital * 100
            afterSellTv.text = "减仓后 仓位占用 ${"%.1f".format(occ)}%（账户持仓市值降至 ${"¥%,.0f".format(afterMv)}）"
        }
        val sellWatcher = object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
            override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) { updateAfterSell() }
            override fun afterTextChanged(s: android.text.Editable?) {}
        }
        qtyEt.addTextChangedListener(sellWatcher)
        priceEt.addTextChangedListener(sellWatcher)
        updateAfterSell()

        android.app.AlertDialog.Builder(ctx)
            .setTitle("💰 卖出/减仓")
            .setView(container)
            .setPositiveButton("确认卖出") { _, _ ->
                val sellQty = qtyEt.text.toString().trim().toIntOrNull() ?: 0
                val sellPrice = priceEt.text.toString().trim().toDoubleOrNull() ?: 0.0

                if (sellQty <= 0) {
                    android.widget.Toast.makeText(ctx, "请输入有效的卖出数量", android.widget.Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                if (sellQty > position.quantity) {
                    android.widget.Toast.makeText(ctx, "卖出数量不能超过持有数量(${position.quantity})", android.widget.Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }

                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(ctx.applicationContext)
                        val periodType = getQuantType()
                        val tradeDate = java.time.LocalDate.now().toString()

                        if (sellQty >= position.quantity) {
                            // 全部卖出 → 标记清仓
                            db.realPositionDao().markInactive(position.id)
                        } else {
                            // 部分卖出 → 更新剩余数量（均价沿用原成本基准）
                            val remainQty = position.quantity - sellQty
                            db.realPositionDao().updateQuantity(
                                id = position.id,
                                quantity = remainQty,
                                avgBuyPrice = position.avgBuyPrice
                            )
                        }

                        // 记录卖出信息到 TTradeRecordEntity（复用现有表，tradeType="REAL_SELL"）
                        val profit = (sellPrice - position.avgBuyPrice) * sellQty
                        val profitPct = if (position.avgBuyPrice > 0)
                            (sellPrice - position.avgBuyPrice) / position.avgBuyPrice * 100 else 0.0
                        db.tTradeRecordDao().insert(
                            TTradeRecordEntity(
                                stockCode = position.stockCode,
                                stockName = position.stockName,
                                tradeDate = tradeDate,
                                tradeType = "REAL_SELL",
                                quantity = sellQty,
                                price = sellPrice,
                                pairedPrice = position.avgBuyPrice,
                                profit = profit,
                                profitPct = profitPct,
                                status = "CLOSED",
                                periodType = periodType,
                                basePositionQty = position.quantity
                            )
                        )
                        Log.i(TAG, "💰 真仓卖出记录: ${position.stockCode} ${sellQty}股 @${sellPrice} 盈亏${"%.2f".format(profit)}")

                        // 2026-10-12：真实卖出/减仓 → 自动闭合对应 SIM 解套记录（回填 profit 使解套胜率反映真实结果）
                        runCatching {
                            val openRecs = db.tUnwindRecordDao().getOpenSimByCode(position.stockCode)
                            openRecs.firstOrNull()?.let { rec ->
                                val pPct = if (rec.price > 0) (sellPrice - rec.price) / rec.price * 100 else 0.0
                                val p = (sellPrice - rec.price) * rec.basePositionQty
                                db.tUnwindRecordDao().closeUnwind(rec.id, p, pPct)
                            }
                        }

                        withContext(Dispatchers.Main) {
                            val msg = if (sellQty >= position.quantity)
                                "✅ 已清仓 ${position.stockName.ifEmpty { position.stockCode }}"
                            else
                                "✅ 已减仓 ${position.stockName.ifEmpty { position.stockCode }} 剩余${position.quantity - sellQty}股"
                            android.widget.Toast.makeText(ctx, msg, android.widget.Toast.LENGTH_SHORT).show()
                            statusTv.text = msg
                            refreshPositions()
                        }
                        // 持仓减/清仓自动 force 上传云端（PC 盘中守护 ≤10 分钟感知；60s 节流/未配置静默跳过）
                        try {
                            com.chin.stockanalysis.cloud.CloudSyncManager(ctx.applicationContext)
                                .autoSyncAfterHoldingsEdit()
                        } catch (_: Exception) {}
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) {
                            android.widget.Toast.makeText(ctx, "❌ 卖出失败: ${e.message}", android.widget.Toast.LENGTH_SHORT).show()
                        }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 对真实持仓生成做T信号 */
    private fun showRealPositionTSignals() {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext().applicationContext)
                val positions = if (accountId.isNotEmpty())
                    db.realPositionDao().getAllActiveByAccount(accountId)
                else db.realPositionDao().getAllActive()

                if (positions.isEmpty()) {
                    withContext(Dispatchers.Main) {
                        showDialog("真实持仓做T", "暂无真实持仓\n\n请先添加真实持仓")
                    }
                    return@launch
                }

                val tEngine = TTradeEngine(requireContext().applicationContext)
                val allSignals = mutableListOf<TTradeSignal>()

                for (pos in positions) {
                    try {
                        val signals = tEngine.generateSignals(
                            pos.stockCode,
                            pos.quantity,
                            "RealPosition"
                        )
                        allSignals.addAll(signals)
                    } catch (_: Exception) {}
                }

                // 保存推荐记录（自动去重）
                if (allSignals.isNotEmpty()) {
                    tEngine.saveRecommendations(allSignals, "REAL")
                }

                withContext(Dispatchers.Main) {
                    val sb = StringBuilder()
                    sb.appendLine("真实持仓做T建议")
                    sb.appendLine("持仓 ${positions.size} 只 | 信号 ${allSignals.size} 个")
                    sb.appendLine("─".repeat(50))

                    if (allSignals.isEmpty()) {
                        sb.appendLine()
                        sb.appendLine("暂无做T信号")
                        sb.appendLine()
                        sb.appendLine("做T条件：")
                        sb.appendLine("• 股价接近支撑位 + RSI超卖 → 做T买入")
                        sb.appendLine("• 股价接近阻力位 + RSI超买 → 反T卖出")
                        sb.appendLine("• 需有底仓才能做T")
                        sb.appendLine()
                        sb.appendLine("💡 提示：做T信号基于技术分析（RSI+量能+K线形态+趋势），")
                        sb.appendLine("请在券商APP手动执行后记录结果")
                    } else {
                        // 趋势预警（最优先显示）
                        val risingStocks = allSignals.filter {
                            it.trendDirection.contains("上升") || it.trendDirection.contains("准备上升")
                        }
                        val fallingStocks = allSignals.filter {
                            it.trendDirection.contains("下跌") || it.trendDirection.contains("准备下跌")
                        }
                        if (risingStocks.isNotEmpty()) {
                            sb.appendLine("⚡ 准备上升: ${risingStocks.joinToString { it.stockName }}")
                        }
                        if (fallingStocks.isNotEmpty()) {
                            sb.appendLine("⚡ 准备下跌: ${fallingStocks.joinToString { it.stockName }}")
                        }
                        if (risingStocks.isNotEmpty() || fallingStocks.isNotEmpty()) {
                            sb.appendLine("─".repeat(50))
                        }

                        for (sig in allSignals) {
                            val typeLabel = when (sig.signalType) {
                                TTradeType.T_BUY -> "🟢 做T买入"
                                TTradeType.T_SELL -> "🔴 做T卖出(配对)"
                                TTradeType.RT_SELL -> "🟡 反T卖出"
                                TTradeType.RT_BUY -> "🔵 反T买回(配对)"
                            }
                            val trendIcon = when {
                                sig.trendDirection.contains("上升") -> "📈"
                                sig.trendDirection.contains("下跌") -> "📉"
                                else -> "➡️"
                            }
                            sb.appendLine("▸ $typeLabel ${sig.stockName}(${sig.stockCode})")
                            sb.appendLine("  $trendIcon 趋势: ${sig.trendDirection} | 置信度: ${sig.confidence}%")
                            sb.appendLine("  RSI: ${"%.0f".format(sig.rsi)} | 量比: ${"%.1f".format(sig.volumeRatio)}" +
                                if (sig.patternName.isNotEmpty()) " | 形态: ${sig.patternName}" else "")
                            sb.appendLine("  数量: ${sig.quantity}股 | 建议价: ${"%.2f".format(sig.suggestedPrice)} → 目标: ${"%.2f".format(sig.targetPrice)}")
                            sb.appendLine("  原因: ${sig.reason}")
                            sb.appendLine()
                        }
                        sb.appendLine("─".repeat(50))
                        sb.appendLine("💡 请在券商APP手动执行以上建议")
                        sb.appendLine("💡 执行后可通过「做T统计」记录结果")
                    }

                    showDialog("真实持仓做T建议", sb.toString())
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    showDialog("真实持仓做T", "❌ 加载失败: ${e.message}")
                }
            }
        }
    }

    /** 真实持仓做T统计 */
    private fun showRealPositionTStats() {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val periodType = getQuantType()
                val st = TTradeEngine(requireContext().applicationContext).getTTradeStats(periodType)
                val tRate = if (st.tCount > 0) st.tWin * 100.0 / st.tCount else 0.0
                val rtRate = if (st.rtCount > 0) st.rtWin * 100.0 / st.rtCount else 0.0

                withContext(Dispatchers.Main) {
                    val sb = StringBuilder()
                    sb.appendLine("📊 做T统计 ($periodType)")
                    sb.appendLine("─".repeat(40))
                    sb.appendLine("💰 总盈亏: ${"%.2f".format(st.totalProfit)}")
                    sb.appendLine("📈 总胜率: ${"%.1f".format(st.winRate)}%")
                    sb.appendLine("✅ 已完成: ${st.totalTrades} 笔 ｜ ⏳ 未平仓: ${st.openCount} 笔")
                    sb.appendLine()
                    // 2026-11-12：做T/反T 分开统计
                    sb.appendLine("🟢 做T(正T·先买后卖): ${st.tWin}/${st.tCount} 笔 胜率 ${"%.1f".format(tRate)}% 盈亏 ${"%.2f".format(st.tProfit)}")
                    sb.appendLine("🔵 反T(反T·先卖后买): ${st.rtWin}/${st.rtCount} 笔 胜率 ${"%.1f".format(rtRate)}% 盈亏 ${"%.2f".format(st.rtProfit)}")
                    sb.appendLine()
                    sb.appendLine("💡 含真实+模拟持仓；正T看低吸后反弹，反T看高抛后回落")
                    showDialog("做T统计", sb.toString())
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    showDialog("做T统计", "❌ 加载失败: ${e.message}")
                }
            }
        }
    }

    /** 自动检测真实持仓的做T机会并在状态栏通知（refreshPositions 渲染完成后调用） */
    protected fun checkRealPositionTSignals() {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext().applicationContext)
                val positions = if (accountId.isNotEmpty())
                    db.realPositionDao().getAllActiveByAccount(accountId)
                else db.realPositionDao().getAllActive()
                if (positions.isEmpty()) return@launch

                val tEngine = TTradeEngine(requireContext().applicationContext)
                val allSignals = mutableListOf<TTradeSignal>()
                val details = mutableListOf<String>()

                for (pos in positions) {
                    try {
                        val signals = tEngine.generateSignals(
                            pos.stockCode, pos.quantity, "RealPosition"
                        )
                        if (signals.isNotEmpty()) {
                            allSignals.addAll(signals)
                            for (sig in signals) {
                                val typeLabel = when (sig.signalType) {
                                    TTradeType.T_BUY -> "做T买入"
                                    TTradeType.T_SELL -> "做T卖出"
                                    TTradeType.RT_SELL -> "反T卖出"
                                    TTradeType.RT_BUY -> "反T买回"
                                }
                                details.add(
                                    "${sig.stockName}(${sig.stockCode}) $typeLabel " +
                                    "建议价${"%.2f".format(sig.suggestedPrice)} → 目标${"%.2f".format(sig.targetPrice)}"
                                )
                            }
                        }
                    } catch (_: Exception) {}
                }

                // 保存推荐记录（自动去重）
                if (allSignals.isNotEmpty()) {
                    tEngine.saveRecommendations(allSignals, "REAL")
                }

                // 获取今日待处理推荐数
                val pendingCount = tEngine.getRecommendationStats().todayPending

                val totalSignals = allSignals.size
                withContext(Dispatchers.Main) {
                    // 更新买卖评估按钮显示待处理推荐数
                    tTradeBtn.text = if (pendingCount > 0) "💰买卖评估($pendingCount) ▾" else "💰买卖评估 ▾"

                    if (totalSignals > 0) {
                        Log.i(TAG, "真仓做T信号: 共 $totalSignals 个\n${details.joinToString("\n")}")
                        statusTv.text = "做T信号: $totalSignals 个 ▾"
                        statusTv.setTextColor(Color.parseColor("#FFB300"))
                        statusTv.setClickable(true)
                        statusTv.setOnClickListener { showRealPositionTSignals() }
                    }
                }
            } catch (_: Exception) {}
        }
    }

    // ═══════════════════════════════════════════════════
    // 做 T（T+0 日内交易）
    // ═══════════════════════════════════════════════════

    /** 显示做 T 面板 */
    /** 工作台顶部「🔄做T信号」全局入口（作用于当前周期页） */
    fun triggerTTradeSignal() { showTTradeMenu() }

    /** 工作台顶部「💰卖出评估」全局入口（作用于当前周期页） */
    fun triggerSellEvaluation() { runAutoSellEvaluation() }

    protected open fun showTTradeMenu() {
        val periodType = getQuantType()
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val tEngine = TTradeEngine(requireContext())

                // 获取当前周期持仓
                val holdingOrders = db.strategyTradeOrderDao().getRecent(500)
                    .filter { (it.status == "BUYING" || it.status == "PENDING") && it.orderType == periodType }

                // 为模拟持仓生成做T信号
                val allSignals = mutableListOf<TTradeSignal>()
                for (order in holdingOrders) {
                    val signals = tEngine.generateSignals(order.stockCode, order.quantity, periodType)
                    allSignals.addAll(signals)
                }

                // 同时检查真实持仓的做T信号
                val realPositions = db.realPositionDao().getAllActive()
                for (pos in realPositions) {
                    if (pos.quantity <= 0) continue
                    val realSignals = tEngine.generateSignals(pos.stockCode, pos.quantity, "RealPosition")
                    allSignals.addAll(realSignals)
                }

                // 获取做T统计
                val stats = tEngine.getTTradeStats(periodType)

                // 获取今日推荐（后台监控生成的）
                val todayRecommendations = tEngine.getTodayRecommendations()

                // 获取推荐历史（近7天）
                val history = tEngine.getRecommendationHistory(7)

                // 获取推荐统计
                val recStats = tEngine.getRecommendationStats()

                // 获取今日做T统计摘要（含虚拟成功率）
                val today = java.time.LocalDate.now().toString()
                val dailySummary = tEngine.getDailySummary(today, periodType)

                // 获取做T成功率（7天 + 30天）
                val successRate7d = tEngine.getSuccessRate(7)
                val successRate30d = tEngine.getSuccessRate(30)

                // 在 IO 线程获取市场报告（suspend function）
                val marketReport = try {
                    com.chin.stockanalysis.strategy.market.MarketAnalyzer.analyze(requireContext(), emptyList())
                } catch (_: Exception) { null }

                // 2026-10-09：预取持仓成本/账户 + 实时价，做T卡片按持仓分账户指导
                val dbT = StockDatabase.getInstance(requireContext())
                val positionsByCode = runCatching { dbT.realPositionDao().getAllActive().associateBy { it.stockCode } }.getOrDefault(emptyMap())
                val rtCodes = (todayRecommendations + history).map { it.stockCode }.distinct()
                val priceMap = runCatching {
                    StockDataSourceFactory.createDefaultRepository(requireContext())
                        .getRealtime(rtCodes).mapValues { it.value.price }
                }.getOrDefault(emptyMap())

                withContext(Dispatchers.Main) {
                    // 更新买卖评估按钮显示待处理推荐数
                    tTradeBtn.text = if (recStats.todayPending > 0) "💰买卖评估(${recStats.todayPending}) ▾" else "💰买卖评估 ▾"
                    showTTradeDialog(allSignals, stats, periodType, todayRecommendations, history, recStats, dailySummary, marketReport, successRate7d, successRate30d, positionsByCode, priceMap)
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    android.widget.Toast.makeText(requireContext(), "做T面板加载失败: ${e.message}", android.widget.Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    /** 显示做T交易对话框（含推荐历史和每日统计） */
    /**
     * 做T推荐「事后复盘」判定：用推荐后实际走势（peak/trough）判断指导是否正确。
     *
     * - 买侧(T_BUY/RT_BUY)：建议低吸价 suggestedPrice，目标 targetPrice(更高)。
     *   正确 = 后续最低价触及低吸区(trough<=suggested)，或最高价达目标(peak>=target)。
     * - 卖侧(RT_SELL/T_SELL)：建议高抛价 suggestedPrice，目标 targetPrice(更低)。
     *   正确 = 后续最高价触及高抛区(peak>=suggested)，或最低价达目标(trough<=target)。
     * 数据缺失(peak/trough 均为0)时回退「已过期(无走势数据)」。
     */
    private fun recommendationVerdict(rec: TTradeRecommendationEntity): Pair<String, String> {
        val peak = rec.peakPriceAfter
        val trough = rec.troughPriceAfter
        if (peak <= 0 && trough <= 0) {
            // 区分「假期/未开盘」与「真·数据缺失」：A股长假(如国庆)期间无后续交易，
            // 不应判“已过期”，应提示待开盘后评估（明天 10-08 才开盘）。
            val td = runCatching { java.time.LocalDate.parse(rec.tradeDate) }.getOrNull()
            val today = java.time.LocalDate.now()
            return when {
                td != null && td.isAfter(today) -> "⏳ 未到交易日(待开盘)" to "#9E9E9E"
                td != null && !com.chin.stockanalysis.ui.TradingDayPickerView.isTradingDay(td) ->
                    "⏳ 假期未开盘(待评估)" to "#9E9E9E"
                else -> "已过期(无走势数据)" to "#FF9800"
            }
        }
        val buySide = rec.signalType == "T_BUY" || rec.signalType == "RT_BUY"
        return if (buySide) {
            val dipped = trough > 0 && trough <= rec.suggestedPrice
            val targetHit = peak > 0 && peak >= rec.targetPrice
            when {
                dipped && targetHit -> "✅完美做T(低吸→目标)" to "#2E7D32"
                dipped -> "✅指导正确(触及低吸区)" to "#2E7D32"
                targetHit -> "✅目标达成" to "#2E7D32"
                else -> "❌未触及低吸区(指导偏差)" to "#C62828"
            }
        } else {
            val rose = peak > 0 && peak >= rec.suggestedPrice
            val targetHit = trough > 0 && trough <= rec.targetPrice
            when {
                rose && targetHit -> "✅完美反T(高抛→目标)" to "#2E7D32"
                rose -> "✅指导正确(触及高抛区)" to "#2E7D32"
                targetHit -> "✅目标达成" to "#2E7D32"
                else -> "❌未触及高抛区(指导偏差)" to "#C62828"
            }
        }
    }

    private fun showTTradeDialog(
        signals: List<TTradeSignal>,
        stats: TTradeStats,
        periodType: String,
        todayRecommendations: List<TTradeRecommendationEntity>,
        history: List<TTradeRecommendationEntity>,
        recStats: RecommendationStats,
        dailySummary: DailyTSummary,
        marketReport: com.chin.stockanalysis.strategy.market.MarketAnalyzer.MarketReport? = null,
        successRate7d: TTradeSuccessRate? = null,
        successRate30d: TTradeSuccessRate? = null,
        positionsByCode: Map<String, RealPositionEntity> = emptyMap(),
        priceMap: Map<String, Double> = emptyMap()
    ) {
        dismissActiveEvalDialog()  // 做T面板弹出前关闭旧的评估对话框，避免一键评估时叠加
        val dialog = android.app.Dialog(requireContext())
        dialog.setTitle("做T面板 — $periodType")
        activeEvalDialog = dialog
        val scrollView = android.widget.ScrollView(requireContext())
        val container = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(16, 16, 16, 16)
        }

        // ── 市场环境区（外盘 + 大盘方向） ──
        try {
            if (marketReport != null) {
            val trend = marketReport.trend
            val overseas = marketReport.overseas
            val trendLabel = when (trend.direction) {
                "BULLISH" -> "多头 ↑"
                "BEARISH" -> "空头 ↓"
                else -> "震荡 ↔"
            }
            val trendColor = when (trend.direction) {
                "BULLISH" -> "#2E7D32"
                "BEARISH" -> "#C62828"
                else -> "#FF9800"
            }
            val overseasLabel = when (overseas?.direction) {
                "BULLISH" -> "偏多 ↑"
                "BEARISH" -> "偏空 ↓"
                else -> "中性"
            }
            val overseasColor = when (overseas?.direction) {
                "BULLISH" -> "#2E7D32"
                "BEARISH" -> "#C62828"
                else -> "#666666"
            }
            val weightedChange = overseas?.weightedChange?.let { "%.2f%%".format(it) } ?: "-"
            container.addView(TextView(requireContext()).apply {
                text = "大盘: $trendLabel (强度${trend.strength}) | 外盘: $overseasLabel ($weightedChange)"
                textSize = 11f
                setTextColor(Color.parseColor(trendColor))
                setPadding(0, 0, 0, 2)
            })
            if (!overseas?.impactHint.isNullOrEmpty()) {
                container.addView(TextView(requireContext()).apply {
                    text = "外盘影响: ${overseas.impactHint}"
                    textSize = 10f; setTextColor(Color.parseColor(overseasColor))
                    setPadding(0, 0, 0, 4)
                })
            }
            }
        } catch (_: Exception) {
            // 市场数据加载失败时不阻塞 UI
        }

        // ── 做T统计区 ──
        val winRateStr = "%.1f%%".format(stats.winRate)
        val profitStr = "%.2f".format(stats.totalProfit)
        container.addView(TextView(requireContext()).apply {
            text = "做T统计: 总盈亏 $profitStr | 胜率 $winRateStr | 已完成 ${stats.totalTrades} 笔 | 未平仓 ${stats.openCount} 笔"
            textSize = 11f; setTextColor(Color.parseColor("#333333"))
            setPadding(0, 0, 0, 4)
        })

        // 推荐统计
        container.addView(TextView(requireContext()).apply {
            text = "推荐统计: 今日待处理 ${recStats.todayPending} 条 | 近7天已执行 ${recStats.weekExecuted} 条"
            textSize = 10f; setTextColor(Color.parseColor("#666666"))
            setPadding(0, 0, 0, 8)
        })

        // ── 今日做T统计摘要 ──
        if (dailySummary.totalRecommendations > 0) {
            container.addView(TextView(requireContext()).apply {
                text = "今日做T统计: 推荐 ${dailySummary.totalRecommendations} 条 | " +
                       "目标触及 ${dailySummary.targetHitCount} 条 | " +
                       "虚拟成功率 ${"%.1f".format(dailySummary.virtualSuccessRate)}% | " +
                       "已执行 ${dailySummary.executedCount} 条"
                textSize = 10f
                setTextColor(Color.parseColor(if (dailySummary.virtualSuccessRate >= 50) "#2E7D32" else "#C62828"))
                setPadding(0, 0, 0, 8)
            })
        }

        // ── 做T成功率统计（7天 / 30天） ──
        val sr7 = successRate7d
        val sr30 = successRate30d
        if ((sr7 != null && sr7.total > 0) || (sr30 != null && sr30.total > 0)) {
            // 分隔线
            container.addView(View(requireContext()).apply {
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dpToPx(1))
                setBackgroundColor(Color.parseColor("#E0E0E0"))
                setPadding(0, 4, 0, 4)
            })

            container.addView(TextView(requireContext()).apply {
                text = "做T成功率:"
                textSize = 12f; setTypeface(null, android.graphics.Typeface.BOLD)
                setTextColor(Color.parseColor("#1565C0"))
                setPadding(0, 4, 0, 4)
            })

            // 7天成功率
            if (sr7 != null && sr7.total > 0) {
                val rateColor = if (sr7.overallSuccessRate >= 50) "#2E7D32" else "#C62828"
                container.addView(TextView(requireContext()).apply {
                    text = "近7天: 共${sr7.total}条 | 触及目标 ${sr7.hitCount}条 (${ "%.1f%%".format(sr7.overallSuccessRate)}) | " +
                           "盈利 ${sr7.profitableCount}条 (${ "%.1f%%".format(sr7.profitRate)}) | " +
                           "做T ${sr7.tCount}条(${ "%.0f%%".format(sr7.tSuccessRate)}) 反T ${sr7.rtCount}条(${ "%.0f%%".format(sr7.rtSuccessRate)}) | " +
                           "均盈 ${"%.2f%%".format(sr7.avgVirtualProfitPct)}"
                    textSize = 10f; setTextColor(Color.parseColor(rateColor))
                    setPadding(0, 0, 0, 4)
                })
            }

            // 30天成功率
            if (sr30 != null && sr30.total > 0) {
                val rateColor30 = if (sr30.overallSuccessRate >= 50) "#2E7D32" else "#C62828"
                container.addView(TextView(requireContext()).apply {
                    text = "近30天: 共${sr30.total}条 | 触及目标 ${sr30.hitCount}条 (${ "%.1f%%".format(sr30.overallSuccessRate)}) | " +
                           "盈利 ${sr30.profitableCount}条 (${ "%.1f%%".format(sr30.profitRate)}) | " +
                           "做T ${sr30.tCount}条(${ "%.0f%%".format(sr30.tSuccessRate)}) 反T ${sr30.rtCount}条(${ "%.0f%%".format(sr30.rtSuccessRate)}) | " +
                           "均盈 ${"%.2f%%".format(sr30.avgVirtualProfitPct)}"
                    textSize = 10f; setTextColor(Color.parseColor(rateColor30))
                    setPadding(0, 0, 0, 8)
                })
            }
        }

        // ── 当前做T信号（即时生成的） ──
        container.addView(TextView(requireContext()).apply {
            text = if (signals.isEmpty()) "即时做T信号: 无" else "即时做T信号 (${signals.size} 个):"
            textSize = 12f; setTypeface(null, android.graphics.Typeface.BOLD)
            setTextColor(Color.parseColor("#333333"))
            setPadding(0, 8, 0, 4)
        })

        if (signals.isEmpty()) {
            container.addView(TextView(requireContext()).apply {
                text = "暂无做T信号\n做T条件：股价接近支撑位→做T买入 / 接近阻力位→反T卖出"
                textSize = 10f; setTextColor(Color.parseColor("#999999"))
                setPadding(0, 4, 0, 8)
            })
        } else {
            for (signal in signals) {
                val signalColor = when (signal.signalType) {
                    TTradeType.T_BUY, TTradeType.T_SELL -> Color.parseColor("#E53935")
                    TTradeType.RT_SELL, TTradeType.RT_BUY -> Color.parseColor("#43A047")
                }
                val signalCard = LinearLayout(requireContext()).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(12, 8, 12, 8)
                    setBackgroundColor(Color.parseColor("#F5F5F5"))
                    layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                        bottomMargin = 8
                    }
                }
                signalCard.addView(TextView(requireContext()).apply {
                    val trendIcon = when {
                        signal.trendDirection.contains("上升") -> "📈"
                        signal.trendDirection.contains("下跌") -> "📉"
                        else -> "➡️"
                    }
                    val trendLine = if (signal.trendDirection.isNotEmpty())
                        "$trendIcon 趋势: ${signal.trendDirection} | 置信度: ${signal.confidence}%\n" else ""
                    val rsiLine = if (signal.rsi != 50.0 || signal.volumeRatio != 1.0)
                        "RSI: ${"%.0f".format(signal.rsi)} | 量比: ${"%.1f".format(signal.volumeRatio)}" +
                        if (signal.patternName.isNotEmpty()) " | 形态: ${signal.patternName}" else ""
                        else ""
                    val rsiLineFull = if (rsiLine.isNotEmpty()) "$rsiLine\n" else ""

                    text = "${signal.stockName} (${signal.stockCode})\n" +
                           "操作: ${signal.signalType.label} ${signal.signalType.desc}\n" +
                           trendLine +
                           rsiLineFull +
                           "价格: ${"%.2f".format(signal.suggestedPrice)} → 目标 ${"%.2f".format(signal.targetPrice)}\n" +
                           "数量: ${signal.quantity}股 | 预期收益: ${"%.2f%%".format(signal.expectedProfitPct)}\n" +
                           "原因: ${signal.reason}"
                    textSize = 10f; setTextColor(Color.parseColor("#444444"))
                    setLineSpacing(2f, 1f)
                })
                // 执行按钮
                val btnRow = LinearLayout(requireContext()).apply {
                    orientation = LinearLayout.HORIZONTAL
                    setPadding(0, 4, 0, 0)
                }
                btnRow.addView(Button(requireContext()).apply {
                    text = "执行 ${signal.signalType.label}"
                    textSize = 10f
                    setTextColor(Color.WHITE)
                    setBackgroundColor(signalColor)
                    setPadding(4, 1, 4, 1)
                    setMinWidth(0); setMinimumWidth(0)
                    layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dpToPx(22)).apply {
                        marginEnd = 8
                    }
                    setOnClickListener {
                        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                            try {
                                val tEngine = TTradeEngine(requireContext())
                                tEngine.executeTTrade(signal, periodType)
                                // 同时在推荐表中查找匹配的推荐并标记为已执行
                                val today = java.time.LocalDate.now().toString()
                                val signalTypeStr = when (signal.signalType) {
                                    TTradeType.T_BUY -> "T_BUY"
                                    TTradeType.T_SELL -> "T_SELL"
                                    TTradeType.RT_SELL -> "RT_SELL"
                                    TTradeType.RT_BUY -> "RT_BUY"
                                }
                                val matching = todayRecommendations.find {
                                    it.stockCode == signal.stockCode && it.signalType == signalTypeStr && it.status == "PENDING"
                                }
                                if (matching != null) {
                                    tEngine.markRecommendationExecuted(matching.id, signal.suggestedPrice)
                                }
                                withContext(Dispatchers.Main) {
                                    android.widget.Toast.makeText(requireContext(), "${signal.signalType.label} 已执行", android.widget.Toast.LENGTH_SHORT).show()
                                    dialog.dismiss()
                                    showTTradeMenu()
                                }
                            } catch (e: Exception) {
                                withContext(Dispatchers.Main) {
                                    android.widget.Toast.makeText(requireContext(), "执行失败: ${e.message}", android.widget.Toast.LENGTH_SHORT).show()
                                }
                            }
                        }
                    }
                })
                signalCard.addView(btnRow)
                container.addView(signalCard)
            }
        }

        // ── 今日推荐（后台监控生成的） ──
        val pendingRecs = todayRecommendations.filter { it.status == "PENDING" }
        if (pendingRecs.isNotEmpty()) {
            // 分隔线
            container.addView(View(requireContext()).apply {
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dpToPx(1))
                setBackgroundColor(Color.parseColor("#DDDDDD"))
                setPadding(0, 8, 0, 8)
            })

            container.addView(TextView(requireContext()).apply {
                text = "后台推荐 (${pendingRecs.size} 条待处理):"
                textSize = 12f; setTypeface(null, android.graphics.Typeface.BOLD)
                setTextColor(Color.parseColor("#1565C0"))
                setPadding(0, 4, 0, 4)
            })

            for (rec in pendingRecs) {
                val recCard = createRecommendationCard(rec, dialog, positionsByCode, priceMap)
                container.addView(recCard)
            }
        }

        // ── 推荐历史（近7天，含已处理） ──
        val processedHistory = history.filter { it.status != "PENDING" }.take(20)
        if (processedHistory.isNotEmpty()) {
            // 分隔线
            container.addView(View(requireContext()).apply {
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dpToPx(1))
                setBackgroundColor(Color.parseColor("#DDDDDD"))
                setPadding(0, 8, 0, 8)
            })

            container.addView(TextView(requireContext()).apply {
                text = "推荐历史 (近7天 ${processedHistory.size} 条):"
                textSize = 12f; setTypeface(null, android.graphics.Typeface.BOLD)
                setTextColor(Color.parseColor("#666666"))
                setPadding(0, 4, 0, 4)
            })

            for (rec in processedHistory) {
                val (statusLabel, statusColor) = when (rec.status) {
                    "EXECUTED" -> "已执行" to "#43A047"
                    "IGNORED" -> "已忽略" to "#9E9E9E"
                    "EXPIRED" -> recommendationVerdict(rec)
                    "TARGET_HIT" -> "✅目标触及" to "#2E7D32"
                    "TARGET_MISSED" -> "❌目标未达" to "#C62828"
                    else -> rec.status to "#666666"
                }
                val signalLabel = when (rec.signalType) {
                    "T_BUY" -> "做T买入"
                    "T_SELL" -> "做T卖出"
                    "RT_SELL" -> "反T卖出"
                    "RT_BUY" -> "反T买回"
                    else -> rec.signalType
                }
                // 判断时间（从 createdAt 时间戳）
                val judgeTime = if (rec.createdAt > 0) {
                    java.text.SimpleDateFormat("HH:mm", java.util.Locale.getDefault())
                        .format(java.util.Date(rec.createdAt))
                } else ""
                // 虚拟盈亏
                val profitStr = if (rec.virtualProfitPct != 0.0) {
                    "${if (rec.virtualProfitPct > 0) "+" else ""}${"%.2f%%".format(rec.virtualProfitPct)}"
                } else ""
                val profitColor = if (rec.virtualProfitPct > 0) "#2E7D32" else if (rec.virtualProfitPct < 0) "#C62828" else "#999999"

                val histCard = LinearLayout(requireContext()).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(8, 4, 8, 4)
                    layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                        bottomMargin = 2
                    }
                }
                // 第一行：日期 股票 信号 状态
                val row1 = LinearLayout(requireContext()).apply {
                    orientation = LinearLayout.HORIZONTAL
                }
                row1.addView(TextView(requireContext()).apply {
                    text = "${rec.tradeDate.takeLast(5)} $judgeTime ${rec.stockName.take(6)} $signalLabel"
                    textSize = 9f; setTextColor(Color.parseColor("#555555"))
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                })
                row1.addView(TextView(requireContext()).apply {
                    text = statusLabel
                    textSize = 9f; setTextColor(Color.parseColor(statusColor))
                    setTypeface(null, android.graphics.Typeface.BOLD)
                })
                histCard.addView(row1)
                // 第二行：推荐价 目标价 虚拟盈亏
                val detailLine = "推荐 ${"%.2f".format(rec.suggestedPrice)} → 目标 ${"%.2f".format(rec.targetPrice)}" +
                        if (profitStr.isNotEmpty()) " | 盈亏 $profitStr" else ""
                histCard.addView(TextView(requireContext()).apply {
                    text = detailLine
                    textSize = 8f; setTextColor(Color.parseColor(profitColor))
                    setPadding(0, 1, 0, 0)
                })
                container.addView(histCard)
            }
        }

        scrollView.addView(container)
        // 底部关闭按钮
        container.addView(Button(requireContext()).apply {
            text = "关闭"
            textSize = 12f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#757575"))
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dpToPx(36)).apply {
                topMargin = dpToPx(12)
            }
            setOnClickListener { dialog.dismiss() }
        })
        dialog.setContentView(scrollView)
        dialog.window?.setLayout(
            android.view.WindowManager.LayoutParams.MATCH_PARENT,
            android.view.WindowManager.LayoutParams.WRAP_CONTENT
        )
        dialog.show()
    }

    /** 创建推荐卡片（含执行/忽略按钮） */
    private fun createRecommendationCard(
        rec: TTradeRecommendationEntity,
        dialog: android.app.Dialog,
        positionsByCode: Map<String, RealPositionEntity> = emptyMap(),
        priceMap: Map<String, Double> = emptyMap()
    ): LinearLayout {
        val signalLabel = when (rec.signalType) {
            "T_BUY" -> "做T买入"
            "T_SELL" -> "做T卖出"
            "RT_SELL" -> "反T卖出"
            "RT_BUY" -> "反T买回"
            else -> rec.signalType
        }
        val signalColor = when (rec.signalType) {
            "T_BUY", "T_SELL" -> Color.parseColor("#E53935")
            else -> Color.parseColor("#43A047")
        }

        val card = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(12, 8, 12, 8)
            setBackgroundColor(Color.parseColor("#E3F2FD"))
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                bottomMargin = 6
            }
        }

        card.addView(TextView(requireContext()).apply {
            text = "${rec.stockName} (${rec.stockCode.takeLast(6)})\n" +
                   "操作: $signalLabel\n" +
                   "推荐价: ${"%.2f".format(rec.suggestedPrice)} → 目标 ${"%.2f".format(rec.targetPrice)}\n" +
                   "数量: ${rec.quantity}股 | 预期: ${"%.2f%%".format(rec.expectedProfitPct)}"
            textSize = 10f; setTextColor(Color.parseColor("#333333"))
            setLineSpacing(2f, 1f)
        })

        // 区间位置 + 做T时机（复刻 PC range_context，做T 引擎本地计算）
        val rangeTxt = buildString {
            if (rec.rangePos != null) append("区间位置 %.1f%%".format(rec.rangePos))
            if (!rec.rangeTiming.isNullOrBlank()) {
                if (rec.rangePos != null) append("  ")
                append(rec.rangeTiming)
            }
        }
        if (rangeTxt.isNotBlank()) {
            card.addView(TextView(requireContext()).apply {
                text = rangeTxt
                textSize = 9f; setTextColor(Color.parseColor("#1565C0"))
                setLineSpacing(2f, 1f)
            })
        }

        // 持仓成本/账户 + 实时价 → 分账户指导（2026-10-09：成本不同、仓位不同，操作不同）
        val posRec = positionsByCode[rec.stockCode] ?: positionsByCode[rec.stockCode.takeLast(6)]
        val rtPx = priceMap[rec.stockCode] ?: priceMap[rec.stockCode.takeLast(6)] ?: posRec?.currentPrice
        val cost = posRec?.avgBuyPrice ?: 0.0
        val posInfo = if (posRec != null) {
            "账户 ${posRec.accountId} | 成本 ¥%.2f | 持仓 %d 股".format(cost, posRec.quantity)
        } else {
            "账户 - | 模拟/无持仓记录"
        }
        card.addView(TextView(requireContext()).apply {
            text = posInfo
            textSize = 9f; setTextColor(Color.parseColor("#555555"))
            setLineSpacing(2f, 1f)
        })
        if (rtPx != null && rtPx > 0 && posRec != null && cost > 0) {
            val pnl = (rtPx - cost) / cost * 100.0
            val advice = when {
                rtPx >= cost -> when (rec.signalType) {
                    "RT_SELL", "RT_BUY" -> "盈利仓·优先高抛(反T)锁利"
                    else -> "盈利仓·低吸后冲高抛更安全"
                }
                else -> when (rec.signalType) {
                    "T_BUY", "RT_BUY" -> "套牢仓·仅低吸摊薄, 勿追加仓; 反弹至成本先减"
                    else -> "套牢仓·高抛降仓, 反弹再接"
                }
            }
            val pnlColor = if (pnl >= 0) "#2E7D32" else "#C62828"
            card.addView(TextView(requireContext()).apply {
                text = "现价 ¥%.2f (%s%.1f%%) · %s".format(rtPx, if (pnl >= 0) "+" else "", pnl, advice)
                textSize = 9f; setTextColor(Color.parseColor(pnlColor))
                setLineSpacing(2f, 1f)
            })
        } else if (rtPx != null && rtPx > 0) {
            card.addView(TextView(requireContext()).apply {
                text = "现价 ¥%.2f (实时)".format(rtPx)
                textSize = 9f; setTextColor(Color.parseColor("#555555"))
                setLineSpacing(2f, 1f)
            })
        }

        // 按钮行
        val btnRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 4, 0, 0)
        }

        // 执行按钮
        btnRow.addView(Button(requireContext()).apply {
            text = "已执行"
            textSize = 10f
            setTextColor(Color.WHITE)
            setBackgroundColor(signalColor)
            setPadding(4, 1, 4, 1)
            setMinWidth(0); setMinimumWidth(0)
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dpToPx(22)).apply {
                marginEnd = 8
            }
            setOnClickListener {
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val tEngine = TTradeEngine(requireContext())
                        tEngine.markRecommendationExecuted(rec.id, rec.suggestedPrice)
                        withContext(Dispatchers.Main) {
                            android.widget.Toast.makeText(requireContext(), "已标记为执行", android.widget.Toast.LENGTH_SHORT).show()
                            dialog.dismiss()
                            showTTradeMenu()
                        }
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) {
                            android.widget.Toast.makeText(requireContext(), "操作失败: ${e.message}", android.widget.Toast.LENGTH_SHORT).show()
                        }
                    }
                }
            }
        })

        // 忽略按钮
        btnRow.addView(Button(requireContext()).apply {
            text = "忽略"
            textSize = 10f
            setTextColor(Color.parseColor("#666666"))
            setBackgroundColor(Color.parseColor("#E0E0E0"))
            setPadding(4, 1, 4, 1)
            setMinWidth(0); setMinimumWidth(0)
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dpToPx(22))
            setOnClickListener {
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val tEngine = TTradeEngine(requireContext())
                        tEngine.markRecommendationIgnored(rec.id)
                        withContext(Dispatchers.Main) {
                            dialog.dismiss()
                            showTTradeMenu()
                        }
                    } catch (_: Exception) {}
                }
            }
        })

        card.addView(btnRow)
        return card
    }

    // ═══════════════════════════════════════════════════
    // 数据管理
    // ═══════════════════════════════════════════════════

    /** 显示数据菜单（两级分类版，所有周期共用） */
    protected open fun showDataMenu(anchor: View) {
        val periodLabel = getQuantType()
        val categories = arrayOf(
            "📋 持仓与交易",
            "📊 报告与分析",
            "⚙️ 设置与维护"
        )
        AlertDialog.Builder(requireContext())
            .setTitle("🗄️ 数据中心 — $periodLabel")
            .setItems(categories) { _, which ->
                when (which) {
                    0 -> showDataCategory_Trades()
                    1 -> showDataCategory_Reports()
                    2 -> showDataCategory_Maintenance()
                }
            }
            .setNegativeButton("关闭", null)
            .show()
    }

    /** 数据分类 1：持仓与交易 */
    private fun showDataCategory_Trades() {
        val items = arrayOf(
            "📋 查看交易记录",
            "💰 查看持仓详情"
        )
        AlertDialog.Builder(requireContext())
            .setTitle("📋 持仓与交易")
            .setItems(items) { _, which ->
                when (which) {
                    0 -> showTradeHistory()
                    1 -> loadPositions()
                }
            }
            .setNegativeButton("返回", null)
            .show()
    }

    /** 数据分类 2：报告与分析 */
    private fun showDataCategory_Reports() {
        val periodLabel = getQuantType()
        val items = arrayOf(
            "📊 全周期报告",
            "📊 ${periodLabel}量化报告",
            "📊 查看精选池",
            "💰 持有收益历史",
            "📅 月度热点前瞻",
            "🔥 查看热门板块报告",
            "📋 查看策略报告",
            "📈 回溯测试",
            "🔧 拟合调优",
            "🔄 全周期拟合"
        )
        AlertDialog.Builder(requireContext())
            .setTitle("📊 报告与分析")
            .setItems(items) { _, which ->
                when (which) {
                    0 -> showTradeReportsHistory()
                    1 -> showPeriodReportHistory()
                    2 -> showFinalPool()
                    3 -> showHoldingProfitHistory()
                    4 -> showMonthlyForecast()
                    5 -> exportHotSectors()
                    6 -> exportStrategyReport()
                    7 -> onBacktrackClick()
                    8 -> onFittingClick()
                    9 -> runCrossPeriodFitting()
                }
            }
            .setNegativeButton("返回", null)
            .show()
    }

    /** 数据分类 3：设置与维护 */
    private fun showDataCategory_Maintenance() {
        val items = arrayOf(
            "🧠 市场记忆设置",
            "🧹 清空持仓",
            "🧹 清空报告"
        )
        AlertDialog.Builder(requireContext())
            .setTitle("⚙️ 设置与维护")
            .setItems(items) { _, which ->
                when (which) {
                    0 -> showMarketMemoryDialog()
                    1 -> confirmAndClearPositions()
                    2 -> confirmAndClearReports()
                }
            }
            .setNegativeButton("返回", null)
            .show()
    }

    // ═══════════════════════════════════════
    // 数据导出/导入（从中线提升到基类，所有周期共用）
    // ═══════════════════════════════════════

    /** 查看全周期量化报告历史（所有周期汇总，不含大盘/严选详情） */
    protected open fun showTradeReportsHistory() {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val entities = db.dailyPeriodResultDao().getRecent(100)
                    .filter { it.strategyId != "FINAL_POOL" && it.strategyId != "BACKTRACK" }
                if (entities.isEmpty()) {
                    withContext(Dispatchers.Main) {
                        Toast.makeText(requireContext(), "暂无量化报告记录", Toast.LENGTH_SHORT).show()
                    }
                    return@launch
                }
                val codeToName = try { db.stockBasicDao().getAll().associate { it.code to it.name } } catch (_: Exception) { emptyMap() }
                val grouped = entities.groupBy { it.tradeDate }
                val sb = StringBuilder()
                val timeFmt = java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault())
                sb.appendLine("📊 全周期报告 (共 ${entities.size} 条)")
                sb.appendLine("总纲：逃顶要快，抄底要慢")
                sb.appendLine()
                for ((date, items) in grouped.toSortedMap().entries.reversed().take(10)) {
                    sb.appendLine("━━━ $date ━━━")
                    for (item in items) {
                        val mainBoardLabel = if (item.mainBoardFilter) " 主板" else ""
                        val timeStr = timeFmt.format(java.util.Date(item.createdAt))
                        sb.appendLine("  [$timeStr] ${item.strategyName}[${item.periodDays}日]$mainBoardLabel: ${item.stockCount}只信号")
                        if (item.newsStrengthScore > 0) sb.appendLine("    新闻力度:${item.newsStrengthScore} 轮动惩罚:${item.rotationPenalty}")
                        // 解析 finalTop3Json（兼容 flat 和 nested 两种格式）
                        val top3Json = try { org.json.JSONArray(item.finalTop3Json) } catch (_: Exception) { org.json.JSONArray() }
                        if (top3Json.length() > 0) {
                            val picks = extractTopPicks(top3Json, codeToName)
                            for ((idx, pick) in picks.withIndex()) {
                                if (idx >= 3) break
                                val sector = try { com.chin.stockanalysis.stock.database.StockDataCenter.getSectorsByStock(pick.code).firstOrNull() ?: "" } catch (_: Exception) { "" }
                                val sectorStr = if (sector.isNotBlank()) " [$sector]" else ""
                                sb.appendLine("    Top${idx+1}: ${pick.name}(${pick.code.takeLast(6)})$sectorStr 得分:${pick.score}")
                            }
                        }
                        // 从 stockCodesJson 显示实际选到的股票
                        try {
                            val codesJson = org.json.JSONArray(item.stockCodesJson)
                            if (codesJson.length() > 0) {
                                val codes = (0 until codesJson.length()).map { codesJson.optString(it) }.filter { it.isNotBlank() }
                                if (codes.isNotEmpty()) {
                                    val names = codes.take(5).map { c ->
                                        val n = codeToName[c] ?: c.takeLast(6)
                                        n
                                    }
                                    sb.appendLine("    选股: ${names.joinToString("、")}")
                                }
                            }
                        } catch (_: Exception) {}
                    }
                    sb.appendLine()
                }
                withContext(Dispatchers.Main) { showDialog("全周期报告", sb.toString()) }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { Toast.makeText(requireContext(), "加载失败: ${e.message}", Toast.LENGTH_SHORT).show() }
            }
        }
    }

    /** 从 finalTop3Json 提取 top picks（兼容 flat 和 nested DAG 格式） */
    private data class TopPick(val code: String, val name: String, val score: Int)

    private fun extractTopPicks(top3Json: org.json.JSONArray, codeToName: Map<String, String>): List<TopPick> {
        val picks = mutableListOf<TopPick>()
        for (i in 0 until top3Json.length()) {
            val obj = top3Json.optJSONObject(i) ?: continue
            // 格式A: flat {code, name, score/reason}
            val flatCode = obj.optString("code", "")
            if (flatCode.isNotBlank()) {
                val name = obj.optString("name").takeIf { it.isNotBlank() } ?: codeToName[flatCode] ?: flatCode.takeLast(6)
                val score = if (obj.has("score")) obj.optInt("score") else obj.optInt("strength")
                picks.add(TopPick(flatCode, name, score))
                continue
            }
            // 格式B: nested {strategyId, strategyName, picks: [{code, name, strength}]}
            val innerPicks = obj.optJSONArray("picks")
            if (innerPicks != null) {
                for (j in 0 until innerPicks.length()) {
                    val inner = innerPicks.optJSONObject(j) ?: continue
                    val code = inner.optString("code", "")
                    if (code.isNotBlank()) {
                        val name = inner.optString("name").takeIf { it.isNotBlank() } ?: codeToName[code] ?: code.takeLast(6)
                        val score = if (inner.has("score")) inner.optInt("score") else inner.optInt("strength")
                        picks.add(TopPick(code, name, score))
                    }
                }
            }
        }
        return picks.sortedByDescending { it.score }
    }

    /** 查看当前周期独立量化报告（含大盘均线 + 6项严选详情） */
    protected open fun showPeriodReportHistory() {
        val quantType = getQuantType()
        val periodStrategyId = when (quantType) {
            "ShortTermQuant" -> "DAG_SHORT"
            "MidTermQuant" -> "DAG_MID"
            "LongTermQuant" -> "DAG_LONG"
            else -> "DAG_${quantType.uppercase()}"
        }
        val periodLabel = when (quantType) {
            "ShortTermQuant" -> "短线"
            "MidTermQuant" -> "中线"
            "LongTermQuant" -> "长线"
            else -> quantType
        }
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val entities = db.dailyPeriodResultDao().getRecent(200)
                    .filter { it.strategyId == periodStrategyId }
                if (entities.isEmpty()) {
                    withContext(Dispatchers.Main) {
                        Toast.makeText(requireContext(), "暂无${periodLabel}量化报告", Toast.LENGTH_SHORT).show()
                    }
                    return@launch
                }
                val codeToName = try { db.stockBasicDao().getAll().associate { it.code to it.name } } catch (_: Exception) { emptyMap() }
                val grouped = entities.groupBy { it.tradeDate }
                val sb = StringBuilder()
                val timeFmt = java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault())
                sb.appendLine("📊 $periodLabel 量化报告 (共 ${entities.size} 条)")
                sb.appendLine("总纲：逃顶要快，抄底要慢")
                sb.appendLine()
                for ((date, items) in grouped.toSortedMap().entries.reversed().take(10)) {
                    sb.appendLine("━━━ $date ━━━")
                    for (item in items) {
                        val timeStr = timeFmt.format(java.util.Date(item.createdAt))
                        sb.appendLine("  [$timeStr] ${item.strategyName}[${item.periodDays}日]: ${item.stockCount}只信号")
                        if (item.newsStrengthScore > 0) sb.appendLine("    新闻力度:${item.newsStrengthScore} 轮动惩罚:${item.rotationPenalty}")
                        // 从 pipelineFlowJson 提取大盘均线 + 严选详情
                        try {
                            val flowJson = org.json.JSONObject(item.pipelineFlowJson)
                            val pipelines = flowJson.optJSONObject("pipelines")
                            if (pipelines != null) {
                                val keys = pipelines.keys()
                                while (keys.hasNext()) {
                                    val pipeObj = pipelines.optJSONObject(keys.next()) ?: continue
                                    // 大盘均线检查
                                    val marketMa = pipeObj.optJSONObject("n_market_ma_check")
                                    if (marketMa != null) {
                                        val converged = marketMa.optBoolean("isConvergedUpward", false)
                                        val desc = marketMa.optString("description", "")
                                        sb.appendLine("    大盘均线: ${if (converged) "✅" else "⚠️"} $desc")
                                    }
                                    // 严选检查
                                    val strict = pipeObj.optJSONObject("n_strict_selection")
                                    if (strict != null) {
                                        val passed = strict.optInt("passedCount", 0)
                                        val total = strict.optInt("totalCount", 0)
                                        sb.appendLine("    严选检查: $passed/$total 只全部通过")
                                        val passedStocks = strict.optJSONObject("passedStocks")
                                        if (passedStocks != null && passedStocks.length() > 0) {
                                            val stockKeys = passedStocks.keys()
                                            while (stockKeys.hasNext()) {
                                                val k = stockKeys.next()
                                                val d = passedStocks.optJSONObject(k) ?: continue
                                                val n = d.optString("name", k.takeLast(6))
                                                val cnt = d.optInt("passCount", 0)
                                                val total = d.optInt("totalChecks", 7)
                                                val conv = if (d.optBoolean("convergenceOk")) "✓" else "✗"
                                                val bull = if (d.optBoolean("bullishAligned")) "✓" else "✗"
                                                val dur = if (d.optBoolean("convergenceDurationOk")) "✓" else "✗"
                                                val vol = if (d.optBoolean("volumeConditionOk")) "✓" else "✗"
                                                val dd = if (d.optBoolean("drawdownOk")) "✓" else "✗"
                                                val ma60 = if (d.optBoolean("ma60Rising")) "✓" else "✗"
                                                val year = if (d.optBoolean("aboveYearLine")) "✓" else "✗"
                                                val chg = if (d.optBoolean("changePctOk")) "✓" else "✗"
                                                val above = if (d.optBoolean("aboveAllMAs")) "✓" else "✗"
                                                sb.appendLine("    $n($cnt/$total): 粘合$conv 多头$bull 持续$dur 量能$vol 跌幅$dd MA60$ma60 年线$year 涨幅$chg 站上$above")
                                            }
                                        }
                                    }
                                }
                            }
                        } catch (_: Exception) {}
                        // 选到的股票 + 评分
                        val top3Json = try { org.json.JSONArray(item.finalTop3Json) } catch (_: Exception) { org.json.JSONArray() }
                        if (top3Json.length() > 0) {
                            val picks = extractTopPicks(top3Json, codeToName)
                            for ((idx, pick) in picks.withIndex()) {
                                if (idx >= 5) break
                                sb.appendLine("    Top${idx+1}: ${pick.name}(${pick.code.takeLast(6)}) 得分:${pick.score}")
                            }
                        }
                    }
                    sb.appendLine()
                }
                withContext(Dispatchers.Main) { showDialog("$periodLabel 量化报告", sb.toString()) }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { Toast.makeText(requireContext(), "加载失败: ${e.message}", Toast.LENGTH_SHORT).show() }
            }
        }
    }

    /** 查看精选池 */
    protected open fun showFinalPool() {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val entities = db.dailyPeriodResultDao().getRecent(100)
                    .filter { it.strategyId == "FINAL_POOL" }
                    .sortedByDescending { it.tradeDate }
                if (entities.isEmpty()) {
                    withContext(Dispatchers.Main) { Toast.makeText(requireContext(), "暂无精选池记录", Toast.LENGTH_SHORT).show() }
                    return@launch
                }
                val latest = entities.first()
                val codes = try { org.json.JSONArray(latest.stockCodesJson) } catch (_: Exception) { org.json.JSONArray() }
                val crossDayJson = try { org.json.JSONArray(latest.finalTop3Json) } catch (_: Exception) { org.json.JSONArray() }
                val sb = StringBuilder()
                sb.appendLine("📋 精选最终池")
                sb.appendLine("交易日: ${latest.tradeDate}")
                sb.appendLine("共 ${latest.stockCount} 只股票输入AI")
                sb.appendLine()
                sb.appendLine("🔥 跨日聚合命中 Top10:")
                for (i in 0 until crossDayJson.length()) {
                    val obj = crossDayJson.getJSONObject(i)
                    sb.appendLine("  ${obj.optString("code").takeLast(6)}: ${obj.optInt("days")}天命中")
                }
                sb.appendLine()
                sb.appendLine("📊 完整精选池 (${codes.length()} 只):")
                for (i in 0 until minOf(codes.length(), 60)) {
                    sb.appendLine("  ${i+1}. ${codes.optString(i)}")
                }
                if (codes.length() > 60) sb.appendLine("  ... 共 ${codes.length()} 只，仅显示前60")
                withContext(Dispatchers.Main) { showDialog("精选池_${latest.tradeDate}", sb.toString()) }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { Toast.makeText(requireContext(), "载入精选池失败: ${e.message}", Toast.LENGTH_SHORT).show() }
            }
        }
    }

    protected open fun exportToJson(exporter: DataExportImport) {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val path = exporter.exportAllToJson()
                withContext(Dispatchers.Main) { showDialog("导出成功", "文件已保存到:\n$path") }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { Toast.makeText(requireContext(), "导出失败: ${e.message}", Toast.LENGTH_LONG).show() }
            }
        }
    }

    protected open fun showExportFiles(exporter: DataExportImport) {
        val files = exporter.getExportFiles()
        if (files.isEmpty()) {
            Toast.makeText(requireContext(), "暂无导出文件", Toast.LENGTH_SHORT).show()
            return
        }
        val sb = StringBuilder()
        sb.appendLine("📂 已导出的文件:")
        sb.appendLine()
        for (f in files) {
            sb.appendLine("${f.name} (${f.length()/1024}KB)")
            sb.appendLine("  修改时间: ${java.text.SimpleDateFormat("yyyy-MM-dd HH:mm", java.util.Locale.getDefault()).format(java.util.Date(f.lastModified()))}")
            sb.appendLine()
        }
        showDialog("导出文件列表", sb.toString())
    }

    protected open fun showDbStats(exporter: DataExportImport) {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val stats = exporter.getDatabaseStats()
            withContext(Dispatchers.Main) { showDialog("数据库统计", stats) }
        }
    }

    /** 清空持仓（带二次确认） */
    protected open fun confirmAndClearPositions() {
        val periodType = getQuantType()
        AlertDialog.Builder(requireContext())
            .setTitle("🧹 清空持仓")
            .setMessage("确定要清空所有 $periodType 持仓记录吗？此操作不可撤销。")
            .setPositiveButton("确定") { _, _ ->
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        val orders = db.strategyTradeOrderDao().getRecent(500)
                            .filter { it.orderType == periodType }
                        for (order in orders) {
                            db.strategyTradeOrderDao().deleteById(order.id)
                        }
                        withContext(Dispatchers.Main) {
                            refreshPositions()
                            statusTv.text = "✅ 已清空 $periodType 持仓"
                            Toast.makeText(requireContext(), "持仓已清空", Toast.LENGTH_SHORT).show()
                        }
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) { statusTv.text = "❌ 清空失败: ${e.message?.take(40)}" }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 清空选股（带二次确认） */
    protected open fun confirmAndClearPicks() {
        val periodType = getQuantType()
        AlertDialog.Builder(requireContext())
            .setTitle("🧹 清空选股")
            .setMessage("确定要清空所有 $periodType 选股记录吗？")
            .setPositiveButton("确定") { _, _ ->
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        val source = getWatchlistSource()
                        val today = java.time.LocalDate.now().format(
                            java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd")
                        )
                        db.userWatchlistDao().deleteBySourceAndDate(source, today)
                        withContext(Dispatchers.Main) {
                            lastPickStocks = emptyList()
                            lastPickTechRows = emptyList()
                            pickStockCodes = emptySet()
                            refreshPositions()
                            statusTv.text = "✅ 已清空 $periodType 选股"
                            Toast.makeText(requireContext(), "选股已清空", Toast.LENGTH_SHORT).show()
                        }
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) { statusTv.text = "❌ 清空选股失败: ${e.message?.take(40)}" }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 清空报告（带二次确认） */
    protected open fun confirmAndClearReports() {
        AlertDialog.Builder(requireContext())
            .setTitle("🧹 清空报告")
            .setMessage("确定要清空所有量化报告记录吗？此操作不可撤销。")
            .setPositiveButton("确定") { _, _ ->
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        val entities = db.dailyPeriodResultDao().getRecent(1000)
                        for (e in entities) {
                            try { db.dailyPeriodResultDao().deleteByDate(e.tradeDate) } catch (_: Exception) {}
                        }
                        withContext(Dispatchers.Main) {
                            statusTv.text = "✅ 已清空报告"
                            Toast.makeText(requireContext(), "报告已清空", Toast.LENGTH_SHORT).show()
                        }
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) { statusTv.text = "❌ 清空失败: ${e.message?.take(40)}" }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /**
     * 全周期拟合：依序执行 4 个周期 DAG Pipeline，
     * 合并结果找出被 ≥2 个周期同时选中的股票（高置信度）。
     */
    protected fun runCrossPeriodFitting() {
        buildBtn.isEnabled = false; buildBtn.text = "⏳ 全周期..."
        progressBar.visibility = View.VISIBLE
        statusTv.text = "🔄 全周期拟合：启动 3 个 Pipeline..."

        lifecycleScope.launch(Dispatchers.IO) {
            val tradeDate = try {
                com.chin.stockanalysis.ui.TradingDayPickerView.recentTradingDay().toString()
            } catch (_: Exception) { java.time.LocalDate.now().toString() }
            val today = java.time.LocalDate.now().toString()

            val periods = listOf(
                Triple("short_term", "短线", 60),
                Triple("mid_term", "中线", 60),
                Triple("long_term", "长线", 60)
            )

            val periodEnumMap = mapOf(
                "short_term" to HoldingPeriod.SHORT,
                "mid_term" to HoldingPeriod.MID,
                "long_term" to HoldingPeriod.LONG
            )

            val results = mutableMapOf<String, String>()  // period → summary
            var allSuccess = true

            for ((useCaseId, label, importDays) in periods) {
                withContext(Dispatchers.Main) {
                    statusTv.text = "🔄 全周期拟合：$label Pipeline 执行中..."
                }
                try {
                    val strategies = engine?.getEnabledStrategiesByPeriod(
                        periodEnumMap[useCaseId] ?: HoldingPeriod.SHORT
                    ) ?: emptyList()

                    val r = com.chin.stockanalysis.strategy.topology.xml.DagTradeExecutor.execute(
                        context = requireContext(),
                        useCaseId = useCaseId,
                        tradeDate = tradeDate,
                        today = today,
                        strategies = strategies,
                        orderType = useCaseId,
                        importDays = importDays,
                        onNodeProgress = { _, nodeName ->
                            lifecycleScope.launch(Dispatchers.Main) {
                                statusTv.text = "🔄 $label: $nodeName..."
                            }
                        }
                    )
                    results[label] = if (r.success) "✅ ${r.ordersCount}笔订单" else "❌ 失败"
                    if (!r.success) allSuccess = false
                } catch (e: Exception) {
                    results[label] = "❌ ${e.message?.take(30)}"
                    allSuccess = false
                }
            }

            // 合并：查询今日所有 BUYING 订单，按股票分组
            val db = StockDatabase.getInstance(requireContext())
            val todayOrders = db.strategyTradeOrderDao().getByDate(tradeDate)
                .filter { it.status == "BUYING" || it.status == "HOLDING" }

            // 按股票代码分组，统计被几个周期选中
            val stockPeriods = todayOrders.groupBy { it.stockCode }
                .mapValues { (_, orders) -> orders.map { it.orderType }.distinct() }

            val multiHit = stockPeriods.filter { it.value.size >= 2 }
                .entries.sortedByDescending { it.value.size }

            // 生成报告
            val report = buildString {
                appendLine("═══ 全周期拟合报告 ═══")
                appendLine("交易日: $tradeDate")
                appendLine()
                appendLine("── 各周期执行结果 ──")
                results.forEach { (period, summary) -> appendLine("$period: $summary") }
                appendLine()

                if (multiHit.isNotEmpty()) {
                    appendLine("── 🎯 多周期共振（≥2 周期选中）──")
                    multiHit.forEach { (code, periods) ->
                        val name = todayOrders.firstOrNull { it.stockCode == code }?.stockName ?: code
                        appendLine("★ $name ($code) ← ${periods.joinToString("+")}")
                    }
                    appendLine()
                    appendLine("💡 多周期共振股票置信度更高，建议优先关注")
                } else {
                    appendLine("── 无多周期共振股票 ──")
                    appendLine("各周期选股无交集，市场分歧较大")
                }

                appendLine()
                appendLine("── 各周期选股明细 ──")
                stockPeriods.entries.sortedByDescending { it.value.size }.forEach { (code, periods) ->
                    val name = todayOrders.firstOrNull { it.stockCode == code }?.stockName ?: code
                    val score = todayOrders.firstOrNull { it.stockCode == code }?.scoreAtBuy ?: 0
                    appendLine("$name ($code) | 分数:$score | ${periods.joinToString("+")}")
                }
            }

            withContext(Dispatchers.Main) {
                showDialog("全周期拟合报告", report)
                statusTv.text = if (allSuccess) "✅ 全周期拟合完成" else "⚠ 部分周期失败"
                buildBtn.isEnabled = true; updateBuildButtonText()
                progressBar.visibility = View.GONE
                refreshPositions()
            }
        }
    }

    /** 清除数据 */
    protected fun clearData() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val quantType = getQuantType()
                val orders = db.strategyTradeOrderDao().getRecent(500)
                    .filter { it.orderType == quantType }
                val dates = orders.map { it.tradeDate }.distinct()
                for (date in dates) {
                    db.strategyTradeOrderDao().deleteByDate(date)
                }
                withContext(Dispatchers.Main) {
                    refreshPositions()
                    statusTv.text = "✅ 已清除 ${orders.size} 条 $quantType 数据"
                    Toast.makeText(requireContext(), "已清除 ${orders.size} 条记录", Toast.LENGTH_SHORT).show()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    statusTv.text = "❌ 清除失败: ${e.message?.take(40)}"
                }
            }
        }
    }

    /** 按日期清除数据 */
    protected fun clearDataByDate(date: String) {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                StockDatabase.getInstance(requireContext()).strategyTradeOrderDao().deleteByDate(date)
                withContext(Dispatchers.Main) {
                    refreshPositions()
                    statusTv.text = "✅ 已清除 $date 的 ${getQuantType()} 数据"
                    Toast.makeText(requireContext(), "已清除 $date 的数据", Toast.LENGTH_SHORT).show()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    statusTv.text = "❌ 清除失败: ${e.message?.take(40)}"
                }
            }
        }
    }

    // ═══════════════════════════════════════════════════
    // 持仓管理（共用）
    // ═══════════════════════════════════════════════════

    /**
     * 动态补全持仓订单中缺失的股票名称
     *
     * 任何周期（短/中/长线）选到的股票，如果订单中 stockName 为空，
     * 通过 StockNameResolver 统一补全（stock_basics → daily_snapshot → 新浪API）。
     * 补全后持久化到 strategy_trade_orders 表，避免重复查询。
     *
     * @return 补全名称后的订单列表（与输入列表同序，但 stockName 可能已更新）
     */
    private suspend fun ensureStockNames(
        db: StockDatabase,
        orders: List<StrategyTradeOrderEntity>
    ): List<StrategyTradeOrderEntity> {
        val missingNameOrders = orders.filter { it.stockName.isBlank() }
        if (missingNameOrders.isEmpty()) return orders

        val missingCodes = missingNameOrders.map { it.stockCode }.distinct()
        Log.i("QuantFragmentBase", "🔧 ensureStockNames: ${missingCodes.size} 只股票缺少名称，开始补全")

        // 统一调用 StockNameResolver 批量解析
        val nameMap = com.chin.stockanalysis.stock.database.StockNameResolver
            .resolveBatch(requireContext(), missingCodes)
        Log.i("QuantFragmentBase", "  StockNameResolver 解析命中: ${nameMap.size}/${missingCodes.size}")

        // 持久化补全结果到数据库
        var fixedCount = 0
        for (order in missingNameOrders) {
            val name = nameMap[order.stockCode]
            if (!name.isNullOrBlank()) {
                db.strategyTradeOrderDao().updateStockName(order.id, name)
                fixedCount++
            }
        }
        Log.i("QuantFragmentBase", "  ✅ ensureStockNames 完成: 补全 $fixedCount/${missingNameOrders.size} 笔订单名称")

        // 返回更新后的列表（用 nameMap 覆盖空名称）
        return if (fixedCount > 0) {
            orders.map { order ->
                if (order.stockName.isBlank() && nameMap.containsKey(order.stockCode)) {
                    order.copy(stockName = nameMap[order.stockCode]!!)
                } else {
                    order
                }
            }
        } else {
            orders
        }
    }

    /**
     * 计算数据哈希，用于判断是否需要重新渲染。
     * 基于订单的 id/status/tradeDate/stockCode 和选股列表内容。
     */
    protected fun computeDataHash(
        orders: List<StrategyTradeOrderEntity>,
        picks: List<Triple<String, String, Int>>
    ): Int {
        var h = 17
        for (o in orders) {
            h = h * 31 + o.id.hashCode()
            h = h * 31 + (o.status ?: "").hashCode()
            h = h * 31 + (o.tradeDate ?: "").hashCode()
            h = h * 31 + (o.stockCode ?: "").hashCode()
        }
        for (p in picks) {
            h = h * 31 + p.hashCode()
        }
        return h
    }

    /**
     * 2026-11-06：账户型持仓（real_positions）渲染钩子。
     * 基金链 etf_pure_screen 无 generate_orders 节点，refine 只写 real_positions(accountId=FundQuant)，
     * 旧「基金量化持仓」读 strategy_trade_order → 必然空表。子类覆写本钩子按账户出表。
     */
    protected var accountRows: List<List<String>> = emptyList()
    protected open suspend fun loadAccountRows(db: StockDatabase): List<List<String>> = emptyList()

    /** 刷新持仓 */
    open fun refreshPositions() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val quantType = getQuantType()
                val period = orderTypePeriod(quantType)
                val rawOrders = db.strategyTradeOrderDao().getRecent(500)
                    .filter {
                        orderTypePeriod(it.orderType) == period &&
                        (it.status == "BUYING" || it.status == "PENDING")
                    }
                    .sortedByDescending { it.tradeDate }

                // 从 DB 恢复选股区（lastPickStocks 为空时从 user_watchlist 读取）
                if (lastPickStocks.isEmpty()) {
                    val source = getWatchlistSource()
                    val today = TradingDayPickerView.recentTradingDay(browsingDate).format(DATE_FMT)
                    val picks = db.userWatchlistDao().getBySourceAndDate(source, today)
                    if (picks.isNotEmpty()) {
                        lastPickStocks = picks.map { Triple(it.stockCode, it.stockName, it.scoreAtAdd) }
                        pickStockCodes = lastPickStocks.map { it.first }.toSet()
                    }
                }

                // 恢复选股后补建「技术假设」行：重启 App / 换页时内存里没有 Pipeline 的结果对象，
                // 按 DB 日K重建（与 Pipeline、ETF 页同一公共构建器 PickTechTable.buildRow，
                // 口径一致），否则三周期结果表会空白 —— 这正是此前「ETF 页有表、三周期没表」的原因
                if (lastPickTechRows.isEmpty() && lastPickStocks.isNotEmpty()) {
                    lastPickTechRows = lastPickStocks.mapNotNull { (code, name, _) ->
                        PickTechTable.buildRow(db, code, name, "入选")
                    }
                }

                // 2026-11-08 用户需求（基金）：账户型持仓（real_positions）每轮都要重新出表。
                // 过去 loadAccountRows 只在「拟合」分支里被调用过一次 → 基金选股写进
                // real_positions(FundQuant) 后，「基金量化持仓」仍然恒为空表。
                accountRows = try { loadAccountRows(db) } catch (_: Exception) { emptyList() }

                // ── 数据哈希比对：未变化则跳过重新渲染 ──
                val currentHash = computeDataHash(rawOrders, lastPickStocks) * 31 + accountRows.hashCode()
                if (currentHash == lastRefreshHash) {
                    Log.d(TAG, "⏭️ refreshPositions: 数据未变化，跳过重新渲染 (hash=$currentHash)")
                    return@launch
                }
                lastRefreshHash = currentHash
                Log.d(TAG, "🔄 refreshPositions: 数据已变化，重新渲染 (hash=$currentHash)")

                // 2026-11-08 用户需求：结果区「信号巡诊」= 该周期窗口内选到的票 + 入选后实际走势
                // （短线 10 个交易日 / 中线 1~6 个月 / 长线 6~24 个月 / 基金 20 个交易日）
                val reviewWin = PickSignalReview.windowOf(quantType)
                lastReviewWindow = reviewWin
                lastReviewRows = runCatching {
                    PickSignalReview.build(db, getWatchlistSource(), reviewWin.first, ctx = requireContext())
                }.getOrDefault(emptyList())

                // 2026-11-08：账户型持仓（基金量化持仓）非空时不能提前 return，
                // 否则基金链（无 generate_orders、有时也没有当日选股）永远走空表分支。
                if (rawOrders.isEmpty() && lastPickStocks.isEmpty() && accountRows.isEmpty()) {
                    // 仍然渲染持仓/选股 title（即使为空）
                    withContext(Dispatchers.Main) {
                        renderPositions(emptyList(), emptyList(), emptyMap())
                    }
                    return@launch
                }

                // 动态补全缺失的股票名称（任何周期通用）
                val orders = ensureStockNames(db, rawOrders)

                val minTradeDate = orders.minByOrNull { it.tradeDate }?.tradeDate ?: browsingDate.format(DATE_FMT)
                val allDates = db.dailySnapshotDao().getAvailableDates(20)
                var dates = allDates
                    .filter { it >= minTradeDate && it <= browsingDate.format(DATE_FMT) }
                    .filter { dateStr ->
                        // 自动排除周六日和节假日
                        try {
                            val d = java.time.LocalDate.parse(dateStr)
                            com.chin.stockanalysis.ui.TradingDayPickerView.isTradingDay(d)
                        } catch (_: Exception) { false }
                    }
                    .sorted().takeLast(10)

                val priceMap = mutableMapOf<String, MutableMap<String, Double>>()
                for (date in dates) {
                    val snaps = db.dailySnapshotDao().getByDate(date)
                    for (snap in snaps) {
                        priceMap.getOrPut(snap.code) { mutableMapOf() }[date] = snap.close
                    }
                }

                // 实时行情补充：仅在交易日使用实时价格。非交易日/休市时价格固定为最近交易日快照，
                // 避免刚买入的股票被实时接口返回的价格覆盖而出现虚假涨幅（非交易日价格不应变化）
                val todayStr = browsingDate.format(DATE_FMT)
                val isTradingDate = try {
                    com.chin.stockanalysis.ui.TradingDayPickerView.isTradingDay(browsingDate)
                } catch (_: Exception) { false }
                if (isTradingDate) {
                    val realtimeMap = try {
                        com.chin.stockanalysis.stock.data.StockDataSourceFactory
                            .createDefaultRepository(requireContext().applicationContext)
                            .getRealtime(orders.map { it.stockCode })
                    } catch (_: Exception) { emptyMap() }
                    if (realtimeMap.isNotEmpty()) {
                        for ((code, rt) in realtimeMap) {
                            if (rt.price > 0) {
                                priceMap.getOrPut(code) { mutableMapOf() }[todayStr] = rt.price
                            }
                        }
                        // 确保今日日期在 dates 列表中（盘中快照可能尚未入库）
                        if (todayStr !in dates) {
                            dates.toMutableList().also {
                                it.add(todayStr); it.sort()
                            }.let { dates = it }
                        }
                    }
                }

                withContext(Dispatchers.Main) {
                    renderPositions(orders, dates, priceMap)
                }
            } catch (e: Exception) {
                Log.w(TAG, "持仓刷新失败: ${e.message}", e)
                try {
                    withContext(Dispatchers.Main) {
                        if (isAdded) {
                            Toast.makeText(requireContext(), "持仓刷新失败: ${e.message?.take(30)}", Toast.LENGTH_SHORT).show()
                        }
                    }
                } catch (_: Exception) {}
            }
        }
    }

    /** 渲染持仓列表（多日表格视图，可被子类覆写） */
    protected open fun renderPositions(
        orders: List<StrategyTradeOrderEntity>,
        dates: List<String>,
        priceMap: Map<String, Map<String, Double>>
    ) {
        positionContainer.removeAllViews()

        // 重新插入 Pipeline 节点详情（避免被 removeAllViews 清除后消失）
        pipelineDetailsWrapper?.let { positionContainer.addView(it) }

        // ── 持仓区（始终显示标题，即使为空） ──
        // 选股区块已移除：Pipeline 选股结果统一保存到「AI 精选」（ai_selected_stock），
        // 一键建仓仍可用（lastPickStocks 内存态由 Pipeline 完成后维护）
        if (orders.isNotEmpty()) {
            renderOrderTable(orders, dates, priceMap, "持仓")
        } else if (accountRows.isNotEmpty()) {
            renderAccountPositionTable(accountRows)
        } else {
            renderEmptySection("持仓")
        }

        // ── 2026-11-08 用户需求：「当日选股 · 技术假设」全部下线，改「信号巡诊」──
        // 技术假设只是选股当时的静态指标快照；用户要的是**选完之后走得怎么样**：
        // 短线近 10 个交易日 / 中线 1~6 个月 / 长线 6~24 个月，逐票给实际走势（sparkline）。
        renderSignalReviewSection()
    }

    /**
     * 渲染「信号巡诊」区块（2026-11-08 取代原「当日选股 · 技术假设」11 列表）。
     * 列：名称 / 代码 / 入选日 / 入选价 / 现价 / 涨跌% / 走势（sparkline）。
     */
    private fun renderSignalReviewSection() {
        val ctx = requireContext()
        val winText = lastReviewWindow.second
        val rows = lastReviewRows
        positionContainer.addView(
            QuantUiKit.titleRow(
                ctx, QuantUiKit.LIGHT, "🩺 信号巡诊",
                subtitle = "（$winText · ${rows.size} 只 · 入选后实际走势）",
                textSize = 12f, topPaddingDp = 12
            )
        )
        if (rows.isEmpty()) {
            positionContainer.addView(android.widget.TextView(ctx).apply {
                text = "$winText 内没有选股记录（跑一次选股后这里会列出走势）"
                textSize = 11f
                setTextColor(android.graphics.Color.rgb(0x90, 0xA4, 0xAE))
                setPadding(dp(6), dp(4), dp(6), dp(8))
            })
            return
        }
        val header = PickSignalReview.HEADER
        // 名称/代码/周期/入选日/成本/现价/涨跌%/走势/近10日价（表格横向可滑动，末列放宽以容纳 10 个价格）
        val widths = intArrayOf(78, 56, 48, 68, 52, 52, 50, 82, 216)
        val t = QuantUiKit.table(ctx, QuantUiKit.LIGHT, header, widths, positionContainer)
        for (r in rows) {
            // 2026-11-13 用户口径：信号巡诊逐行点击跳股票详情页
            t.addView(
                QuantUiKit.row(ctx, QuantUiKit.LIGHT, PickSignalReview.cells(r), widths,
                    colorOf = { i, v ->
                        if (i == 6) when {   // 2026-12-12：插入「周期」列后，涨跌% 右移一位
                            v.startsWith("+") -> android.graphics.Color.rgb(0xC6, 0x28, 0x28)
                            v.startsWith("-") -> android.graphics.Color.rgb(0x1B, 0x7A, 0x3D)
                            else -> null
                        } else null
                    }, padV = 3, gap = 0,
                    onClick = {
                        com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                            this@QuantFragmentBase, r.code, r.name, price = r.last, changePct = r.pct)
                    })
            )
        }
    }

    /**
     * 渲染「当日选股 · 技术假设」区块（11 列，与工作台·ETF 页同一公共组件）。
     * 标题行走公共构件 [QuantUiKit]（浅色主题），表格内容走 [PickTechTable]；
     * 与 ETF 页的差别只剩一个调色板 —— 这正是「公共类创建三周期与 ETF 的 UI」的落点。
     * 列：名称 / 代码 / 收盘 / 回撤60 / RSI6 / SAR / MACD / OBV / 跌后K形态 / 趋势图 / 状态。
     */
    private fun renderPickTechSection(rows: List<PickTechRow>) {
        renderPickTechSection(
            positionContainer, rows, "📊 当日选股 · 技术假设", "（${rows.size} 只 · 同 ETF 页口径）"
        )
    }

    /**
     * 通用版（2026-09-11 抽出）：把「技术指标 / 技术假设」11 列表渲染到**任意父容器**，标题可自定义。
     * 子类复用同一公共组件（如实仓页容器由 [RealHoldingQuantFragment.buildRealHoldingReport] 构建，
     * 与三周期页不同容器；其实仓口径标题为「📊 技术指标」）。
     *
     * @param parent 目标父容器（用 parent.context 建视图，避免跨线程调用 requireContext）
     */
    protected fun renderPickTechSection(
        parent: LinearLayout,
        rows: List<PickTechRow>,
        title: String,
        subtitle: String? = null,
        topPaddingDp: Int = 12
    ) {
        val ctx = parent.context
        parent.addView(
            QuantUiKit.titleRow(ctx, QuantUiKit.LIGHT, title, subtitle, textSize = 12f, topPaddingDp = topPaddingDp)
        )

        val host = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        parent.addView(
            host,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        )
        PickTechTable.render(ctx, host, rows)
    }

    /** 用 real_positions 账户持仓出表（基金页等不写订单表的链专用）。 */
    protected fun renderAccountPositionTable(rows: List<List<String>>) {
        val ctx = requireContext()
        val prefix = if (positionTitlePrefix.isNotEmpty()) positionTitlePrefix else getQuantType()
        val fullTitle = if (prefix.contains("量化")) prefix + "入选" else prefix + "量化入选"
        positionContainer.addView(
            QuantUiKit.titleRow(ctx, QuantUiKit.LIGHT, "📌 $fullTitle",
                subtitle = "共 " + rows.size + " 只 · 账户 " + accountId,
                trailing = "🔄", textSize = 12f, topPaddingDp = 2,
                onTrailing = { refreshPositions() })
        )
        val header = listOf("名称", "代码", "数量", "成本", "买入日", "现价", "盈亏%")
        val widths = intArrayOf(64, 52, 46, 50, 62, 50, 48)
        val t = QuantUiKit.table(ctx, QuantUiKit.LIGHT, header, widths, positionContainer)
        for (r in rows) {
            // 2026-11-13 用户口径：账户持仓逐行点击跳股票详情页
            t.addView(QuantUiKit.row(ctx, QuantUiKit.LIGHT, r, widths,
                colorOf = { i, v -> if (i == 6) when {
                    v.startsWith("+") -> android.graphics.Color.rgb(0xC6, 0x28, 0x28)
                    v.startsWith("-") -> android.graphics.Color.rgb(0x1B, 0x7A, 0x3D)
                    else -> null
                } else null }, padV = 3, gap = 0,
                onClick = {
                    com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                        this@QuantFragmentBase, r[1], r[0])
                }))
        }
    }

    /** 渲染空白区块占位（保持持仓/选股两区块标题始终可见） */
    private fun renderEmptySection(sectionTitle: String, titleColor: String = "#1A1A2E") {
        val quantType = getQuantType()
        val titlePrefix = if (positionTitlePrefix.isNotEmpty()) positionTitlePrefix else quantType
        val _ds = displaySection(sectionTitle)
        val fullTitle = if (titlePrefix.contains("量化")) "${titlePrefix}${_ds}" else "${titlePrefix}量化${_ds}"
        val isPickSection = sectionTitle == "选股"

        // 标题行 + 「暂无」提示 + 🔄 刷新：统一走公共构件（三周期页 = 浅色主题）
        positionContainer.addView(
            QuantUiKit.titleRow(
                requireContext(), QuantUiKit.LIGHT, "📌 $fullTitle",
                subtitle = "暂无${_ds}",
                trailing = "🔄",
                titleColorHex = titleColor,
                textSize = 12f,
                topPaddingDp = if (isPickSection) 12 else 2,
                onTrailing = { refreshPositions() }
            )
        )
    }

    /**
     * 渲染订单表格区块（持仓或选股共用）
     * @param sectionTitle "持仓" 或 "选股"
     * @param titleColor 标题颜色
     */
    protected fun renderOrderTable(
        orders: List<StrategyTradeOrderEntity>,
        dates: List<String>,
        priceMap: Map<String, Map<String, Double>>,
        sectionTitle: String,
        titleColor: String = "#1A1A2E",
        sellAction: (HoldingRow) -> Unit = { row ->
            val o = row.ref as? StrategyTradeOrderEntity
            if (o != null) {
                val lastDate = dates.lastOrNull() ?: browsingDate.format(DATE_FMT)
                val lastPrice = priceMap[o.stockCode]?.get(lastDate) ?: o.buyPrice
                showSellConfirmDialog(o, lastPrice)
            }
        },
        clearAction: () -> Unit = { confirmAndClearPositions() },
        onNameClick: ((HoldingRow) -> Unit)? = { row ->
            val o = row.ref as? StrategyTradeOrderEntity
            if (o != null) {
                com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                    this@QuantFragmentBase, o.stockCode, o.stockName, price = o.buyPrice
                )
            }
        }
    ) {
        val quantType = getQuantType()

        // 固化持有收益（仅持仓区）
        if (sectionTitle == "持仓") {
            val lastDate = dates.lastOrNull() ?: browsingDate.format(DATE_FMT)
            var totalCost = 0.0; var totalValue = 0.0
            for (order in orders) {
                totalCost += order.buyPrice * order.quantity
                val lastPrice = priceMap[order.stockCode]?.get(lastDate) ?: order.buyPrice
                totalValue += lastPrice * order.quantity
            }
            val totalPnl = totalValue - totalCost
            val totalPnlPct = if (totalCost > 0) totalPnl / totalCost * 100 else 0.0
            val tradeDateStr = browsingDate.format(DATE_FMT)
            val stockCodes = orders.joinToString(",") { it.stockCode }
            val appCtx = requireContext().applicationContext
            lifecycleScope.launch(Dispatchers.IO) {
                try {
                    val entity = com.chin.stockanalysis.strategy.trade.PeriodHoldingProfitEntity(
                        periodType = quantType, tradeDate = tradeDateStr,
                        holdingCount = orders.size, totalCost = totalCost, totalValue = totalValue,
                        totalPnl = totalPnl, totalPnlPct = totalPnlPct, stockCodes = stockCodes
                    )
                    StockDatabase.getInstance(appCtx).periodHoldingProfitDao().insert(entity)
                } catch (_: Exception) {}
            }
        }

        // 显示日期：非多日模式（）只展示末一日，与统一表一致
        val displayDates = if (showMultiDayPrices) dates else dates.takeLast(1)
        val rows = orders.map { o ->
            HoldingRow(o.stockCode, o.stockName, o.tradeDate, o.buyPrice, o.quantity, ref = o)
        }
        positionContainer.addView(
            buildHoldingTable(
                ctx = requireContext(),
                orders = rows,
                dates = displayDates,
                priceMap = priceMap,
                sellAction = sellAction,
                clearAction = clearAction,
                refreshAction = { refreshPositions() },
                titleColor = titleColor,
                sectionTitle = sectionTitle,
                onNameClick = onNameClick,
                // 2026-09-26：操作列三个小圆钮（＋加仓 / －卖出 / ×清仓）
                buyAction = { r -> showAddMorePositionDialog(r) },
                clearOneAction = { r ->
                    confirmClearOnePosition(
                        r,
                        priceMap[r.stockCode]?.get(displayDates.lastOrNull() ?: "") ?: r.buyPrice
                    )
                }
            )
        )
    }

    /** 一键建仓：将选股区的股票写入 DB 作为正式持仓（含去重/价格校验/持仓上限/腾笼换鸟） */
    protected fun convertPicksToPositions() {
        if (lastPickStocks.isEmpty()) return
        AlertDialog.Builder(requireContext())
            .setTitle("确认建仓")
            .setMessage("将 ${lastPickStocks.size} 只选股建仓？\n\n${lastPickStocks.joinToString("\n") { "  ${it.second}(${it.first}) 评分${it.third}" }}")
            .setPositiveButton("确认建仓") { _, _ ->
                lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        val codes = lastPickStocks.map { it.first }
                        // 获取实时价格
                        val realtime = try {
                            com.chin.stockanalysis.stock.data.StockDataSourceFactory
                                .createDefaultRepository(requireContext().applicationContext)
                                .getRealtime(codes)
                        } catch (_: Exception) { emptyMap() }
                        val today = TradingDayPickerView.recentTradingDay().format(DATE_FMT)
                        val now = java.time.LocalTime.now().toString().take(8)
                        val quantType = getQuantType()
                        val period = orderTypePeriod(quantType)

                        // ── 1) 该周期现有订单：去重依据 ──
                        val orders = db.strategyTradeOrderDao().getRecent(500)
                            .filter { orderTypePeriod(it.orderType) == period }
                        // 已持有（持仓中）：BUYING / HOLD
                        val heldCodes = orders
                            .filter { it.status == "BUYING" || it.status == "HOLD" }
                            .map { it.stockCode }.toSet()
                        // 今日已买入（无论状态，含当天已卖出的也视为当日已操作过，避免同日重复）
                        val todayBought = orders
                            .filter { it.tradeDate == today }
                            .map { it.stockCode }.toSet()

                        // ── 2) 过滤重复 + 价格校验（实时价<=0 回退昨收，仍无效则跳过）──
                        val pending = mutableListOf<Triple<String, String, Int>>()
                        var skipHeld = 0; var skipToday = 0; var skipPrice = 0
                        for ((code, name, score) in lastPickStocks) {
                            val q = realtime[code]
                            val price = q?.takeIf { it.price > 0 }?.price
                                ?: q?.takeIf { it.yestClose > 0 }?.yestClose
                                ?: 0.0
                            when {
                                code in heldCodes -> skipHeld++
                                code in todayBought -> skipToday++
                                price <= 0 -> skipPrice++
                                else -> pending += Triple(code, name, score)
                            }
                        }
                        pending.sortByDescending { it.third }

                        // ── 3) 每周期最大持仓 5 + 腾笼换鸟（新票显著强于最弱持仓才换）──
                        val maxHold = AutoTradePortfolioEngine.MAX_HOLDINGS
                        val activeHeld = orders
                            .filter { it.status == "BUYING" || it.status == "HOLD" }
                            .distinctBy { it.stockCode }
                            .toMutableList()
                        var slotLeft = (maxHold - activeHeld.size).coerceAtLeast(0)
                        val toBuy = mutableListOf<Triple<String, String, Int>>()
                        var swapCount = 0
                        for (c in pending) {
                            if (slotLeft > 0) {
                                toBuy += c; slotLeft--
                                continue
                            }
                            // 仓位已满 → 腾笼换鸟：候选评分需 ≥ 最弱持仓评分 + 15 才替换
                            val weakest = activeHeld.minByOrNull { it.scoreAtBuy }
                            if (weakest != null && c.third >= weakest.scoreAtBuy + 15) {
                                val sellQ = realtime[weakest.stockCode]
                                val sellPrice = sellQ?.takeIf { it.price > 0 }?.price
                                    ?: sellQ?.takeIf { it.yestClose > 0 }?.yestClose
                                    ?: weakest.buyPrice
                                val profitPct = if (weakest.buyPrice > 0)
                                    (sellPrice - weakest.buyPrice) / weakest.buyPrice * 100 else 0.0
                                db.strategyTradeOrderDao().updateSellInfo(
                                    id = weakest.id, status = "SOLD",
                                    sellPrice = sellPrice, sellTime = "$today $now",
                                    profitPct = profitPct
                                )
                                db.strategyTradeOrderDao().updateReason(weakest.id, "腾笼换鸟换出")
                                activeHeld.removeIf { it.id == weakest.id }
                                toBuy += c
                                swapCount++
                            }
                        }

                        // ── 4) 落库 ──
                        val entities = toBuy.map { (code, name, score) ->
                            val q = realtime[code]
                            val price = q?.takeIf { it.price > 0 }?.price
                                ?: q?.takeIf { it.yestClose > 0 }?.yestClose
                                ?: 0.0
                            StrategyTradeOrderEntity(
                                strategyId = quantType,
                                stockCode = code, stockName = name,
                                tradeDate = today, buyPrice = price,
                                buyTime = "$today $now", quantity = 100,
                                orderType = quantType, status = "BUYING",
                                reason = "一键建仓", scoreAtBuy = score
                            )
                        }
                        db.strategyTradeOrderDao().insertAll(entities)
                        withContext(Dispatchers.Main) {
                            val skipped = skipHeld + skipToday + skipPrice
                            val summary = buildString {
                                append("✅ 已建仓 ${entities.size} 只")
                                if (swapCount > 0) append("，腾笼换鸟 $swapCount 只")
                                if (skipped > 0) append(
                                    "\n已跳过 $skipped 只：持仓重复 $skipHeld、今日已买 $skipToday、无有效价格 $skipPrice"
                                )
                                if (entities.isEmpty() && skipped == 0) append("（无可建仓标的）")
                            }
                            pickStockCodes = emptySet()
                            lastPickStocks = emptyList()
                            lastPickTechRows = emptyList()
                            refreshPositions()
                            statusTv.text = summary
                        }
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) {
                            statusTv.text = "建仓失败: ${e.message}"
                        }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 显示单笔卖出确认对话框 */
    /**
     * 持仓「＋」买入/加仓（2026-09-26 用户需求）。
     *
     * 弹小表单输入加仓数量与价格，按**加权平均**更新数量与成本。
     * 策略持仓（strategy_trade_orders）与实仓（real_positions）都走这里 —— 三周期/实仓/ETF 表同款。
     */
    protected fun showAddMorePositionDialog(row: HoldingRow) {
        val ctx = requireContext()
        val d = ctx.resources.displayMetrics.density
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((20 * d).toInt(), (6 * d).toInt(), (20 * d).toInt(), 0)
        }
        box.addView(TextView(ctx).apply {
            text = "${row.stockName}(${row.stockCode.takeLast(6)}) 现持 ${row.quantity} 股 " +
                "@ ¥${"%.3f".format(row.buyPrice)}"
            textSize = 12f
            setTextColor(android.graphics.Color.parseColor("#666666"))
        })
        // 2026-10-07：账户总资金上下文（做T/加仓 考虑总资金）
        val capInfo = kotlinx.coroutines.runBlocking(kotlinx.coroutines.Dispatchers.IO) { accountCapitalInfo(ctx, accountId) }
        box.addView(TextView(ctx).apply {
            text = capitalHintText(capInfo)
            textSize = 11f
            setTextColor(android.graphics.Color.parseColor("#8D6E63"))
            setPadding(0, 0, 0, 6)
        })
        // ★ A 表③（2026-11-01）浮亏禁加仓：只有浮盈的票才允许加仓，浮亏严禁加仓摊薄成本。
        //   这里先给硬提示，确认时再走二次确认（不直接封死，避免做T解套场景无路可走）。
        val livePx = runCatching {
            kotlinx.coroutines.runBlocking(kotlinx.coroutines.Dispatchers.IO) {
                com.chin.stockanalysis.strategy.trade.trading.TradingApi
                    .RealtimeQuoteProvider.quote(row.stockCode)?.price ?: 0.0
            }
        }.getOrDefault(0.0)
        val curPnl = if (livePx > 0 && row.buyPrice > 0) (livePx / row.buyPrice - 1) * 100 else 0.0
        val addBlocked = livePx > 0 && com.chin.stockanalysis.strategy.trade.trading.HoldDiscipline
            .addOnBlocked(curPnl)
        if (livePx > 0) box.addView(TextView(ctx).apply {
            text = if (addBlocked)
                "⚠️ 当前浮亏 %.2f%%（现价 ¥%.3f）—— 体系规定「浮亏禁加仓」".format(curPnl, livePx)
            else "✅ 当前浮盈 %+.2f%%（现价 ¥%.3f）—— 浮盈可递进加仓".format(curPnl, livePx)
            textSize = 11f
            setTypeface(null, android.graphics.Typeface.BOLD)
            setTextColor(android.graphics.Color.parseColor(if (addBlocked) "#C62828" else "#2E7D32"))
            setPadding(0, 0, 0, 6)
        })
        val qtyEt = android.widget.EditText(ctx).apply {
            hint = "加仓数量（股）"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            textSize = 14f
        }
        // 建议加仓量：占总资金 5%，且不超过可用资金
        val basePx = row.buyPrice
        if (capInfo.capital > 0 && basePx > 0) {
            val budget = Math.min(capInfo.capital * 0.05, capInfo.available)
            val suggested = (budget / basePx).toInt()
            if (suggested > 0) qtyEt.setText(suggested.toString())
        }
        val priceEt = android.widget.EditText(ctx).apply {
            hint = "加仓价（默认 ¥%.3f）".format(row.buyPrice)
            inputType = android.text.InputType.TYPE_CLASS_NUMBER or
                android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL
            textSize = 14f
        }
        box.addView(qtyEt)
        box.addView(priceEt)
        val afterAddTv = TextView(ctx).apply {
            textSize = 11f
            setTextColor(android.graphics.Color.parseColor("#8D6E63"))
            setPadding(0, 4, 0, 0)
        }
        box.addView(afterAddTv)
        fun updateAfterAdd() {
            val q = qtyEt.text.toString().toIntOrNull() ?: 0
            val px = priceEt.text.toString().toDoubleOrNull()?.takeIf { it > 0 } ?: basePx
            if (capInfo.capital <= 0) { afterAddTv.text = ""; return }
            val afterMv = capInfo.marketValue + q * px
            val occ = afterMv / capInfo.capital * 100
            afterAddTv.text = "加仓后 仓位占用 ${"%.1f".format(occ)}%（账户持仓市值升至 ${"¥%,.0f".format(afterMv)}）"
        }
        val addWatcher = object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
            override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) { updateAfterAdd() }
            override fun afterTextChanged(s: android.text.Editable?) {}
        }
        qtyEt.addTextChangedListener(addWatcher)
        priceEt.addTextChangedListener(addWatcher)
        updateAfterAdd()

        AlertDialog.Builder(ctx)
            .setTitle("＋ 加仓 / 买入")
            .setView(box)
            .setPositiveButton("确认") { _, _ ->
                val addQty = qtyEt.text.toString().trim().toIntOrNull() ?: 0
                val px = priceEt.text.toString().trim().toDoubleOrNull() ?: row.buyPrice
                if (addQty <= 0 || px <= 0) {
                    Toast.makeText(ctx, "数量/价格不合法", Toast.LENGTH_SHORT).show()
                } else if (addBlocked) {
                    // A 表③：浮亏加仓二次确认（体系铁律，但保留做T/解套的人工override）
                    AlertDialog.Builder(ctx)
                        .setTitle("⚠️ 浮亏禁加仓")
                        .setMessage(
                            "${row.stockName}(${row.stockCode.takeLast(6)}) 当前浮亏 " +
                                "%.2f%%（现价 ¥%.3f / 成本 ¥%.3f）。\n\n".format(curPnl, livePx, row.buyPrice) +
                                "《交易体系》第四条：只有浮盈的单子才允许加仓，亏损的单子严禁加仓摊薄成本。"
                        )
                        .setPositiveButton("仍要加仓") { _, _ ->
                            applyPositionChange(row, addQty, px, clear = false)
                        }
                        .setNegativeButton("取消", null)
                        .show()
                } else {
                    applyPositionChange(row, addQty, px, clear = false)
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 持仓「×」清仓（2026-09-26 用户需求）：单只清掉 —— 策略持仓记 SOLD、实仓置 inactive。 */
    protected fun confirmClearOnePosition(row: HoldingRow, lastPrice: Double) {
        val ctx = requireContext()
        val px = if (lastPrice > 0) lastPrice else row.buyPrice
        AlertDialog.Builder(ctx)
            .setTitle("× 清仓")
            .setMessage(
                "确认清仓 ${row.stockName}(${row.stockCode.takeLast(6)})？\n" +
                    "持仓 ${row.quantity} 股 @ ¥${"%.3f".format(row.buyPrice)}　现价 ¥${"%.3f".format(px)}"
            )
            .setPositiveButton("清仓") { _, _ -> applyPositionChange(row, 0, px, clear = true) }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 加仓 / 清仓的统一落库（策略持仓 + 实仓），成功后刷新持仓区。 */
    private fun applyPositionChange(row: HoldingRow, addQty: Int, price: Double, clear: Boolean) {
        val dbCtx = requireContext().applicationContext
        lifecycleScope.launch(Dispatchers.IO) {
            var msg = "无可执行的操作"
            try {
                val db = StockDatabase.getInstance(dbCtx)
                val ref = row.ref
                if (clear) {
                    when (ref) {
                        is StrategyTradeOrderEntity -> {
                            val profit = if (ref.buyPrice > 0)
                                (price - ref.buyPrice) / ref.buyPrice * 100 else 0.0
                            db.strategyTradeOrderDao().updateSellInfo(
                                id = ref.id, status = "SOLD", sellPrice = price,
                                sellTime = LocalDate.now().toString() + " " +
                                    java.time.LocalTime.now().toString().take(8),
                                profitPct = profit
                            )
                            msg = "× ${row.stockName} 已清仓 ¥${"%.3f".format(price)}" +
                                "（${"%+.2f".format(profit)}%）"
                        }
                        is RealPositionEntity -> {
                            db.realPositionDao().markInactive(ref.id)
                            msg = "× ${row.stockName} 已清仓（实仓置为不活跃）"
                        }
                        else -> { }
                    }
                } else {
                    val oldQty: Double
                    val oldCost: Double
                    when (ref) {
                        is StrategyTradeOrderEntity -> {
                            oldQty = ref.quantity.toDouble(); oldCost = ref.buyPrice
                        }
                        is RealPositionEntity -> {
                            oldQty = ref.quantity.toDouble(); oldCost = ref.avgBuyPrice
                        }
                        else -> {
                            oldQty = 0.0; oldCost = 0.0
                        }
                    }
                    val newQty = (oldQty + addQty).toInt()
                    val newCost = if (newQty > 0)
                        (oldQty * oldCost + addQty * price) / newQty else price
                    when (ref) {
                        is StrategyTradeOrderEntity ->
                            db.strategyTradeOrderDao()
                                .updateQuantityAndPrice(ref.id, newQty, newCost)
                        is RealPositionEntity ->
                            db.realPositionDao().updateQuantity(ref.id, newQty, newCost)
                        else -> { }
                    }
                    msg = "＋ ${row.stockName} 加仓 $addQty 股 @ ¥${"%.3f".format(price)}" +
                        " → 持仓 $newQty 股 / 成本 ¥${"%.3f".format(newCost)}"
                }
            } catch (e: Exception) {
                msg = "操作失败：${e.message}"
            }
            withContext(Dispatchers.Main) {
                if (isAdded) {
                    Toast.makeText(requireContext(), msg, Toast.LENGTH_SHORT).show()
                    refreshPositions()
                }
            }
        }
    }

    protected fun showSellConfirmDialog(order: StrategyTradeOrderEntity, currentPrice: Double) {
        val profitPct = if (order.buyPrice > 0) (currentPrice - order.buyPrice) / order.buyPrice * 100 else 0.0
        val profitStr = if (profitPct >= 0) "+${"%.2f".format(profitPct)}%" else "${"%.2f".format(profitPct)}%"

        val message = """
            股票: ${order.stockName} (${order.stockCode})
            买入价: ¥${"%.2f".format(order.buyPrice)}
            当前价: ¥${"%.2f".format(currentPrice)}
            盈亏: $profitStr
            数量: ${order.quantity} 股
            
            确认卖出？
        """.trimIndent()

        AlertDialog.Builder(requireContext())
            .setTitle("💰 确认卖出")
            .setMessage(message)
            .setPositiveButton("确认卖出") { _, _ -> executeSingleSell(order, currentPrice) }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 执行单笔卖出 */
    protected fun executeSingleSell(order: StrategyTradeOrderEntity, sellPrice: Double) {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val profitPct = if (order.buyPrice > 0) (sellPrice - order.buyPrice) / order.buyPrice * 100 else 0.0

                if (order.status == "WATCHING") {
                    // 选股区：从 user_watchlist 删除
                    db.userWatchlistDao().deleteByCode(order.stockCode)
                    withContext(Dispatchers.Main) {
                        lastPickStocks = lastPickStocks.filter { it.first != order.stockCode }
                        pickStockCodes = lastPickStocks.map { it.first }.toSet()
                        statusTv.text = "✅ 已卖出 ${order.stockName} @ ¥${"%.2f".format(sellPrice)} (${"%.2f".format(profitPct)}%)"
                        Toast.makeText(requireContext(), "卖出成功: ${order.stockName}", Toast.LENGTH_SHORT).show()
                        refreshPositions()
                    }
                } else {
                    // 持仓区：更新 strategy_trade_orders
                    db.strategyTradeOrderDao().updateSellInfo(
                        id = order.id, status = "SOLD", sellPrice = sellPrice,
                        sellTime = LocalDate.now().toString() + " " + java.time.LocalTime.now().toString().take(8),
                        profitPct = profitPct
                    )
                    withContext(Dispatchers.Main) {
                        statusTv.text = "✅ 已卖出 ${order.stockName} @ ¥${"%.2f".format(sellPrice)} (${"%.2f".format(profitPct)}%)"
                        Toast.makeText(requireContext(), "卖出成功: ${order.stockName}", Toast.LENGTH_SHORT).show()
                        refreshPositions()
                    }
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    statusTv.text = "❌ 卖出失败: ${e.message?.take(40)}"
                }
            }
        }
    }

    // ═══════════════════════════════════════════════════
    // 通用对话框与导出
    // ═══════════════════════════════════════════════════

    /** 显示通用对话框 */
    protected fun showDialog(title: String, content: String) {
        val sv = ScrollView(requireContext())
        sv.addView(TextView(requireContext()).apply {
            text = content; textSize = 10f; setTextColor(Color.parseColor("#333333"))
            setPadding(16, 12, 16, 12); setLineSpacing(2f, 1.1f); setTypeface(Typeface.MONOSPACE)
        })
        dismissActiveEvalDialog()  // 弹新框前先关闭旧的，避免一键评估时 Dialog 叠加
        val dialog = AlertDialog.Builder(requireContext())
            .setTitle(title)
            .setView(sv)
            .setPositiveButton("关闭", null)
            .create()
            .apply {
                show()
                window?.setLayout(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT)
            }
        activeEvalDialog = dialog
    }

    /**
     * 执行完成后更新日志面板顶部的「选股结果」摘要：
     * - 头部状态文字 = 标题（保留格式：xxx (N个节点, M ms)）
     * - 面板顶部插入一张可折叠摘要卡，内容仅保留「买入订单生成」选到的股票
     */
    protected fun showPickResultSummary(
        title: String,
        result: com.chin.stockanalysis.strategy.topology.xml.DagTradeExecutor.DagExecResult,
        stockNameMap: Map<String, String>
    ) {
        if (!::execLogPanel.isInitialized) return
        val ctx = requireContext()
        val density = resources.displayMetrics.density
        val details = result.nodeFlowDetails

        // 头部状态文字 = 摘要标题（保留 "xxx (N个节点, M ms)" 格式）
        statusTv.text = "$title  (${details.size} 个节点, ${result.totalElapsedMs}ms)"

        // 重建顶部摘要卡（重复执行时先移除旧卡）
        pickResultCard?.let { execLogPanel.removeView(it) }
        val detailContainer = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((20 * density).toInt(), (4 * density).toInt(), 0, 0)
            visibility = View.GONE
        }
        val arrowTv = TextView(ctx).apply {
            text = "▶"
            textSize = 12f
            setTextColor(Color.parseColor("#3F51B5"))
            setPadding(0, 0, (8 * density).toInt(), 0)
        }
        val cardTitle = TextView(ctx).apply {
            text = title.replace("[DAG] ", "")
            textSize = 14f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#1A237E"))
        }
        val headerRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setOnClickListener {
                val expanded = detailContainer.visibility == View.VISIBLE
                arrowTv.text = if (expanded) "▶" else "▼"
                detailContainer.visibility = if (expanded) View.GONE else View.VISIBLE
            }
            addView(arrowTv)
            addView(cardTitle)
        }
        // 内容：仅「买入订单生成」选到的股票
        val buyNodeDetail = details.firstOrNull { it.nodeName.contains("买入订单生成") }
        val picked = when {
            buyNodeDetail != null && buyNodeDetail.outputCodes.isNotEmpty() ->
                buyNodeDetail.outputCodes
            lastPickStocks.isNotEmpty() -> lastPickStocks.map { it.first }
            else -> emptyList()
        }
        if (picked.isNotEmpty()) {
            detailContainer.addView(TextView(ctx).apply {
                text = "🎯 买入订单生成（选到 ${picked.size} 只）："
                textSize = 13f
                setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#2E7D32"))
                setPadding(0, 0, 0, (4 * density).toInt())
            })
            picked.forEach { code ->
                val name = stockNameMap[code] ?: ""
                detailContainer.addView(TextView(ctx).apply {
                    text = if (name.isNotEmpty()) "$name($code)" else code
                    textSize = 13f
                    setTextColor(Color.parseColor("#333333"))
                })
            }
        } else {
            detailContainer.addView(TextView(ctx).apply {
                text = "本轮未生成买入订单"
                textSize = 13f
                setTextColor(Color.parseColor("#999999"))
            })
        }
        // ── 2026-11-08 用户需求：「技术假设」表全部下线（结果区已统一改「信号巡诊」）──
        // 这里不再渲染 11 列静态指标，避免同一份结果两处展示、口径割裂；
        // 选完之后的实际走势看结果区「🩺 信号巡诊」。`result.pickTechRows` 仍用于
        // 基金链的候选兜底（见 getLastPickCandidates）。
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#E8EAF6"))
            setPadding((8 * density).toInt(), (4 * density).toInt(), (8 * density).toInt(), (4 * density).toInt())
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = (4 * density).toInt() }
            addView(headerRow)
            addView(detailContainer)
        }
        execLogPanel.addView(card, execLogPanel.indexOfChild(execLogHeader) + 1)
        pickResultCard = card
    }

    /**
     * 在内容区顶部插入 Pipeline 节点执行详情（可折叠）。
     * 每个 Node 显示：名称、状态、输入/输出数量、过滤原因、实际股票代码。
     *
     * @param stockNameMap 代码 → 名称 映射（本地 stock_basics 批量查询），用于展示 "名称(代码)"
     */
    protected fun showPipelineNodeDetails(
        title: String,
        result: com.chin.stockanalysis.strategy.topology.xml.DagTradeExecutor.DagExecResult,
        stockNameMap: Map<String, String> = emptyMap()
    ) {
        val ctx = requireContext()
        val density = resources.displayMetrics.density
        val details = result.nodeFlowDetails
        if (details.isEmpty()) return

        // ── 详情容器（先声明，供标题列点击引用） ──
        val detailContainer = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F5F5"))
            setPadding(8, 4, 8, 4)
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        }
        val arrowTv = TextView(ctx).apply {
            text = "▶"
            textSize = 12f
            setTextColor(Color.parseColor("#3F51B5"))
            setPadding(0, 0, (8 * density).toInt(), 0)
        }

        // ── 可折叠标题列 ──
        val headerRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(12, (8 * density).toInt(), 12, (8 * density).toInt())
            setBackgroundColor(Color.parseColor("#E8EAF6"))
            setOnClickListener {
                detailContainer.visibility =
                    if (detailContainer.visibility == View.VISIBLE) View.GONE else View.VISIBLE
                arrowTv.text = if (detailContainer.visibility == View.VISIBLE) "▼" else "▶"
            }
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        }
        headerRow.addView(arrowTv)
        val titleTv = TextView(ctx).apply {
            text = "$title  (${details.size} 个节点, ${result.totalElapsedMs}ms)"
            textSize = 13f
            setTypeface(null, android.graphics.Typeface.BOLD)
            setTextColor(Color.parseColor("#283593"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        headerRow.addView(titleTv)
        val statusBadge = TextView(ctx).apply {
            text = if (result.success) "✅" else "❌"
            textSize = 14f
        }
        headerRow.addView(statusBadge)

        for (node in details) {
            val nodeCard = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(8, 6, 8, 6)
                setBackgroundColor(Color.WHITE)
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                ).apply { topMargin = (2 * density).toInt() }
            }

            // 第一行：节点名 + 状态 + 耗时
            val row1 = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            val statusIcon = if (node.errorMsg.isNotEmpty()) "❌" else if (node.success) "✅" else "⚠️"
            val nameTv = TextView(ctx).apply {
                text = "$statusIcon ${node.nodeName}"
                textSize = 12f
                setTypeface(null, android.graphics.Typeface.BOLD)
                setTextColor(Color.parseColor("#1A237E"))
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
            row1.addView(nameTv)
            if (node.elapsedMs > 0) {
                val timeTv = TextView(ctx).apply {
                    text = "${node.elapsedMs}ms"
                    textSize = 10f
                    setTextColor(Color.parseColor("#9E9E9E"))
                }
                row1.addView(timeTv)
            }
            nodeCard.addView(row1)

            // 第二行：输入 → 输出
            val flowTv = TextView(ctx).apply {
                val flowText = buildString {
                    append("输入 ${node.inputCount} → 输出 ${node.outputCount}")
                    if (node.filterCount > 0) append(" | 过滤 ${node.filterCount}: ${node.filterReason}")
                }
                text = flowText
                textSize = 11f
                setTextColor(Color.parseColor("#424242"))
                setPadding(0, 2, 0, 2)
            }
            nodeCard.addView(flowTv)

            // 第三/四行：输入/输出股票列表
            // 规则：用户要求打印 pipeline 中所有节点的输入/输出具体股票（输入来源 + 输出结果），不再按数量截断
            val showList = true

            // 第三行：输入股票列表（显示 名称(代码)）
            if (showList && node.inputCodes.isNotEmpty()) {
                val inTv = TextView(ctx).apply {
                    text = "⬅ 入: ${node.inputCodes.joinToString(", ") { formatStockName(it, stockNameMap) }}"
                    textSize = 10f
                    setTextColor(Color.parseColor("#1565C0"))
                    setPadding(0, 1, 0, 1)
                }
                nodeCard.addView(inTv)
            }

            // 第四行：输出股票列表（显示 名称(代码)）
            if (showList && node.outputCodes.isNotEmpty()) {
                val outTv = TextView(ctx).apply {
                    text = "➡ 出: ${node.outputCodes.joinToString(", ") { formatStockName(it, stockNameMap) }}"
                    textSize = 10f
                    setTextColor(Color.parseColor("#2E7D32"))
                    setPadding(0, 1, 0, 1)
                }
                nodeCard.addView(outTv)
            }

            // 错误信息
            if (node.errorMsg.isNotEmpty()) {
                val errTv = TextView(ctx).apply {
                    text = "❌ ${node.errorMsg}"
                    textSize = 10f
                    setTextColor(Color.parseColor("#C62828"))
                    setPadding(0, 2, 0, 0)
                }
                nodeCard.addView(errTv)
            }

            detailContainer.addView(nodeCard)
        }

        // 插入到 positionContainer 顶部（用 wrapper 包裹，便于 renderPositions 后重新插入）
        val wrapper = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
            addView(headerRow)
            addView(detailContainer)
        }
        pipelineDetailsWrapper = wrapper
        positionContainer.addView(wrapper, 0)
    }

    /**
     * 格式化股票展示：有本地名称时显示 "名称(代码)"，否则仅显示代码。
     * 兼容 6 位代码 / 带市场后缀（如 600519.SH）的入参。
     */
    private fun formatStockName(code: String, stockNameMap: Map<String, String>): String {
        val key = code.substringBefore('.')
        val name = stockNameMap[key]?.takeIf { it.isNotBlank() && it != key }
        return if (name != null) "$name($code)" else code
    }

    /** 显示各周期持有收益历史 */
    protected fun showHoldingProfitHistory() {
        val appCtx = requireContext().applicationContext
        val currentPeriod = getQuantType()
        val periodNames = mapOf(
            "ShortTermQuant" to "短线",
            "MidTermQuant" to "中线",
            "LongTermQuant" to "长线"
        )
        val currentName = periodNames[currentPeriod] ?: currentPeriod

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(appCtx)
                // 查询当前周期最近 30 天的收益记录
                val records = db.periodHoldingProfitDao().getByPeriodType(currentPeriod, 30)
                // 同时查询所有周期的最新记录
                val latestAll = db.periodHoldingProfitDao().getLatestAllPeriods()
                // 查询所有周期的历史记录（用于计算日变化）
                val allPeriodLatest = mutableMapOf<String, List<PeriodHoldingProfitEntity>>()
                for (p in periodNames.keys) {
                    allPeriodLatest[p] = db.periodHoldingProfitDao().getByPeriodType(p, 2)
                }

                withContext(Dispatchers.Main) {
                    val sb = StringBuilder()
                    sb.appendLine("💰 持有收益历史 — $currentName")
                    sb.appendLine("━".repeat(40))
                    sb.appendLine()

                    // 各周期最新收益概览（含日变化）
                    sb.appendLine("📊 各周期最新持仓收益：")
                    sb.appendLine()
                    var grandPnl = 0.0
                    var grandCost = 0.0
                    for (entity in latestAll.sortedBy { it.periodType }) {
                        val name = periodNames[entity.periodType] ?: entity.periodType
                        val pnlStr = if (entity.totalPnl >= 0) "+" else ""
                        val color = if (entity.totalPnl >= 0) "🔴" else "🟢"
                        // 计算与前一交易日的变化
                        val prevRecords = allPeriodLatest[entity.periodType] ?: emptyList()
                        val changeStr = if (prevRecords.size >= 2) {
                            val prev = prevRecords[1]
                            val diff = entity.totalPnl - prev.totalPnl
                            val arrow = if (diff >= 0) "↑" else "↓"
                            " | 日变化$arrow${"%.0f".format(kotlin.math.abs(diff))}"
                        } else ""
                        sb.appendLine("  $color $name: ${pnlStr}¥${"%.0f".format(entity.totalPnl)} (${"%.2f".format(entity.totalPnlPct)}%) | ${entity.holdingCount}只 | ${entity.tradeDate}$changeStr")
                        grandPnl += entity.totalPnl
                        grandCost += entity.totalCost
                    }
                    if (latestAll.isNotEmpty()) {
                        val grandPct = if (grandCost > 0) grandPnl / grandCost * 100 else 0.0
                        val gStr = if (grandPnl >= 0) "+" else ""
                        sb.appendLine("  ────────────────────────────────")
                        sb.appendLine("  📊 合计: ${gStr}¥${"%.0f".format(grandPnl)} (${"%.2f".format(grandPct)}%)")
                    }
                    sb.appendLine()

                    // 当前周期历史走势
                    sb.appendLine("📈 $currentName 最近收益走势：")
                    sb.appendLine()
                    if (records.isEmpty()) {
                        sb.appendLine("  暂无历史记录")
                    } else {
                        sb.appendLine("  日期         盈亏金额       盈亏%    持仓数  日变化")
                        sb.appendLine("  " + "─".repeat(46))
                        for ((idx, r) in records.withIndex()) {
                            val pnlStr = if (r.totalPnl >= 0) "+" else ""
                            // 计算与前一条记录的变化
                            val dayChange = if (idx < records.size - 1) {
                                val prev = records[idx + 1]
                                val diff = r.totalPnl - prev.totalPnl
                                val arrow = if (diff >= 0) "↑" else "↓"
                                "$arrow${"%.0f".format(kotlin.math.abs(diff))}"
                            } else "—"
                            sb.appendLine("  ${r.tradeDate}  ${pnlStr}¥${"%8.0f".format(r.totalPnl)}  ${pnlStr}${"%6.2f".format(r.totalPnlPct)}%  ${r.holdingCount}只   $dayChange")
                        }
                    }

                    showDialog("持有收益历史", sb.toString())
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "加载收益历史失败: ${e.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    /** 显示月度热点前瞻报告 */
    protected fun showMonthlyForecast() {
        statusTv.text = "📅 正在生成月度热点前瞻..."
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val forecaster = com.chin.stockanalysis.strategy.market.SectorTrendForecaster(
                    requireContext().applicationContext
                )
                val report = forecaster.forecast()

                withContext(Dispatchers.Main) {
                    statusTv.text = "✅ ${report.targetMonth} 月度前瞻已生成（${report.sectors.size} 个板块）"
                    showDialog("月度热点前瞻", report.narrative)
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    statusTv.text = "❌ 月度前瞻失败: ${e.message}"
                    Toast.makeText(requireContext(), "月度前瞻失败: ${e.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    /** 显示交易历史 */
    protected fun showTradeHistory() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val quantType = getQuantType()
                val orders = db.strategyTradeOrderDao().getRecent(100)
                    .filter { it.orderType == quantType }
                withContext(Dispatchers.Main) {
                    val sb = StringBuilder()
                    sb.appendLine("📋 交易记录 (最近100条)"); sb.appendLine()
                    if (orders.isEmpty()) sb.appendLine("暂无交易记录")
                    else for (order in orders) {
                        val statusEmoji = when (order.status) {
                            "SOLD" -> "✅"; "BUYING" -> "🟢"; "FAILED" -> "❌"; else -> "⏳"
                        }
                        val name = order.stockName.ifBlank { order.stockCode.takeLast(6) }
                        sb.appendLine("$statusEmoji $name(${order.stockCode.takeLast(6)})")
                        // buyTime 兼容 "HH:mm:ss" 与 "yyyy-MM-dd HH:mm:ss" 两种格式，统一取时分
                        val buyTimeDisplay = order.buyTime.takeIf { !it.isNullOrBlank() }
                            ?.let { if (it.length >= 16) it.substring(11, 16) else if (it.length >= 5) it.take(5) else it } ?: ""
                        sb.appendLine("   买入: ${order.tradeDate} $buyTimeDisplay ¥${"%.2f".format(order.buyPrice)} x${order.quantity}")
                        if (order.status == "SOLD") {
                            val profitStr = if (order.profitPct >= 0) "+${"%.2f".format(order.profitPct)}%"
                            else "${"%.2f".format(order.profitPct)}%"
                            val sellTimeDisplay = order.sellTime.takeIf { !it.isNullOrBlank() } ?: "—"
                            sb.appendLine("   卖出: $sellTimeDisplay ¥${"%.2f".format(order.sellPrice)} 收益: $profitStr")
                        } else sb.appendLine("   状态: ${order.status}")
                        sb.appendLine()
                    }
                    showDialog("交易记录", sb.toString())
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "加载失败: ${e.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    /** 导出热门板块（从 sector_daily_record 表读取已保存的数据） */
    protected fun exportHotSectors() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val recentDays = db.sectorDailyRecordDao().getRecentDays(30)
                if (recentDays.isEmpty()) {
                    withContext(Dispatchers.Main) {
                        Toast.makeText(requireContext(), "无热门板块数据（请先导入或运行量化）", Toast.LENGTH_SHORT).show()
                    }
                    return@launch
                }
                val sb = StringBuilder()
                sb.appendLine("🔥 热门板块报告（最近 30 个交易日）")
                sb.appendLine("导出时间: ${LocalDate.now()}"); sb.appendLine()

                // 按日期分组
                val grouped = recentDays.groupBy { it.date }.toSortedMap()
                for ((date, sectors) in grouped) {
                    val hotCount = sectors.count { it.isHot in listOf("S", "Y", "true", "A") }
                    sb.appendLine("📅 $date（${sectors.size} 板块，${hotCount} 热门）")
                    for (s in sectors.sortedByDescending { it.hotScore }.take(10)) {
                        val tag = when (s.rank) { in 1..3 -> "🔥"; in 4..10 -> "⭐"; else -> "  " }
                        val hotLabel = when (s.isHot) {
                            "S", "Y", "true" -> "🔥热门"
                            "A" -> "⭐关注"
                            else -> ""
                        }
                        val hotSuffix = if (hotLabel.isNotEmpty()) " $hotLabel" else ""
                        val consecLabel = if (s.consecutiveHotDays > 0) " 连板${s.consecutiveHotDays}天" else ""
                        sb.appendLine("  $tag ${s.sectorName} 涨幅:${"%.2f".format(s.changePct)}% 主力:${"%.0f".format(s.mainNetInflow)}万 评分:${"%.1f".format(s.hotScore)}$consecLabel$hotSuffix")
                    }
                    sb.appendLine()
                }
                withContext(Dispatchers.Main) {
                    showDialog("热门板块报告", sb.toString())
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "导出失败: ${e.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    /** 导出策略报告（各策略的权重、拟合结果、回测表现） */
    protected fun exportStrategyReport() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val eng = com.chin.stockanalysis.strategy.StrategyEngineHolder.get()
                val strategies = eng.getStrategies().filter { eng.isEnabled(it.id) }

                val sb = StringBuilder()
                sb.appendLine("📋 策略配置报告")
                sb.appendLine("导出时间: ${LocalDate.now()}")
                sb.appendLine("量化类型: ${getQuantType()}"); sb.appendLine()

                for (strategy in strategies) {
                    sb.appendLine("━━ ${strategy.name} (${strategy.id}) ━━")
                    sb.appendLine("  类别: ${strategy.category.label}")
                    sb.appendLine("  权重因子:")
                    for (f in strategy.weightFactors) {
                        sb.appendLine("    - ${f.label}: ${f.weight}%")
                    }
                    // 读取最近的拟合结果
                    val snapshots = try {
                        db.strategyWeightSnapshotDao().getByStrategy(strategy.id)
                    } catch (_: Exception) { emptyList() }
                    if (snapshots.isNotEmpty()) {
                        val latest = snapshots.first()
                        sb.appendLine("  最近拟合: ${latest.date} | 命中: ${latest.hitCount}")
                    }
                    sb.appendLine()
                }

                // 市场环境
                try {
                    val marketReport = com.chin.stockanalysis.strategy.market.MarketAnalyzer.analyze(requireContext(), emptyList())
                    sb.appendLine("━━ 当前市场环境 ━━")
                    sb.appendLine("  趋势: ${marketReport.trend.direction} (强度:${marketReport.trend.strength})")
                    sb.appendLine("  ADX: ${marketReport.trend.adx?.let { "%.1f".format(it) } ?: "N/A"}")
                    sb.appendLine("  卖出类型: ${marketReport.sellType.sellType}")
                    sb.appendLine()
                    sb.append(marketReport.summary)
                } catch (_: Exception) {
                    sb.appendLine("（市场环境分析失败）")
                }

                withContext(Dispatchers.Main) {
                    showDialog("策略报告", sb.toString())
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "导出失败: ${e.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    /** 显示市场记忆设置对话框（AI检测 + 多选板块 + 新增） */
    protected fun showMarketMemoryDialog() {
        val memory = com.chin.stockanalysis.strategy.sector.UserMarketMemory(requireContext())
        val ctx = requireContext()

        // 先显示载入中的对话框，异步获取数据后更新内容
        val container = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 16, 24, 8)
        }
        val loadingTv = android.widget.TextView(ctx).apply {
            text = "⏳ 正在载入市场记忆数据..."
            textSize = 13f
            setPadding(16, 24, 16, 24)
            gravity = android.view.Gravity.CENTER
        }
        container.addView(loadingTv)

        val dialog = androidx.appcompat.app.AlertDialog.Builder(ctx)
            .setTitle("🧠 市场记忆设置")
            .setView(container)
            .setNegativeButton("关闭", null)
            .show()

        // 异步载入 AI 检测 + 近期热门板块 + 新闻板块 + 所有已记录板块
        lifecycleScope.launch(Dispatchers.IO) {
            val aiDetection = memory.aiYearDetection
            val hotSectors = memory.getRecentHotSectors()
            val newsSectors = memory.getRecentNewsSectors()
            val allSectors = memory.getAllFocusSectors()
            val activeNames = allSectors.filter { it.isActive }.map { it.sectorName }

            // 建议板块 = 热门+新闻 中尚未记录的
            val suggestedNames = (hotSectors.map { it.sectorName } + newsSectors)
                .distinct().filter { name -> allSectors.none { it.sectorName == name } }.take(8)

            withContext(Dispatchers.Main) {
                if (!isAdded) { dialog.dismiss(); return@withContext }
                container.removeAllViews()

                // ════ AI 检测区 ════
                val aiSection = LinearLayout(ctx).apply {
                    orientation = LinearLayout.VERTICAL
                    setBackgroundColor(Color.parseColor("#F0F7FF"))
                    setPadding(16, 12, 16, 12)
                    val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                    lp.bottomMargin = 8
                    layoutParams = lp
                }

                aiSection.addView(android.widget.TextView(ctx).apply {
                    text = "🤖 AI 市场检测"
                    textSize = 13f
                    setTextColor(Color.parseColor("#1565C0"))
                    setTypeface(null, Typeface.BOLD)
                })

                aiSection.addView(android.widget.TextView(ctx).apply {
                    text = "📊 风格判断：$aiDetection"
                    textSize = 11f
                    setTextColor(Color.parseColor("#333333"))
                    setPadding(0, 4, 0, 8)
                })

                if (hotSectors.isNotEmpty()) {
                    aiSection.addView(android.widget.TextView(ctx).apply {
                        text = "🔥 近5日热门板块（按热度排序）："
                        textSize = 11f
                        setTextColor(Color.parseColor("#555555"))
                        setTypeface(null, Typeface.BOLD)
                    })
                    val hotSb = StringBuilder()
                    for (s in hotSectors.take(6)) {
                        val trendIcon = if (s.totalChangePct > 0) "📈" else if (s.totalChangePct < 0) "📉" else "➡️"
                        hotSb.appendLine("  $trendIcon ${s.sectorName} 热度${"%.0f".format(s.avgHotScore)} 累计${"%+.1f".format(s.totalChangePct)}% ${s.hotDays}天热门")
                    }
                    aiSection.addView(android.widget.TextView(ctx).apply {
                        text = hotSb.toString().trim()
                        textSize = 10f
                        setTextColor(Color.parseColor("#666666"))
                        setPadding(0, 2, 0, 8)
                    })
                }

                if (newsSectors.isNotEmpty()) {
                    aiSection.addView(android.widget.TextView(ctx).apply {
                        text = "📰 新闻高频板块：${newsSectors.joinToString(" · ")}"
                        textSize = 10f
                        setTextColor(Color.parseColor("#666666"))
                        setPadding(0, 2, 0, 4)
                    })
                }

                // AI 刷新按钮
                aiSection.addView(android.widget.Button(ctx).apply {
                    text = "🔄 重新检测市场风格"
                    textSize = 11f
                    setOnClickListener {
                        text = "⏳ 检测中..."
                        isEnabled = false
                        lifecycleScope.launch {
                            val result = memory.detectSectorYearByIndex()
                            memory.aiYearDetection = result
                            com.chin.stockanalysis.strategy.sector.StrategyMarketContext.invalidateCache()
                            withContext(Dispatchers.Main) {
                                text = "✅ $result"
                                isEnabled = true
                                dialog.dismiss()
                                showMarketMemoryDialog()
                            }
                        }
                    }
                })

                container.addView(aiSection)

                // ════ 已记录板块区（多选 chips） ════
                val manualSection = LinearLayout(ctx).apply {
                    orientation = LinearLayout.VERTICAL
                    setBackgroundColor(Color.parseColor("#FAFAFA"))
                    setPadding(16, 12, 16, 12)
                    val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                    lp.topMargin = 4
                    layoutParams = lp
                }

                manualSection.addView(android.widget.TextView(ctx).apply {
                    text = "📋 已记录的主力板块（点击切换启用/停用）"
                    textSize = 13f
                    setTextColor(Color.parseColor("#E65100"))
                    setTypeface(null, Typeface.BOLD)
                })

                if (allSectors.isNotEmpty()) {
                    val chipsFlow = com.chin.stockanalysis.ui.FlowLayout(ctx).apply {
                        setPadding(0, 8, 0, 8)
                    }
                    for (sector in allSectors) {
                        val isActive = sector.isActive
                        val chip = android.widget.TextView(ctx).apply {
                            text = if (isActive) "✓ ${sector.sectorName}" else "☐ ${sector.sectorName}"
                            textSize = 11f
                            setPadding(20, 8, 20, 8)
                            setTextColor(if (isActive) Color.WHITE else Color.parseColor("#999999"))
                            background = android.graphics.drawable.GradientDrawable().apply {
                                shape = android.graphics.drawable.GradientDrawable.RECTANGLE
                                cornerRadius = 16f
                                setColor(if (isActive) Color.parseColor("#4CAF50") else Color.parseColor("#EEEEEE"))
                            }
                            setOnClickListener {
                                lifecycleScope.launch(Dispatchers.IO) {
                                    memory.toggleSector(sector.sectorName, !isActive)
                                    com.chin.stockanalysis.strategy.sector.StrategyMarketContext.invalidateCache()
                                    withContext(Dispatchers.Main) {
                                        dialog.dismiss()
                                        showMarketMemoryDialog()
                                    }
                                }
                            }
                        }
                        val chipLp = com.chin.stockanalysis.ui.FlowLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT
                        )
                        chipLp.setMargins(0, 0, 8, 8)
                        chip.layoutParams = chipLp
                        chipsFlow.addView(chip)
                    }
                    manualSection.addView(chipsFlow)
                } else {
                    manualSection.addView(android.widget.TextView(ctx).apply {
                        text = "（尚无记录，请在下方新增）"
                        textSize = 11f
                        setTextColor(Color.parseColor("#999999"))
                        setPadding(0, 4, 0, 8)
                    })
                }

                // ════ 新增板块输入 ════
                manualSection.addView(android.widget.TextView(ctx).apply {
                    text = "➕ 新增关注板块"
                    textSize = 11f
                    setTextColor(Color.parseColor("#888888"))
                    setPadding(0, 8, 0, 4)
                })

                val input = android.widget.EditText(ctx).apply {
                    hint = "输入板块名称"
                    textSize = 12f
                    tag = "sector_input"
                }
                manualSection.addView(input)

                manualSection.addView(android.widget.Button(ctx).apply {
                    text = "✅ 新增"
                    textSize = 11f
                    setOnClickListener {
                        val name = input.text.toString().trim()
                        if (name.isEmpty()) {
                            android.widget.Toast.makeText(ctx, "请输入板块名称", android.widget.Toast.LENGTH_SHORT).show()
                            return@setOnClickListener
                        }
                        lifecycleScope.launch(Dispatchers.IO) {
                            memory.addOrActivateSector(name)
                            com.chin.stockanalysis.strategy.sector.StrategyMarketContext.invalidateCache()
                            withContext(Dispatchers.Main) {
                                android.widget.Toast.makeText(ctx, "已新增「$name」", android.widget.Toast.LENGTH_SHORT).show()
                                dialog.dismiss()
                                showMarketMemoryDialog()
                            }
                        }
                    }
                })

                // ════ 建议板块 chips ════
                if (suggestedNames.isNotEmpty()) {
                    manualSection.addView(android.widget.TextView(ctx).apply {
                        text = "💡 近期热门但未记录（点击新增）："
                        textSize = 10f
                        setTextColor(Color.parseColor("#999999"))
                        setPadding(0, 8, 0, 4)
                    })
                    val suggestFlow = com.chin.stockanalysis.ui.FlowLayout(ctx)
                    for (name in suggestedNames) {
                        val chip = android.widget.TextView(ctx).apply {
                            text = "+ $name"
                            textSize = 11f
                            setPadding(20, 8, 20, 8)
                            setTextColor(Color.parseColor("#555555"))
                            background = android.graphics.drawable.GradientDrawable().apply {
                                shape = android.graphics.drawable.GradientDrawable.RECTANGLE
                                cornerRadius = 16f
                                setColor(Color.parseColor("#FFF3E0"))
                            }
                            setOnClickListener {
                                lifecycleScope.launch(Dispatchers.IO) {
                                    memory.addOrActivateSector(name)
                                    com.chin.stockanalysis.strategy.sector.StrategyMarketContext.invalidateCache()
                                    withContext(Dispatchers.Main) {
                                        android.widget.Toast.makeText(ctx, "已新增「$name」", android.widget.Toast.LENGTH_SHORT).show()
                                        dialog.dismiss()
                                        showMarketMemoryDialog()
                                    }
                                }
                            }
                        }
                        val lp = com.chin.stockanalysis.ui.FlowLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT
                        )
                        lp.setMargins(0, 0, 8, 8)
                        chip.layoutParams = lp
                        suggestFlow.addView(chip)
                    }
                    manualSection.addView(suggestFlow)
                }

                container.addView(manualSection)
            }
        }
    }

}
