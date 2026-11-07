package com.chin.stockanalysis.ui

import com.chin.stockanalysis.strategy.trade.WorkbenchRefreshable

import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.util.Log
import android.view.*
import android.widget.*
import android.widget.LinearLayout.LayoutParams
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.RecyclerView
import androidx.viewpager2.widget.ViewPager2
import com.chin.stockanalysis.stock.database.BacktestSelectedStockEntity
import com.chin.stockanalysis.stock.database.DataExportImport
import com.chin.stockanalysis.stock.database.StockDatabase
import com.google.android.material.tabs.TabLayout
import com.google.android.material.tabs.TabLayoutMediator
import com.chin.stockanalysis.strategy.HoldingPeriod
import com.chin.stockanalysis.strategy.Strategy
import com.chin.stockanalysis.strategy.StrategyEngine
import com.chin.stockanalysis.strategy.StrategyEngineHolder
import com.chin.stockanalysis.strategy.backtest.FullCycleBacktestEngine
import com.chin.stockanalysis.strategy.backtest.StrategySelfTuner
import com.chin.stockanalysis.strategy.data.HistoricalDataFetcher
import com.chin.stockanalysis.strategy.sector.StrategyMarketContext
import com.chin.stockanalysis.strategy.sector.UserMarketMemory
import com.chin.stockanalysis.strategy.trade.StrategyTradeBacktestEntity
import com.chin.stockanalysis.strategy.trade.HoldingsAccountStore
import com.chin.stockanalysis.strategy.trade.PcCandidatesDialog
import com.chin.stockanalysis.strategy.trade.PickTechTable
import com.chin.stockanalysis.strategy.trade.ui.EtfNotesPanel
import com.chin.stockanalysis.common.StockDataService
import com.chin.stockanalysis.common.FundamentalFetcher
import com.chin.stockanalysis.cloud.CloudSyncManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.time.LocalDate
import java.time.temporal.ChronoUnit

/**
 * ## 量化 → 数据 Tab — 数据管理 + 导入 + 拟合调优 + 回溯分析（承接工作台全部公共操作）
 *
 * - 🔄 刷新市场上下文（清空 StrategyMarketContext 缓存）
 * - 📊 数据库统计信息 / 🧠 市场记忆设置 / 📥 拉取股票报告
 * - 📤 导出热门板块 / 📤 导出K线快照
 * - 🎯 拟合调优 & 批量数据（自工作台迁移）：四周期自测拟合 / 状态矩阵拟合 / 导出拟合矩阵 / 增量拉取 / JSON 导入
 * - 📌 PC 拟合参数（自工作台迁移）：导出 / 重置内置 / 参数详情 / PC 候选（选股/排序/卖出联动）
 * - 📌 回溯 & 分析（自工作台迁移）：按周期回溯 / 多周期回溯 / AI 跨周期分析 / 选中记录
 * - ⬇️ 导入历史行情：显示导入进度，完成后展示当前热门板块
 */
class StrategyImportFragment : Fragment(), WorkbenchRefreshable {
    override fun refreshWorkbench() {
        val backtestOnly = arguments?.getBoolean("backtestOnly", false) == true
        val statsOnly = arguments?.getBoolean("statsOnly", false) == true
        when {
            backtestOnly -> refreshResults()
            statsOnly -> fetchWorkbenchStats()
        }
    }

    private val TAG = "StrategyImportFragment"

    private lateinit var layout: LinearLayout
    private lateinit var tabBar: LinearLayout
    private lateinit var pageData: LinearLayout
    private lateinit var pageParams: LinearLayout
    private lateinit var pageBacktest: LinearLayout
    private lateinit var pageStats: LinearLayout
    private val pages: List<LinearLayout>
        get() = when {
            arguments?.getBoolean("backtestOnly", false) == true -> listOf(pageBacktest)
            arguments?.getBoolean("statsOnly", false) == true -> listOf(pageStats)
            else -> listOf(pageData, pageParams, pageStats)
        }
    private lateinit var importBtn: Button
    private lateinit var progressBar: ProgressBar
    private lateinit var statusTv: TextView
    private lateinit var dateLabelTv: TextView
    private lateinit var datePicker: TradingDayPickerView
    private lateinit var recordsHost: FrameLayout
    private var selectedHotPeriod = 0
    private var browsingDate: LocalDate = TradingDayPickerView.recentTradingDay()

    private data class PeriodInfo(
        val key: String, // 落库周期键：ShortTermQuant / MidTermQuant / LongTermQuant
        val holdingPeriod: HoldingPeriod?, // null = 使用所有启用策略
        val label: String
    )

    // 2026-10-10： usecase 已删除，回溯只覆盖 短/中/长 三周期
    private val FIT_PERIODS = listOf(
        PeriodInfo("ShortTermQuant", null, "短线"),
        PeriodInfo("MidTermQuant", null, "中线"),
        PeriodInfo("LongTermQuant", HoldingPeriod.LONG, "长线")
    )

    // 2026-10-10 回溯窗口选择器（周期页「周期 当日/3日...」行迁移到回溯）
    private val WINDOW_OPTIONS = listOf(3 to "3日", 10 to "10日", 30 to "30日", 50 to "50日", 100 to "100日")
    private var selectedWindow = 30
    private var backtestStart: LocalDate = TradingDayPickerView.recentTradingDay().minusDays(30)

    /** JSON 数据导入选择器（从工作台迁移：DataExportImport 全量导入） */
    private val importPicker = registerForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        uri?.let { doImport(it) }
    }

    /** PC 拟合参数文件选择器（backtest_params.json 回传） */
    private val paramsPicker = registerForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        uri?.let { doImportParams(it) }
    }

    /** PC 拟合参数导出（写回 backtest_params.json） */
    private var pendingExportParams: String? = null
    private val exportParamsLauncher =
        registerForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri ->
            val text = pendingExportParams ?: return@registerForActivityResult
            if (uri == null) return@registerForActivityResult
            try {
                requireContext().contentResolver.openOutputStream(uri)?.use { it.write(text.toByteArray()) }
                Toast.makeText(requireContext(), "参数已导出（${text.length} 字符）", Toast.LENGTH_LONG).show()
            } catch (e: Exception) {
                Log.e(TAG, "导出参数失败: ${e.message}", e)
                Toast.makeText(requireContext(), "导出失败: ${e.message?.take(40)}", Toast.LENGTH_LONG).show()
            } finally {
                pendingExportParams = null
            }
        }

    private lateinit var resultTv: TextView
    private lateinit var paramsStatusTv: TextView

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        // 外层：顶部 tab 栏（固定）+ 内容滚动区
        val outer = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setBackgroundColor(Color.parseColor("#F5F6FA"))
        }
        tabBar = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.WHITE)
        }
        outer.addView(tabBar, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        layout = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setBackgroundColor(Color.parseColor("#F5F6FA"))
        }
        val scroll = ScrollView(requireContext()).apply {
            isFillViewport = true
            setBackgroundColor(Color.parseColor("#F5F6FA"))
            // 2026-10-25：上下滚动条常显（原来淡出后看不到，误以为内容被截断）
            isVerticalScrollBarEnabled = true
            isScrollbarFadingEnabled = false
        }
        scroll.addView(layout, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        outer.addView(scroll, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f))
        buildUI(); return outer
    }

    override fun onResume() {
        super.onResume()
        if (arguments?.getBoolean("backtestOnly", false) == true) refreshResults()
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun buildUI() {
        // 3 个 tab 页面容器：数据 / PC参数(含拟合) / 回溯
        pageData = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        pageParams = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        pageBacktest = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        pageStats = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        val backtestOnly = arguments?.getBoolean("backtestOnly", false) == true
        val statsOnly = arguments?.getBoolean("statsOnly", false) == true
        if (backtestOnly) {
            // 仅回溯模式（自工作台内联）：隐藏 tab 栏，只挂回溯页
            tabBar.visibility = View.GONE
            layout.addView(pageBacktest, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        } else if (statsOnly) {
            // 仅统计模式（自工作台内联，2026-10-11）：隐藏 tab 栏，只挂「工作台统计」页
            tabBar.visibility = View.GONE
            layout.addView(pageStats, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
            // 2026-10-24：刷新 / 经验笔记 左右切换
            buildSwipeableStatsNotes()
        } else {
            listOf(pageStats).forEach { p ->
                layout.addView(p, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
            }
            buildTabBar()
            // 2026-10-24：刷新 / 经验笔记 左右切换
            buildSwipeableStatsNotes()
        }

        // ── 标题 ──
        pageData.addView(TextView(requireContext()).apply {
            text = "📥 数据管理 & 导入"
            textSize = 16f; setTextColor(Color.parseColor("#1A1A2E")); setTypeface(null, Typeface.BOLD)
            setPadding(dp(16), dp(16), dp(16), dp(4)); setBackgroundColor(Color.WHITE)
        })

        // ── 数据管理按钮区（2 行 × 2 列） ──
        val card = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(8), dp(8), dp(8), dp(8)); setBackgroundColor(Color.WHITE)
        }
        fun buildActionRow(btn: Button): LinearLayout {
            val row = LinearLayout(requireContext()).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            row.addView(btn, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = dp(6) })
            return row
        }
        fun actionButton(text: String, color: String, onClick: () -> Unit): Button =
            Button(requireContext()).apply {
                this.text = text; textSize = 12f; setTextColor(Color.WHITE)
                // 2026-10-28 用户口径：按钮高度/宽度刚好覆盖文字（原纵向 padding 10dp + Button
                // 默认 minHeight 48dp，在统计/导入页显得又高又宽）
                setPadding(dp(8), dp(3), dp(8), dp(3))
                setMinWidth(0); setMinimumWidth(0)
                minHeight = 0; minimumHeight = 0
                setBackgroundColor(Color.parseColor(color))
                setOnClickListener {
                    android.widget.Toast.makeText(requireContext(), "▶ $text", android.widget.Toast.LENGTH_SHORT).show()
                    onClick()
                }
            }

        // 行1：刷新市场上下文 | 数据库统计信息
        card.addView(buildActionRow(actionButton("🔄 刷新市场上下文", "#455A64") { refreshMarketContext() }))
        val statsBtn = actionButton("📊 数据库统计信息", "#00897B") { showDbStats() }
        card.addView(buildActionRow(statsBtn))

        // 行2：市场记忆设置 | 拉取股票报告
        val memoryBtn = actionButton("🧠 市场记忆设置", "#6A1B9A") { showMarketMemoryDialog() }
        card.addView(buildActionRow(memoryBtn))
        val fetchBtn = actionButton("📥 拉取股票报告", "#1565C0") { showFetchReport() }
        card.addView(buildActionRow(fetchBtn))

        // 行3：导出热门板块 | 导出K线快照
        val hotBtn = actionButton("📤 导出热门板块", "#E65100") { showHotSectorsReport() }
        card.addView(buildActionRow(hotBtn))
        val snapBtn = actionButton("📤 导出K线快照", "#BF360C") { exportSnapshotData() }
        card.addView(buildActionRow(snapBtn))
        pageData.addView(card)

        // ── 🎯 拟合调优 & 批量数据（自工作台迁移） ──
        val fitCard = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(8), dp(12), dp(12)); setBackgroundColor(Color.WHITE)
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8) }
        }
        fitCard.addView(TextView(requireContext()).apply {
            text = "🎯 拟合调优 & 批量数据"
            textSize = 13f; setTextColor(Color.parseColor("#1A1A2E")); setTypeface(null, Typeface.BOLD)
            setPadding(0, dp(4), 0, dp(6))
        })
        // 行1：自测拟合 | 状态矩阵拟合
        fitCard.addView(buildActionRow(actionButton("🎯 自测拟合(目标90%)", "#6A1B9A") { runFitting() }))
        fitCard.addView(buildActionRow(actionButton("📐 状态矩阵拟合", "#00838F") { runStateFit() }))
        // 行2：导出拟合矩阵 | 增量拉取历史
        fitCard.addView(buildActionRow(actionButton("📤 导出拟合矩阵", "#E65100") { exportFitMatrix() }))
        fitCard.addView(buildActionRow(actionButton("📥 增量拉取历史", "#1565C0") { fetchBacktestHistory() }))
        // 行3：JSON 数据导入（全量）
        fitCard.addView(buildActionRow(actionButton("📦 JSON 数据导入", "#2E7D32") { importPicker.launch("application/json") }))
        pageParams.addView(fitCard)

        // ── 📌 PC 拟合参数（选股/排序/卖出联动，自工作台迁移） ──
        val paramsCard = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(8), dp(12), dp(12)); setBackgroundColor(Color.WHITE)
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8) }
        }
        paramsCard.addView(TextView(requireContext()).apply {
            text = "📌 PC 拟合参数（选股/排序/卖出联动）"
            textSize = 13f; setTextColor(Color.parseColor("#1A1A2E")); setTypeface(null, Typeface.BOLD)
            setPadding(0, dp(4), 0, dp(6))
        })
        paramsCard.addView(buildActionRow(actionButton("📤 导出参数", "#E65100") { exportParamsFile() }))
        paramsCard.addView(buildActionRow(actionButton("🔄 重置内置", "#546E7A") { resetParamsFile() }))
        paramsCard.addView(buildActionRow(actionButton("🔍 参数详情", "#1565C0") { showParamsDetail() }))
        paramsCard.addView(buildActionRow(actionButton("📋 PC 候选", "#00838F") {
            com.chin.stockanalysis.strategy.trade.PcCandidatesDialog(requireContext()).show()
        }))
        paramsStatusTv = TextView(requireContext()).apply {
            text = "当前参数: ${com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.paramName(requireContext())}（${com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.sourceLabel(requireContext())} v${com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.version(requireContext())}）"
            textSize = 10f
            setTextColor(Color.parseColor("#1976D2"))
            setPadding(dp(4), 0, dp(4), dp(4))
            setOnClickListener { showParamsDetail() }
        }
        paramsCard.addView(paramsStatusTv)
        pageParams.addView(paramsCard)

        // ── 📌 回溯 & 分析（backtestOnly 模式专属；周期窗口选择器 + 区间，自周期页迁移） ──
        if (backtestOnly) {
            val backCard = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(8), dp(12), dp(12)); setBackgroundColor(Color.WHITE)
                layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8) }
            }
            backCard.addView(TextView(requireContext()).apply {
                text = "📌 回溯 & 分析"
                textSize = 13f; setTextColor(Color.parseColor("#1A1A2E")); setTypeface(null, Typeface.BOLD)
                setPadding(0, dp(4), 0, dp(6))
            })
            // 2026-10-10 周期窗口选择器（自周期页「周期 当日/3日...」行迁移到回溯）
            val winRow = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                setPadding(0, dp(4), 0, dp(4))
            }
            winRow.addView(TextView(requireContext()).apply {
                text = "周期窗口:"; textSize = 11f; setTextColor(Color.parseColor("#333333")); setPadding(0, 0, dp(4), 0)
            })
            val winGroup = RadioGroup(requireContext()).apply { orientation = RadioGroup.HORIZONTAL }
            for ((days, label) in WINDOW_OPTIONS) {
                winGroup.addView(RadioButton(requireContext()).apply {
                    text = label; textSize = 11f; id = days
                    isChecked = days == selectedWindow
                    setOnCheckedChangeListener { _, c -> if (c) selectedWindow = days }
                })
            }
            winRow.addView(winGroup)
            backCard.addView(winRow)
            // 2026-10-10 区间选择器（回溯起点）
            val rangeRow = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                setPadding(0, dp(4), 0, dp(4))
            }
            rangeRow.addView(TextView(requireContext()).apply {
                text = "回溯起点:"; textSize = 11f; setTextColor(Color.parseColor("#333333")); setPadding(0, 0, dp(4), 0)
            })
            rangeRow.addView(TradingDayPickerView(requireContext()).apply {
                selectedDate = backtestStart
                onDateChanged = { d -> backtestStart = d }
            })
            backCard.addView(rangeRow)
            // 2026-10-12：紧凑两行四列（回溯/选中记录/数据统计/矩阵拟合 | 导入/增量拉取/重置参数/参数详情）
            fun addTradeBtn(row: LinearLayout, label: String, color: String, onClick: () -> Unit) {
                row.addView(actionButton(label, color) { onClick() },
                    LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = dp(4) })
            }
            val tradeRow1 = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                setPadding(0, dp(4), 0, dp(3))
            }
            val tradeRow2 = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(3), 0, dp(3))
            }
            addTradeBtn(tradeRow1, "📈 回溯", "#E65100") { runBacktest() }
            addTradeBtn(tradeRow1, "📋 选中记录", "#1565C0") { showSelectedRecordsTabbed() }
            addTradeBtn(tradeRow1, "📊 数据统计", "#00897B") { showDbStats() }
            addTradeBtn(tradeRow1, "📐 矩阵拟合", "#00838F") { runStateFit() }
            addTradeBtn(tradeRow2, "⬇️ 导入", "#2E7D32") { importHistoricalData() }
            addTradeBtn(tradeRow2, "📥 增量拉取", "#1565C0") { fetchBacktestHistory() }
            addTradeBtn(tradeRow2, "🔄 重置参数", "#546E7A") { resetParamsFile() }
            addTradeBtn(tradeRow2, "🔍 参数详情", "#1565C0") { showParamsDetail() }
            backCard.addView(tradeRow1)
            backCard.addView(tradeRow2)
            backCard.addView(TextView(requireContext()).apply {
                text = "── 最近回溯结果对比 ──"
                textSize = 12f
                setTextColor(Color.parseColor("#E65100"))
                setPadding(0, dp(8), 0, dp(4))
            })
            resultTv = TextView(requireContext()).apply {
                text = "暂无回溯数据\n\n点击「📈 回溯」按短/中/长三周期执行历史回溯测试，结果将自动落库。"
                textSize = 12f
                setTextColor(Color.parseColor("#444444"))
                setPadding(dp(10), dp(10), dp(10), dp(10))
                setLineSpacing(3f, 1.15f)
                setTypeface(Typeface.MONOSPACE)
                setBackgroundColor(Color.WHITE)
            }
            backCard.addView(resultTv)
            pageBacktest.addView(backCard)
            // 2026-10-11：选中记录左右切换 tab 的宿主容器（点「选中记录」后填充）
            recordsHost = FrameLayout(requireContext()).apply { id = View.generateViewId() }
            pageBacktest.addView(recordsHost, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8) })
        }

        // ── 导入区域 ──
        val importCard = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(8), dp(12), dp(12)); setBackgroundColor(Color.WHITE)
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8) }
        }
        importCard.addView(TextView(requireContext()).apply {
            text = "⬇️ 导入历史行情（东方财富）"
            textSize = 13f; setTextColor(Color.parseColor("#1A1A2E")); setTypeface(null, Typeface.BOLD)
            setPadding(0, dp(4), 0, dp(6))
        })
        // 周期选择
        val periodRow = LinearLayout(requireContext()).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val periodSpinner = Spinner(requireContext()).apply {
            val presets = listOf("当日", "近3日", "近10日", "近30日", "近50日", "近100日")
            adapter = object : ArrayAdapter<String>(requireContext(), android.R.layout.simple_spinner_item, presets) {
                init { setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item) }
                override fun getView(pos: Int, cv: View?, parent: ViewGroup): View {
                    val tv = super.getView(pos, cv, parent) as TextView
                    tv.textSize = 12f; tv.setTextColor(Color.parseColor("#2E7D32")); tv.typeface = Typeface.DEFAULT_BOLD
                    return tv
                }
            }
            setSelection(0); setBackgroundColor(Color.parseColor("#E8F5E9")); setPadding(dp(6), dp(4), dp(6), dp(4))
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
            onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) { selectedHotPeriod = pos }
                override fun onNothingSelected(p: AdapterView<*>?) {}
            }
        }
        periodRow.addView(periodSpinner)
        dateLabelTv = TextView(requireContext()).apply {
            text = "  交易日:"; textSize = 12f; setTextColor(Color.parseColor("#999999")); setPadding(dp(8), 0, dp(2), 0)
        }; periodRow.addView(dateLabelTv)
        datePicker = TradingDayPickerView(requireContext()).apply {
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
            onDateChanged = { d ->
                browsingDate = d
                val isNonTrading = d.dayOfWeek == java.time.DayOfWeek.SATURDAY ||
                        d.dayOfWeek == java.time.DayOfWeek.SUNDAY ||
                        d in TradingDayPickerView.CHINESE_HOLIDAYS
                dateLabelTv.text = if (isNonTrading) "  非交易日:" else "  交易日:"
            }
        }; periodRow.addView(datePicker)
        importCard.addView(periodRow)

        // 进度行
        val statusRow = LinearLayout(requireContext()).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(0, dp(6), 0, 0) }
        progressBar = ProgressBar(requireContext()).apply { visibility = View.GONE; layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginEnd = dp(8) } }
        statusRow.addView(progressBar)
        statusTv = TextView(requireContext()).apply { text = "  选择周期与起始交易日，点击开始导入"; textSize = 11f; setTextColor(Color.parseColor("#888888")) }
        statusRow.addView(statusTv)
        importCard.addView(statusRow)

        // 导入按钮
        importBtn = Button(requireContext()).apply {
            text = "⬇️ 开始导入"; textSize = 13f; setTextColor(Color.WHITE); setBackgroundColor(Color.parseColor("#2E7D32"))
            setPadding(dp(8), dp(12), dp(8), dp(12)); layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dp(48)).apply { topMargin = dp(8) }
            setOnClickListener { importHistoricalData() }
        }
        importCard.addView(importBtn)
        pageData.addView(importCard)

        // 说明
        pageData.addView(TextView(requireContext()).apply {
            text = "💡 导入完成后自动展示当前热门板块；市场上下文缓存用于策略执行时聚合最新板块/指数数据，刷新后下次执行策略强制重新拉取。"
            textSize = 10f; setTextColor(Color.parseColor("#AAAAAA")); setPadding(dp(16), dp(8), dp(16), dp(4))
        })
    }

    /** 构建顶部 tab 栏并默认选中第一个页面 */
    private fun buildTabBar() {
        val tabs = listOf(
            "📊 统计" to 2
        )
        tabs.forEach { (title, idx) ->
            val tab = TextView(requireContext()).apply {
                text = title
                gravity = Gravity.CENTER
                textSize = 12f
                setTypeface(null, Typeface.BOLD)
                setPadding(0, dp(12), 0, dp(12))
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
                setOnClickListener { switchTab(idx) }
            }
            tabBar.addView(tab)
        }
        switchTab(0)
    }

    /** 切换 tab：显示对应页面，高亮选中项 */
    private fun switchTab(idx: Int) {
        pages.forEachIndexed { i, page ->
            page.visibility = if (i == idx) View.VISIBLE else View.GONE
        }
        for (i in 0 until tabBar.childCount) {
            val tab = tabBar.getChildAt(i) as TextView
            val selected = i == idx
            tab.setBackgroundColor(if (selected) Color.parseColor("#1E88E5") else Color.WHITE)
            tab.setTextColor(if (selected) Color.WHITE else Color.parseColor("#444444"))
        }
    }

    // ═══════════════ ① 🔄 刷新市场上下文 ═══════════════
    private fun refreshMarketContext() {
        StrategyMarketContext.invalidateCache()
        Toast.makeText(requireContext(), "市场上下文缓存已清空，下次执行策略将重新拉取最新数据", Toast.LENGTH_SHORT).show()
    }

    // ═══════════════ ② 📊 数据库统计信息 ═══════════════
    private fun showDbStats() {
        val exporter = DataExportImport(requireContext())
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val stats = exporter.getDatabaseStats()
                withContext(Dispatchers.Main) {
                    AlertDialog.Builder(requireContext())
                        .setTitle("📊 数据库统计")
                        .setMessage(stats as CharSequence)
                        .setPositiveButton("关闭", null)
                        .show()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "获取统计失败: ${e.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    // ═══════════════ ③ 🧠 市场记忆设置 ═══════════════
    private fun showMarketMemoryDialog() {
        val memory = UserMarketMemory(requireContext())
        val ctx = requireContext()

        val loadingTv = TextView(ctx).apply {
            text = "⏳ 正在载入..."
            textSize = 13f
            setPadding(dp(32), dp(48), dp(32), dp(48))
            gravity = Gravity.CENTER
        }
        val dialog = AlertDialog.Builder(ctx)
            .setTitle("🧠 市场记忆设置")
            .setView(loadingTv)
            .setNegativeButton("关闭", null)
            .show()

        lifecycleScope.launch(Dispatchers.IO) {
            val allSectors = memory.getAllFocusSectors()
            val aiDetection = memory.aiYearDetection
            val hotNames = memory.getRecentHotSectors().map { it.sectorName }
            val newsNames = memory.getRecentNewsSectors()
            val suggestedNames = (hotNames + newsNames).distinct()
                .filter { name -> allSectors.none { it.sectorName == name } }
                .take(8)

            withContext(Dispatchers.Main) {
                if (!isAdded) { dialog.dismiss(); return@withContext }
                dialog.dismiss()
                buildMemoryDialogContent(ctx, memory, allSectors, suggestedNames, aiDetection)
            }
        }
    }

    private fun buildMemoryDialogContent(
        ctx: android.content.Context,
        memory: UserMarketMemory,
        allSectors: List<com.chin.stockanalysis.strategy.sector.UserFocusSectorEntity>,
        suggestedNames: List<String>,
        aiDetection: String
    ) {
        val scrollView = ScrollView(ctx).apply { setPadding(dp(24), dp(16), dp(24), dp(16)) }
        val container = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        scrollView.addView(container)

        // AI 检测区
        container.addView(TextView(ctx).apply {
            text = "🤖 AI 市场判断：$aiDetection"
            textSize = 12f
            setTextColor(Color.parseColor("#1565C0"))
            setPadding(0, 0, 0, dp(12))
        })
        container.addView(Button(ctx).apply {
            text = "🔄 重新检测市场风格"
            textSize = 11f
            setOnClickListener {
                text = "⏳ 检测中..."
                isEnabled = false
                lifecycleScope.launch {
                    val result = memory.detectSectorYearByIndex()
                    memory.aiYearDetection = result
                    StrategyMarketContext.invalidateCache()
                    Toast.makeText(ctx, "AI 检测：$result", Toast.LENGTH_LONG).show()
                }
            }
        })

        // 分隔线
        container.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 2).apply { topMargin = dp(16); bottomMargin = dp(16) }
            setBackgroundColor(Color.parseColor("#E0E0E0"))
        })

        // 已记录板块区
        container.addView(TextView(ctx).apply {
            text = "📋 已记录的主力板块（点击切换启用/停用）"
            textSize = 12f
            setTextColor(Color.parseColor("#333333"))
            setTypeface(null, Typeface.BOLD)
            setPadding(0, 0, 0, dp(8))
        })
        if (allSectors.isEmpty()) {
            container.addView(TextView(ctx).apply {
                text = "（尚无记录，请在下方新增）"
                textSize = 11f
                setTextColor(Color.parseColor("#999999"))
                setPadding(0, dp(4), 0, dp(12))
            })
        } else {
            val chipsFlow = FlowLayout(ctx).apply { setPadding(0, 0, 0, dp(8)) }
            for (sector in allSectors) {
                chipsFlow.addView(buildSectorChip(ctx, memory, sector.sectorName, sector.isActive))
            }
            container.addView(chipsFlow)
        }

        // 分隔线
        container.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 2).apply { topMargin = dp(8); bottomMargin = dp(16) }
            setBackgroundColor(Color.parseColor("#E0E0E0"))
        })

        // 新增关注板块
        container.addView(TextView(ctx).apply {
            text = "➕ 新增关注板块"
            textSize = 12f
            setTextColor(Color.parseColor("#E65100"))
            setTypeface(null, Typeface.BOLD)
            setPadding(0, 0, 0, dp(8))
        })
        val input = EditText(ctx).apply { hint = "输入板块名称（如：新能源）"; textSize = 12f }
        container.addView(input)
        container.addView(Button(ctx).apply {
            text = "✅ 新增"
            textSize = 11f
            setOnClickListener {
                val name = input.text.toString().trim()
                if (name.isEmpty()) { Toast.makeText(ctx, "请输入板块名称", Toast.LENGTH_SHORT).show(); return@setOnClickListener }
                lifecycleScope.launch(Dispatchers.IO) {
                    memory.addOrActivateSector(name)
                    StrategyMarketContext.invalidateCache()
                    val updated = memory.getAllFocusSectors()
                    val ai = memory.aiYearDetection
                    val hot = memory.getRecentHotSectors().map { it.sectorName }
                    val news = memory.getRecentNewsSectors()
                    val suggested = (hot + news).distinct().filter { n -> updated.none { it.sectorName == n } }.take(8)
                    withContext(Dispatchers.Main) {
                        if (isAdded) buildMemoryDialogContent(ctx, memory, updated, suggested, ai)
                        Toast.makeText(ctx, "已新增「$name」", Toast.LENGTH_SHORT).show()
                    }
                }
            }
        })

        // 建议板块
        if (suggestedNames.isNotEmpty()) {
            container.addView(TextView(ctx).apply {
                text = "💡 近期热门但未记录的板块（点击新增）："
                textSize = 11f
                setTextColor(Color.parseColor("#888888"))
                setPadding(0, dp(12), 0, dp(4))
            })
            val suggestFlow = FlowLayout(ctx)
            for (name in suggestedNames) {
                val chip = TextView(ctx).apply {
                    text = "+ $name"
                    textSize = 11f
                    setPadding(dp(20), dp(8), dp(20), dp(8))
                    setTextColor(Color.parseColor("#555555"))
                    background = android.graphics.drawable.GradientDrawable().apply {
                        shape = android.graphics.drawable.GradientDrawable.RECTANGLE
                        cornerRadius = 16f
                        setColor(Color.parseColor("#FFF3E0"))
                    }
                    setOnClickListener {
                        lifecycleScope.launch(Dispatchers.IO) {
                            memory.addOrActivateSector(name)
                            StrategyMarketContext.invalidateCache()
                            val updated = memory.getAllFocusSectors()
                            val ai = memory.aiYearDetection
                            val hot = memory.getRecentHotSectors().map { it.sectorName }
                            val news = memory.getRecentNewsSectors()
                            val suggested = (hot + news).distinct().filter { n -> updated.none { it.sectorName == n } }.take(8)
                            withContext(Dispatchers.Main) {
                                if (isAdded) buildMemoryDialogContent(ctx, memory, updated, suggested, ai)
                                Toast.makeText(ctx, "已新增「$name」", Toast.LENGTH_SHORT).show()
                            }
                        }
                    }
                }
                val lp = FlowLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                lp.setMargins(0, 0, dp(8), dp(8))
                chip.layoutParams = lp
                suggestFlow.addView(chip)
            }
            container.addView(suggestFlow)
        }

        AlertDialog.Builder(ctx)
            .setTitle("🧠 市场记忆设置")
            .setView(scrollView)
            .setNegativeButton("关闭", null)
            .show()
    }

    private fun buildSectorChip(
        ctx: android.content.Context,
        memory: UserMarketMemory,
        name: String,
        isActive: Boolean
    ): TextView {
        return TextView(ctx).apply {
            text = if (isActive) "✓ $name" else "☐ $name"
            textSize = 11f
            setPadding(dp(20), dp(8), dp(20), dp(8))
            setTextColor(if (isActive) Color.WHITE else Color.parseColor("#999999"))
            background = android.graphics.drawable.GradientDrawable().apply {
                shape = android.graphics.drawable.GradientDrawable.RECTANGLE
                cornerRadius = 16f
                setColor(if (isActive) Color.parseColor("#4CAF50") else Color.parseColor("#EEEEEE"))
            }
            setOnClickListener {
                val newActive = !isActive
                lifecycleScope.launch(Dispatchers.IO) {
                    memory.toggleSector(name, newActive)
                    StrategyMarketContext.invalidateCache()
                    val updated = memory.getAllFocusSectors()
                    val ai = memory.aiYearDetection
                    val hot = memory.getRecentHotSectors().map { it.sectorName }
                    val news = memory.getRecentNewsSectors()
                    val suggested = (hot + news).distinct().filter { n -> updated.none { it.sectorName == n } }.take(8)
                    withContext(Dispatchers.Main) {
                        if (isAdded) buildMemoryDialogContent(ctx, memory, updated, suggested, ai)
                    }
                }
            }
        }
    }

    // ═══════════════ ④ 📥 拉取股票报告 ═══════════════
    private fun showFetchReport() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val latestDates = db.dailySnapshotDao().getAvailableDates(20).sorted()
                if (latestDates.size < 2) { withContext(Dispatchers.Main) { Toast.makeText(requireContext(), "需先导入数据", Toast.LENGTH_SHORT).show() }; return@launch }
                val sb = StringBuilder()
                sb.appendLine("📥 拉取股票报告 (最近 ${latestDates.size} 天)")
                sb.appendLine()
                for (date in latestDates.takeLast(5)) {
                    val snaps = db.dailySnapshotDao().getByDate(date)
                    sb.appendLine("━━━ $date ━━━")
                    sb.appendLine("  总股票数: ${snaps.size}")
                    val avgPct = snaps.map { it.changePct }.average().let { String.format("%.2f", it) }
                    val posCount = snaps.count { it.changePct > 0 }
                    sb.appendLine("  上涨数: $posCount / ${snaps.size} (${(posCount * 100.0 / snaps.size).let { "%.1f".format(it) }}%)")
                    sb.appendLine("  平均涨幅: ${avgPct}%")
                    val topGainers = snaps.sortedByDescending { it.changePct }.take(5)
                    sb.appendLine("  Top5涨幅: ${topGainers.joinToString { "${it.name}(${String.format("%.2f", it.changePct)}%)" }}")
                    sb.appendLine()
                }
                val prefs = requireContext().getSharedPreferences("data_import", android.content.Context.MODE_PRIVATE)
                val lastImport = prefs.getString("last_import_date", "从未")
                sb.appendLine("📅 上次导入: $lastImport")
                withContext(Dispatchers.Main) { AlertDialog.Builder(requireContext()).setTitle("拉取股票报告").setMessage(sb.toString()).setPositiveButton("关闭", null).show() }
            } catch (e: Exception) { withContext(Dispatchers.Main) { Toast.makeText(requireContext(), "加载失败: ${e.message}", Toast.LENGTH_SHORT).show() } }
        }
    }

    // ═══════════════ ⑤ ⬇️ 导入历史行情 ═══════════════
    private fun importHistoricalData() {
        importBtn.isEnabled = false; importBtn.text = "⏳"
        progressBar.visibility = View.VISIBLE
        val days = when (selectedHotPeriod) { 0->1; 1->3; 2->10; 3->30; 4->50; 5->100; else->60 }
        val label = when (selectedHotPeriod) { 0->"当日"; 1->"近3日"; 2->"近10日"; 3->"近30日"; 4->"近50日"; 5->"近100日"; else->"历史" }
        val useStartDate = browsingDate
        statusTv.text = "  正在从东方财富拉取 $browsingDate ~ 至今 的${label}K线..."
        lifecycleScope.launch {
            try {
                val f = HistoricalDataFetcher(requireContext())
                val t = f.fetchAllHistoricalData(days, force = true, startDateOverride = useStartDate) { p ->
                    lifecycleScope.launch(Dispatchers.Main) { statusTv.text = "  进度: ${p.completedStocks}/${p.totalStocks} 只 · ${p.totalRecords} 条" }
                }
                withContext(Dispatchers.Main) {
                    importBtn.isEnabled = true; importBtn.text = "⬇️ 开始导入"; progressBar.visibility = View.GONE
                    statusTv.text = "  ✅ 导入完成 · $t 条历史记录"
                    // 导入完成后展示当前热门板块
                    showHotSectorsReport()
                    val recent = TradingDayPickerView.recentTradingDay()
                    if (browsingDate != recent) { browsingDate = recent; datePicker.selectedDate = recent }
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { importBtn.isEnabled = true; importBtn.text = "⬇️ 开始导入"; progressBar.visibility = View.GONE; statusTv.text = "  导入失败: ${e.message}" }
            }
        }
    }

    /** 导入完成后展示热门板块（最近 30 个交易日报告） */
    private fun showHotSectorsReport() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val recentDays = db.sectorDailyRecordDao().getRecentDays(30)
                if (recentDays.isEmpty()) {
                    withContext(Dispatchers.Main) {
                        Toast.makeText(requireContext(), "无热门板块数据（可先运行策略扫描）", Toast.LENGTH_SHORT).show()
                    }
                    return@launch
                }
                val sb = StringBuilder()
                sb.appendLine("🔥 当前热门板块（最近 30 个交易日）")
                sb.appendLine("导出时间: ${LocalDate.now()}"); sb.appendLine()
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
                    AlertDialog.Builder(requireContext())
                        .setTitle("🔥 热门板块报告")
                        .setMessage(sb.toString() as CharSequence)
                        .setPositiveButton("关闭", null)
                        .show()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "热门板块加载失败: ${e.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    // ═══════════════ ⑦ 📤 导出K线快照 ═══════════════
    /** 按所选周期导出 N 日 K 线快照到 Downloads（CSV），移植自旧版策略 Tab */
    private fun exportSnapshotData() {
        val days = when (selectedHotPeriod) { 0->1; 1->3; 2->10; 3->30; 4->50; 5->100; else->1 }
        val label = when (selectedHotPeriod) { 0->"1日"; 1->"3日"; 2->"10日"; 3->"30日"; 4->"50日"; 5->"100日"; else->"当日" }
        statusTv.text = "  正在导出${label}K线数据..."
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val allDates = db.dailySnapshotDao().getAvailableDates(days + 5).sorted().takeLast(days)
                if (allDates.isEmpty()) {
                    withContext(Dispatchers.Main) { statusTv.text = "  ⚠️ 无可用日期数据"; Toast.makeText(requireContext(), "数据库中没有K线数据，请先导入", Toast.LENGTH_SHORT).show() }
                    return@launch
                }
                val sb = StringBuilder()
                sb.appendLine("stockCode,stockName,date,open,high,low,close,volume,amount,changePct,turnoverRate")
                var totalRows = 0
                for (date in allDates) {
                    try {
                        val snaps = db.dailySnapshotDao().getByDate(date)
                        for (snap in snaps) {
                            sb.appendLine("${snap.code},${snap.name},${snap.date},${snap.open},${snap.high},${snap.low},${snap.close},${snap.volume},${snap.amount},${snap.changePct},${snap.turnoverRate}")
                            totalRows++
                        }
                    } catch (_: Exception) {}
                }
                if (totalRows == 0) {
                    withContext(Dispatchers.Main) { statusTv.text = "  ⚠️ 无快照数据可导出"; Toast.makeText(requireContext(), "无数据可导出", Toast.LENGTH_SHORT).show() }
                    return@launch
                }
                val dir = android.os.Environment.getExternalStoragePublicDirectory(android.os.Environment.DIRECTORY_DOWNLOADS)
                val fileName = "StockAnalysis_snapshot_${label}_${LocalDate.now()}.csv"
                val file = java.io.File(dir, fileName)
                file.writeText(sb.toString())
                val sizeKb = file.length() / 1024
                withContext(Dispatchers.Main) {
                    statusTv.text = "  ✅ 已导出 ${allDates.size}天K线数据 (${totalRows}行, ${sizeKb}KB)"
                    Toast.makeText(requireContext(), "已保存到 Downloads/$fileName（$totalRows 行）", Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    statusTv.text = "  导出失败: ${e.message?.take(30)}"
                    Toast.makeText(requireContext(), "导出失败: ${e.message}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    // ═══════════════ ⑧ 🎯 自测拟合（自工作台迁移） ═══════════════
    /** 按四周期逐周期自测拟合调优（StrategySelfTuner 增量梯度优化，目标准确率 90%） */
    private fun runFitting() {
        val eng = getEngine()
        setBusy(true, "🎯 自测拟合(目标90%)中...")
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val tuner = StrategySelfTuner(requireContext())
                val sb = StringBuilder()
                var totalTuned = 0
                for (p in FIT_PERIODS) {
                    val strategies = strategiesFor(p, eng)
                    if (strategies.isEmpty()) {
                        sb.appendLine("${p.label}: ⚠️ 无启用策略")
                        continue
                    }
                    try {
                        val report = tuner.selfTune(strategies, backtestDays = 30, targetAccuracy = 0.90f)
                        totalTuned += report.strategyTuneDetails.size
                        sb.appendLine("${p.label}: ${strategies.size} 个策略自测调优完成（回测区间 ${report.dateRange}）")
                    } catch (e: Exception) {
                        Log.w(TAG, "${p.label}自测拟合失败: ${e.message}")
                        sb.appendLine("${p.label}: ⚠️ 自测拟合失败: ${e.message?.take(30)}")
                    }
                }
                sb.appendLine()
                sb.appendLine("✅ 共调优 $totalTuned 个策略（权重已落库 strategy_weight_snapshot，下次执行策略自动加载）")
                withContext(Dispatchers.Main) {
                    setBusy(false, "✅ 自测拟合完成")
                    showDialog("🎯 自测拟合报告(目标90%)", sb.toString())
                }
            } catch (e: Exception) {
                Log.e(TAG, "自测拟合失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    setBusy(false, "❌ 自测拟合失败: ${e.message?.take(40)}")
                    Toast.makeText(requireContext(), "自测拟合失败: ${e.message?.take(40)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    // ═══════════════ ⑨ 📐 状态矩阵拟合（自工作台迁移） ═══════════════
    /** 按大盘状态对四周期网格拟合卖出参数（=隔日/短线=连跌破线/中线长线=持有止盈止损），产出状态参数矩阵并落库（HoldingGuardNode 自动应用） */
    private fun runStateFit() {
        setBusy(true, "📐 状态矩阵拟合中...")
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val ctx = requireContext()
                val sb = StringBuilder()
                for (period in listOf("短线", "中线", "长线")) {
                    try {
                        val res = FullCycleBacktestEngine.fitByState(ctx, period) { msg ->
                            withContext(Dispatchers.Main) { statusTv.text = msg.take(60) }
                        }
                        sb.appendLine(res.report)
                    } catch (e: Exception) {
                        sb.appendLine("[$period] 拟合异常: ${e.message?.take(50)}")
                    }
                }
                sb.appendLine()
                sb.appendLine("✅ 参数矩阵已落库 backtest_meta；HoldingGuardNode 按当前大盘状态自动应用")
                sb.appendLine("暴跌期(CRASH)强制 1 天迅速离场，不依赖矩阵参数")
                withContext(Dispatchers.Main) {
                    setBusy(false, "✅ 状态矩阵拟合完成")
                    showDialog("状态参数矩阵", sb.toString())
                }
            } catch (e: Exception) {
                Log.e(TAG, "状态矩阵拟合失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    setBusy(false, "❌ 拟合失败: ${e.message?.take(40)}")
                    Toast.makeText(requireContext(), "拟合失败: ${e.message?.take(40)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    // ═══════════════ ⑩ 📤 导出拟合矩阵（自工作台迁移） ═══════════════
    /**
     * 📤 导出本机拟合矩阵（backtest_meta → sell_rules 结构 JSON），
     * 供 PC 端 smalltools 纳入下次 walk-forward 拟合（边买卖边完善 PC 拟合）。
     * 文件写到 app 外部私有目录 pc_fit_export/，Toast 显示完整路径。
     */
    private fun exportFitMatrix() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val ctx = requireContext()
                val db = StockDatabase.getInstance(ctx)
                val root = JSONObject()
                root.put("exported_at", LocalDate.now().toString())
                root.put("source", "StockAnalysis APK 本机拟合导出 → PC walk-forward 素材")
                val sellRules = JSONObject()
                for (period in listOf("短线", "中线", "长线")) {
                    val json = db.backtestMetaDao().get("fit_matrix_$period") ?: continue
                    val matrix = JSONObject(json)
                    val periodObj = JSONObject()
                    val byState = JSONObject()
                    var defaultRule: JSONObject? = null
                    val keys = matrix.keys()
                    while (keys.hasNext()) {
                        val k = keys.next()
                        val item = matrix.optJSONObject(k) ?: continue
                        val rule = JSONObject()
                        rule.put("style", when (period) {
                            "短线" -> "streak"
                            else -> "hold"
                        })
                        rule.put("maxHold", item.optInt("hold", 15))
                        rule.put("tp", item.optDouble("tp", 20.0))
                        rule.put("sl", item.optDouble("sl", -10.0))
                        if (item.has("avg")) rule.put("avg", item.optDouble("avg"))
                        if (item.has("wr")) rule.put("wr", item.optDouble("wr"))
                        if (item.has("n")) rule.put("n", item.optInt("n"))
                        byState.put(k, rule)
                        if (k == "OSCILLATION") defaultRule = rule
                    }
                    if (defaultRule != null) periodObj.put("default", defaultRule)
                    periodObj.put("by_state", byState)
                    sellRules.put(period, periodObj)
                }
                root.put("sell_rules", sellRules)
                val dir = File(ctx.getExternalFilesDir(null) ?: ctx.filesDir, "pc_fit_export").apply { mkdirs() }
                val file = File(dir, "fit_matrix_${LocalDate.now()}.json")
                file.writeText(root.toString(2))
                withContext(Dispatchers.Main) {
                    Toast.makeText(ctx, "已导出拟合矩阵: ${file.absolutePath}", Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                Log.e(TAG, "导出拟合矩阵失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "导出失败: ${e.message?.take(50)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    // ═══════════════ ⑪ 📥 增量拉取历史（自工作台迁移） ═══════════════
    /** 增量拉取 2024 年至今的历史K线：只补每只股票缺失区间，已同步到最新交易日的不重复拉取 */
    private fun fetchBacktestHistory() {
        setBusy(true, "📥 增量拉取（只补缺失区间）...")
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val fetcher = HistoricalDataFetcher(requireContext())
                val count = fetcher.fetchAllHistoricalData(days = 550, force = true, incremental = true) { p ->
                    requireActivity().runOnUiThread {
                        statusTv.text = "📥 增量拉取中 ${p.completedStocks}/${p.totalStocks} 只 · ${p.totalRecords} 条 · ${p.currentStock}"
                    }
                }
                withContext(Dispatchers.Main) {
                    setBusy(false, "✅ 增量拉取完成：新增 $count 条")
                    Toast.makeText(requireContext(), "增量拉取完成：新增 $count 条，可执行回溯", Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                Log.e(TAG, "拉取历史失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    setBusy(false, "❌ 拉取失败: ${e.message?.take(40)}")
                    Toast.makeText(requireContext(), "拉取失败: ${e.message?.take(40)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    // ═══════════════ ⑫ 📊 工作台统计（点4 2026-10-08） ═══════════════
    private lateinit var statsContainer: LinearLayout
    private lateinit var statsStatusTv: TextView

    // 2026-10-28 用户口径：统计页（原名「刷新」）的**页面宽度必须与「经验笔记」页一致**（都按屏宽 100%）。
    // 宽表格改为「表格自己内部横滚」；外层不再用 HorizontalScrollView 把整页撑宽，
    // 否则整页只显示左半部分，观感与笔记页不一致。
    private var statsMaxWidthDp = 0
    private lateinit var statsPageContent: LinearLayout

    private fun buildStatsPage(): View {
        // 2026-10-24：移除「🔄 刷新」标题控件（冗余）；刷新改为切到该页时自动执行（见 buildSwipeableStatsNotes）
        val content = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        // 2026-11-06 用户口径：统计页加「清空」小控件 —— 只清当前页面显示，
        // 不动 workbench_stats.json / 任何台账，切走再回来会自动重载。
        val statusRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = android.view.Gravity.CENTER_VERTICAL
        }
        statsStatusTv = TextView(requireContext()).apply {
            text = "状态: 准备中…"; textSize = 11f; setTextColor(Color.parseColor("#888888"))
            setPadding(dp(12), dp(2), dp(12), dp(2))
        }
        statusRow.addView(statsStatusTv, LinearLayout.LayoutParams(
            0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f
        ))
        statusRow.addView(TextView(requireContext()).apply {
            text = "🧹 清空"; textSize = 11f
            setTextColor(Color.WHITE)
            setPadding(dp(10), dp(4), dp(10), dp(4))
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor("#37474F")); cornerRadius = dp(8).toFloat()
            }
            isClickable = true
            setOnClickListener {
                if (::statsContainer.isInitialized) statsContainer.removeAllViews()
                statsStatusTv.text = "已清空（仅清显示，数据未删）· 切到别的页签再回来自动重载"
            }
        })
        content.addView(statusRow, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        statsContainer = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(4), dp(12), dp(16))
        }
        content.addView(statsContainer)
        statsPageContent = content
        fetchWorkbenchStats()
        return content
    }

    /** 2026-10-28：页面宽度恒为屏宽（与「经验笔记」页一致），宽表由 statsTable 内部横滚。
     *  保留此函数仅为兼容既有调用点，不再撑宽外层容器。 */
    private fun applyStatsPageWidth() {
        if (!this::statsPageContent.isInitialized) return
        val lp = statsPageContent.layoutParams ?: return
        if (lp.width != ViewGroup.LayoutParams.MATCH_PARENT) {
            lp.width = ViewGroup.LayoutParams.MATCH_PARENT
            lp.height = ViewGroup.LayoutParams.WRAP_CONTENT
            statsPageContent.layoutParams = lp
            statsPageContent.requestLayout()
        }
    }

    /**
     * 统计页：🔄 刷新 / 📒 经验笔记 / 📝 复盘 三页切换（Tab 点击 + 横向滑动手势）。
     * 2026-10-24：把原堆在统计页底部的经验笔记提升为与「刷新」平行的独立页。
     * 2026-10-27：新增「📝 复盘」页（与 exe「统计 → 📝 复盘」同层级），内容 = ReviewFragment，
     *             数据来自 PC `_review_bundle.py` 上传的 review_latest.json。
     */
    private fun buildSwipeableStatsNotes() {
        val statsContent = buildStatsPage()
        val notesPage = EtfNotesPanel.buildNotesPage(this@StrategyImportFragment)
        val reviewHost = FrameLayout(requireContext()).apply {
            id = View.generateViewId()
            visibility = View.GONE
        }
        val tabLayout = TabLayout(requireContext()).apply {
            setSelectedTabIndicatorColor(Color.parseColor("#E65100"))
            setTabTextColors(Color.parseColor("#999999"), Color.parseColor("#E65100"))
            setBackgroundColor(Color.WHITE); elevation = 2f
            tabMode = TabLayout.MODE_FIXED
            addTab(newTab().setText("工作台统计"))
            addTab(newTab().setText("经验笔记"))
            addTab(newTab().setText("复盘"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        }
        val frame = FrameLayout(requireContext()).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        }
        frame.addView(statsContent)
        frame.addView(notesPage)
        frame.addView(reviewHost)
        notesPage.visibility = View.GONE
        tabLayout.addOnTabSelectedListener(object : TabLayout.OnTabSelectedListener {
            override fun onTabSelected(tab: TabLayout.Tab) {
                val showStats = tab.position == 0
                val showNotes = tab.position == 1
                val showReview = tab.position == 2
                statsContent.visibility = if (showStats) View.VISIBLE else View.GONE
                notesPage.visibility = if (showNotes) View.VISIBLE else View.GONE
                reviewHost.visibility = if (showReview) View.VISIBLE else View.GONE
                if (showStats) fetchWorkbenchStats()   // 切到「刷新」页自动执行刷新
                if (showReview && childFragmentManager.findFragmentByTag("wap_review") == null) {
                    childFragmentManager.beginTransaction()
                        .add(reviewHost.id,
                            com.chin.stockanalysis.strategy.trade.ReviewFragment(), "wap_review")
                        .commit()
                }
            }
            override fun onTabUnselected(tab: TabLayout.Tab) {}
            override fun onTabReselected(tab: TabLayout.Tab) {}
        })
        var downX = 0f
        frame.setOnTouchListener { _, ev ->
            when (ev.action) {
                MotionEvent.ACTION_DOWN -> downX = ev.x
                MotionEvent.ACTION_UP -> {
                    val dx = ev.x - downX
                    if (dx < -80 || dx > 80) {
                        val cur = tabLayout.selectedTabPosition
                        val next = if (dx < 0) kotlin.math.min(cur + 1, 2) else kotlin.math.max(cur - 1, 0)
                        if (next != cur) tabLayout.selectTab(tabLayout.getTabAt(next))
                    }
                }
            }
            false
        }
        pageStats.removeAllViews()
        pageStats.addView(tabLayout)
        pageStats.addView(frame)
    }

    /**
     * 2026-10-29 用户口径：统计页**不再自己发起下载**，只读本机已经下好的文件。
     * 想更新数据 → 远程页 → 📥 下载 → 「工作台统计」（PC 精选统计、各周期、账户等）。
     */
    private fun fetchWorkbenchStats() {
        val f = java.io.File(requireContext().filesDir, "workbench_stats.json")
        if (!f.exists() || f.length() == 0L) {
            statsContainer.removeAllViews()
            setBusy(false, "无本地统计")
            statsStatusTv.text = "本机还没有 workbench_stats.json"
            statsContainer.addView(TextView(requireContext()).apply {
                text = "统计页只读本机已下载的数据，不会自己去 PC 拉。\n" +
                    "取数：远程 → 📥 下载 → 「工作台统计」。下载后回到本页点「⟳ 刷新」即可。"
                textSize = 12f
                setTextColor(Color.parseColor("#90A4AE"))
                setPadding(dp(8), dp(10), dp(8), dp(4))
            })
            return
        }
        setBusy(true, "📊 读取本地工作台统计…")
        // 2026-10-29 用户口径：统计页要合并「本机 APK 精选 / 实仓镜像」→ 渲染改成协程（内部读 DB 日线）
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                val txt = withContext(Dispatchers.IO) { f.readText() }
                renderWorkbenchStats(txt)
                val t = java.text.SimpleDateFormat("MM-dd HH:mm", java.util.Locale.CHINA)
                    .format(java.util.Date(f.lastModified()))
                setBusy(false, "✅ 统计已刷新（本地 · $t 下载）")
            } catch (e: Exception) {
                setBusy(false, "❌ 解析失败: ${e.message?.take(40)}")
            }
        }
    }

    /**
     * 本机补算 D+1~D+5 收盘价（2026-10-31 用户需求：信号巡诊要看到「入选价 + 之后逐日价格」）。
     * asof 为空 → 取最近 n 根；否则只取 asof 之后的交易日。取不到的位置返回 null（渲染成 —）。
     */
    private suspend fun dNCloses(code: String, asof: String?, n: Int): List<Double?> =
        withContext(Dispatchers.IO) {
            try {
                val dao = StockDatabase.getInstance(requireContext()).dailySnapshotDao()
                var bars = dao.getByCode(code, 40)
                if (bars.isEmpty()) bars = dao.getByCode(code.takeLast(6), 40)
                val sorted = bars.sortedBy { it.date }
                if (sorted.isEmpty()) return@withContext List(n) { null }
                val from = if (asof.isNullOrBlank()) sorted.size - n
                else sorted.indexOfFirst { it.date > asof }.let { if (it < 0) sorted.size else it }
                (0 until n).map { k ->
                    val idx = from + k
                    if (idx in sorted.indices) sorted[idx].close else null
                }
            } catch (e: Exception) {
                List(n) { null }
            }
        }

    /** 本机最新收盘（daily_snapshot），取不到返回 0.0。 */
    private suspend fun localLastClose(code: String): Double {
        val ds = dNCloses(code, null, 1)
        return ds.firstOrNull() ?: 0.0
    }

    /** 定性应对（不造假数字，只给口径）。 */
    private fun localAdvice(pnl: Double, hasCost: Boolean): String = when {
        !hasCost || pnl.isNaN() -> "无成本·观察"
        pnl <= -5.0 -> "止损/等企稳"
        pnl <= -2.0 -> "减仓观察"
        pnl >= 8.0 -> "分批止盈"
        pnl >= 3.0 -> "持有·可做T"
        else -> "持有"
    }

    private suspend fun renderWorkbenchStats(jsonText: String) {
        val obj = JSONObject(jsonText)
        statsContainer.removeAllViews()
        statsMaxWidthDp = 0   // 2026-10-25：重渲染时重置最宽表格宽度
        fun section(title: String) {
            statsContainer.addView(TextView(requireContext()).apply {
                text = title; textSize = 14f; setTypeface(null, Typeface.BOLD)
                setPadding(0, dp(10), 0, dp(4)); setTextColor(Color.parseColor("#1E88E5"))
            })
        }
        fun line(t: String) {
            statsContainer.addView(TextView(requireContext()).apply {
                text = t; textSize = 12f; setPadding(dp(8), dp(2), dp(8), dp(2))
            })
        }
        fun plText(o: JSONObject): String =
            if (o.isNull("pl")) "∞(全赚)" else String.format("%.2f", o.optDouble("pl"))
        fun statsTable(headers: List<String>, rows: List<List<String>>, colW: List<Int>): View {
            val ctx = requireContext()
            val table = TableLayout(ctx)
            fun addRow(cells: List<String>, header: Boolean, bg: Int) {
                val tr = TableRow(ctx)
                cells.forEachIndexed { i, c ->
                    val tv = TextView(ctx).apply {
                        text = c; textSize = 11f
                        setTypeface(null, if (header) Typeface.BOLD else Typeface.NORMAL)
                        setTextColor(if (header) Color.WHITE else Color.parseColor("#212121"))
                        setBackgroundColor(bg)
                        gravity = Gravity.CENTER
                        setPadding(dp(6), dp(4), dp(6), dp(4))
                    }
                    val w = if (i < colW.size) colW[i] else 72
                    tr.addView(tv, TableRow.LayoutParams(dp(w), TableRow.LayoutParams.WRAP_CONTENT))
                }
                table.addView(tr)
            }
            addRow(headers, true, Color.parseColor("#1565C0"))
            rows.forEachIndexed { idx, r ->
                addRow(r, false, if (idx % 2 == 0) Color.WHITE else Color.parseColor("#EEF3F8"))
            }
            // 2026-10-28：表格自己套一层 HSV（外层整页不再横滚）→ 页面宽度恒等于屏宽，与笔记页一致
            val totalDp = colW.sum()
            if (totalDp > statsMaxWidthDp) statsMaxWidthDp = totalDp
            table.layoutParams = ViewGroup.LayoutParams(
                dp(totalDp), ViewGroup.LayoutParams.WRAP_CONTENT)
            val wrap = HorizontalScrollView(ctx).apply {
                isHorizontalScrollBarEnabled = true
                isScrollbarFadingEnabled = false
                layoutParams = ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                addView(table)
            }
            return wrap
        }
        fun patrolBlock(row: JSONObject): View {
            val block = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(4), dp(6), dp(4), dp(6))
                setBackgroundColor(Color.parseColor("#F5F5F5"))
            }
            val name = row.optString("name", "?")
            val code = row.optString("code", "")
            val period = row.optString("period", "")
            val asof = row.optString("asof", "")
            val entry = row.optDouble("entry", 0.0)
            val maxg = row.optDouble("max_gain%", Double.NaN)
            val minlo = row.optDouble("min_lo", 0.0)
            val maxdd = row.optDouble("max_dd%", Double.NaN)
            val judge = row.optString("judge", "—")
            val src = row.optString("src", "")
            block.addView(TextView(requireContext()).apply {
                text = String.format("%s(%s) [%s] 入选%s 价%.2f | 5日最高%s %s 最低%s(%s) src=%s",
                    name, code, period, asof, entry,
                    if (maxg.isNaN()) "—" else String.format("%+.1f%%", maxg), judge,
                    if (minlo <= 0.0) "—" else String.format("%.2f", minlo),
                    if (maxdd.isNaN()) "—" else String.format("%+.1f%%", maxdd), src)
                textSize = 12f; setTypeface(null, Typeface.BOLD)
                setPadding(dp(4), dp(2), dp(4), dp(2))
            })
            val days = row.optJSONArray("days")
            val nDays = days?.length() ?: 0
            val hsv = HorizontalScrollView(requireContext())
            val dayRow = LinearLayout(requireContext()).apply { orientation = LinearLayout.HORIZONTAL }
            val barW = dp(56); val barH = dp(10)
            for (k in 0 until 5) {
                val cell = LinearLayout(requireContext()).apply {
                    orientation = LinearLayout.VERTICAL; setPadding(dp(2), dp(2), dp(2), dp(2))
                }
                if (k < nDays && days != null) {
                    val d = days.getJSONObject(k)
                    val lo = d.optDouble("lo", 0.0)
                    val hi = d.optDouble("hi", 0.0)
                    val bar = LinearLayout(requireContext()).apply { orientation = LinearLayout.HORIZONTAL }
                    val (gw, rw) = if (hi > lo) {
                        when {
                            hi <= entry -> Pair(1f, 0f)
                            lo >= entry -> Pair(0f, 1f)
                            else -> Pair(((entry - lo) / (hi - lo)).toFloat(), ((hi - entry) / (hi - lo)).toFloat())
                        }
                    } else Pair(1f, 0f)
                    if (gw > 0f) bar.addView(View(requireContext()).apply { setBackgroundColor(Color.parseColor("#2E7D32")) },
                        LinearLayout.LayoutParams((barW * gw).toInt(), barH))
                    if (rw > 0f) bar.addView(View(requireContext()).apply { setBackgroundColor(Color.parseColor("#C62828")) },
                        LinearLayout.LayoutParams((barW * rw).toInt(), barH))
                    cell.addView(bar, LinearLayout.LayoutParams(barW, barH))
                    cell.addView(TextView(requireContext()).apply {
                        text = String.format("D+%d\n%.2f~%.2f", k + 1, lo, hi)
                        textSize = 9f; gravity = Gravity.CENTER
                    })
                } else {
                    cell.addView(TextView(requireContext()).apply {
                        text = String.format("D+%d\n—", k + 1); textSize = 9f; gravity = Gravity.CENTER
                    })
                }
                dayRow.addView(cell, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT))
            }
            hsv.addView(dayRow)
            block.addView(hsv)
            return block
        }

        // 2026-10-31 用户口径：**删除「一、工作台各周期（赚率/合格/盈亏比/均收益）」及其横向柱形图**
        //   （各周期口径已在 DAG / 回测里可看，统计页不再重复展示）。
        // 2026-10-31 用户口径：**删除「二、各账户持仓」整段 + 各账户赚率条形图**
        //   （账户持仓在「持仓 → 账户」页已有，统计页重复）。
        //   下面只保留后续段落（信号巡诊等）要用的辅助定义。
        val localAccounts: List<HoldingsAccountStore.Account> =
            runCatching { HoldingsAccountStore.load(requireContext()) }.getOrNull() ?: emptyList()
        fun accLabel(id: String, fallback: String): String =
            localAccounts.firstOrNull { it.id == id }?.label ?: fallback
        fun subTitle(t: String) {
            statsContainer.addView(TextView(requireContext()).apply {
                text = t; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
                setPadding(dp(6), dp(8), dp(6), dp(2)); setTextColor(Color.parseColor("#00695C"))
            })
        }
        // 本机自算复盘表（a/b 段 = 板块判定 + 入选票跟踪；c 段 = 实仓镜像）
        val tabs = withContext(Dispatchers.IO) {
            runCatching { com.chin.stockanalysis.stock.database.DailyRhythmEngine.reviewTables(requireContext()) }
                .getOrDefault(emptyList())
        }
        val apkBlocks = tabs.filter { !it.first.startsWith("c.") }
        // 2026-10-31 用户口径：**删除「二、各账户持仓」的 ① APK 精选 / ② PC 精选 / ③ 实仓镜像 明细，以及各账户赚率条形图**
        //   （账户持仓/盈亏统一以「持仓 → 账户」页为准，统计页不再重复展示）
        // 一、工作台各周期（2026-10-31 用户口径：**文字保留，只删下面的横向柱形图**）
        section("一、工作台各周期（前向收益口径·三档）")
        line("· 口径说明：账户为未实现浮盈；N<5 的赚率/合格率只是样本比例，不具统计意义（见 ⚠ 标注）")
        val bp = obj.optJSONArray("by_period")
        if (bp != null) for (i in 0 until bp.length()) {
            val o = bp.getJSONObject(i)
            val pLabel = o.optString("period")
            if (pLabel == "超短" || pLabel == "超短线") continue   // 超短线策略已删除，历史数据不展示
            line("· " + pLabel + "  N=" + o.optInt("n") +
                "  赚率" + String.format("%.1f", o.optDouble("win%")) + "%" +
                "  合格" + String.format("%.1f", o.optDouble("qual%")) + "%" +
                "  盈亏比" + plText(o) +
                "  均收益" + String.format("%.2f", o.optDouble("avg%")) + "%" + (if (!o.optBoolean("reliable", true)) "  ⚠" + o.optString("hint") else ""))
        }
        if (bp == null || bp.length() == 0) line("· （PC 未返回 by_period 数据：检查 workbench_stats 生成端）")

        // 二、ETF（含板块埋伏）
        section("二、ETF")
        val amb = obj.optJSONObject("ambush")
        val etf = amb?.optJSONObject("etf")
        val sec = amb?.optJSONObject("sector")
        line("· ETF 埋伏: " + (if (etf != null) "N=" + etf.optInt("n") +
            " 赚率" + String.format("%.1f", etf.optDouble("win%")) + "% 盈亏比" + plText(etf) else "无数据"))
        line("· 板块埋伏: " + (if (sec != null) "N=" + sec.optInt("n") +
            " 赚率" + String.format("%.1f", sec.optDouble("win%")) + "% 盈亏比" + plText(sec) else "无数据"))

        // 三、高股息：优先用 PC 包 dividend 摘要（与 PC 侧同口径），否则读本机自算结果
        section("三、高股息")
        val divObj = obj.optJSONObject("dividend")
        val divF = java.io.File(requireContext().filesDir, "dividend_local.json")
        if (divObj != null) {
            line("· 高股息: 命中 " + divObj.optInt("n") + " 只（≥5% 高息线 " +
                divObj.optInt("high") + " 只）" +
                divObj.optString("generated_at").take(16).let { if (it.isBlank()) "" else " ｜ $it" })
        } else if (divF.exists() && divF.length() > 4) {
            val dObj = runCatching { JSONObject(withContext(Dispatchers.IO) { divF.readText() }) }.getOrNull()
            val dRows = dObj?.optJSONArray("rows")
            val dn = dRows?.length() ?: 0
            var high = 0
            for (i in 0 until dn) {
                if ((dRows?.optJSONObject(i)?.optDouble("div_yield", 0.0) ?: 0.0) >= 5.0) high++
            }
            line("· 高股息: 命中 $dn 只（≥5% 高息线 $high 只）" +
                (dObj?.optString("generated_at")?.take(16)?.let { " ｜ $it" } ?: ""))
        } else {
            line("· 高股息: 本机还没算过（工作台 → 💰 高息 → ⟳ 刷新）")
        }
        // 四、因子：本机全池打分在「🧪 因子」页；PC 包若有 factor 字段则显示
        section("四、因子")
        val fac = obj.optJSONObject("factor")
        line("· 因子: " + (if (fac != null) "N=" + fac.optInt("n") +
            " 赚率" + String.format("%.1f", fac.optDouble("win%")) + "%" else "见 工作台 → 🧪 因子（本机全池打分）"))

        // 五、信号巡诊（2026-10-29 用户口径：① apk 精选 ② pc 精选，逐票 D+1~D+5 区间）
        section("五、🔍 信号巡诊（近 5 交易日 D+1~D+5）")
        val patrolArr = obj.optJSONArray("patrol")
        val patrolAll = mutableListOf<JSONObject>()
        if (patrolArr != null) {
            val cutoff = java.time.LocalDate.now().minusDays(7)
            for (i in 0 until patrolArr.length()) {
                val r = patrolArr.optJSONObject(i) ?: continue
                val asofDate = runCatching { java.time.LocalDate.parse(r.optString("asof", "")) }.getOrNull()
                if (asofDate != null && asofDate.isBefore(cutoff)) continue   // 超出窗口视为过期
                patrolAll.add(r)
            }
        }
        // 2026-11-06 用户口径：① 只显示 apk 当日精选；近 5 日轨迹交给下面 ③ 巡诊表，别再堆老票。
        subTitle("① 📱 " + accLabel(HoldingsAccountStore.ID_MAIN, "APK 当日精选") + "（入选价→现价，逐票跟踪）")
        val apkPatrol = apkBlocks.filter { it.first.startsWith("b.") }
        if (apkPatrol.isEmpty() || apkPatrol.all { it.second.second.isEmpty() }) {
            line("   · 当日无 APK 精选（非交易日 / 今日尚未选股）；近 5 日轨迹见下方 ③")
        } else {
            for ((_, pair) in apkPatrol) if (pair.second.isNotEmpty()) {
                val ws = pair.first.map { if (it.contains("入选")) 92 else 78 }
                statsContainer.addView(statsTable(pair.first, pair.second, ws))
            }
        }
        subTitle("② ☁ " + accLabel(HoldingsAccountStore.ID_PC, "PC 精选") + "（D+1~D+5 日高低区间）")
        if (patrolAll.isEmpty()) {
            line("   · 近 5 交易日无 PC 精选信号票")
        } else {
            statsContainer.addView(statsTable(
                listOf("名称", "代码", "周期", "入选", "价", "5日最高", "最低", "最大回撤", "判", "源"),
                patrolAll.map { r ->
                    val maxg = r.optDouble("max_gain%", Double.NaN)
                    val minlo = r.optDouble("min_lo", 0.0)
                    val maxdd = r.optDouble("max_dd%", Double.NaN)
                    listOf(
                        r.optString("name", "?"), r.optString("code", ""), r.optString("period", ""),
                        r.optString("asof", ""), String.format("%.2f", r.optDouble("entry", 0.0)),
                        if (maxg.isNaN()) "—" else String.format("%+.1f%%", maxg),
                        if (minlo <= 0.0) "—" else String.format("%.2f", minlo),
                        if (maxdd.isNaN()) "—" else String.format("%+.1f%%", maxdd),
                        r.optString("judge", "—"), r.optString("src", "")
                    )
                },
                listOf(96, 64, 48, 72, 60, 72, 64, 72, 48, 56)
            ))
            for (r in patrolAll.take(10)) statsContainer.addView(patrolBlock(r))
        }
        // ③ 入选价 → D+1~D+5 收盘价（2026-10-31 用户需求：巡诊要看到「入选后逐日价格」，
        //    不只看最高/最低/回撤。全部由本机 daily_snapshot 补算，不依赖 PC 包字段。）
        subTitle("③ 📈 入选价 → D+1~D+5 收盘（本机日线补算）")
        // 2026-11-06 用户口径：加入选「日期时分」；同时按 (源, 代码, 入选日) 去重，
        // 免得 PC patrol 与本机 ai_selected_stock 里同一票各占一行、看着像表很多数据。
        val trackRows = mutableListOf<List<String>>()
        val seenTrack = HashSet<String>()
        val hhmm = java.text.SimpleDateFormat("HH:mm", java.util.Locale.CHINA)
        for (r in patrolAll.take(20)) {
            val code = r.optString("code")
            val asof = r.optString("asof")
            val entry = r.optDouble("entry", 0.0)
            val tm = r.optString("entry_time", "")
            val stamp = asof.take(10) + if (tm.isNotBlank()) " " + tm else ""
            if (!seenTrack.add("PC|$code|" + asof.take(10))) continue
            val ds = dNCloses(code, asof, 5)
            trackRows.add(
                listOf(
                    r.optString("name", "?"), code.takeLast(6), "PC", stamp,
                    if (entry > 0) String.format("%.2f", entry) else "—"
                ) + ds.map { if (it == null) "—" else String.format("%.2f", it) }
            )
        }
        val apkAi = withContext(Dispatchers.IO) {
            runCatching {
                StockDatabase.getInstance(requireContext()).aiSelectedStockDao()
                    .getRecentDays(java.time.LocalDate.now().minusDays(5).toString())
            }.getOrDefault(emptyList())
        }
        for (a in apkAi.take(20)) {
            if (!seenTrack.add("APK|" + a.stockCode + "|" + a.selectedDate)) continue
            val ds = dNCloses(a.stockCode, a.selectedDate, 5)
            val stamp = a.selectedDate + " " + hhmm.format(java.util.Date(a.createdAt))
            trackRows.add(
                listOf(
                    a.stockName.take(6), a.stockCode.takeLast(6),
                    if (a.source.startsWith("auto_")) "自动" else "精选",
                    stamp,
                    if (a.buyPrice > 0) String.format("%.2f", a.buyPrice) else "—"
                ) + ds.map { if (it == null) "—" else String.format("%.2f", it) }
            )
        }
        if (trackRows.isEmpty()) {
            line("   · 近 5 交易日无入选记录")
        } else {
            statsContainer.addView(statsTable(
                listOf("名称", "代码", "源", "入选日时", "入选价", "D+1", "D+2", "D+3", "D+4", "D+5"),
                trackRows, listOf(76, 60, 44, 92, 56, 46, 46, 46, 46, 46)
            ))
            line("   · 与 ①APK精选 的区别：① 是【当前持仓视角的盈亏】；③ 是【逐票入场后 5 天收盘轨迹】，同一票会在两表各出现一行，用途不同。")
        }
        // 六、信号类型对照（2026-10-31 用户口径：抄底/ETF低吸/埋伏/高息/因子Top 的前向表现）
        //  数据源 = PC `smalltools/_signal_ledger.py` 统计结果（workbench_stats.signal_types）；
        //  这张表就是「某类信号该不该在选股里加分、乘多少系数」的依据。
        val sigTypes = obj.optJSONObject("signal_types")
        if (sigTypes != null && sigTypes.length() > 0) {
            section("六、🧭 信号类型对照（前向 D+5）")
            val sigRows = ArrayList<List<String>>()
            val sigKeys = sigTypes.keys()
            while (sigKeys.hasNext()) {
                val t = sigKeys.next()
                val o = sigTypes.optJSONObject(t) ?: continue
                val d5 = o.optJSONObject("d5") ?: o.optJSONObject("d3") ?: continue
                if (d5.optInt("n") <= 0) continue
                sigRows.add(listOf(
                    t, "${d5.optInt("n")}",
                    "%.2f".format(d5.optDouble("avg")),
                    "%.1f".format(d5.optDouble("win%")),
                    if (d5.isNull("pl")) "—" else "%.2f".format(d5.optDouble("pl"))
                ))
            }
            if (sigRows.isEmpty()) {
                line("   · 账本暂无可统计信号（PC 侧 _signal_ledger.py sync 后逐日累积）")
            } else {
                statsContainer.addView(statsTable(
                    listOf("信号类型", "N", "均值%", "赚率%", "盈亏比"),
                    sigRows, listOf(78, 44, 60, 60, 60)
                ))
            }
        }
        // 巡诊段已上移到「五、」位置（见上文），这里只留口径说明
        line(String.format("（口径：赚率=收益≥%.2f%%笔/总笔；合格=收益≥%.2f%%笔/总笔（真实交易费≈盈亏平衡0.07%%，取整0.1%%含微滑点）；盈亏比=笔均(≥赚幅度)/|笔均(<合格幅度)|，不含胜率与仓位；净=按仓位加权的账户浮盈亏；前向窗口 3/短5/中10/长20；巡诊=D+1~D+5 日高低区间）",
            obj.optDouble("th_win", 1.0), obj.optDouble("th_qual", 0.5)))
        applyStatsPageWidth()   // 表格撑开 → 外层左右滚动条生效
    }

    // ═══════════════ ⑫ 📦 JSON 数据导入（自工作台迁移） ═══════════════
    /** JSON 数据导入（SAF 选择文件 → 缓存 → DataExportImport 解析入库） */
    private fun doImport(uri: Uri) {
        setBusy(true, "📥 导入中...")
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val bytes = requireContext().contentResolver.openInputStream(uri)?.use { it.readBytes() }
                    ?: throw IllegalStateException("无法读取所选文件")
                val tmp = File(requireContext().cacheDir, "workbench_import_${System.currentTimeMillis()}.json")
                tmp.writeBytes(bytes)
                val report = DataExportImport(requireContext()).importFromJson(tmp.absolutePath)
                tmp.delete()
                val msg = if (report.success) {
                    "导入成功:\n${report.message}"
                } else {
                    "导入失败: ${report.message}"
                }
                withContext(Dispatchers.Main) {
                    setBusy(false, if (report.success) "✅ 导入完成" else "❌ 导入失败")
                    showDialog("数据导入", msg)
                }
            } catch (e: Exception) {
                Log.e(TAG, "导入失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    setBusy(false, "❌ 导入失败: ${e.message?.take(40)}")
                    Toast.makeText(requireContext(), "导入失败: ${e.message?.take(40)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    // ═══════════════ ⑬ 📌 PC 拟合参数（自工作台迁移） ═══════════════

    /** 📤 导出当前生效的 PC 拟合参数（backtest_params.json），供 PC 端继续拟合/分享 */
    private fun exportParamsFile() {
        val text = com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.exportParams(requireContext())
        if (text == null) {
            Toast.makeText(requireContext(), "无参数可导出", Toast.LENGTH_SHORT).show()
            return
        }
        exportParamsLauncher.launch("backtest_params.json")
        pendingExportParams = text
    }

    /** 🔄 重置为 APK 内置参数（删除导入文件） */
    private fun resetParamsFile() {
        if (com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.resetToBuiltIn(requireContext())) {
            paramsStatusTv.text = "当前参数: ${com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.sourceLabel(requireContext())}（版本 ${com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.version(requireContext())}）"
            Toast.makeText(requireContext(), "已恢复内置参数", Toast.LENGTH_SHORT).show()
        } else {
            Toast.makeText(requireContext(), "重置失败", Toast.LENGTH_SHORT).show()
        }
    }

    /** 🔍 展示当前生效参数的文本概览（来源/版本/各周期阈值/卖出规则/IC权重/做T阈值） */
    private fun showParamsDetail() {
        val summary = com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.summary(requireContext())
        showDialog("📦 当前 PC 拟合参数", summary)
    }

    /**
     * 🧬 参数导入：PC 端更新后的 backtest_params.json（含最新 select_params/rank_factors/sell_rules）
     * 导入 APK → BacktestParamsLoader 写入 filesDir 并立即生效。这是「边买卖边完善 PC 拟合」闭环的回传入口。
     */
    private fun doImportParams(uri: Uri) {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val text = requireContext().contentResolver.openInputStream(uri)
                    ?.bufferedReader()?.use { it.readText() }
                if (text.isNullOrBlank()) {
                    withContext(Dispatchers.Main) {
                        Toast.makeText(requireContext(), "文件为空", Toast.LENGTH_SHORT).show()
                    }
                    return@launch
                }
                val err = com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader
                    .importParams(requireContext().applicationContext, text)
                withContext(Dispatchers.Main) {
                    if (err == null) {
                        paramsStatusTv.text = "当前参数: ${com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.sourceLabel(requireContext())}（版本 ${com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.version(requireContext())}）"
                        Toast.makeText(requireContext(), "✅ 参数已导入，选股/排序/卖出全部立即生效", Toast.LENGTH_LONG).show()
                    } else {
                        Toast.makeText(requireContext(), "❌ $err", Toast.LENGTH_LONG).show()
                    }
                }
            } catch (e: Exception) {
                Log.e(TAG, "参数导入失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "导入失败: ${e.message?.take(50)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    // ═══════════════ ⑭ 📌 回溯 & 分析（自工作台迁移） ═══════════════

    /** 按四周期逐周期回溯并落库 */
    private fun runBacktest() {
        val selected = FIT_PERIODS
        val tradingDays = selectedWindow.coerceIn(1, 365)
        val eng = getEngine()
        setBusy(true, "⏳ 回溯中...")
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val sb = StringBuilder()
                var totalSaved = 0
                for (p in selected) {
                    val strategies = strategiesFor(p, eng)
                    if (strategies.isEmpty()) {
                        sb.appendLine("${p.label}: ⚠️ 无启用策略")
                        continue
                    }
                    val backtestEngine = com.chin.stockanalysis.strategy.backtest.HistoricalBacktestEngine(requireContext())
                    val report = backtestEngine.runHistoricalBacktest(strategies, tradingDays = tradingDays, targetDate = backtestStart.toString())

                    val today = LocalDate.now().toString()
                    val entities = report.strategyReports.map { r ->
                        StrategyTradeBacktestEntity(
                            periodKey = p.key,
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
                    totalSaved += entities.size
                    val best = report.strategyReports.maxByOrNull { it.buyAccuracy }
                    sb.appendLine("${p.label}: ${strategies.size} 个策略 | 落库 ${entities.size} 条")
                    if (best != null) {
                        sb.appendLine("  最佳: ${best.strategyName} 准确率 ${"%.1f".format(best.buyAccuracy * 100)}% 平均收益 ${"%.2f".format(best.avgReturn)}%")
                    }
                }
                sb.appendLine()
                sb.appendLine("✅ 共落库 $totalSaved 条回溯结果（窗口 ${selectedWindow}日 @ ${backtestStart}，共 ${tradingDays} 日，按周期分别保存）")
                withContext(Dispatchers.Main) {
                    setBusy(false, "✅ 回溯完成")
                    refreshResults()
                    showDialog("回溯完成", sb.toString())
                }
            } catch (e: Exception) {
                Log.e(TAG, "回溯失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    setBusy(false, "❌ 回溯失败: ${e.message?.take(40)}")
                    Toast.makeText(requireContext(), "回溯失败: ${e.message?.take(40)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    /**
     * 多周期全流程回溯（增量）：
     * 隔日卖 / 短线连跌卖 / 中长线做T+止盈止损，固定本金口径统计。
     * 已回溯的信号日不重复跑（backtest_meta 记录进度）；中/长线记录持久化，短期只留30天。
     */
    private fun runFullCycleBacktest() {
        setBusy(true, "🔄 多周期回溯中（增量）...")
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val ctx = requireContext()
                val results = com.chin.stockanalysis.strategy.backtest.FullCycleBacktestEngine.runAll(ctx) { msg ->
                    withContext(Dispatchers.Main) { statusTv.text = msg.take(60) }
                }
                val sb = StringBuilder()
                for (r in results) sb.appendLine(r.report)
                sb.appendLine()
                sb.appendLine("周期   信号  平均       胜率    固定本金累计  盈亏因子")
                for (r in results) {
                    val pf = if (r.profitFactor == Double.POSITIVE_INFINITY) "∞" else "%.2f".format(r.profitFactor)
                    sb.appendLine("${r.period}   ${r.realizedCount}   ${"%.2f".format(r.avgRet).padStart(8)}%  ${"%.1f".format(r.winRate).padStart(5)}%  ${"%.2f".format(r.fixedCum).padStart(9)}%  $pf")
                }
                sb.appendLine()
                sb.appendLine("💾 中/长线选中记录已持久化（backtest_selected_stock），短线仅保留30天")
                sb.appendLine("下次点击「🔄 多周期回溯」只回溯新增区间")
                withContext(Dispatchers.Main) {
                    setBusy(false, "✅ 多周期回溯完成")
                    showDialog("多周期回溯报告（固定本金口径）", sb.toString())
                }
            } catch (e: Exception) {
                Log.e(TAG, "多周期回溯失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    setBusy(false, "❌ 回溯失败: ${e.message?.take(40)}")
                    Toast.makeText(requireContext(), "回溯失败: ${e.message?.take(40)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    /** 查看历史选中记录：改为「短线/中线/长线」左右切换（可滑动）的 tab（2026-10-11） */
    private fun showSelectedRecordsTabbed() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val periods = listOf("短线", "中线", "长线")
                val data = periods.associateWith { db.backtestSelectedStockDao().getByPeriod(it) }
                withContext(Dispatchers.Main) { buildRecordsTabs(periods, data) }
            } catch (e: Exception) {
                Log.e(TAG, "查看选中记录失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "查看记录失败: ${e.message?.take(40)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    /** 构建「短线/中线/长线」可左右滑动的选中记录 tab（2026-10-11） */
    private fun buildRecordsTabs(periods: List<String>, data: Map<String, List<BacktestSelectedStockEntity>>) {
        recordsHost.removeAllViews()
        val outer = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setBackgroundColor(Color.WHITE)
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
        }
        val tabLayout = TabLayout(requireContext()).apply {
            setSelectedTabIndicatorColor(Color.parseColor("#E65100"))
            setTabTextColors(Color.parseColor("#999999"), Color.parseColor("#E65100"))
            setBackgroundColor(Color.WHITE); elevation = 2f
            tabMode = TabLayout.MODE_FIXED
        }
        val pager = ViewPager2(requireContext()).apply {
            adapter = RecordsPagerAdapter(periods, data)
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(420))
        }
        TabLayoutMediator(tabLayout, pager) { tab, pos -> tab.text = periods[pos] }.attach()
        outer.addView(tabLayout)
        outer.addView(pager)
        recordsHost.addView(outer)
        // 顶部提示
        recordsHost.addView(TextView(requireContext()).apply {
            text = "← 左右滑动切换周期（短线/中线/长线）选中记录 →"
            textSize = 11f; setTextColor(Color.parseColor("#888888"))
            setPadding(dp(8), dp(4), dp(8), dp(2))
        })
    }

    /** 单条选中记录卡片 */
    private fun recordCard(r: BacktestSelectedStockEntity): LinearLayout {
        return LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F5F5"))
            setPadding(dp(10), dp(6), dp(10), dp(6))
            val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            lp.setMargins(0, 0, 0, dp(6)); layoutParams = lp
            addView(TextView(requireContext()).apply {
                text = "${r.period} ${r.name}(${r.code.takeLast(6)})"; textSize = 12f
                setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#1A1A2E"))
            })
            addView(TextView(requireContext()).apply {
                text = "${r.signalDate} [${r.marketState}] 买${r.buyDate}@${"%.2f".format(r.buyPrice)} → 卖${r.sellDate ?: "持有中"} 收益${"%.2f".format(r.retPct)}% 做T+${"%.2f".format(r.tProfitPct)}% [${r.exitReason}]"
                textSize = 11f; setTextColor(Color.parseColor("#444444")); setPadding(0, dp(2), 0, 0)
            })
        }
    }

    /** 选中记录左右切换 tab 的Pager适配器（每页一个周期的滚动列表） */
    private inner class RecordsPagerAdapter(
        private val periods: List<String>,
        private val data: Map<String, List<BacktestSelectedStockEntity>>
    ) : RecyclerView.Adapter<RecyclerView.ViewHolder>() {
        override fun getItemCount(): Int = periods.size
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): RecyclerView.ViewHolder {
            val sv = ScrollView(parent.context).apply {
                layoutParams = RecyclerView.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
                setBackgroundColor(Color.WHITE)
            }
            return object : RecyclerView.ViewHolder(sv) {}
        }
        override fun onBindViewHolder(holder: RecyclerView.ViewHolder, position: Int) {
            val period = periods[position]
            val list = data[period].orEmpty()
            val sv = holder.itemView as ScrollView
            val content = LinearLayout(sv.context).apply {
                orientation = LinearLayout.VERTICAL; setPadding(dp(10), dp(8), dp(10), dp(8))
            }
            if (list.isEmpty()) {
                content.addView(TextView(sv.context).apply {
                    text = "暂无${period}选中记录"; textSize = 12f
                    setTextColor(Color.parseColor("#888888")); setPadding(0, dp(8), 0, dp(8))
                })
            } else {
                for (r in list.take(80)) content.addView(recordCard(r))
            }
            sv.removeAllViews(); sv.addView(content)
        }
    }

    /** 汇总各周期回溯 + 拟合数据 → 生成 prompt → 跳转聊天页 */
    private fun runCrossPeriodAnalysis() {
        setBusy(true, "🤖 汇总跨周期数据中...")
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val eng = getEngine()
                val sb = StringBuilder()

                sb.appendLine("请基于以下各周期量化策略的【历史回溯】与【拟合调优】数据，给出综合的交易策略建议：")
                sb.appendLine()
                sb.appendLine("## 一、各周期历史回溯结果（最近一次）")
                for (p in FIT_PERIODS) {
                    val items = db.strategyTradeBacktestDao().getByPeriod(p.key).take(5)
                    if (items.isEmpty()) {
                        sb.appendLine()
                        sb.appendLine("【${p.label}】暂无回溯数据（可先执行「📈 回溯」后重试）")
                        continue
                    }
                    sb.appendLine()
                    sb.appendLine("【${p.label}】回溯日期 ${items.first().tradeDate}：")
                    for (it in items) {
                        sb.appendLine("- ${it.strategyName}: 准确率 ${"%.1f".format(it.accuracy * 100)}% | 平均收益 ${"%.2f".format(it.avgReturn)}% | 信号 ${it.signalCount} 次 | 最大盈 ${"%.1f".format(it.maxGain)}% / 最大亏 ${"%.1f".format(it.maxLoss)}%")
                    }
                }

                sb.appendLine()
                sb.appendLine("## 二、各策略拟合调优最佳参数")
                var fittedCount = 0
                for (strategy in eng.getStrategies()) {
                    if (!eng.isEnabled(strategy.id)) continue
                    val params = db.strategyTradeFittingParamDao().getRecentByStrategy(strategy.id, 50)
                    if (params.isEmpty()) continue
                    fittedCount++
                    val best = params.maxByOrNull { it.accuracy }
                    sb.appendLine()
                    sb.appendLine("【${strategy.name}】共 ${params.size} 条拟合记录")
                    if (best != null) {
                        sb.appendLine("- 最佳: [${best.periodDays}日] 准确率 ${"%.2f".format(best.accuracy * 100)}% | 平均收益 ${"%.2f".format(best.avgReturn)}%")
                        if (best.paramJson.isNotBlank()) sb.appendLine("- 参数: ${best.paramJson.take(200)}")
                    }
                }
                if (fittedCount == 0) sb.appendLine("（暂无拟合数据）")

                sb.appendLine()
                sb.appendLine("请结合以上数据，从以下角度给出可执行建议：")
                sb.appendLine("1. 各周期（短/中/长）策略的有效性对比与取舍")
                sb.appendLine("2. 当前市场环境下建议的仓位配置与周期侧重")
                sb.appendLine("3. 需要注意的风险点与止损建议")
                sb.appendLine("4. 是否需要调整或停用某周期表现较差的策略")

                val prompt = sb.toString()
                withContext(Dispatchers.Main) {
                    setBusy(false, "✅ 已生成跨周期分析请求")
                    (activity as? MainActivity)?.switchToChatAndSend(prompt)
                }
            } catch (e: Exception) {
                Log.e(TAG, "跨周期分析失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    setBusy(false, "❌ 汇总失败: ${e.message?.take(40)}")
                    Toast.makeText(requireContext(), "跨周期分析失败: ${e.message?.take(40)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    /** 从库里读取各周期最近回溯结果，统一对比展示 */
    private fun refreshResults() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                val sb = StringBuilder()
                var anyData = false
                var accSum = 0.0; var accN = 0
                for (p in FIT_PERIODS) {
                    val items = db.strategyTradeBacktestDao().getByPeriod(p.key).take(4)
                    if (items.isEmpty()) continue
                    anyData = true
                    for (it in items) { accSum += it.accuracy; accN++ }
                    sb.appendLine("【${p.label}】${items.first().tradeDate}")
                    for (it in items) {
                        sb.appendLine("  ${it.strategyName}: 准确率 ${"%.1f".format(it.accuracy * 100)}% | 收益 ${"%.2f".format(it.avgReturn)}% | 信号 ${it.signalCount}")
                    }
                    sb.appendLine()
                }
                if (!anyData) {
                    sb.append("暂无回溯数据\n\n点击「📈 回溯」按周期执行历史回溯测试，结果将自动落库。")
                } else if (accN > 0) {
                    // 2026-10-15：整体成功率 = 各周期回溯平均准确率（统计成功率）
                    sb.insert(0, "整体成功率（平均准确率）：%.1f%%\n\n".format(accSum / accN * 100))
                }
                withContext(Dispatchers.Main) {
                    resultTv.text = sb.toString()
                }
            } catch (e: Exception) {
                Log.w(TAG, "刷新回溯结果失败: ${e.message}")
            }
        }
    }

    // ═══════════════ 辅助方法 ═══════════════
    private fun getEngine(): StrategyEngine {
        val ctx = requireContext().applicationContext
        StrategyEngineHolder.init(ctx)
        return StrategyEngineHolder.get()
    }

    private fun strategiesFor(p: PeriodInfo, eng: StrategyEngine): List<Strategy> =
        if (p.holdingPeriod != null) eng.getEnabledStrategiesByPeriod(p.holdingPeriod)
        else eng.getStrategies().filter { eng.isEnabled(it.id) }

    private fun setBusy(busy: Boolean, tip: String) {
        if (::statusTv.isInitialized) statusTv.text = if (busy) tip else ""
        if (::progressBar.isInitialized) progressBar.visibility = if (busy) View.VISIBLE else View.GONE
    }

    private fun showDialog(title: String, content: String) {
        val sv = ScrollView(requireContext())
        sv.addView(TextView(requireContext()).apply {
            text = content
            textSize = 11f
            setTextColor(Color.parseColor("#333333"))
            setPadding(16, 12, 16, 12)
            setLineSpacing(2f, 1.1f)
            setTypeface(Typeface.MONOSPACE)
        })
        AlertDialog.Builder(requireContext())
            .setTitle(title)
            .setView(sv)
            .setPositiveButton("确定", null)
            .show()
    }
}
