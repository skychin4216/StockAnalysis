package com.chin.stockanalysis.ui

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.util.Log
import android.view.Gravity
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.*
import android.widget.LinearLayout.LayoutParams
import androidx.activity.OnBackPressedCallback
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.news.NewsFactorEntity
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource
import com.chin.stockanalysis.stock.data.sources.SectorSubDivision
import com.chin.stockanalysis.stock.database.ChinaMarketTradingHours as A股TradingHours
import com.chin.stockanalysis.stock.database.StockDataCenter
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.agent.stock.StockAnalysisAgent
import com.chin.stockanalysis.strategy.backtest.PeriodDeepAnalysisRunner
import com.chin.stockanalysis.strategy.topology.xml.UseCaseExecution
import com.chin.stockanalysis.strategy.analysis.CandlePatternDetector
import com.chin.stockanalysis.strategy.analysis.MacdDivergenceAnalyzer
import com.chin.stockanalysis.strategy.analysis.MaConvergenceAnalyzer
import com.chin.stockanalysis.strategy.analysis.TrendPatternEngine
import com.chin.stockanalysis.strategy.data.InstitutionalRatingProvider
import com.chin.stockanalysis.strategy.data.MinuteTrendFetcher
import com.chin.stockanalysis.strategy.data.DividendScanner
import com.chin.stockanalysis.strategy.trade.FactorInsightFragment
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
import com.chin.stockanalysis.strategy.trade.ui.TechChartKit
import com.chin.stockanalysis.strategy.trade.ui.TrendMatchKit
import com.github.mikephil.charting.charts.CombinedChart
import com.chin.stockanalysis.ui.SafeCombinedChart
import com.github.mikephil.charting.components.XAxis
import com.github.mikephil.charting.components.YAxis
import com.github.mikephil.charting.components.MarkerView
import com.github.mikephil.charting.components.LimitLine
import com.github.mikephil.charting.charts.BarChart
import com.github.mikephil.charting.charts.BarLineChartBase
import com.github.mikephil.charting.charts.LineChart
import com.github.mikephil.charting.data.BarData
import com.github.mikephil.charting.data.BarDataSet
import com.github.mikephil.charting.data.BarEntry
import com.github.mikephil.charting.data.CandleData
import com.github.mikephil.charting.data.CandleDataSet
import com.github.mikephil.charting.data.CandleEntry
import com.github.mikephil.charting.data.LineData
import com.github.mikephil.charting.data.LineDataSet
import com.github.mikephil.charting.data.Entry
import com.github.mikephil.charting.data.CombinedData
import com.github.mikephil.charting.data.ScatterData
import com.github.mikephil.charting.data.ScatterDataSet
import com.github.mikephil.charting.highlight.Highlight
import com.github.mikephil.charting.listener.ChartTouchListener.ChartGesture
import com.github.mikephil.charting.listener.OnChartGestureListener
import com.github.mikephil.charting.utils.MPPointF
import androidx.recyclerview.widget.RecyclerView
import androidx.viewpager2.widget.ViewPager2
import kotlinx.coroutines.Job
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 股票详情页（v1.0 — 完整版）
 *
 * 展示内容：
 * 1. 股票头部：名称/代码/现价/涨跌幅/涨跌额
 * 2. 所属板块：板块标签 + 子板块标签
 * 3. 热度评分：从板块热度推算
 * 4. 行情数据：开盘/最高/最低/成交量/成交额/换手率/市值
 * 5. 五档盘口：买卖比 + 低吸评级（可选，需网络数据）
 * 6. 相似股票：同子板块的其他股票（优先主板）
 * 7. AI 综合分析：结合新闻因子 + 成交情况的综合分析
 */
class StockDetailFragment : Fragment() {

    companion object {
        private const val TAG = "StockDetailFragment"
        private const val ARG_STOCK_CODE = "stock_code"
        private const val ARG_STOCK_NAME = "stock_name"
        private const val ARG_STOCK_PRICE = "stock_price"
        private const val ARG_CHANGE_PCT = "change_pct"
        private const val ARG_SECTOR_NAME = "sector_name"
        private const val ARG_AUTO_EXPAND_AI = "auto_expand_ai"
        // 2026-11-13：从「工作台→持仓」跳转时携带的本仓分析（原表格「参数/备注」整合而来）
        private const val ARG_HOLD_OP = "hold_op"
        private const val ARG_HOLD_DISC = "hold_disc"
        private const val ARG_HOLD_BUY_DATE = "hold_buy_date"
        private const val ARG_HOLD_PNL = "hold_pnl"
        private const val ARG_HOLD_MAIN_COST = "hold_main_cost"
        private const val ARG_HOLD_TRAP_COST = "hold_trap_cost"
        private const val ARG_HOLD_BAND = "hold_band"
        private const val ARG_HOLD_QTY = "hold_qty"
        private const val ARG_HOLD_COST = "hold_cost"
        // 2026-11-13：原持仓表「参数」列（做T买卖区间/套牢%/VWAP/ATR 等）整合进本仓分析
        private const val ARG_HOLD_PARAM = "hold_param"

        fun newInstance(
            stockCode: String,
            stockName: String,
            price: Double = 0.0,
            changePct: Double = 0.0,
            sectorName: String = "",
            autoExpandAi: Boolean = true,
            holdOp: String? = null,
            holdDisc: String? = null,
            holdBuyDate: String? = null,
            holdPnl: Double = 0.0,
            holdMainCost: Double = 0.0,
            holdTrapCost: Double = Double.NaN,
            holdBand: String? = null,
            holdQty: Int = 0,
            holdCost: Double = 0.0,
            holdParam: String? = null
        ): StockDetailFragment {
            return StockDetailFragment().apply {
                arguments = Bundle().apply {
                    putString(ARG_STOCK_CODE, stockCode)
                    putString(ARG_STOCK_NAME, stockName)
                    putDouble(ARG_STOCK_PRICE, price)
                    putDouble(ARG_CHANGE_PCT, changePct)
                    putString(ARG_SECTOR_NAME, sectorName)
                    putBoolean(ARG_AUTO_EXPAND_AI, autoExpandAi)
                    putString(ARG_HOLD_OP, holdOp)
                    putString(ARG_HOLD_DISC, holdDisc)
                    putString(ARG_HOLD_BUY_DATE, holdBuyDate)
                    putDouble(ARG_HOLD_PNL, holdPnl)
                    putDouble(ARG_HOLD_MAIN_COST, holdMainCost)
                    putDouble(ARG_HOLD_TRAP_COST, holdTrapCost)
                    putString(ARG_HOLD_BAND, holdBand)
                    putInt(ARG_HOLD_QTY, holdQty)
                    putDouble(ARG_HOLD_COST, holdCost)
                    putString(ARG_HOLD_PARAM, holdParam)
                }
            }
        }

        /**
         * 构造打开 [StockDetailActivity] 的 Intent（独立 Activity 承载详情页，返回键 finish 回主界面）。
         * 参数与 [newInstance] 完全一致；arguments Bundle 经 Intent 透传给托管 Fragment。
         */
        fun buildIntent(
            ctx: Context,
            stockCode: String,
            stockName: String,
            price: Double = 0.0,
            changePct: Double = 0.0,
            sectorName: String = "",
            autoExpandAi: Boolean = true,
            holdOp: String? = null,
            holdDisc: String? = null,
            holdBuyDate: String? = null,
            holdPnl: Double = 0.0,
            holdMainCost: Double = 0.0,
            holdTrapCost: Double = Double.NaN,
            holdBand: String? = null,
            holdQty: Int = 0,
            holdCost: Double = 0.0,
            holdParam: String? = null
        ): android.content.Intent {
            val f = newInstance(
                stockCode, stockName, price, changePct, sectorName, autoExpandAi,
                holdOp, holdDisc, holdBuyDate, holdPnl, holdMainCost, holdTrapCost,
                holdBand, holdQty, holdCost, holdParam
            )
            return android.content.Intent(ctx, StockDetailActivity::class.java)
                .putExtra(StockDetailActivity.EXTRA_ARGS, f.arguments)
        }
    }

    private lateinit var root: LinearLayout
    private lateinit var contentContainer: LinearLayout
    private lateinit var contentScrollView: ScrollView
    private lateinit var loadingTv: TextView

    private var stockCode = ""
    private var stockName = ""
    private var initialPrice = 0.0
    private var initialChangePct = 0.0
    private var initialSector = ""
    private var autoExpandAi = true
    // 2026-11-13：本仓分析（从工作台持仓表跳转携带；为空则不显示该卡片）
    private var holdOp: String? = null
    private var holdDisc: String? = null
    private var holdBuyDate: String? = null
    private var holdPnl = 0.0
    private var holdMainCost = 0.0
    private var holdTrapCost = Double.NaN
    private var holdBand: String? = null
    private var holdQty = 0
    private var holdCost = 0.0
    private var holdParam: String? = null
    // 2026-11-13：实时价（行情到货后记录；本仓分析算浮盈 / 自取兜底用）
    private var lastPrice = 0.0
    // 2026-11-14：智能体决策矩阵用的估值（行情/因子回填；0=未取到）
    private var lastPe = 0.0
    private var lastPb = 0.0
    // 3a：header「当前市值」（行情加载后回填）
    private var lastMarketCap = 0.0
    // 2026-11-11：本地 DAG 深度分析报告（零 LLM），供 AI 综合分析注入量化上下文 / 失败兜底
    @Volatile private var localDagReport: String = ""
    // 2026-11-16：属性速览卡各异步数据（到货即回填 fillAttrBox）
    private var attrRating = ""
    private var attrFunds = ""
    // 2026-11-16：基准大盘环境（传统看上证 / 科技看创业板·科创50），共振卡顶部提示
    private var benchLine = ""
    private var attrYield = ""

    // K 线图时间范围状态
    private var allKlineSnaps: List<DailySnapshotEntity> = emptyList()
    // 2026-11-18 用户Q4：K线补数失败/数据陈旧提醒（渲染时显示在图顶部）
    private var klineStaleWarning: String = ""
    private var klineRangeDays = 250  // 2026-12-09 用户口径：默认显示近 1 年（原 90=3月）
    // 2026-11-13 用户口径：副图「指标信号」本身已含 量/MACD/RSI6/OBV/SKDJ/BIAS/BOLL 全部信号副图，
    // 其余单图页签属重复 → 只保留「指标信号」并默认显示。
    private val klineSubTabs = listOf("指标信号")
    private var klineSubMode = 0  // 默认 0=指标信号（K线+7信号副图，进页即见，用户认为最重要）；1=量 2=MACD 3=RSI 4=OBV 5=BB/WR 6=匹配趋势 7=SAR主图
    // 3c：当前 K 线可视根数（缩放后更新），决定 X 轴日期显示精度（长跨度显示「年-月」，放大显示「月-日」）
    private var curVisibleSpan = 90
    private var lastSubChart: BarLineChartBase<*>? = null
    private var klineIsIntraday = false  // true=当日分时模式（腾讯→东财双源）
    private var minuteLoading = false
    private var minuteCacheKey = ""
    private var minuteCache: MinuteTrendFetcher.MinuteResult? = null
    private lateinit var klineContentContainer: LinearLayout  // K线专用容器，按钮切换时只清空此容器
    private var klineTabIndex = 0  // 0=个股, 1=上证指数, 2=科创50, 3=创业板指
    private val klineTabLabels = arrayOf("个股", "上证", "科创", "创业")
    private val klineIndexCodes = arrayOf("", "sh000001", "sh000688", "sz399006")

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        arguments?.let {
            val rawCode = it.getString(ARG_STOCK_CODE, "")
            // 解析中文名称 → 代码（如 "兆易创新" → "603986"）
            val resolvedCode = com.chin.stockanalysis.ai.StockEntityExtractor.resolveSync(rawCode) ?: rawCode
            stockCode = StockAnalysisAgent.normalizeStockCode(resolvedCode)
            stockName = it.getString(ARG_STOCK_NAME, "")
            initialPrice = it.getDouble(ARG_STOCK_PRICE, 0.0)
            initialChangePct = it.getDouble(ARG_CHANGE_PCT, 0.0)
            initialSector = it.getString(ARG_SECTOR_NAME, "")
            autoExpandAi = it.getBoolean(ARG_AUTO_EXPAND_AI, true)
            holdOp = it.getString(ARG_HOLD_OP)
            holdDisc = it.getString(ARG_HOLD_DISC)
            holdBuyDate = it.getString(ARG_HOLD_BUY_DATE)
            holdPnl = it.getDouble(ARG_HOLD_PNL, 0.0)
            holdMainCost = it.getDouble(ARG_HOLD_MAIN_COST, 0.0)
            holdTrapCost = it.getDouble(ARG_HOLD_TRAP_COST, Double.NaN)
            holdBand = it.getString(ARG_HOLD_BAND)
            holdQty = it.getInt(ARG_HOLD_QTY, 0)
            holdCost = it.getDouble(ARG_HOLD_COST, 0.0)
            holdParam = it.getString(ARG_HOLD_PARAM)
        }
    }

    override fun onCreateView(inflater: LayoutInflater, c: ViewGroup?, b: Bundle?): View {
        root = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F6FA"))
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT)
        }

        // Header
        buildHeader()
        buildAiAnalysisSection()
        buildMarketStatusBar()
        buildMarketRiskBar()

        // Scroll content
        contentScrollView = ScrollView(requireContext()).apply {
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f)
        }
        contentContainer = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(12, 8, 12, 24)
        }

        // 2026-11-13：本仓分析卡片（从工作台持仓表跳转时置顶显示；原「参数/备注」两列整合而来）
        buildHoldCard()?.let { contentContainer.addView(it) }

        loadingTv = TextView(requireContext()).apply {
            text = "⏳ 加载中..."; textSize = 14f; setTextColor(Color.GRAY)
            setPadding(24, 24, 24, 24)
        }
        contentContainer.addView(loadingTv)

        // 2026-11-15 用户口径：详情页「一页全展示」，卡片顺序 = 行情(含所属板块) → K线/机构评级/基金持仓 →
        // 股息 → 因子打分 → 综合分析(本地DAG+LLM智能体，最下方)。
        // 依据：综合分析/因子耗时最长，放下方不挡前面的查看体验；K线/评级/持仓上移到所属板块下方。
        // 进页从上往下依次可见，不再互斥切换、不再需要点按钮才看得到。
        quoteHost = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        contentContainer.addView(quoteHost)

        // 2026-11-16 用户口径：属性速览（MA5.. / K线形态 / 基金持仓 / 机构评级 / 高息）放**卡片最上方、
        // 所属板块下方**——进页一眼看全，不必滚到 K线/评级/股息各卡里翻。异步数据到货后由
        // loadKlineAndRatings / buildDividendSection 回填 attrBox。
        // 2026-11-16 用户口径：所属板块并入属性速览一张卡，删去独立的"所属板块"标题行。
        // 卡内顺序 = 板块(含实时趋势) → MA/形态 → 评级 → 持仓 → 股息。
        attrBox = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        sectorHost = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        attrInfoBox = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        trendDetailHost = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        dividendHost = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        attrBox.addView(sectorHost)
        attrBox.addView(attrInfoBox)
        attrBox.addView(trendDetailHost)
        attrBox.addView(dividendHost)
        // 2026-11-16：属性速览改用指标信号同款深色卡片；高息详情也剪切进本卡，不再单独一张卡
        val attrCard = createDarkCard()
        attrCard.addView(createDarkCardTitle("属性速览（板块.MA.形态.评级.持仓.股息）"))
        attrCard.addView(attrBox)
        contentContainer.addView(attrCard)

        factorHost = FrameLayout(requireContext()).apply {
            id = View.generateViewId()
            layoutParams = FrameLayout.LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
        }
        val factorCard = createSectionCard()
        factorCard.addView(createSectionTitle("🧪 因子打分（近250日分位，下方为各因子分值与强弱）"))
        factorCard.addView(factorHost)

        // 🧠 综合分析（2026-11-14 用户口径）：本地 DAG 三周期打分（确定性，先出）
        //  + LLM 智能体（StockAnalysisAgent，语义补充，后出）合并为**一张卡**，避免两处结论互相打架。
        aiQuickHost = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        // 2026-11-25 用户要求：综合分析 与 LLM智能体补充 各自一张卡
        val aiResultCard = createSectionCard()
        aiResultCard.addView(createSectionTitle("🧠 综合分析（本地 DAG 三周期打分）"))
        aiResultCard.addView(aiResultContainer)
        val llmCard = createSectionCard()
        llmCard.addView(createSectionTitle("🤖 LLM 智能体补充（StockAnalysisAgent · 失败自动回落本地结论）"))
        llmCard.addView(aiQuickHost)

        // 2026-11-16：评级/持仓/股息摘要已并入上方属性速览卡，下方只保留 K线图，不再重复文字版
        val klineCard = createSectionCard()
        klineCard.addView(createSectionTitle("K线走势"))
        klineCard.addView(aiDetailContainer)
        contentContainer.addView(klineCard)

        // 2026-11-27 用户口径：Wave共振文字不单独成卡，移到上方「属性速览」卡内（attrBox）。
        // 用深色卡内文字色 #E8EAF6 + 小标题，风格与属性速览一致。
        val waveLocalBody = TextView(requireContext()).apply {
            tag = "wave_local_card"
            text = "Wave共振 + 六维波谷：计算中…"
            textSize = 11f
            // 级别标签用 Spannable 标红当前级（见 buildWaveCardText）
            setTextColor(Color.parseColor("#E8EAF6"))
            // 2026-11-29：与上方属性之间留白（去线改用空格），上8dp/下2dp
            setPadding(0, com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.dp(requireContext(), 8), 0, com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.dp(requireContext(), 2))
        }
        attrBox.addView(waveLocalBody)
        // 异步本机计算（不依赖 PC 推送）
        lifecycleScope.launch(kotlinx.coroutines.Dispatchers.IO) {
            val result = try {
                val dao = com.chin.stockanalysis.stock.database.StockDatabase
                    .getInstance(requireContext().applicationContext).dailySnapshotDao()
                val bars = com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
                    dao.getByCode(stockCode, 120).sortedBy { it.date })
                if (bars.size >= 80) {
                    val v = com.chin.stockanalysis.strategy.techsignal.WaveLocalEngine
                        .evaluate(requireContext().applicationContext, stockCode, bars)
                    buildWaveCardText(v)
                } else "⚠ 本机日线不足 ${bars.size}/80 根，联网补数后再判定"
            } catch (e: Exception) { "判定失败：${e.message}" }
            withContext(kotlinx.coroutines.Dispatchers.Main) {
                if (isAdded) waveLocalBody.text = result
            }
        }

        contentContainer.addView(factorCard)
        contentContainer.addView(aiResultCard)
        contentContainer.addView(llmCard)

        // 2026-11-25：所有卡片文字可复制（内容挂载完成后统一处理）
        enableTextSelect(contentContainer)
        contentScrollView.addView(contentContainer)
        root.addView(contentScrollView)
        root.addView(aiBtnRow)                        // 底部常驻「💬 向AI追问」


        // 加载数据
        loadDetailData()
        loadMarketRisk()
        buildDividendSection()

        // 因子片段内嵌：进页即自动算并渲染（传入固定代码，不再需要「查看因子」按钮）
        root.post {
            if (!isAdded || view == null) return@post
            val fm = childFragmentManager
            if (fm.findFragmentById(factorHost.id) == null) {
                fm.beginTransaction()
                    .replace(factorHost.id, FactorInsightFragment.newInstance(stockCode))
                    .commitAllowingStateLoss()
            }
        }

        // 2026-10-29：K线 + 机构评级一律进页加载（一页全展示，不再依赖展开开关）
        if (aiDetailContainer.childCount == 0) {
            loadKlineAndRatings()
        }

        // 2026-10-28 用户口径：进页即**自动**执行「体系深度分析」（原「🤖 深度分析」按钮的行为合并进来）
        if (autoExpandAi) {
            aiExpanded = true
            root.postDelayed({ runPeriodDeepAnalysis() }, 300L)
        }

        return root
    }

    /**
     * 2026-11-13：「本仓分析」卡片 —— 原工作台持仓表「参数 / 备注」两列的**整合版**，
     * 只保留对持仓决策真正有用的信息：持仓概况、浮盈亏、主力成本/套牢、纪律标记、操作建议。
     * 技术指标细节（MACD/RSI/BOLL/量比等）本页 K 线副图已完整呈现，此处不再重复。
     * 非持仓票（无 hold 参数）返回 null，不显示。
     */
    private fun buildHoldCard(): View? {
        val hasData = !holdOp.isNullOrBlank() || !holdBuyDate.isNullOrBlank() ||
                (!holdBand.isNullOrBlank() && holdBand != "—") || holdQty > 0
        if (!hasData) return null
        val card = createSectionCard()
        card.tag = "holdCard"
        card.addView(createSectionTitle("📦 本仓分析"))
        fun addLine(t: String, color: Int = 0xFF37474F.toInt(), bold: Boolean = false) {
            card.addView(TextView(requireContext()).apply {
                text = t; textSize = 12f; setTextColor(color)
                if (bold) setTypeface(null, Typeface.BOLD)
                setPadding(6, 4, 6, 2)
            })
        }
        val head = ArrayList<String>()
        if (holdQty > 0) head.add("持仓 ${holdQty}股")
        if (holdCost > 0) head.add("成本 ${"%.2f".format(holdCost)}")
        if (!holdBuyDate.isNullOrBlank()) head.add("入选日 $holdBuyDate")
        if (head.isNotEmpty()) addLine(head.joinToString(" · "))
        if (holdCost > 0) {
            val c = when {
                holdPnl > 0.01 -> 0xFFC62828.toInt()
                holdPnl < -0.01 -> 0xFF1B7A3D.toInt()
                else -> 0xFF37474F.toInt()
            }
            addLine("浮盈亏 %+.2f%%".format(holdPnl), c, bold = true)
        }
        val sub = ArrayList<String>()
        if (holdMainCost > 0) sub.add("主力成本 ${"%.2f".format(holdMainCost)}")
        if (!holdTrapCost.isNaN()) sub.add("套牢% ${"%.2f".format(holdTrapCost)}")
        if (!holdBand.isNullOrBlank() && holdBand != "—") sub.add("适宜度 $holdBand")
        if (sub.isNotEmpty()) addLine(sub.joinToString(" · "))
        if (!holdParam.isNullOrBlank()) addLine("📐 参数：$holdParam", 0xFF455A64.toInt())
        if (!holdDisc.isNullOrBlank()) addLine("⚠ 纪律：$holdDisc", 0xFFC62828.toInt(), bold = true)
        if (!holdOp.isNullOrBlank()) {
            card.addView(TextView(requireContext()).apply {
                text = "操作建议\n$holdOp"; textSize = 12.5f; setTextColor(0xFF263238.toInt())
                setTypeface(null, Typeface.BOLD)
                setPadding(6, 8, 6, 6)
            })
        }
        return card
    }

    /**
     * 2026-11-13 用户口径：原持仓表「参数 / 备注」两列删除后，有用信息统一在详情页「本仓分析」呈现。
     * 从自选/搜索/板块等入口进页时 bundle 不带本仓数据 —— 这里按代码自取一次实仓（real_positions），
     * 保证任何入口都能看到持仓成本、浮盈亏与备注（备注以「参数」行展示）。
     */
    private fun ensureHoldCard() {
        if (holdQty > 0 && holdCost > 0) return
        if (!this::contentContainer.isInitialized) return
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val bare = stockCode.replace(Regex("^[a-z]{2}"), "")
            val pos = runCatching {
                StockDatabase.getInstance(requireContext().applicationContext)
                    .realPositionDao().getAllActive()
                    .firstOrNull { it.stockCode.replace(Regex("^[a-z]{2}"), "") == bare }
            }.getOrNull() ?: return@launch
            withContext(Dispatchers.Main) {
                // 2026-11-18 审查修：旧版 && 逻辑错误——Fragment 已 detach 但 View 未 null 时不拦截，
            // 会在 onDestroyView 后操作已销毁视图。应为 ||（任一失效即退出）。
            if (!isAdded || view == null) return@withContext
                holdQty = pos.quantity
                holdCost = pos.avgBuyPrice
                holdBuyDate = pos.buyDate
                if (lastPrice > 0 && holdCost > 0) holdPnl = (lastPrice / holdCost - 1) * 100
                if (holdParam.isNullOrBlank() && pos.notes.isNotBlank() && !pos.notes.startsWith("SIMJSON::"))
                    holdParam = pos.notes.take(60)
                val card = buildHoldCard() ?: return@withContext
                contentContainer.removeView(contentContainer.findViewWithTag("holdCard"))
                contentContainer.addView(card, 0)
                contentContainer.requestLayout()
            }
        }
    }

    private fun buildHeader() {
        val headerCard = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(20, 36, 20, 16)
            elevation = 2f
        }

        // 标题行：名称 + 价格(小字靠右) + AI 按钮
        val titleRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        // 左侧：名称（左） + 价格（名称右边，小字）
        val namePriceCol = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
        }
        // 股票名称
        namePriceCol.addView(TextView(requireContext()).apply {
            text = stockName
            textSize = 20f; setTextColor(Color.parseColor("#1A1A2E"))
            setTypeface(null, Typeface.BOLD)
        })
        // 价格（名称右边，小字）
        namePriceCol.addView(TextView(requireContext()).apply {
            tag = "tvPrice"
            text = if (initialPrice > 0) " ¥${String.format("%.2f", initialPrice)}" else ""
            textSize = 12f; setTextColor(Color.parseColor("#E53935"))
            gravity = Gravity.CENTER_VERTICAL
            setPadding(8, 0, 0, 0)
        })
        // 涨跌幅（更小字）
        namePriceCol.addView(TextView(requireContext()).apply {
            tag = "tvChangePct"
            val sign = if (initialChangePct >= 0) "+" else ""
            text = if (initialChangePct != 0.0) " $sign${String.format("%.2f", initialChangePct)}%" else ""
            textSize = 10f; setTypeface(null, Typeface.BOLD)
            setTextColor(if (initialChangePct >= 0) Color.parseColor("#E53935") else Color.parseColor("#43A047"))
            gravity = Gravity.CENTER_VERTICAL
        })
        titleRow.addView(namePriceCol)

        // 2026-10-28 用户口径：删除右上角可折叠的「🤖 AI分析」控件
        // （AI 区进页即展开并自动跑体系深度分析，不再需要手动折叠开关）
        headerCard.addView(titleRow)

        // 代码 + 板块标签行
        val codeSectorRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 4, 0, 0)
            tag = "codeSectorRow"
        }
        codeSectorRow.addView(TextView(requireContext()).apply {
            text = stockCode.takeLast(6)
            textSize = 11f; setTextColor(Color.parseColor("#999999"))
        })
        // 板块标签
        if (initialSector.isNotEmpty()) {
            codeSectorRow.addView(createTagChip(initialSector, "#1565C0"))
        }
        // 3a：所属板块右侧显示「当前市值」（行情加载后回填）
        addCapLabel(codeSectorRow)
        headerCard.addView(codeSectorRow)

        root.addView(headerCard)
    }



    private fun buildMarketStatusBar() {
        val statusBar = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(12, 4, 12, 4)
            setBackgroundColor(Color.parseColor("#FFF3E0"))
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
            tag = "statusBar"
        }
        val statusText = A股TradingHours.获取状态摘要()
        statusBar.addView(TextView(requireContext()).apply {
            text = statusText
            textSize = 10f; setTextColor(Color.parseColor("#E65100"))
            maxLines = 2
        })
        root.addView(statusBar)
    }

    /** 大盘风险提示条（初始隐藏，加载数据后显示） */
    private fun buildMarketRiskBar() {
        val riskBar = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(12, 4, 12, 4)
            setBackgroundColor(Color.parseColor("#FFEBEE"))
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
            visibility = View.GONE  // 初始隐藏
            tag = "marketRiskBar"
        }
        val riskTv = TextView(requireContext()).apply {
            text = ""
            textSize = 10f; setTextColor(Color.parseColor("#C62828"))
            tag = "marketRiskTv"
        }
        riskBar.addView(riskTv)
        root.addView(riskBar)
    }

    /** 加载大盘风险状态（异步，不阻塞 UI） */
    private fun loadMarketRisk() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val report = com.chin.stockanalysis.strategy.market.MarketAnalyzer.analyze(
                    requireContext().applicationContext, emptyList()
                )
                val trend = report.trend
                val sellType = report.sellType

                val msg = buildString {
                    when (trend.direction) {
                        "BEARISH" -> {
                            append("⚠️ 大盘下行（强度${trend.strength}/100）")
                            if (sellType.sellType == "INSTITUTIONAL_EXIT") append(" | 主力撤资中")
                            else if (sellType.sellType == "QUANT_CRASH") append(" | 量化砸盘")
                            append(" — 建议降低仓位，关注防御板块")
                        }
                        "OSCILLATION" -> {
                            if (trend.strength > 40) append("⚡ 大盘震荡加剧（强度${trend.strength}） — 控制仓位")
                            else append("📊 大盘震荡（强度${trend.strength}） — 轻仓操作")
                        }
                        else -> return@launch // BULLISH 不显示风险条
                    }
                }

                withContext(Dispatchers.Main) {
                    val riskBar = root.findViewWithTag<LinearLayout>("marketRiskBar")
                    val riskTv = root.findViewWithTag<TextView>("marketRiskTv")
                    if (riskBar != null && riskTv != null) {
                        riskTv.text = msg
                        riskBar.visibility = View.VISIBLE
                        // 根据风险等级设置背景色
                        riskBar.setBackgroundColor(when (trend.direction) {
                            "BEARISH" -> Color.parseColor("#FFCDD2")
                            else -> Color.parseColor("#FFF3E0")
                        })
                    }
                }
            } catch (_: Exception) {
                // 大盘风险加载失败不影响页面
            }
        }
    }

    /** 动态更新 header 中的板块标签（loadDetailData 获取板块后回调） */
    private fun updateHeaderSectorTags(sectors: List<String>, subSector: String) {
        val codeSectorRow = root.findViewWithTag<LinearLayout>("codeSectorRow")
            ?: return
        // 移除旧板块标签（保留第一个 TextView 即股票代码）
        while (codeSectorRow.childCount > 1) {
            codeSectorRow.removeViewAt(codeSectorRow.childCount - 1)
        }
        // 添加新板块标签（2026-11-16：过滤纯英文/拼音板块代码）
        if (isDisplaySector(subSector)) {
            codeSectorRow.addView(createTagChip(subSector, "#E65100"))
        }
        for (sector in sectors.filter { isDisplaySector(it) }.take(2)) {
            if (sector != subSector) {
                codeSectorRow.addView(createTagChip(sector, "#1565C0"))
            }
        }
        // 3a：板块标签重建后，重新追加「当前市值」（清空时被一并移除）
        addCapLabel(codeSectorRow)
    }

    /** 3a：所属板块右侧的「当前市值」小标签（随行情数据回填）。 */
    private fun addCapLabel(row: LinearLayout) {
        row.addView(TextView(requireContext()).apply {
            tag = "capTv"
            text = capText()
            textSize = 10f
            setTextColor(Color.parseColor("#607D8B"))
            setPadding((6 * resources.displayMetrics.density).toInt(), 0, 0, 0)
        })
    }

    private fun capText(): String =
        if (lastMarketCap > 0) "市值 ${String.format("%.0f", lastMarketCap)}亿" else "市值 —"

    /** 板块名是否值得展示：过滤纯英文/拼音代码（如 noferro / nonferrous_metals）与占位词。 */
    private fun isDisplaySector(s: String): Boolean {
        val t = s.trim()
        if (t.isEmpty() || t == "-" || t == "其他" || t.equals("null", true)) return false
        return t.any { it.code in 0x4E00..0x9FFF }   // 至少含一个汉字
    }

    // ── AI 分析展开区域 ──
    private var aiExpanded = false
    private var aiContentAdded = false
    private lateinit var aiDetailContainer: LinearLayout  // K线+机构评级
    private lateinit var aiDetailScrollView: View          // 2026-10-29：改为容器本身（不再独占整屏）
    private lateinit var aiResultContainer: LinearLayout   // AI Agent 分析结果
    private lateinit var aiResultScrollView: View           // 同上
    private lateinit var aiBtnRow: LinearLayout             // 底部「向AI追问」按钮行（常驻 root 底部）

    // ── 2026-10-29 一页全展示：主滚动流固定分区顺序 行情 → 因子 → 股息 → AI → K线 ──
    private lateinit var quoteHost: LinearLayout     // 行情/相似/新闻
    private lateinit var attrBox: LinearLayout       // 2026-11-16：属性速览合并卡（板块+MA+形态+评级+持仓+股息）
    private lateinit var sectorHost: LinearLayout    // 卡内"板块"区（原独立所属板块卡的内容）
    private lateinit var attrInfoBox: LinearLayout   // 卡内"MA/评级/持仓/股息"文字区
    private lateinit var trendDetailHost: LinearLayout // 卡内"趋势研判/BOLL·WR"区（原散落在 K线副图下方）
    private lateinit var factorHost: FrameLayout     // 因子画像（内嵌 FactorInsightFragment）
    private lateinit var dividendHost: LinearLayout  // 股息/高息属性
    private lateinit var aiQuickHost: LinearLayout   // AI 综合分析

    private fun buildAiAnalysisSection() {
        // 2026-10-29 用户口径：详情页「一页全展示」—— K线/机构评级、AI 分析结果不再各自独占整屏
        // （原来是三个 weight=1f 的 ScrollView 互斥切换，必须点按钮才看得到），
        // 现在都并入主滚动流 contentContainer，进页从上往下依次可见：行情 → 因子 → 股息 → AI → K线。
        val ctx = requireContext()
        aiDetailContainer = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 0, 0, 8)
            tag = "aiDetailContainer"
        }
        aiDetailScrollView = aiDetailContainer

        aiResultContainer = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 0, 0, 8)
            tag = "aiResultContainer"
        }
        aiResultScrollView = aiResultContainer

        // 底部按钮行：仅保留「💬 向AI追问」
        // 2026-10-28 用户口径：原「🤖 深度分析」按钮删除 —— 同一套体系深度分析改为进页自动执行
        val btnRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            setPadding(0, 6, 0, 6)
            setBackgroundColor(Color.WHITE)
            elevation = 3f
            tag = "aiBtnRow"
        }
        btnRow.addView(Button(requireContext()).apply {
            text = "💬 向AI追问"
            textSize = 9f; setTextColor(Color.parseColor("#1565C0"))
            setBackgroundColor(Color.parseColor("#E3F2FD"))
            setPadding(12, 4, 12, 4)
            minimumHeight = 0; minHeight = 0
            setOnClickListener {
                val today = java.time.LocalDate.now()
                val msg = "请使用【最新交易日（${today}）的实时行情数据】，详细分析股票 $stockName($stockCode) 的投资价值，包括：\n" +
                    "1. 基本面分析（财报、估值、业绩）\n" +
                    "2. 技术面分析（K线走势、支撑阻力位）\n" +
                    "3. 资金面分析（主力资金流向、机构动态）\n" +
                    "4. 风险评估与投资建议\n" +
                    "请严格基于实时数据分析，不要使用训练数据中的旧价格。"
                // 2026-12-17：详情页面现在是独立 StockDetailActivity（原来强转 MainActivity
                // 永远为 null → 按钮点了没反应的 bug）。改为直接弹 AI 对话弹窗，带股票上下文。
                val act = activity as? androidx.fragment.app.FragmentActivity
                if (act != null) {
                    com.chin.stockanalysis.ui.AiChatLauncher.open(act, msg)
                }
            }
        })
        // 2026-10-29：按钮行不在此挂载，由 onCreateView 统一 add 到 root 底部（常驻，页面滚动不动）
        aiBtnRow = btnRow
    }

    /**
     * 2026-11-16：属性速览卡（所属板块下方）——一进页就看全 MA / K线形态 / 机构评级 / 基金持仓 / 高息。
     * 异步数据到货后由 loadKlineAndRatings / buildDividendSection 调用本函数回填。
     */
    private fun fillAttrBox() {
        if (!this::attrBox.isInitialized || !isAdded) return
        val snaps = allKlineSnaps
        fun ma(k: Int): Double = if (snaps.size >= k) snaps.takeLast(k).map { it.close }.average() else Double.NaN
        val last = snaps.lastOrNull()?.close ?: initialPrice
        val ma5 = ma(5); val ma10 = ma(10); val ma20 = ma(20); val ma60 = ma(60)
        val maLine = if (ma5.isNaN()) "MA —（本机日线不足）" else {
            val arr = StringBuilder("MA5 ${"%.2f".format(ma5)} / MA10 ${"%.2f".format(ma10)} / MA20 ${"%.2f".format(ma20)} / MA60 ${"%.2f".format(ma60)}")
            val shape = when {
                ma5 > ma10 && ma10 > ma20 && ma20 > ma60 -> "多头排列"
                ma5 < ma10 && ma10 < ma20 && ma20 < ma60 -> "空头排列"
                last > ma20 && ma20 >= ma60 -> "站上MA20"
                last < ma20 && ma20 < ma60 -> "MA20下方"
                else -> "均线纠缠"
            }
            arr.append("  · $shape")
            arr.toString()
        }
        // 2026-11-16：🧧 高息摘要行删除（股息详情已并入下方 dividendHost，避免同一卡里重复）；
        // 顶部先给「市值」——比英文板块代码更有用。
        val capLine = if (lastMarketCap > 0) "市值 %.0f亿".format(lastMarketCap) else "市值 —（未取到实时）"
        val rows = listOf(
            capLine,
            maLine,
            if (attrRating.isNotBlank()) "🏦 $attrRating" else "🏦 机构评级 —（加载中/无覆盖）",
            if (attrFunds.isNotBlank()) "💰 $attrFunds" else "💰 基金持仓 —（加载中/未收录）"
        )
        withContextMainIfNeeded {
            attrInfoBox.removeAllViews()
            for (line in rows) attrInfoBox.addView(TextView(requireContext()).apply {
                text = line; textSize = 11f; setTextColor(Color.parseColor("#E0E0E0")); setPadding(4, 2, 4, 2)
            })
        }
    }

    private inline fun withContextMainIfNeeded(crossinline block: () -> Unit) {
        if (android.os.Looper.myLooper() == android.os.Looper.getMainLooper()) block()
        else requireActivity().runOnUiThread { block() }
    }

    /** 高息详情：2026-11-16 并入属性速览卡，不再单独建卡/标题 */
    private fun buildDividendSection() {
        val tv = TextView(requireContext()).apply {
            text = "⏳ 股息数据载入中..."
            textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
            setPadding(4, 2, 4, 2)
        }
        dividendHost.addView(tv)

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val bare = stockCode.takeLast(6)
                val sector = DividendScanner.sectorOf(bare)
                var price = initialPrice
                if (price <= 0.0) {
                    price = StockDatabase.getInstance(requireContext())
                        .dailySnapshotDao().getByCode(stockCode, 5)
                        .maxByOrNull { it.date }?.close ?: 0.0
                }
                // 优先取「💰高息」页已算好的缓存（dividend_local.json，同源），
                // 避免详情页单独联网失败而显示「—」；取不到再回退到实时 fetchDividends。
                val localRow = DividendScanner.localRow(requireContext(), bare)
                val yld = localRow?.optDouble("div_yield")?.takeIf { it > 0 }
                    ?: if (price > 0) DividendScanner.yieldOf(requireContext(), bare, price) else null
                attrYield = yld?.let { "股息率 %.2f%%".format(it) } ?: "无派息记录"
                val pe = StockDatabase.getInstance(requireContext())
                    .dailySnapshotDao().getByCode(stockCode, 5)
                    .maxByOrNull { it.date }?.pe ?: 0.0
                val payout = localRow?.optDouble("payout")?.takeIf { it > 0 }
                    ?: (if (yld != null && pe > 0.0) yld * pe else null)
                val lines = mutableListOf<CharSequence>()
                lines.add("高息池: " + (sector?.let { "是 · $it（周期/高息池）" } ?: "否（不在股息池）"))
                lines.add("股息率: " + (yld?.let { String.format("%.2f%%", it) } ?: "—（无近一年派息或数据缺失）"))
                val divFinRatio = com.chin.stockanalysis.util.LongValueTable.ratioOf(requireContext(), bare)
                lines.add("股息分红投资比: " + com.chin.stockanalysis.util.LongValueTable.label(divFinRatio))
                lines.add(
                    if (payout != null && payout > 0.0)
                        String.format("派息率: %.0f%%（股息率×PE 估算）", payout)
                    else "派息率: —（缺 PE 或派息数据）"
                )
                // 2026-11-29 用户口径：等级统一 [分类枚举]+当前标红（去emoji）
                val yldLevel = when {
                    yld == null -> "无派息"
                    yld >= 5.0 -> "高息"
                    yld >= 3.0 -> "中高息"
                    else -> "低息"
                }
                lines.add(android.text.SpannableStringBuilder("  股息档位 ").append(
                    com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.gradeBadge(listOf("高息", "中高息", "低息", "无派息"), yldLevel)).append(
                    "  ").append(when {
                        yld == null -> "不适用分红填权逻辑，按趋势/题材口径交易"
                        yld >= 5.0 -> "类债属性强，跌下来是机会，可股息+价差双吃"
                        yld >= 3.0 -> "可做防守仓位，注意填权/贴权"
                        else -> "股息不构成安全垫，按趋势口径交易"
                    }))
                if (localRow != null) {
                    val grade = localRow.optString("grade", "")
                    val state = localRow.optString("state", "")
                    if (grade.isNotBlank()) {
                        val gb = android.text.SpannableStringBuilder("  高息评级 ")
                        gb.append(com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.gradeBadge(listOf("S", "A", "B", "C"), grade))
                        gb.append("  $grade" + if (state.isNotBlank()) " · $state" else "")
                        lines.add(gb)
                    }
                }
                withContext(Dispatchers.Main) {
                    val joined = android.text.SpannableStringBuilder()
                    lines.forEachIndexed { idx, line ->
                        if (idx > 0) joined.append("\n")
                        joined.append(line)
                    }
                    tv.text = joined
                    tv.setTextColor(Color.parseColor("#CFD8DC"))
                    tv.setLineSpacing(3f, 1f)
                }
                fillAttrBox()   // 高息到货，速览卡再刷一次
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    tv.text = "股息数据载入失败: ${e.message}"
                    tv.setTextColor(Color.parseColor("#EF9A9A"))
                }
            }
        }
    }

    /** 构建真正的 K 线图表（CombinedChart = K线 + 均线 + 坐标轴） */
    private fun buildCandleStickChart(
        snaps: List<DailySnapshotEntity>,
        sarOverlay: Boolean = false,
        bollOverlay: Boolean = false,
        onViewport: ((low: Float, high: Float) -> Unit)? = null
    ): CombinedChart {
        val chart = SafeCombinedChart(requireContext())
        chart.layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpToPx(280))
        chart.setBackgroundColor(Color.WHITE)
        chart.description.isEnabled = false
        chart.legend.isEnabled = true
        chart.legend.textSize = 9f
        chart.legend.textColor = Color.parseColor("#666666")
        chart.setScaleEnabled(true)
        chart.setPinchZoom(true)       // 双指缩放
        chart.setDragEnabled(true)     // 拖动平移
        chart.setDoubleTapToZoomEnabled(true)  // 双击缩放
        chart.setHighlightPerTapEnabled(true)  // 点击高亮
        chart.setHighlightPerDragEnabled(true) // 拖动时持续显示十字光标
        chart.setVisibleXRangeMaximum(250f)  // 最多可见 250 根（1年）
        chart.setVisibleXRangeMinimum(15f)   // 最少可见 15 根，防止过度放大
        val drawOrder = arrayListOf(
            CombinedChart.DrawOrder.CANDLE,
            CombinedChart.DrawOrder.LINE
        )
        if (sarOverlay) drawOrder.add(CombinedChart.DrawOrder.SCATTER)
        chart.drawOrder = drawOrder.toTypedArray()
        // 定位到最新数据（右侧）
        if (snaps.size > 60) {
            chart.moveViewToX((snaps.size - 60).toFloat())
        } else {
            chart.moveViewToX(0f)
        }

        // 数据（显示层压平复权离群尖峰：除权日未复权会导致「两根高高的蜡烛」；
        // 以局部中位数(±5根窗口)为参考，单根收盘偏离 >50% 视为离群，压成贴近中位数的扁蜡烛，
        // 仅影响显示，不改动底层数据库）
        val closesAll = snaps.map { it.close.toDouble() }
        val entries = ArrayList<CandleEntry>()
        for (i in snaps.indices) {
            val s = snaps[i]
            val od = s.open.toDouble(); val hd = s.high.toDouble(); val ld = s.low.toDouble(); val cd = s.close.toDouble()
            val from = kotlin.math.max(0, i - 5); val to = kotlin.math.min(snaps.size, i + 6)
            val w = closesAll.subList(from, to).sorted()
            val med = w[w.size / 2]
            // 2026-11-19 修「平安银行日K刻度1000」：除 close 离群外，high/low 单根尖峰
            // （补数把成交量/错价写成 high）同样要压平，否则高上影把 Y 轴撑爆。
            val outlier = med > 0 && (
                kotlin.math.abs(cd - med) / med > 0.5 ||
                hd > med * 2.0 || (ld > 0 && ld < med * 0.5))
            val (o, h, l, c) = if (outlier) {
                val hi = kotlin.math.min(hd, med * 1.1); val lo = kotlin.math.max(ld, med * 0.9)
                listOf(med, kotlin.math.max(med, hi), kotlin.math.min(med, lo), med)
            } else listOf(od, hd, ld, cd)
            entries.add(CandleEntry(i.toFloat(), h.toFloat(), l.toFloat(), o.toFloat(), c.toFloat()))
        }
        val candleDataSet = CandleDataSet(entries, "K线").apply {
            color = Color.parseColor("#333333")
            shadowColor = Color.parseColor("#999999")
            shadowWidth = 1f
            increasingPaintStyle = android.graphics.Paint.Style.FILL
            decreasingPaintStyle = android.graphics.Paint.Style.FILL
            increasingColor = Color.parseColor("#E53935")  // 涨红
            decreasingColor = Color.parseColor("#43A047")  // 跌绿
            valueTextSize = 9f
            isHighlightEnabled = true
            setDrawValues(false)
            // 十字光标：虚线
            setDrawHighlightIndicators(true)
            setHighLightColor(Color.parseColor("#999999"))
            setHighlightLineWidth(1f)
            enableDashedHighlightLine(8f, 4f, 0f)  // 虚线：实线8px 间隙4px
        }

        // 均线计算
        val closes = snaps.map { it.close }
        val lineData = LineData()

        // MA5 均线
        val ma5Entries = calcMA(closes, 5, snaps)
        if (ma5Entries.isNotEmpty()) {
            lineData.addDataSet(LineDataSet(ma5Entries, "MA5").apply {
                color = Color.parseColor("#FF9800")
                lineWidth = 1.2f
                setDrawCircles(false)
                setDrawValues(false)
                isHighlightEnabled = false
            })
        }

        // MA10 均线
        val ma10Entries = calcMA(closes, 10, snaps)
        if (ma10Entries.isNotEmpty()) {
            lineData.addDataSet(LineDataSet(ma10Entries, "MA10").apply {
                color = Color.parseColor("#2196F3")
                lineWidth = 1.2f
                setDrawCircles(false)
                setDrawValues(false)
                isHighlightEnabled = false
            })
        }

        // MA20 均线
        val ma20Entries = calcMA(closes, 20, snaps)
        if (ma20Entries.isNotEmpty()) {
            lineData.addDataSet(LineDataSet(ma20Entries, "MA20").apply {
                color = Color.parseColor("#9C27B0")
                lineWidth = 1.2f
                setDrawCircles(false)
                setDrawValues(false)
                isHighlightEnabled = false
            })
        }

        // BOLL 主图叠加（BB/WR、主图 页签时开启）：上/中/下三轨
        if (bollOverlay) {
            val bUp = ArrayList<Entry>(); val bMid = ArrayList<Entry>(); val bLow = ArrayList<Entry>()
            for (i in 19 until snaps.size) {
                var sum = 0.0; for (j in i - 19..i) sum += closes[j]; val m = sum / 20.0
                var vv = 0.0; for (j in i - 19..i) vv += (closes[j] - m) * (closes[j] - m)
                val sd = kotlin.math.sqrt(vv / 20.0)
                bUp.add(Entry(i.toFloat(), (m + 2 * sd).toFloat()))
                bMid.add(Entry(i.toFloat(), m.toFloat()))
                bLow.add(Entry(i.toFloat(), (m - 2 * sd).toFloat()))
            }
            if (bMid.isNotEmpty()) {
                lineData.addDataSet(LineDataSet(bUp, "BOLL上").apply {
                    color = Color.parseColor("#E57373"); lineWidth = 1f; setDrawCircles(false); setDrawValues(false); isHighlightEnabled = false
                })
                lineData.addDataSet(LineDataSet(bMid, "BOLL中").apply {
                    color = Color.parseColor("#BDBDBD"); lineWidth = 1f; setDrawCircles(false); setDrawValues(false); isHighlightEnabled = false
                })
                lineData.addDataSet(LineDataSet(bLow, "BOLL下").apply {
                    color = Color.parseColor("#81C784"); lineWidth = 1f; setDrawCircles(false); setDrawValues(false); isHighlightEnabled = false
                })
            }
        }

        // 组合数据：K线 + 均线 + （可选）SAR
        val combinedData = com.github.mikephil.charting.data.CombinedData()
        combinedData.setData(CandleData(candleDataSet))
        combinedData.setData(lineData)

        // SAR 主图叠加：青点=上升SAR（看多），橙点=下降SAR（看空）
        if (sarOverlay) {
            val sar = computeSar(snaps)
            val pts = ArrayList<Entry>()
            val cols = ArrayList<Int>()
            for (i in snaps.indices) {
                val v = sar[i].second
                if (v.isNaN()) continue
                pts.add(Entry(i.toFloat(), v.toFloat()))
                cols.add(if (sar[i].first) Color.parseColor("#00BFA5") else Color.parseColor("#FF7043"))
            }
            if (pts.isNotEmpty()) {
                val scatter = ScatterDataSet(pts, "SAR").apply {
                    setColors(cols)
                    setDrawValues(false)
                    isHighlightEnabled = false
                    scatterShapeSize = 11f
                }
                combinedData.setData(ScatterData(scatter))
            }
        }
        chart.data = combinedData

        // X 轴：日期
        chart.xAxis.apply {
            position = XAxis.XAxisPosition.BOTTOM
            // X轴=K线下标，日期经由 formatter 翻译。刻度密度不在这里写死，
            // 由 refreshXAxisDensity() 按"可视根数"动态重算：90~250(乃至500)根时
            // 约"一个月(22根)一个日期刻度"，缩放/平移结束再按当前窗口重算，避免挤成一团。
            textSize = 9f
            textColor = Color.parseColor("#999999")
            setDrawGridLines(false)
            setAvoidFirstLastClipping(true)
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val idx = value.toInt()
                    if (idx !in snaps.indices) return ""
                    val full = snaps[idx].date            // yyyy-MM-dd
                    // 3c：跨度大→「年-月」(带年份防混淆)；放大后→「月-日」(更细)
                    return if (curVisibleSpan >= 180) full.substring(2, 7) else full.takeLast(5)
                }
            }
        }

        // Y 轴
        chart.axisLeft.apply {
            textSize = 9f
            textColor = Color.parseColor("#999999")
            setDrawGridLines(true)
            gridColor = Color.parseColor("#EEEEEE")
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String =
                    "%.2f".format(value)
            }
        }
        chart.axisRight.isEnabled = false

        // ── 十字光标弹窗（点击/拖动时显示日期+开高低收） ──
        val marker = object : MarkerView(requireContext(), android.R.layout.simple_list_item_1) {
            private val tv: TextView = findViewById(android.R.id.text1)
            private val dp = resources.displayMetrics.density

            init {
                tv.apply {
                    textSize = 9f
                    setTextColor(Color.parseColor("#FFFFFF"))
                    setBackgroundColor(Color.parseColor("#CC333333"))
                    setPadding((8 * dp).toInt(), (4 * dp).toInt(), (8 * dp).toInt(), (4 * dp).toInt())
                }
            }

            override fun refreshContent(e: Entry?, highlight: Highlight?) {
                if (e is CandleEntry) {
                    val idx = e.x.toInt()
                    val snap = if (idx in snaps.indices) snaps[idx] else null
                    val date = snap?.date?.takeLast(5) ?: ""
                    val change = if (snap != null && snap.open != 0.0) {
                        val pct = (snap.close - snap.open) / snap.open * 100
                        val sign = if (pct >= 0) "+" else ""
                        " $sign${"%.2f".format(pct)}%"
                    } else ""
                    tv.text = "$date\n开${"%.2f".format(e.open)} 高${"%.2f".format(e.high)}\n低${"%.2f".format(e.low)} 收${"%.2f".format(e.close)}$change"
                } else if (e != null) {
                    tv.text = "%.2f".format(e.y)
                }
                super.refreshContent(e, highlight)
            }

            override fun getOffset(): MPPointF {
                // 弹窗显示在触摸点上方居中
                return MPPointF.getInstance(-(width / 2f), -(height + 6 * dp))
            }

            override fun getOffsetForDrawingAtPoint(posX: Float, posY: Float): MPPointF {
                val offset = getOffset()
                // 如果弹窗超出右边界，向左偏移
                val adjustedX = when {
                    posX + offset.x + width > chart.width -> -(posX + width - chart.width + 4 * dp)
                    posX + offset.x < 0 -> -posX + 4 * dp
                    else -> offset.x
                }
                // 如果弹窗超出顶部，改为显示在下方
                val adjustedY = if (posY + offset.y < 0) 6 * dp else offset.y
                return MPPointF.getInstance(adjustedX, adjustedY)
            }
        }
        chart.marker = marker

        // 2026-12-09 用户口径：主 K 线放大后「很难恢复原始大小」→ **连续 3 次缩小手势即回全图**。
        // （指标信号卡走 TechChartKit.installElasticPan，同一口径：连续 3 次往全图方向捏）
        var lastScaleX = 1f
        var zoomOutCount = 0
        // 缩放/拖动结束，按当前可视K线根数重算 X 轴日期刻度密度
        chart.setOnChartGestureListener(object : OnChartGestureListener {
            override fun onChartGestureStart(e: MotionEvent?, lastPerformedGesture: ChartGesture?) {}
            override fun onChartGestureEnd(e: MotionEvent?, lastPerformedGesture: ChartGesture?) {
                val sx = chart.viewPortHandler.scaleX
                if (sx < lastScaleX - 0.01f) {
                    zoomOutCount++
                    if (zoomOutCount >= 3) {
                        zoomOutCount = 0
                        chart.fitScreen()       // 回到默认可视范围（当前范围=250 根≈1 年）
                        android.widget.Toast.makeText(requireContext(), "已恢复全图",
                            android.widget.Toast.LENGTH_SHORT).show()
                    }
                } else if (sx > lastScaleX + 0.01f) {
                    zoomOutCount = 0
                }
                lastScaleX = chart.viewPortHandler.scaleX
                refreshXAxisDensity(chart, snaps)
                onViewport?.invoke(chart.lowestVisibleX, chart.highestVisibleX)
                refitKlineY(chart, snaps)
            }
            override fun onChartLongPressed(e: MotionEvent?) {}
            override fun onChartDoubleTapped(e: MotionEvent?) {}
            override fun onChartSingleTapped(e: MotionEvent?) {}
            override fun onChartFling(e1: MotionEvent?, e2: MotionEvent?, vx: Float, vy: Float) {}
            override fun onChartScale(e: MotionEvent?, scaleX: Float, scaleY: Float) {}
            override fun onChartTranslate(e: MotionEvent?, dx: Float, dy: Float) {}
        })
        // 首次布局完成后按默认可视范围（最右 60 根）设置一次刻度，并让 Y 轴贴合该窗口
        chart.post {
            refreshXAxisDensity(chart, snaps)
            refitKlineY(chart, snaps)
        }

        chart.invalidate()
        return chart
    }

    /**
     * X 轴日期刻度抽稀：按当前可视K线根数选"每 N 根一个日期"。
     * 可视 ≥90 根时约一个月(22个交易日)一标；可视根数越少步长越小，
     * 保证任意缩放下刻度不重叠、不糊成一团。
     */
    private fun refreshXAxisDensity(chart: CombinedChart, snaps: List<DailySnapshotEntity>) {
        val low = chart.lowestVisibleX
        val high = chart.highestVisibleX
        val visible = ((high - low + 1f).coerceIn(1f, snaps.size.toFloat())).toInt()
        curVisibleSpan = visible  // 3c：供 X 轴日期 formatter 决定「年-月 / 月-日」
        val step = when {
            visible >= 90 -> 22   // 3月/6月/1年/全部：约一月一根（90根≈4个、250根≈11个刻度）
            visible >= 45 -> 10
            visible >= 24 -> 5
            visible >= 12 -> 2
            else -> 1
        }
        chart.xAxis.apply {
            granularity = step.toFloat()
            setLabelCount((visible / step).coerceIn(2, 12), false)
        }
        chart.invalidate()
    }

    /**
     * 2026-11-19 自愈：清除 daily_snapshot 里「指数/个股串码」脏数据。
     * 典型：上证指数(sh000001, ~3600) 误写成平安银行(sz000001, ~12)，
     * 单根 high/low 暴增会把整个 Y 轴撑到 1000+。判据：某根 close 偏离邻近
     * (前后各3根中位) 8 倍以上 → 视为串码，删除该 (code,date) 行并重读。
     * 正常高价股(茅台1400)因相邻也是千元级，不会误判。
     */
    private suspend fun sanitizeOutliers(code: String): List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity> {
        val dao = StockDatabase.getInstance(requireContext()).dailySnapshotDao()
        var list = dao.getByCode(code, 500).sortedBy { it.date }
        if (list.size < 9) return list
        val bad = mutableListOf<Pair<String, Double>>()
        for (i in 3 until list.size - 3) {
            val c = list[i].close
            if (c <= 0) continue
            val near = list.subList(i - 3, i + 4).map { it.close }
                .filterIndexed { idx, _ -> idx != 3 }.sorted()
            val med = near[near.size / 2]
            // 2026-11-20：补 high 判据——close正常但 high=3634（分时价混入）同样要清，
            // 否则 ATR(用high算TR)仍会爆到4320%（用户实测）。
            val highBad = list[i].high > med * 8 || list[i].high < med / 8
            if (med > 0 && (c > med * 8 || c < med / 8 || highBad)) {
                bad.add(list[i].date to c)
            }
        }
        for ((date, price) in bad) {
            try {
                dao.deleteByCodeAndDate(code, date)
                Log.w(TAG, "🧹 自愈清除串码脏数据 $code $date close=$price（疑似指数混入个股）")
            } catch (e: Exception) {
                Log.w(TAG, "自愈删除失败 $code $date: ${e.message}")
            }
        }
        if (bad.isNotEmpty()) list = dao.getByCode(code, 500).sortedBy { it.date }
        return list
    }

    /**
     * Y 轴随可见区间自适应：缩放/拖动结束后按"当前可见K线的最高/最低"重新定轴，
     * 解决长跨度（近1年/全部）下近期波动被压成一条线的问题。
     * 2026-09-05：可见窗口放宽到 >=10 根即自动贴紧（原先 <45 根不贴，
     * 导致用户放大到几十根时 Y 仍取全量 min/max，细节被压成平线）。
     */
    private fun refitKlineY(chart: CombinedChart, snaps: List<DailySnapshotEntity>) {
        if (snaps.size < 4) return
        val low = chart.lowestVisibleX.toInt().coerceIn(0, snaps.size - 1)
        val high = chart.highestVisibleX.toInt().coerceIn(0, snaps.size - 1)
        if (high - low + 1 < 10) return
        // 2026-11-19 修「平安银行日K刻度 1000」：补数偶发把单根 high/low 写成异常值
        // （如成交量/分时价混入），直接取极值会把整个 Y 轴撑爆。先用可见区间收盘中位数做锚，
        // 过滤偏离中位数 >100% 的坏 high / <50% 的坏 low（数据正常时完全不影响）。
        val window = snaps.subList(low, high + 1)
        val medClose = window.map { it.close }.filter { it > 0 }.sorted()
            .let { if (it.isEmpty()) 0.0 else it[it.size / 2] }
        val hiCap = if (medClose > 0) medClose * 2.0 else Double.MAX_VALUE
        val loFloor = if (medClose > 0) medClose * 0.5 else 0.0
        var mn = Double.MAX_VALUE
        var mx = -Double.MAX_VALUE
        for (i in low..high) {
            val s = snaps[i]
            val hi = if (s.high > 0 && s.high <= hiCap) s.high else medClose
            val lo = if (s.low > 0 && s.low >= loFloor) s.low else medClose
            if (hi > 0) mn = minOf(mn, lo)
            if (hi > 0) mx = maxOf(mx, hi)
        }
        if (mn >= mx || mn <= 0) return
        val pad = (mx - mn) * 0.05
        chart.axisLeft.axisMinimum = (mn - pad).toFloat()
        chart.axisLeft.axisMaximum = (mx + pad).toFloat()
        chart.invalidate()
    }

    // ═══════════════ K线指标副图（量/MACD/RSI/OBV + SAR主图叠加） ═══════════════

    /** 主图十字光标/缩放平移结束 → 把视口同步给副图，保证两图时间轴一致 */
    private fun syncSubChart(low: Float, high: Float) {
        val sub = lastSubChart ?: return
        val span = (high - low + 1f).coerceIn(2f, 250f)
        sub.setVisibleXRangeMaximum(span)
        sub.setVisibleXRangeMinimum(1f)
        sub.moveViewToX(low)
        sub.invalidate()
    }

    // 2026-11-11：子页签（量/MACD/RSI/OBV/BB·WR/指标信号/匹配趋势/SAR主图 共 8 个）包进横向滚动，
    // 避免一行放不下导致「指标信号」「匹配趋势」被挤出屏幕看不到。
    private fun buildSubToolRow(): View {
        // 2026-11-13：只保留「指标信号」一个页签时，切换条无意义 → 用零高占位代替（不显示「← 横滑看全 →」）
        if (klineSubTabs.size <= 1) {
            return View(requireContext()).apply { layoutParams = LayoutParams(0, 0) }
        }
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 2, 0, 4)
        }
        row.addView(TextView(requireContext()).apply {
            text = "副图 "
            textSize = 9f
            setTextColor(Color.parseColor("#999999"))
        })
        for (i in klineSubTabs.indices) {
            val name = klineSubTabs[i]
            val isActive = klineSubMode == i
            row.addView(TextView(requireContext()).apply {
                text = name
                textSize = 9f
                setTextColor(if (isActive) Color.WHITE else Color.parseColor("#666666"))
                setBackgroundColor(if (isActive) Color.parseColor("#1976D2") else Color.parseColor("#EEEEEE"))
                setPadding(8, 3, 8, 3)
                layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply {
                    marginEnd = 3
                }
                setOnClickListener {
                    if (klineSubMode == i) return@setOnClickListener
                    klineSubMode = i
                    renderKlineChart()
                }
            })
        }
        val sv = HorizontalScrollView(requireContext()).apply {
            isHorizontalScrollBarEnabled = false
            addView(row)
        }
        val wrap = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        wrap.addView(sv, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        wrap.addView(TextView(requireContext()).apply {
            text = "← 横滑看全 →"
            textSize = 8f
            setTextColor(Color.parseColor("#AAAAAA"))
            gravity = Gravity.CENTER_VERTICAL
            setPadding(4, 0, 0, 0)
        })
        return wrap
    }

    /**
     * 2026-11-11 e：BB(20,2) / WR(10) —— **本机 OHLC 现算，零外部指标 API**。
     * 与 PC `core/algorithms/boll_signal.py`、APK `TradeTechExtras.kt` 同口径：
     * 总体标准差 ddof=0、`%b=(C-lower)/(upper-lower)`、
     * `WR10=(HHV10-C)/(HHV10-LLV10)*100`（越大越超跌）。
     * BB/WR 只定买卖点、不判方向（5 日方向 AUC≈0.51），不进选股打分。
     */
    private fun bollWrLine(snaps: List<DailySnapshotEntity>): String {
        if (snaps.size < 20) return "📐 BB/WR：日线不足 20 根，暂不计算（本机现算，零外部 API）"
        val w = snaps.takeLast(20).map { it.close }
        val mid = w.average()
        val sd = kotlin.math.sqrt(w.sumOf { (it - mid) * (it - mid) } / w.size)
        val up = mid + 2 * sd
        val low = mid - 2 * sd
        val c = w.last()
        val pctb = if (up > low) (c - low) / (up - low) else 0.5
        val pos = when {
            pctb < 0 -> "跌破下轨"
            pctb <= 0.2 -> "下轨超跌区"
            pctb <= 0.55 -> "中轨下方"
            pctb < 0.8 -> "中轨上方"
            pctb <= 1.0 -> "上轨强势区"
            else -> "突破上轨"
        }
        val last10 = snaps.takeLast(10)
        val hh = last10.maxOf { it.high }
        val ll = last10.minOf { it.low }
        val wr = if (hh > ll) (hh - c) / (hh - ll) * 100.0 else 50.0
        val wrTag = when { wr >= 80 -> "超跌"; wr <= 20 -> "超买"; else -> "中性" }
        return String.format(
            "📐 BB(20,2) 上 %.2f / 中 %.2f / 下 %.2f ｜ %%b=%.2f（%s） ｜ WR10=%.1f（%s）%n" +
                "　低吸参考 %.2f ｜ 高抛参考 %.2f ｜ 只定买卖点不判方向（本机现算，零外部 API）",
            up, mid, low, pctb, pos, wr, wrTag, low, up
        )
    }

    private fun buildIndicatorPane(snaps: List<DailySnapshotEntity>): View {
        return when (klineSubTabs[klineSubMode]) {
            "MACD" -> paneWrap("MACD(12,26,9)", buildMacdPane(snaps))
            "RSI" -> paneWrap("RSI(14)", buildRsiPane(snaps))
            "OBV" -> paneWrap("OBV 能量潮", buildObvPane(snaps))
            "BB/WR" -> {
                // 2026-11-13：原只显示文字；现在上方加 BB(20,2) 三条轨道线图，下方保留解析文字。
                val inner = LinearLayout(requireContext()).apply {
                    orientation = LinearLayout.VERTICAL
                    addView(buildBollPane(snaps))
                    addView(TextView(requireContext()).apply {
                        text = bollWrLine(snaps)
                        textSize = 10f
                        setTextColor(Color.parseColor("#1565C0"))
                        setPadding(0, 4, 0, 4)
                    })
                }
                paneWrap("BB(20,2) / WR(10) · 轨道+解析", inner)
            }
            "指标信号" -> {
                // 3f（2026-11-13）：副图曾做成「独立缩放」，2026-12-09 起改为**卡片联动缩放**
                // （放大任意一张，其余同等放大，见 TechChartKit.linkZoom）。
                lastSubChart = null
                // 复刻指标页：K线 + WR/RSI6/OBV/SKDJ/BIAS/BOLL 7 信号副图，买卖点按真实价格标注
                // P0 修复（2026-11-17）：共振圈必须与「共振埋伏」扫描同源（真实同日、不压缩）；
                // 2026-12-09 用户口径：显示窗口 80 根 → **250 根（≈1 年）**，更早的共振点也按同一
                // 算法延展显示；末 80 根的圈判定与埋伏列≥3 仍一致（指标均为尾部窗口/EMA 递推）。
                val resSnaps = allKlineSnaps.takeLast(125)   // 2026-12-09 用户口径：共振信号 K 线改半年（原 250=1年，太密不好操作）
                val asOf = resSnaps.maxByOrNull { it.date }?.date ?: "—"
                val title = "指标信号（K线 + 7 信号副图）· 📅 数据截至 $asOf · ↓ 图在下方"
                val bars = com.chin.stockanalysis.strategy.trade.ui.TechChartKit.barsOf(resSnaps)
                val outcome = TechSignalEngine.evaluate(bars, TechSignalEngine.Sig.values().toSet(), null)
                // 2026-11-17：把每根柱真实高低价 + 共振信号时间点落盘台账（供统计用真实买卖价）
                if (outcome != null) {
                    try {
                        val dir = java.io.File(requireContext().filesDir, "resonance_ledger").apply { mkdirs() }
                        val json = com.chin.stockanalysis.strategy.trade.ui.TechChartKit
                            .buildResonanceLedgerJson(stockCode, bars, outcome)
                        java.io.File(dir, "${stockCode.replace(Regex("[^A-Za-z0-9]"), "_")}.json").writeText(json)
                    } catch (_: Exception) { /* 台账落盘失败不影响展示 */ }
                }
                val inner = if (outcome == null) {
                    LinearLayout(requireContext()).apply {
                        orientation = LinearLayout.VERTICAL
                        addView(TextView(requireContext()).apply {
                            text = "⚠️ 本机日线不足 35 根，无法计算技术指标信号。\n" +
                                "请到「远程 → 下载 → 行情库」或下拉刷新补齐日线后再切回本页。"
                            textSize = 10f; setTextColor(Color.parseColor("#E65100"))
                            setPadding(0, 4, 0, 4)
                        })
                    }
                } else {
                    // 2026-11-20：共振卡统计扩到近500根(≈2年)——单独算，不影响圈圈/埋伏的80根口径
                    val longBars = com.chin.stockanalysis.strategy.trade.ui.TechChartKit
                        .barsOf(allKlineSnaps.takeLast(500))
                    TechChartKit.renderSignalCharts(requireContext(), bars, outcome, benchLine, stockCode, longBars)
                }
                paneWrap(title, inner)
            }
            "匹配趋势" -> paneWrap(
                "匹配趋势（真实 K 线 + 形态识别 + 未来 5 日情景）",
                TrendMatchKit.matchBox(requireContext(), snaps)
            )
            "SAR主图" -> {
                lastSubChart = null
                LinearLayout(requireContext()).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(0, 2, 0, 6)
                    addView(TextView(requireContext()).apply {
                        // 2026-11-14 用户口径：SAR 没算出来时用一行文字说明，不留空白让人以为坏了
                        val sarArr = computeSar(snaps)
                        val valid = sarArr.count { !it.second.isNaN() }
                        text = if (valid == 0)
                            "⚠ SAR 未收敛（本机日线不足 3 根或数据异常）→ 主图暂不显示 SAR 点，补齐日线后自动出现"
                        else
                            "SAR 已叠加在主图上：青点=上升SAR(看多)，橙点=下降SAR(看空)｜共 %d 点".format(valid)
                        textSize = 9f
                        setTextColor(Color.parseColor("#666666"))
                    })
                    // 2026-11-11 e：SAR 旁边补 BB/WR（本机 OHLC 现算）
                    addView(TextView(requireContext()).apply {
                        text = bollWrLine(snaps)
                        textSize = 9f
                        setTextColor(Color.parseColor("#1565C0"))
                        setPadding(0, 3, 0, 0)
                    })
                }
            }
            else -> paneWrap("成交量（红涨绿跌）", buildVolumePane(snaps))
        }
    }

    private fun paneWrap(title: String, chart: View): View {
        val wrap = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 2, 0, 6)
        }
        wrap.addView(TextView(requireContext()).apply {
            text = "副图·$title"
            textSize = 9f
            setTextColor(Color.parseColor("#888888"))
            setPadding(0, 0, 0, 2)
        })
        wrap.addView(chart)
        return wrap
    }

    /** 副图统一坐标轴样式（时间轴与主图一致；数据量少时一步一标） */
    private fun stylePane(
        chart: BarLineChartBase<*>,
        snaps: List<DailySnapshotEntity>,
        decimal: String = "%.2f"
    ) {
        chart.setBackgroundColor(Color.WHITE)
        chart.description.isEnabled = false
        chart.legend.isEnabled = false
        chart.setScaleEnabled(false)
        chart.setDragEnabled(false)
        chart.setDoubleTapToZoomEnabled(false)
        chart.setHighlightPerTapEnabled(false)
        chart.setHighlightPerDragEnabled(false)
        chart.setVisibleXRangeMaximum(250f)
        chart.setVisibleXRangeMinimum(15f)
        chart.xAxis.apply {
            position = XAxis.XAxisPosition.BOTTOM
            granularity = (snaps.size / 4).coerceAtLeast(1).toFloat()
            labelCount = 4
            textSize = 8f
            textColor = Color.parseColor("#999999")
            setDrawGridLines(false)
            setAvoidFirstLastClipping(true)
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val ix = value.toInt()
                    return if (ix in snaps.indices) snaps[ix].date.takeLast(5) else ""
                }
            }
        }
        chart.axisLeft.apply {
            textSize = 8f
            textColor = Color.parseColor("#999999")
            setDrawGridLines(true)
            gridColor = Color.parseColor("#EEEEEE")
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String = decimal.format(value)
            }
        }
        chart.axisRight.isEnabled = false
        chart.invalidate()
    }

    /** 成交量副图：红涨绿跌柱 */
    private fun buildVolumePane(snaps: List<DailySnapshotEntity>): View {
        val entries = ArrayList<BarEntry>(snaps.size)
        val colors = ArrayList<Int>(snaps.size)
        for (i in snaps.indices) {
            val s = snaps[i]
            entries.add(BarEntry(i.toFloat(), (s.volume.toDouble() / 100.0).toFloat()))
            colors.add(if (s.close >= s.open) Color.parseColor("#E53935") else Color.parseColor("#43A047"))
        }
        val bc = BarChart(requireContext())
        bc.layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpToPx(100))
        val ds = BarDataSet(entries, "量").apply {
            setColors(colors)
            barBorderWidth = 0f
            setDrawValues(false)
            isHighlightEnabled = false
        }
        bc.data = BarData(ds).apply { barWidth = 0.6f }
        stylePane(bc, snaps, "%.0f")
        lastSubChart = bc
        return bc
    }

    /** BB(20,2) 布林轨道：上/中/下三轨线（与 PC core/algorithms/boll_signal.py 同口径）。 */
    private fun buildBollPane(snaps: List<DailySnapshotEntity>): View {
        val n = snaps.size
        if (n < 20) return TextView(requireContext()).apply {
            text = "📐 BB(20,2)：日线不足 20 根，暂不出轨道线"
            textSize = 9f; setTextColor(Color.parseColor("#999999"))
            setPadding(0, 2, 0, 2)
        }
        val closes = snaps.map { it.close }
        val up = ArrayList<Entry>(); val mid = ArrayList<Entry>(); val low = ArrayList<Entry>()
        for (i in 19 until n) {
            var sum = 0.0; for (j in i - 19..i) sum += closes[j]; val m = sum / 20.0
            var v = 0.0; for (j in i - 19..i) v += (closes[j] - m) * (closes[j] - m)
            val sd = kotlin.math.sqrt(v / 20.0)
            up.add(Entry(i.toFloat(), (m + 2 * sd).toFloat()))
            mid.add(Entry(i.toFloat(), m.toFloat()))
            low.add(Entry(i.toFloat(), (m - 2 * sd).toFloat()))
        }
        val lc = LineChart(requireContext())
        lc.layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpToPx(110))
        lc.data = LineData(
            LineDataSet(up, "上轨").apply {
                color = Color.parseColor("#E53935"); lineWidth = 1f
                setDrawCircles(false); setDrawValues(false); isHighlightEnabled = false
            },
            LineDataSet(mid, "中轨").apply {
                color = Color.parseColor("#9E9E9E"); lineWidth = 1f
                setDrawCircles(false); setDrawValues(false); isHighlightEnabled = false
            },
            LineDataSet(low, "下轨").apply {
                color = Color.parseColor("#43A047"); lineWidth = 1f
                setDrawCircles(false); setDrawValues(false); isHighlightEnabled = false
            }
        )
        stylePane(lc, snaps, "%.2f")
        lastSubChart = lc
        return lc
    }

    /** MACD 副图：红绿动能柱 + DIF/DEA 线 */
    private fun buildMacdPane(snaps: List<DailySnapshotEntity>): View {
        val n = snaps.size
        val closes = snaps.map { it.close }
        val dif = DoubleArray(n)
        val dea = DoubleArray(n)
        val hist = DoubleArray(n)
        var e12 = closes[0]
        var e26 = closes[0]
        var d9 = 0.0
        for (i in 0 until n) {
            e12 += (closes[i] - e12) * 2.0 / 13.0
            e26 += (closes[i] - e26) * 2.0 / 27.0
            dif[i] = e12 - e26
            if (i == 0) d9 = dif[0] else d9 += (dif[i] - d9) * 0.2  // EMA9
            dea[i] = d9
            hist[i] = 2.0 * (dif[i] - dea[i])
        }
        val barEntries = ArrayList<BarEntry>(n)
        val barColors = ArrayList<Int>(n)
        val difEntries = ArrayList<Entry>(n)
        val deaEntries = ArrayList<Entry>(n)
        for (i in 0 until n) {
            barEntries.add(BarEntry(i.toFloat(), hist[i].toFloat()))
            barColors.add(if (hist[i] >= 0) Color.parseColor("#EF5350") else Color.parseColor("#43A047"))
            difEntries.add(Entry(i.toFloat(), dif[i].toFloat()))
            deaEntries.add(Entry(i.toFloat(), dea[i].toFloat()))
        }
        val cc = SafeCombinedChart(requireContext())
        cc.layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpToPx(100))
        cc.setScaleEnabled(false)
        cc.setDragEnabled(false)
        cc.setDoubleTapToZoomEnabled(false)
        cc.setHighlightPerTapEnabled(false)
        cc.drawOrder = arrayOf(CombinedChart.DrawOrder.BAR, CombinedChart.DrawOrder.LINE)
        val barDs = BarDataSet(barEntries, "MACD柱").apply {
            setColors(barColors)
            barBorderWidth = 0f
            setDrawValues(false)
            isHighlightEnabled = false
        }
        val difDs = LineDataSet(difEntries, "DIF").apply {
            color = Color.parseColor("#FDD835")
            lineWidth = 1f
            setDrawCircles(false)
            setDrawValues(false)
            isHighlightEnabled = false
        }
        val deaDs = LineDataSet(deaEntries, "DEA").apply {
            color = Color.parseColor("#29B6F6")
            lineWidth = 1f
            setDrawCircles(false)
            setDrawValues(false)
            isHighlightEnabled = false
        }
        val cd = CombinedData()
        cd.setData(BarData(barDs).apply { barWidth = 0.6f })
        val ld = LineData()
        ld.addDataSet(difDs)
        ld.addDataSet(deaDs)
        cd.setData(ld)
        cc.data = cd
        stylePane(cc, snaps, "%.3f")
        lastSubChart = cc
        return cc
    }

    /** RSI 副图：Wilder RSI(14) + 30/70 参考线 */
    private fun buildRsiPane(snaps: List<DailySnapshotEntity>): View {
        val n = snaps.size
        val closes = snaps.map { it.close }
        val period = 14
        val rsi = FloatArray(n) { Float.NaN }
        if (n > period) {
            var avgGain = 0.0
            var avgLoss = 0.0
            for (i in 1..period) {
                val d = closes[i] - closes[i - 1]
                avgGain += if (d > 0) d else 0.0
                avgLoss += if (d < 0) -d else 0.0
            }
            avgGain /= period
            avgLoss /= period
            rsi[period] = rsiValue(avgGain, avgLoss)
            for (i in (period + 1) until n) {
                val d = closes[i] - closes[i - 1]
                val g = if (d > 0) d else 0.0
                val l = if (d < 0) -d else 0.0
                avgGain = (avgGain * (period - 1) + g) / period
                avgLoss = (avgLoss * (period - 1) + l) / period
                rsi[i] = rsiValue(avgGain, avgLoss)
            }
        }
        val entries = ArrayList<Entry>()
        for (i in period until n) {
            if (!rsi[i].isNaN()) entries.add(Entry(i.toFloat(), rsi[i]))
        }
        if (entries.isEmpty()) {
            return TextView(requireContext()).apply {
                text = "RSI 数据不足（需 ${period + 1} 根K线）"
                textSize = 9f
                setTextColor(Color.parseColor("#999999"))
                gravity = Gravity.CENTER
                layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpToPx(100))
            }
        }
        val lc = LineChart(requireContext())
        lc.layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpToPx(100))
        lc.setScaleEnabled(false)
        lc.setDragEnabled(false)
        lc.setHighlightPerTapEnabled(false)
        val ds = LineDataSet(entries, "RSI").apply {
            color = Color.parseColor("#8E24AA")
            lineWidth = 1.2f
            setDrawCircles(false)
            setDrawValues(false)
            isHighlightEnabled = false
        }
        lc.data = LineData(ds)
        stylePane(lc, snaps, "%.1f")
        lc.axisLeft.apply {
            setAxisMinimum(0f)
            setAxisMaximum(100f)
            addLimitLine(LimitLine(70f, "超买").apply {
                lineColor = Color.parseColor("#EF5350")
                lineWidth = 0.6f
                enableDashedLine(6f, 4f, 0f)
                textSize = 8f
                textColor = Color.parseColor("#EF5350")
            })
            addLimitLine(LimitLine(30f, "超卖").apply {
                lineColor = Color.parseColor("#26A69A")
                lineWidth = 0.6f
                enableDashedLine(6f, 4f, 0f)
                textSize = 8f
                textColor = Color.parseColor("#26A69A")
            })
        }
        lc.invalidate()
        lastSubChart = lc
        return lc
    }

    private fun rsiValue(avgGain: Double, avgLoss: Double): Float {
        if (avgLoss <= 0.0) return if (avgGain > 0.0) 100f else 50f
        return (100.0 - 100.0 / (1.0 + avgGain / avgLoss)).toFloat()
    }

    /** OBV 副图：能量潮（量价累计） */
    private fun buildObvPane(snaps: List<DailySnapshotEntity>): View {
        val n = snaps.size
        val obv = DoubleArray(n)
        for (i in 1 until n) {
            val s = snaps[i]
            val prev = snaps[i - 1]
            obv[i] = obv[i - 1] + when {
                s.close > prev.close -> s.volume.toDouble()
                s.close < prev.close -> -s.volume.toDouble()
                else -> 0.0
            }
        }
        val entries = ArrayList<Entry>(n)
        for (i in 0 until n) entries.add(Entry(i.toFloat(), obv[i].toFloat()))
        val lc = LineChart(requireContext())
        lc.layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpToPx(100))
        lc.setScaleEnabled(false)
        lc.setDragEnabled(false)
        lc.setHighlightPerTapEnabled(false)
        val ds = LineDataSet(entries, "OBV").apply {
            color = Color.parseColor("#FB8C00")
            lineWidth = 1.2f
            setDrawCircles(false)
            setDrawValues(false)
            isHighlightEnabled = false
        }
        lc.data = LineData(ds)
        stylePane(lc, snaps, "%.0f")
        lastSubChart = lc
        return lc
    }

    /**
     * SAR（抛物线指标）序列。
     * 返回 List<Pair<isUp, sarValue>>，未收敛的前段置 NaN（不绘制）。
     */
    private fun computeSar(snaps: List<DailySnapshotEntity>): Array<Pair<Boolean, Double>> {
        val n = snaps.size
        val out = Array(n) { false to Double.NaN }
        if (n < 3) return out
        var bull = snaps[1].close >= snaps[0].close
        var ep = if (bull) snaps[0].high else snaps[0].low
        var af = 0.02
        var prevSar = ep
        for (i in 1 until n) {
            val h = snaps[i].high
            val l = snaps[i].low
            var sar = prevSar + af * (ep - prevSar)
            if (bull) {
                if (l < sar) {
                    bull = false
                    sar = ep
                    ep = l
                    af = 0.02
                } else {
                    if (h > ep) {
                        ep = h
                        af = (af + 0.02).coerceAtMost(0.2)
                    }
                    if (i >= 2) sar = minOf(sar, snaps[i - 1].low)
                }
            } else {
                if (h > sar) {
                    bull = true
                    sar = ep
                    ep = h
                    af = 0.02
                } else {
                    if (l < ep) {
                        ep = l
                        af = (af + 0.02).coerceAtMost(0.2)
                    }
                    if (i >= 2) sar = maxOf(sar, snaps[i - 1].high)
                }
            }
            out[i] = bull to sar
            prevSar = sar
        }
        return out
    }

    // ═══════════════ K线页签行 / 范围按钮行 / 分时模式（腾讯→东财双源） ═══════════════

    /** 页签行（个股/上证/科创/创业）；切换时回到日K默认近3月 */
    private fun addKlineTabRowTo(container: LinearLayout) {
        val tabRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, 4)
        }
        for (i in klineTabLabels.indices) {
            val isActive = klineTabIndex == i
            tabRow.addView(TextView(requireContext()).apply {
                text = klineTabLabels[i]
                textSize = 10f
                setTextColor(if (isActive) Color.WHITE else Color.parseColor("#666666"))
                setBackgroundColor(if (isActive) Color.parseColor("#6200EA") else Color.parseColor("#EEEEEE"))
                setPadding(16, 4, 16, 4)
                layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginEnd = 4 }
                setOnClickListener {
                    if (klineTabIndex == i) return@setOnClickListener
                    klineTabIndex = i
                    klineRangeDays = 250  // 2026-12-09：重置为默认范围（1 年）
                    klineIsIntraday = false
                    minuteCache = null
                    minuteCacheKey = ""
                    if (i == 0) switchToStockKline() else switchToIndexKline(i)
                }
            })
        }
        container.addView(tabRow)
    }

    /** 范围行：分时 + 1月/3月/6月/1年/全部 + 操作提示 + 图谱 */
    private fun addRangeRowTo(container: LinearLayout, intradayActive: Boolean) {
        val rangeRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 2, 0, 4)
        }
        fun chip(label: String, active: Boolean, activeColor: String, onClick: () -> Unit) {
            rangeRow.addView(TextView(requireContext()).apply {
                text = label
                textSize = 10f
                setTextColor(if (active) Color.WHITE else Color.parseColor("#666666"))
                setBackgroundColor(if (active) Color.parseColor(activeColor) else Color.parseColor("#EEEEEE"))
                setPadding(12, 4, 12, 4)
                layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginEnd = 4 }
                setOnClickListener { onClick() }
            })
        }
        data class RangeBtn(val label: String, val days: Int)
        val rangeBtns = listOf(
            RangeBtn("1月", 30),
            RangeBtn("3月", 90),
            RangeBtn("半年", 125),   // 2026-12-09：120→125（≈半年交易日，用户口径「半年」）
            RangeBtn("1年", 250),
            RangeBtn("全部", 0)
        )
        chip("分时", intradayActive, "#E65100") {
            if (!klineIsIntraday) {
                klineIsIntraday = true
                renderKlineChart()
            }
        }
        for (rb in rangeBtns) {
            chip(rb.label, !intradayActive && klineRangeDays == rb.days, "#1976D2") {
                klineIsIntraday = false
                klineRangeDays = rb.days
                // 2026-12-09 用户口径：切范围不要再弹「XX: N 根K线」Toast（挡图、不舒服）；
                // 根数已写在图下方区间标签（renderKlineChart 的 rangeLabel）里。
                renderKlineChart()
            }
        }
        rangeRow.addView(TextView(requireContext()).apply {
            text = "  ← 双指缩放/拖动"
            textSize = 8f; setTextColor(Color.parseColor("#AAAAAA"))
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
        })
        rangeRow.addView(TextView(requireContext()).apply {
            text = " 📐图谱"
            textSize = 10f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#7B1FA2"))
            setPadding(12, 4, 12, 4)
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginStart = 8 }
            setOnClickListener { showTrendChartReference() }
        })
        container.addView(rangeRow)
    }

    /** 分时模式渲染：页签行 + 范围行 + 异步取数（腾讯 minute → 东财 trends2 备选） */
    private fun renderKlineIntraday() {
        klineContentContainer.removeAllViews()
        addKlineTabRowTo(klineContentContainer)
        addRangeRowTo(klineContentContainer, intradayActive = true)

        val code = if (klineTabIndex == 0) stockCode else klineIndexCodes.getOrNull(klineTabIndex) ?: ""
        val name = if (klineTabIndex == 0) stockName else klineTabLabels[klineTabIndex]
        if (code.isBlank()) {
            klineContentContainer.addView(errorTip("暂无可取分时数据的代码", onRetry = null))
            return
        }
        val cacheKey = "$klineTabIndex:$code"
        val cached = minuteCache?.takeIf { minuteCacheKey == cacheKey }
        if (cached != null) {
            appendMinuteCharts(name, cached)
            return
        }
        if (minuteLoading) return  // 已有请求在途，回填后会自动重建界面

        minuteLoading = true
        klineContentContainer.addView(TextView(requireContext()).apply {
            text = "⏳ $name 当日分时获取中（腾讯 minute → 东财 trends2 备选）…"
            textSize = 11f; setTextColor(Color.parseColor("#999999"))
            setPadding(0, 4, 0, 8)
        })
        val fetcher = MinuteTrendFetcher()
        lifecycleScope.launch(Dispatchers.IO) {
            val result = try {
                fetcher.fetchMinuteTrend(code)
            } catch (t: Throwable) {
                Log.w(TAG, "分时取数异常: ${t.message}")
                null
            }
            withContext(Dispatchers.Main) {
                minuteLoading = false
                if (!isAdded) return@withContext
                if (!klineIsIntraday) return@withContext  // 用户已切回日K，丢弃
                klineContentContainer.removeAllViews()
                addKlineTabRowTo(klineContentContainer)
                addRangeRowTo(klineContentContainer, intradayActive = true)
                if (result == null || result.points.size < 2) {
                    klineContentContainer.addView(
                        errorTip("❌ $name 分时获取失败：腾讯与东财均不可用。\n请检查网络后点击重试。") {
                            renderKlineChart()
                        }
                    )
                    return@withContext
                }
                minuteCacheKey = cacheKey
                minuteCache = result
                appendMinuteCharts(name, result)
            }
        }
    }

    private fun errorTip(message: String, onRetry: (() -> Unit)?): View {
        val wrap = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 6, 0, 8)
        }
        wrap.addView(TextView(requireContext()).apply {
            text = message
            textSize = 11f
            setTextColor(Color.parseColor("#B71C1C"))
            setPadding(0, 0, 0, 6)
        })
        if (onRetry != null) {
            wrap.addView(TextView(requireContext()).apply {
                text = "🔄 重试"
                textSize = 10f
                setTextColor(Color.WHITE)
                setBackgroundColor(Color.parseColor("#1976D2"))
                setPadding(16, 6, 16, 6)
                setOnClickListener { onRetry() }
            })
        }
        return wrap
    }

    /** 分时内容：统计行 + 价格/均价图 + 分时量柱图 */
    private fun appendMinuteCharts(name: String, res: MinuteTrendFetcher.MinuteResult) {
        val ctx = requireContext()
        val pts = res.points
        val last = pts.last()
        val prev = res.prevClose
        val first = pts.first()
        val up = if (prev > 0) last.price >= prev else last.price >= first.price
        val upColor = Color.parseColor(if (up) "#E53935" else "#43A047")
        val pct = if (prev > 0) (last.price / prev - 1.0) * 100.0 else 0.0
        val hi = pts.maxOf { it.price }
        val lo = pts.minOf { it.price }

        // 标题 + 统计行
        klineContentContainer.addView(TextView(requireContext()).apply {
            text = "## $name 当日分时 · ${res.date}（${res.source}）"
            textSize = 12f; setTextColor(Color.parseColor("#333333"))
            setTypeface(null, Typeface.BOLD)
            setPadding(0, 0, 0, 2)
        })
        klineContentContainer.addView(TextView(requireContext()).apply {
            val pctTxt = if (prev > 0) "  ${pct.toString().take(6)}%" else ""
            text = "最新 %.2f%s   均价 %.2f   昨收 %.2f   高 %.2f  低 %.2f   量 %.2f万手".format(
                last.price, pctTxt, last.avg, prev, hi, lo, last.volumeCum / 10000.0
            )
            textSize = 10f
            setTextColor(if (prev > 0 && !up) Color.parseColor("#43A047") else if (prev <= 0) Color.parseColor("#333333") else Color.parseColor("#E53935"))
            setPadding(0, 0, 0, 4)
        })

        // ── 价格 + 均价 LineChart ──
        val lc = LineChart(ctx)
        lc.layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpToPx(230))
        lc.description.isEnabled = false
        lc.legend.isEnabled = false
        lc.setDrawGridBackground(false)
        lc.isDragEnabled = true
        lc.isScaleXEnabled = true
        lc.isScaleYEnabled = true
        lc.setPinchZoom(true)
        lc.setDoubleTapToZoomEnabled(true)
        lc.setHighlightPerTapEnabled(true)

        val priceEntries = ArrayList<Entry>(pts.size)
        val avgEntries = ArrayList<Entry>(pts.size)
        var minAll = Double.MAX_VALUE
        var maxAll = -Double.MAX_VALUE
        for (i in pts.indices) {
            val p = pts[i]
            priceEntries.add(Entry(i.toFloat(), p.price.toFloat()))
            avgEntries.add(Entry(i.toFloat(), p.avg.toFloat()))
            minAll = minOf(minAll, p.price, p.avg)
            maxAll = maxOf(maxAll, p.price, p.avg)
        }
        if (prev > 0) { minAll = minOf(minAll, prev); maxAll = maxOf(maxAll, prev) }
        val padY = ((maxAll - minAll).coerceAtLeast(0.05) * 0.08)
        lc.axisLeft.apply {
            textSize = 8f; textColor = Color.parseColor("#999999")
            axisMinimum = (minAll - padY).toFloat()
            axisMaximum = (maxAll + padY).toFloat()
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String = "%.2f".format(value.toDouble())
            }
        }
        lc.axisRight.isEnabled = false
        lc.xAxis.apply {
            position = XAxis.XAxisPosition.BOTTOM
            textSize = 8f; textColor = Color.parseColor("#999999")
            granularity = (pts.size / 5).coerceAtLeast(1).toFloat()
            setLabelCount(6, false)
            setDrawGridLines(false)
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val ix = value.toInt()
                    return if (ix in pts.indices) pts[ix].time.takeLast(5) else ""
                }
            }
        }
        if (prev > 0) {
            lc.axisLeft.addLimitLine(LimitLine(prev.toFloat(), "昨收").apply {
                lineColor = Color.parseColor("#F9A825")
                lineWidth = 0.7f
                enableDashedLine(8f, 5f, 0f)
                textSize = 8f
                textColor = Color.parseColor("#F9A825")
            })
        }
        val priceDs = LineDataSet(priceEntries, "价格").apply {
            color = upColor
            lineWidth = 1.5f
            setDrawCircles(false)
            setDrawValues(false)
            mode = LineDataSet.Mode.LINEAR
        }
        val avgDs = LineDataSet(avgEntries, "均价").apply {
            color = Color.parseColor("#BDBDBD")
            lineWidth = 0.8f
            setDrawCircles(false)
            setDrawValues(false)
            enableDashedLine(8f, 6f, 0f)
        }
        lc.data = LineData(priceDs).apply { addDataSet(avgDs) }
        klineContentContainer.addView(lc)

        // ── 分时量柱（每分钟增量，红涨绿跌） ──
        val volEntries = ArrayList<BarEntry>(pts.size)
        val volColors = ArrayList<Int>(pts.size)
        for (i in pts.indices) {
            volEntries.add(BarEntry(i.toFloat(), pts[i].volumeMin.toFloat()))
            volColors.add(
                if (i == 0) Color.parseColor("#9E9E9E")
                else if (pts[i].price >= pts[i - 1].price) Color.parseColor("#E53935")
                else Color.parseColor("#43A047")
            )
        }
        val vc = BarChart(ctx)
        vc.layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpToPx(80))
        vc.description.isEnabled = false
        vc.legend.isEnabled = false
        vc.setScaleEnabled(false)
        vc.isDragEnabled = false
        vc.setDoubleTapToZoomEnabled(false)
        vc.setHighlightPerTapEnabled(false)
        val vDs = BarDataSet(volEntries, "量").apply {
            setColors(volColors)
            barBorderWidth = 0f
            setDrawValues(false)
            isHighlightEnabled = false
        }
        vc.data = BarData(vDs).apply { barWidth = 0.55f }
        vc.xAxis.apply {
            position = XAxis.XAxisPosition.BOTTOM
            textSize = 8f; textColor = Color.parseColor("#999999")
            granularity = (pts.size / 5).coerceAtLeast(1).toFloat()
            setLabelCount(6, false)
            setDrawGridLines(false)
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val ix = value.toInt()
                    return if (ix in pts.indices) pts[ix].time.takeLast(5) else ""
                }
            }
        }
        vc.axisLeft.apply {
            textSize = 8f; textColor = Color.parseColor("#999999")
            setDrawGridLines(true)
            gridColor = Color.parseColor("#EEEEEE")
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String = "%.0f".format(value.toDouble())
            }
        }
        vc.axisRight.isEnabled = false
        vc.invalidate()
        klineContentContainer.addView(vc)

        // 操作提示
        klineContentContainer.addView(TextView(requireContext()).apply {
            text = "↔ 左右拖动可回看历史时段；双指缩放（横向看区间，纵向放大波幅）"
            textSize = 8f; setTextColor(Color.parseColor("#AAAAAA"))
            setPadding(0, 0, 0, 8)
        })
        klineContentContainer.requestLayout()
        klineContentContainer.invalidate()
    }

    /**
     * 渲染 K 线图区块（标题 + 时间范围按钮 + 图表 + MA 简评）
     * 根据 allKlineSnaps 和 klineRangeDays 动态裁剪数据并重建图表
     */
    private fun renderKlineChart() {
        // 分时模式：走独立的联网分时渲染（不依赖日 K 数据）
        if (klineIsIntraday) {
            renderKlineIntraday()
            return
        }
        if (allKlineSnaps.isEmpty()) return
        // 清空 K 线专用容器（不影响后续评级内容）
        klineContentContainer.removeAllViews()

        // ── 按选择的时间范围裁剪数据 ──
        val displaySnaps = if (klineRangeDays <= 0) {
            allKlineSnaps  // 全部
        } else {
            allKlineSnaps.takeLast(klineRangeDays)
        }

        if (displaySnaps.size < 2) {
            klineContentContainer.addView(TextView(requireContext()).apply {
                text = "所选范围数据不足"
                textSize = 11f; setTextColor(Color.parseColor("#999999"))
                setPadding(0, 0, 0, 8)
            })
            return
        }

        // ── Tab 切换行（个股/上证/科创/创业） ──
        addKlineTabRowTo(klineContentContainer)

        // ── 标题行 ──
        val rangeLabel = when (klineRangeDays) {
            30 -> "近1月"
            90 -> "近3月"
            120 -> "近6月"
            125 -> "近半年"          // 2026-12-09：半年 chip（≈125 交易日）
            250 -> "近1年"
            0 -> "全部(${allKlineSnaps.size}天)"
            else -> "近${klineRangeDays}日"
        }
        val tabTitle = if (klineTabIndex == 0) "$stockName 日K线" else "${klineTabLabels[klineTabIndex]}指数 日K线"
        klineContentContainer.addView(TextView(requireContext()).apply {
            text = "## $tabTitle（$rangeLabel · ${displaySnaps.size}根 · 📅 数据截至 " +
                "${displaySnaps.maxByOrNull { it.date }?.date ?: "—"}）"
            textSize = 12f; setTextColor(Color.parseColor("#333333"))
            setTypeface(null, Typeface.BOLD)
            setPadding(0, 0, 0, 4)
        })
        // 2026-11-18 用户Q4：数据陈旧/补数失败醒目提醒（不能静默显示半截K线）
        if (klineStaleWarning.isNotBlank()) {
            klineContentContainer.addView(TextView(requireContext()).apply {
                text = klineStaleWarning
                textSize = 11f; setTextColor(Color.parseColor("#D32F2F"))
                setTypeface(null, Typeface.BOLD)
                setPadding(24, 18, 24, 18)
                setBackgroundColor(Color.parseColor("#FFEBEE"))
            })
        }

        // ── 时间范围 / 分时选择按钮行 ──
        addRangeRowTo(klineContentContainer, intradayActive = false)

        // ── K 线图表（SAR / BOLL 叠加 + 副图视口同步） ──
        val tabName = klineSubTabs[klineSubMode]
        val sarOn = tabName == "SAR主图"
        val bollOn = tabName == "BB/WR" || tabName == "主图"
        val chart = buildCandleStickChart(displaySnaps, sarOn, bollOn) { low, high ->
            syncSubChart(low, high)
        }
        klineContentContainer.addView(chart)

        // ── 3d（2026-11-13 用户口径）：K线形态 / 匹配图谱 从「副图下方」上移到
        //    「K线走势」与「副图」之间 ──
        if (klineTabIndex == 0) appendTrendMatchPanel()

        // ── 指标副图切换行 + 副图（量/MACD/RSI/OBV；SAR 为叠加主图） ──
        klineContentContainer.addView(buildSubToolRow())
        klineContentContainer.addView(buildIndicatorPane(displaySnaps))

        // ── 2026-11-16 用户口径：趋势研判 / BOLL·WR 文字从 K线卡下移到「属性速览」卡内，
        //    指标副图与因子打分之间不再堆一大段 MA/股息文字。K线卡只留图表。
        if (this::trendDetailHost.isInitialized) {
            trendDetailHost.removeAllViews()
            trendDetailHost.addView(TextView(requireContext()).apply {
                text = buildTrendAnalysis(displaySnaps)
                textSize = 10f; setTextColor(Color.parseColor("#B0BEC5"))
                setLineSpacing(2f, 1f); setPadding(0, 4, 0, 2)
            })
            trendDetailHost.addView(TextView(requireContext()).apply {
                text = bollWrLine(displaySnaps)
                textSize = 9f; setTextColor(Color.parseColor("#64B5F6"))
                setLineSpacing(2f, 1f); setPadding(0, 2, 0, 4)
            })
        }

        // 确保容器重新布局
        klineContentContainer.requestLayout()
        klineContentContainer.invalidate()
    }

    /**
     * K 线下方「匹配图谱」区：自动检测看多形态 + SAR 状态，命中即在 K 线下方
     * **直接展示匹配到的图谱**（该股最近 20 根 K 线 + MA5 迷你图），无需再点击跳转。
     */
    private fun appendTrendMatchPanel() {
        // 2026-11-14 用户口径：没匹配到图谱时**不要整块消失**（用户会以为坏了），用一行文字说明。
        if (allKlineSnaps.size < 20) {
            addMatchNote("🔍 未匹配图谱：本机日线仅 ${allKlineSnaps.size} 根（需 ≥20 根）。" +
                "到「远程 → 下载 → 行情库」补齐日线后即可匹配。")
            return
        }
        val match = TrendPatternEngine.match(allKlineSnaps)
        if (match == null) {
            // 2026-11-20：SAR(滞后)→BB 状态（近20日收盘 vs 中轨MA20，更贴近当下位置）
            val recent = allKlineSnaps.takeLast(20).map { it.close }
            val bbTxt = if (recent.size >= 20) {
                val mid = recent.average()
                "BB ${if (recent.last() > mid) "中轨上方(偏强)" else "中轨下方(偏弱)"}"
            } else "BB 数据不足"
            addMatchNote("🔍 未匹配到形态图谱（近 ${allKlineSnaps.size} 根K线无明确形态）｜$bbTxt" +
                "。这不算坏信号，只是没有形态加成。")
            return
        }
        val ctx = requireContext()
        val win = allKlineSnaps.takeLast(20)   // 与识别窗口一致（正序）
        val wrap = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dpToPx(8), dpToPx(6), dpToPx(8), dpToPx(6))
            val bg = android.graphics.drawable.GradientDrawable().apply {
                cornerRadius = dpToPx(10).toFloat()
            }
            bg.setColor(Color.parseColor("#FFF8E1"))
            bg.setStroke(dpToPx(1), Color.parseColor("#E65100"))
            background = bg
        }

        // 标题行：匹配形态 + SAR 状态 + 识别窗口说明
        val titleRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dpToPx(2), 0, dpToPx(2), dpToPx(4))
        }
        titleRow.addView(TextView(ctx).apply {
            text = "📈 匹配图谱·${win.size}日K "
            textSize = 11f
            setTextColor(Color.parseColor("#333333"))
            setTypeface(typeface, Typeface.BOLD)
        })
        titleRow.addView(TextView(ctx).apply {
            text = match.tag
            textSize = 11f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#E65100"))
            setPadding(dpToPx(6), dpToPx(1), dpToPx(6), dpToPx(1))
        })
        if (!match.stateLabel.isNullOrBlank()) {
            titleRow.addView(TextView(ctx).apply {
                // 2026-11-20：SAR 滞后严重 → BB 布林位置状态（与扫描页口径统一）
                text = " BB·${if (match.stateBull) "中轨上方" else "中轨下方"}"
                textSize = 11f
                setTextColor(if (match.stateBull) Color.parseColor("#E53935") else Color.parseColor("#43A047"))
                setTypeface(null, Typeface.BOLD)
            })
        }
        wrap.addView(titleRow)

        // 匹配到的图谱：最近 20 根 K 线迷你图（直接展示，不用跳转）
        wrap.addView(buildPatternMiniChart(win, match.tag))

        // 图库入口仅作补充提示（主展示已内嵌，点此处可看完整形态图库）
        wrap.addView(TextView(ctx).apply {
            text = "↑ 该股最近 20 根K线的匹配形态；点上方「📐图谱」可查看完整形态图库"
            textSize = 9f
            setTextColor(Color.parseColor("#8E5B00"))
            setPadding(dpToPx(2), dpToPx(2), dpToPx(2), 0)
        })
        klineContentContainer.addView(wrap)
    }

    /** 未匹配图谱时的**一行文字**说明（替代原来整块消失）。 */
    private fun addMatchNote(text: String) {
        klineContentContainer.addView(TextView(requireContext()).apply {
            this.text = text
            textSize = 10f
            setTextColor(Color.parseColor("#8E5B00"))
            setPadding(dpToPx(8), dpToPx(6), dpToPx(8), dpToPx(6))
            val bg = android.graphics.drawable.GradientDrawable().apply {
                cornerRadius = dpToPx(8).toFloat()
            }
            bg.setColor(Color.parseColor("#FFF8E1"))
            bg.setStroke(dpToPx(1), Color.parseColor("#FFE0B2"))
            background = bg
            setLineSpacing(2f, 1f)
        })
    }

    /** 迷你图谱：渲染识别窗口（最近 20 根）K 线 + MA5，固定展示不可缩放拖动，避免与主K线重复交互 */
    private fun buildPatternMiniChart(
        snaps: List<DailySnapshotEntity>, tag: String
    ): CombinedChart {
        val chart = SafeCombinedChart(requireContext())
        chart.layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpToPx(150))
        chart.setBackgroundColor(Color.parseColor("#FFFDF7"))
        chart.description.isEnabled = false
        chart.legend.isEnabled = false
        chart.setScaleEnabled(false)
        chart.setDragEnabled(false)
        chart.setDoubleTapToZoomEnabled(false)
        chart.setHighlightPerTapEnabled(false)
        chart.setHighlightPerDragEnabled(false)
        chart.setVisibleXRangeMaximum(snaps.size.toFloat() + 2f)
        chart.drawOrder = arrayOf(
            CombinedChart.DrawOrder.CANDLE,
            CombinedChart.DrawOrder.LINE
        )
        chart.moveViewToX(0f)

        // K 线数据
        val entries = ArrayList<CandleEntry>()
        for (i in snaps.indices) {
            val s = snaps[i]
            entries.add(CandleEntry(
                i.toFloat(),
                s.high.toFloat(), s.low.toFloat(), s.open.toFloat(), s.close.toFloat()
            ))
        }
        val candleDataSet = CandleDataSet(entries, tag).apply {
            color = Color.parseColor("#333333")
            shadowColor = Color.parseColor("#999999")
            shadowWidth = 1f
            increasingPaintStyle = android.graphics.Paint.Style.FILL
            decreasingPaintStyle = android.graphics.Paint.Style.FILL
            increasingColor = Color.parseColor("#E53935")
            decreasingColor = Color.parseColor("#43A047")
            isHighlightEnabled = false
            setDrawValues(false)
        }

        // MA5 均线（迷你图只画一条，保持清爽）
        val lineData = LineData()
        val ma5Entries = calcMA(snaps.map { it.close }, 5, snaps)
        if (ma5Entries.isNotEmpty()) {
            lineData.addDataSet(LineDataSet(ma5Entries, "MA5").apply {
                color = Color.parseColor("#FF9800")
                lineWidth = 1.2f
                setDrawCircles(false)
                setDrawValues(false)
                isHighlightEnabled = false
            })
        }

        val combinedData = com.github.mikephil.charting.data.CombinedData()
        combinedData.setData(CandleData(candleDataSet))
        combinedData.setData(lineData)
        chart.data = combinedData

        chart.xAxis.apply {
            position = XAxis.XAxisPosition.BOTTOM
            // 迷你图固定 20 根，只标约 4~5 个日期（每5根一个），避免底部日期挤成一团
            granularity = (snaps.size / 4).coerceAtLeast(1).toFloat()
            textSize = 8f
            textColor = Color.parseColor("#999999")
            labelCount = 4
            setDrawGridLines(false)
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val idx = value.toInt()
                    return if (idx in snaps.indices) snaps[idx].date.takeLast(5) else ""
                }
            }
        }
        chart.axisLeft.apply {
            textSize = 8f
            textColor = Color.parseColor("#999999")
            setDrawGridLines(true)
            gridColor = Color.parseColor("#F0E7D5")
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String =
                    "%.2f".format(value)
            }
        }
        chart.axisRight.isEnabled = false
        chart.invalidate()
        return chart
    }

    /** 点击匹配趋势区 → 返回主框架并跳转「股票→K线趋势」页聚焦本股 */
    private fun jumpToTrendGraph(tag: String) {
        val act = requireActivity()
        if (act !is MainActivity) {
            android.widget.Toast.makeText(act, "仅主页面支持跳转趋势图谱", android.widget.Toast.LENGTH_SHORT).show()
            return
        }
        Log.i(TAG, "详情页匹配「$tag」，跳转 K线趋势页聚焦 $stockName($stockCode)")
        try {
            // 详情页是通过 replace 覆盖在 content 上的，先出栈返回主框架再切页
            act.supportFragmentManager.popBackStack()
        } catch (_: Exception) {}
        act.findViewById<View>(android.R.id.content)?.postDelayed({
            if (isAdded) act.navigateToTrendPattern(stockCode, stockName)
        }, 350)
    }

    /** 切换回个股 K 线 */
    private fun switchToStockKline() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                allKlineSnaps = sanitizeOutliers(stockCode)   // 2026-11-19：切页签也先自愈串码脏数据
                // 数据不足时从网络补充
                if (allKlineSnaps.size < 250) {
                    try {
                        val fetcher = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(requireContext())
                        val endDate = java.time.LocalDate.now()
                        val startDate = endDate.minusDays(800)
                        val (fetched, _) = fetcher.fetchOneStock(stockCode, startDate, endDate)
                        if (fetched.isNotEmpty()) {
                            db.dailySnapshotDao().insertAll(fetched)
                            allKlineSnaps = sanitizeOutliers(stockCode)
                        }
                    } catch (e: Exception) {
                        Log.w(TAG, "网络补充个股K线失败: ${e.message}")
                    }
                }
                withContext(Dispatchers.Main) { renderKlineChart() }
            } catch (e: Exception) {
                Log.w(TAG, "切换个股K线失败: ${e.message}")
            }
        }
    }

    /** 切换到指数 K 线（异步加载） */
    private fun switchToIndexKline(tabIndex: Int) {
        val indexCode = klineIndexCodes[tabIndex]
        klineContentContainer.removeAllViews()
        klineContentContainer.addView(TextView(requireContext()).apply {
            text = "⏳ 正在加载${klineTabLabels[tabIndex]}指数 K 线..."
            textSize = 10f; setTextColor(Color.parseColor("#999999"))
            setPadding(0, 8, 0, 8)
        })
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())
                var snaps = db.dailySnapshotDao().getByCode(indexCode, 500).sortedBy { it.date }
                // 如果本地数据不足，从网络补充
                if (snaps.size < 30) {
                    try {
                        val fetcher = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(requireContext())
                        val endDate = java.time.LocalDate.now()
                        val startDate = endDate.minusDays(800)
                        val (fetched, _) = fetcher.fetchOneStock(indexCode, startDate, endDate)
                        if (fetched.isNotEmpty()) {
                            db.dailySnapshotDao().insertAll(fetched)
                            snaps = db.dailySnapshotDao().getByCode(indexCode, 500).sortedBy { it.date }
                        }
                    } catch (e: Exception) {
                        Log.w(TAG, "网络补充指数K线失败: ${e.message}")
                    }
                }
                allKlineSnaps = snaps
                withContext(Dispatchers.Main) {
                    if (snaps.size >= 5) {
                        renderKlineChart()
                    } else {
                        klineContentContainer.removeAllViews()
                        klineContentContainer.addView(TextView(requireContext()).apply {
                            text = "${klineTabLabels[tabIndex]}指数数据不足（当前${snaps.size}天）"
                            textSize = 11f; setTextColor(Color.parseColor("#999999"))
                            setPadding(0, 8, 0, 8)
                        })
                    }
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    klineContentContainer.removeAllViews()
                    klineContentContainer.addView(TextView(requireContext()).apply {
                        text = "加载失败: ${e.message}"
                        textSize = 11f; setTextColor(Color.parseColor("#C62828"))
                        setPadding(0, 8, 0, 8)
                    })
                }
            }
        }
    }

    /** 显示 K 线趋势参考图谱（WebView 加载 assets/trend_charts/index.html） */
    private fun showTrendChartReference() {
        val dialog = android.app.Dialog(requireContext())
        dialog.setTitle("K 线趋势参考图谱")
        val webView = android.webkit.WebView(requireContext())
        dialog.setContentView(webView)
        dialog.window?.setLayout(
            android.view.WindowManager.LayoutParams.MATCH_PARENT,
            android.view.WindowManager.LayoutParams.MATCH_PARENT
        )
        webView.settings.javaScriptEnabled = true
        webView.settings.builtInZoomControls = true
        webView.settings.displayZoomControls = false
        webView.settings.loadWithOverviewMode = true
        webView.settings.useWideViewPort = true
        try {
            val html = requireContext().assets.open("trend_charts/index.html").bufferedReader().use { it.readText() }
            webView.loadDataWithBaseURL("file:///android_asset/trend_charts/", html, "text/html", "UTF-8", null)
        } catch (e: Exception) {
            webView.loadData("<html><body><h3>趋势图谱加载失败: ${e.message}</h3></body></html>", "text/html", "UTF-8")
        }
        dialog.show()
    }

    /**
     * 综合趋势分析 — 自动识别趋势类型，用户无需自行判断
     * 包含：均线排列、三天不新低、均线粘合向上、综合趋势类型
     */
    private fun buildTrendAnalysis(snaps: List<DailySnapshotEntity>): String {
        val sb = StringBuilder()
        val closes = snaps.map { it.close }
        val lows = snaps.map { it.low }
        val highs = snaps.map { it.high }
        val currentPrice = closes.last()

        // ── MA 计算 ──
        val ma5 = if (closes.size >= 5) closes.takeLast(5).average() else currentPrice
        val ma10 = if (closes.size >= 10) closes.takeLast(10).average() else null
        val ma20 = if (closes.size >= 20) closes.takeLast(20).average() else null

        sb.append("MA5: ${"%.2f".format(ma5)}")
        if (ma10 != null) sb.append(" | MA10: ${"%.2f".format(ma10)}")
        if (ma20 != null) sb.append(" | MA20: ${"%.2f".format(ma20)}")
        sb.append("\n现价 ${"%.2f".format(currentPrice)}")

        // ── 1. 均线排列趋势 ──
        val maTrend = if (ma20 != null && ma10 != null) {
            when {
                currentPrice > ma5 && ma5 > ma10 && ma10 > ma20 -> "多头排列 ↑↑"
                currentPrice < ma5 && ma5 < ma10 && ma10 < ma20 -> "空头排列 ↓↓"
                currentPrice > ma20 -> "中期偏多 ↑"
                else -> "中期偏空 ↓"
            }
        } else if (currentPrice > ma5) "短期偏多" else "短期偏空"
        sb.append(" → $maTrend")

        // ── 2. 三天不新低 ──
        // 最近3天的最低价都高于前10天的最低价 = 止跌企稳信号
        val threeDayNoNewLow = if (lows.size >= 13) {
            val recent3Lows = lows.takeLast(3)
            val prevMinLow = lows.subList(lows.size - 13, lows.size - 3).minOrNull() ?: Double.MAX_VALUE
            recent3Lows.all { it > prevMinLow }
        } else false
        sb.append("\n三天不新低: ${if (threeDayNoNewLow) "✓ 是（止跌企稳）" else "✗ 否"}")

        // ── 2.5 MACD 柱底背离：价格创新低但动能柱底抬高（不必等三天不新低） ──
        val macdDiv = MacdDivergenceAnalyzer.analyze(snaps)
        val macdDivText = when {
            macdDiv.bullDivergence -> "MACD柱背离: ✓ 是 | ${macdDiv.hint}"
            macdDiv.macdShrinking -> "MACD柱背离: ◐ 动能衰竭 | ${macdDiv.hint}"
            macdDiv.priceNewLow -> "MACD柱背离: ✗ 否 | ${macdDiv.hint}"
            else -> null
        }
        if (macdDivText != null) sb.append("\n$macdDivText")

        // ── 3. 均线粘合向上（共用工具） ──
        val maConvResult = MaConvergenceAnalyzer.analyze(snaps)
        val maConvergingUp = maConvResult.convergedAndUp
        sb.append(" | 均线粘合向上: ${if (maConvergingUp) "✓ 是（蓄势突破）" else "✗ 否"} (偏离${"%.2f".format(maConvResult.divergencePct)}%)")

        // ── 4. 近期高低点突破判断 ──
        val recentHighBreak = if (highs.size >= 20) {
            val prev20High = highs.subList(0, highs.size - 1).takeLast(20).maxOrNull() ?: 0.0
            currentPrice > prev20High
        } else false
        val recentLowBreak = if (lows.size >= 20) {
            val prev20Low = lows.subList(0, lows.size - 1).takeLast(20).minOrNull() ?: Double.MAX_VALUE
            currentPrice < prev20Low
        } else false

        // ── 5. 综合趋势类型（自动判断，用户无需自行分析图形） ──
        val trendType = when {
            maTrend.contains("多头排列") && threeDayNoNewLow -> "上升趋势（强势）"
            maTrend.contains("多头排列") -> "上升趋势"
            maConvergingUp && threeDayNoNewLow -> "底部企稳 + 蓄势突破（关注）"
            maConvergingUp -> "蓄势待发（均线粘合）"
            maTrend.contains("空头排列") && recentLowBreak -> "下跌趋势（破位）"
            maTrend.contains("空头排列") -> "下跌趋势"
            threeDayNoNewLow && maTrend.contains("偏多") -> "震荡偏多（企稳）"
            threeDayNoNewLow -> "底部企稳（待确认）"
            maTrend.contains("偏多") -> "震荡偏多"
            maTrend.contains("偏空") -> "震荡偏空"
            recentHighBreak -> "突破上行（关注）"
            else -> "震荡整理"
        }
        val trendColor = when {
            trendType.contains("上升") || trendType.contains("突破") -> "🔴"
            trendType.contains("下跌") || trendType.contains("破位") -> "🟢"
            trendType.contains("企稳") || trendType.contains("蓄势") -> "🟡"
            else -> "⚪"
        }
        sb.append("\n趋势类型: $trendColor $trendType")

        // ── 6. 操作建议 ──
        val advice = when {
            trendType.contains("上升趋势（强势）") -> "持仓为主，回调可加仓"
            trendType.contains("上升趋势") -> "顺势持仓，注意止盈"
            trendType.contains("蓄势突破") || trendType.contains("突破上行") -> "关注突破方向，放量可跟进"
            trendType.contains("底部企稳") -> "观察确认，轻仓试探"
            trendType.contains("蓄势待发") -> "等待方向选择"
            trendType.contains("下跌趋势（破位）") -> "及时止损，空仓观望"
            trendType.contains("下跌趋势") -> "观望为主，不抢反弹"
            trendType.contains("震荡偏多") -> "轻仓做多，设好止损"
            trendType.contains("震荡偏空") -> "谨慎操作，注意风险"
            else -> "观望等待方向"
        }
        sb.append("\n建议: $advice")

        // ── 7. K 线经典形态识别（自动匹配，对照趋势参考图） ──
        val patterns = CandlePatternDetector.detect(snaps)
        if (patterns.isNotEmpty()) {
            sb.append("\n\n📋 K线形态:")
            for (p in patterns) {
                val stars = "★".repeat(p.kStrength) + "☆".repeat(5 - p.kStrength)
                val emoji = if (p.direction == CandlePatternDetector.Direction.BULLISH) "🔴" else "🟢"
                sb.append("\n  $emoji ${p.patternName} $stars (${p.direction.label})")
                sb.append("\n     ${p.description}")
            }
        } else {
            sb.append("\n\n📋 K线形态: 无明显经典形态")
        }

        return sb.toString()
    }

    /** 计算移动平均线 Entry 列表 */
    private fun calcMA(
        closes: List<Double>,
        period: Int,
        snaps: List<DailySnapshotEntity>
    ): List<Entry> {
        if (closes.size < period) return emptyList()
        val result = mutableListOf<Entry>()
        for (i in (period - 1) until closes.size) {
            val ma = closes.subList(i - period + 1, i + 1).average()
            result.add(Entry(i.toFloat(), ma.toFloat()))
        }
        return result
    }

    private fun dpToPx(dp: Int): Int =
        (dp * resources.displayMetrics.density + 0.5f).toInt()

    /** 加载 K 线走势 + 机构评级数据 */
    private fun loadKlineAndRatings() {
        val t0 = System.currentTimeMillis()
        Log.d(TAG, "⏱ loadKlineAndRatings START")
        aiDetailContainer.removeAllViews()
        // 加载提示
        aiDetailContainer.addView(TextView(requireContext()).apply {
            text = "⏳ 正在加载 K 线走势..."
            textSize = 10f; setTextColor(Color.parseColor("#999999"))
        })

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())

                // ── 1. K 线走势（用 CandleStickChart 真正的图表） ──
                // 一次性拉取 500 天历史数据，按时间范围按钮动态裁剪
                // 2026-11-19：先自愈清除指数/个股串码脏数据（平安银行11-13=上证3634），
                // 否则单根异常 high 会把 Y 轴撑到 1000+。
                allKlineSnaps = sanitizeOutliers(stockCode)
                Log.d(TAG, "⏱ K线本地查询 ${System.currentTimeMillis()-t0}ms (${allKlineSnaps.size}根)")

                // 2026-11-18 用户Q4：中国电影K线只到13号 —— 旧版只在 <250 根时补数，
                // 若本机已有几百根但末根陈旧（停更/补数中断）就永远不补。改为「根数不足 OR 末根距今>3天」都补。
                val lastDateStr = allKlineSnaps.lastOrNull()?.date ?: ""
                val stale = runCatching {
                    val ld = java.time.LocalDate.parse(lastDateStr)
                    java.time.temporal.ChronoUnit.DAYS.between(ld, java.time.LocalDate.now()) > 3
                }.getOrDefault(false)
                // 2026-11-18 用户Q4：补数状态 → K线图顶部醒目提醒（数据不足/补数失败不能静默）
                var klineStaleNote = ""
                if (allKlineSnaps.size < 250 || stale) {
                    var fetchedOk = false
                    try {
                        val fetcher = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(requireContext())
                        val endDate = java.time.LocalDate.now()
                        val startDate = endDate.minusDays(800) // 约 2 年多
                        val (fetched, _) = fetcher.fetchOneStock(stockCode, startDate, endDate)
                        if (fetched.isNotEmpty()) {
                            // 写入数据库
                            db.dailySnapshotDao().insertAll(fetched)
                            // 重新读取（再自愈一次：防补数偶发带回指数串码脏数据）
                            allKlineSnaps = sanitizeOutliers(stockCode)
                            fetchedOk = true
                        }
                    } catch (e: Exception) {
                        Log.w(TAG, "网络补充K线数据失败: ${e.message}")
                    }
                    // 补数后仍陈旧 or 补数失败 → 提醒
                    val afterLast = allKlineSnaps.lastOrNull()?.date ?: ""
                    val stillStale = runCatching {
                        val ld = java.time.LocalDate.parse(afterLast)
                        java.time.temporal.ChronoUnit.DAYS.between(ld, java.time.LocalDate.now()) > 3
                    }.getOrDefault(false)
                    klineStaleNote = if (!fetchedOk || stillStale)
                        "⚠️ 本机K线数据截至 $afterLast（可能非最新）· 补数${if (fetchedOk) "后仍陈旧" else "失败"}，指标/共振结果可能失真，请检查网络或下拉刷新"
                    else ""
                    Log.d(TAG, "⏱ K线网络补充 ${System.currentTimeMillis()-t0}ms fetched=$fetchedOk")
                }
                this@StockDetailFragment.klineStaleWarning = klineStaleNote
                // 2026-11-17 修复「国城矿业 000688 头部现价明显不对」：
                // initialPrice 来自 PC 推送快照（可能陈旧数月），leaderData 只覆盖龙头池票，
                // 不在龙头池的票陈旧价残留。这里独立拉一次腾讯实时价覆盖头部，
                // 同时把末根 snaps 的 close 校正为实时价（只改本次显示，不入库），
                // 让 K 线最后一根与头部现价一致。
                val rt = runCatching {
                    com.chin.stockanalysis.stock.data.StockDataFacade
                        .getInstance(requireContext()).getRealtimeQuote(stockCode)
                }.getOrNull()
                if (rt != null && rt.price > 0) {
                    initialPrice = rt.price
                    if (initialChangePct == 0.0 && rt.changePercent != 0.0) {
                        initialChangePct = rt.changePercent
                    }
                    val lastSnap = allKlineSnaps.lastOrNull()
                    if (lastSnap != null && kotlin.math.abs(lastSnap.close - rt.price) / rt.price > 0.03) {
                        // 2026-11-18 审查修 H3：只改 close 会产生 close>high / close<low 的畸形蜡烛，
                        // 且被实时价污染的 close 会进入指标信号页台账。同步校正 high/low 保证 OHLC 自洽。
                        allKlineSnaps = allKlineSnaps.dropLast(1) + lastSnap.copy(
                            close = rt.price,
                            high = kotlin.math.max(lastSnap.high, rt.price),
                            low = kotlin.math.min(if (lastSnap.low > 0) lastSnap.low else rt.price, rt.price)
                        )
                    }
                    withContext(Dispatchers.Main) {
                        if (!isAdded || view == null) return@withContext   // 2026-11-18 生命周期守卫
                        val tv = root.findViewWithTag<TextView>("tvPrice")
                        tv?.text = " ¥${String.format("%.2f", rt.price)}"
                        val cp = root.findViewWithTag<TextView>("tvChangePct")
                        if (cp != null && initialChangePct != 0.0) {
                            val sign = if (initialChangePct >= 0) "+" else ""
                            cp.text = " $sign${String.format("%.2f", initialChangePct)}%"
                            cp.setTextColor(if (initialChangePct >= 0)
                                Color.parseColor("#E53935") else Color.parseColor("#43A047"))
                        }
                    }
                }
                // 2026-11-16：先算基准大盘环境（共振卡顶部要用），再画 K线/指标图
                benchLine = runCatching { computeBenchLine() }.getOrDefault("")
                withContext(Dispatchers.Main) { aiDetailContainer.removeAllViews() }

                if (allKlineSnaps.size >= 5) {
                    withContext(Dispatchers.Main) {
                        // 创建 K 线专用容器，按钮切换时只清空此容器，不影响后续评级内容
                        klineContentContainer = LinearLayout(requireContext()).apply {
                            orientation = LinearLayout.VERTICAL
                        }
                        aiDetailContainer.addView(klineContentContainer)
                        renderKlineChart()
                    }
                } else {
                    withContext(Dispatchers.Main) {
                        aiDetailContainer.addView(TextView(requireContext()).apply {
                            text = "K线数据不足（需要至少5天，当前${allKlineSnaps.size}天）"
                            textSize = 11f; setTextColor(Color.parseColor("#999999"))
                            setPadding(0, 0, 0, 8)
                        })
                    }
                }

                // ── 2. 机构评级（只算摘要回填上方属性速览卡，下方 K线图不再重复文字版） ──
                val tRating = System.currentTimeMillis()
                val ratingProvider = com.chin.stockanalysis.strategy.data.InstitutionalRatingProvider()
                val ratingSummary = ratingProvider.getRatingSummary(stockCode, days = 90)
                Log.d(TAG, "⏱ 机构评级 ${System.currentTimeMillis()-tRating}ms")
                attrRating = if (ratingSummary.totalReports == 0) "近90天无机构覆盖"
                    else "${ratingSummary.consensusRating}（${ratingSummary.totalReports}份研报）" +
                        ratingSummary.avgTargetPrice?.let { " · 目标¥${"%.2f".format(it)}" }.orEmpty()

                // ── 3. 基金持仓（只算摘要回填上方属性速览卡） ──
                val tEtf = System.currentTimeMillis()
                val bare = stockCode.takeLast(6)
                val etfJson = com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsStore.loadBuiltIn(requireContext())
                Log.d(TAG, "⏱ 基金持仓loadBuiltIn ${System.currentTimeMillis()-tEtf}ms")
                val etfHolders = ArrayList<String>()
                if (etfJson != null) {
                    val funds = etfJson.optJSONArray("funds")
                    val fundMap = HashMap<String, String>()
                    if (funds != null) for (i in 0 until funds.length()) {
                        val f = funds.optJSONObject(i) ?: continue
                        fundMap[com.chin.stockanalysis.strategy.topology.nodes.EtfScreenMath.code6(f.optString("code"))] =
                            f.optString("name", "")
                    }
                    val stObj = etfJson.optJSONObject("stocks")?.optJSONObject(bare)
                    val raw = stObj?.optJSONArray("funds")
                    if (raw != null) for (i in 0 until raw.length()) {
                        val fc = com.chin.stockanalysis.strategy.topology.nodes.EtfScreenMath.code6(raw.optString(i))
                        val nm = fundMap[fc] ?: fc
                        if (nm.isNotBlank()) etfHolders.add(nm)
                    }
                }
                val uniq = etfHolders.distinct()
                attrFunds = if (uniq.isEmpty()) "未收录（不在 ETF 前五重仓）"
                    else "${uniq.size} 只 ETF 重仓：${uniq.take(3).joinToString("、")}"
                Log.d(TAG, "⏱ loadKlineAndRatings TOTAL ${System.currentTimeMillis()-t0}ms")
                fillAttrBox()   // 属性速览回填（MA/形态/评级/持仓；高息另在股息卡回填）
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    aiDetailContainer.removeAllViews()
                    aiDetailContainer.addView(TextView(requireContext()).apply {
                        text = "加载失败: ${e.message}"
                        textSize = 11f; setTextColor(Color.parseColor("#C62828"))
                    })
                }
            }
        }
    }

    /** 当前正在进行的 AI 分析 Job（返回键可取消） */
    private var aiAnalysisJob: Job? = null

    /** 🧭 三周期深度分析：参考一键建仓的周期框架，输入个股 → 短/中/长 三周期打分 → 推荐周期 + 建议（只分析不下单） */
    private fun runPeriodDeepAnalysis() {
        // 取消之前正在进行的分析
        aiAnalysisJob?.cancel()

        aiResultContainer.removeAllViews()
        val loadingRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            setPadding(0, 4, 0, 4)
        }
        loadingRow.addView(ProgressBar(requireContext()).apply {
            layoutParams = LayoutParams(dpToPx(16), dpToPx(16))
            setPadding(0, 0, 4, 0)
        })
        loadingRow.addView(TextView(requireContext()).apply {
            text = "本地 DAG 深度分析中（短/中/长三周期打分，不调用大模型）..."
            textSize = 9f; setTextColor(Color.parseColor("#999999"))
        })
        aiResultContainer.addView(loadingRow)
        // 2026-10-29：不再互斥切换（原隐藏行情/K线、独占整屏），AI 结果就地在主滚动流里渲染

        aiAnalysisJob = lifecycleScope.launch(Dispatchers.IO) {
            val appCtx = requireContext().applicationContext
            // 体系个股深度分析（市场研判 + 四周期打分），只分析不下单
            val tDag = System.currentTimeMillis()
            val result = UseCaseExecution.runStockQuickAnalysis(appCtx, stockCode)
            Log.d(TAG, "⏱ 本地DAG深度分析 ${System.currentTimeMillis()-tDag}ms (result.elapsedMs=${result.elapsedMs})")

            // 2026-11-12：两套入选名单并列（口径不同，不能混成一行）
            // ① AI 精选 = Room ai_selected_stock（自动选股候选池）
            //    修今晚遗留的编译错：getRecentDays 参数是「起始日期字符串」不是天数，
            //    实体字段是 stockCode 不是 code。
            val bareCode = stockCode.replace(Regex("^(sh|sz|bj)"), "")
            val isAiPick = try {
                val minDate = java.time.LocalDate.now().minusDays(8).toString()
                StockDatabase.getInstance(appCtx).aiSelectedStockDao().getRecentDays(minDate)
                    .any { it.stockCode.replace(Regex("^(sh|sz|bj)"), "") == bareCode }
            } catch (e: Exception) { false }
            // ② 指标已入选 = 指标页真实名单 filesDir/pick_signals.jsonl 中 src=指标 的 Top30 记录
            //    （不是「满分≥100」代理，也不是 AI 精选表）
            val techPick = try {
                val f = java.io.File(appCtx.filesDir, "pick_signals.jsonl")
                if (!f.exists()) null else {
                    val cal = java.util.Calendar.getInstance()
                    cal.add(java.util.Calendar.DAY_OF_YEAR, -8)
                    val cutoff = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.CHINA)
                        .format(cal.time)
                    f.readLines().asReversed().firstOrNull { ln ->
                        if (ln.isBlank()) return@firstOrNull false
                        val o = runCatching { org.json.JSONObject(ln) }.getOrNull()
                            ?: return@firstOrNull false
                        o.optString("src") == "指标" &&
                            o.optString("date") >= cutoff &&
                            o.optString("code").replace(Regex("^(sh|sz|bj)"), "") == bareCode
                    }?.let { runCatching { org.json.JSONObject(it) }.getOrNull() }
                }
            } catch (e: Exception) { null }
            // ③ 因子页「因子已入选」（2026-12-14 用户反馈：000521 因子分只有 2，却在名单里，
            //    详情页看不到来源 → 误以为「共振≥3 才入选」。因子台账判据是「综合分 ≥1、每日 Top200」，
            //    与埋伏池的「共振≥3」是两套口径，必须在详情页写清楚。）
            val factorPick = try {
                val f = java.io.File(appCtx.filesDir, "pick_signals.jsonl")
                if (!f.exists()) null else {
                    val cal = java.util.Calendar.getInstance()
                    cal.add(java.util.Calendar.DAY_OF_YEAR, -8)
                    val cutoff = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.CHINA)
                        .format(cal.time)
                    f.readLines().asReversed().firstOrNull { ln ->
                        if (ln.isBlank()) return@firstOrNull false
                        val o = runCatching { org.json.JSONObject(ln) }.getOrNull()
                            ?: return@firstOrNull false
                        o.optString("src") == "因子" &&
                            o.optString("date") >= cutoff &&
                            o.optString("code").replace(Regex("^(sh|sz|bj)"), "") == bareCode
                    }?.let { runCatching { org.json.JSONObject(it) }.getOrNull() }
                }
            } catch (e: Exception) { null }

            // 检查是否被取消或 view 已销毁
            ensureActive()
            if (view == null || !isAdded) return@launch

            withContext(Dispatchers.Main) {
                aiResultContainer.removeAllViews()
                // 四周期打分报告（每周期适配度 + 周期推荐 + 建议；低分不推荐买入）
                aiResultContainer.addView(TextView(requireContext()).apply {
                    text = result.report
                    textSize = 9f
                    setTextColor(Color.parseColor("#1B5E20"))
                    setLineSpacing(2f, 1f)
                    setPadding(0, 0, 0, 2)
                })
                // 2026-11-11：AI 精选入选并列行（与三周期深度口径并存，说明不矛盾）
                if (isAiPick) {
                    aiResultContainer.addView(TextView(requireContext()).apply {
                        text = "📌 AI精选已入选：本股在近 8 日自动选股候选名单中（动量/形态维度）。\n" +
                            "⚠ 与上方「三周期深度适配度未达标」并不矛盾 —— 两套口径不同：精选=当下有看多信号；" +
                            "深度=是否满足短/中/长三周期买入适配。两者可并存。"
                        textSize = 9f
                        setTextColor(Color.parseColor("#0D47A1"))
                        setBackgroundColor(Color.parseColor("#E3F2FD"))
                        setPadding(6, 4, 6, 4)
                        setLineSpacing(2f, 1f)
                    })
                }
                // 2026-12-14：因子页「因子已入选」——写明判据，避免与「埋伏共振≥3」混淆
                if (factorPick != null) {
                    val d = factorPick.optString("date", "—")
                    val sc = factorPick.optDouble("score", 0.0)
                    aiResultContainer.addView(TextView(requireContext()).apply {
                        text = "🧪 因子已入选：$d · 12 因子综合分 ${"%.0f".format(sc)}\n" +
                            "入选判据 = 综合打分 ≥1（全池打分排序取前 200 只/天）——**与埋伏池的「共振≥3」是两套口径**：\n" +
                            "· 因子分：估值/成长/动量/资金 12 因子合成，看「值不值得关注」；\n" +
                            "· 埋伏共振：近 60 日买卖点相差≤2 日的信号对数≥3，看「当下是不是共振买点」。\n" +
                            "所以本票可以「因子入选但共振不足」，两者不矛盾，也不代表共振口径失效。"
                        textSize = 9f
                        setTextColor(Color.parseColor("#00695C"))
                        setBackgroundColor(Color.parseColor("#E0F2F1"))
                        setPadding(6, 4, 6, 4)
                        setLineSpacing(2f, 1f)
                    })
                }
                // 2026-11-12：指标页「指标已入选」并列行（读真实台账，与 AI 精选行分开）
                if (techPick != null) {
                    val d = techPick.optString("date", "—")
                    val sc = techPick.optDouble("score", 0.0)
                    val tg = techPick.optString("tag", "")
                    aiResultContainer.addView(TextView(requireContext()).apply {
                        text = "📊 指标已入选：$d · 总分 ${"%.0f".format(sc)}" +
                            (if (tg.isNotBlank()) " · $tg" else "") +
                            "（指标页 7 信号合并打分 Top30 台账）\n" +
                            "⚠ 指标信号仅作展示与买卖点参考：单信号及合并打分的回测均未证明正向 alpha，不单独作为买入依据。"
                        textSize = 9f
                        setTextColor(Color.parseColor("#4A148C"))
                        setBackgroundColor(Color.parseColor("#F3E5F5"))
                        setPadding(6, 4, 6, 4)
                        setLineSpacing(2f, 1f)
                    })
                }
                // 模式标签
                aiResultContainer.addView(TextView(requireContext()).apply {
                    text = "🧠 ${result.elapsedMs}ms · 本地 DAG 三周期打分（零 LLM）"
                    textSize = 8f; setTextColor(Color.parseColor("#666666"))
                    gravity = Gravity.CENTER
                    setPadding(0, 2, 0, 2)
                })
                // 2026-11-14：移除「加仓/减仓/清仓」按钮组——无实际下单动作，仅把一句话丢给 AI 聊天，
                // 与详情页已有的「综合分析（本地 DAG + LLM 智能体）」重复且易误导，故删除。

                // 2026-11-11 f：本地 DAG 报告只写自己的 aiResultContainer，
                // 不再抢写 AI 综合分析区的 "aiQuickResult"（原来 LLM 结果与本地报告互相覆盖，
                // 谁后返回谁赢 → 详情页两处结论自相矛盾）。
                // 报告缓存下来作为 LLM 的量化上下文与失败兜底。
                localDagReport = result.report
            }
        }
    }

    private fun loadDetailData() {
        val t0 = System.currentTimeMillis()
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                // 1. 获取实时行情（优先）
                val leaderData = fetchRealtimeData()
                Log.d(TAG, "⏱ loadDetailData 实时行情 ${System.currentTimeMillis()-t0}ms")

                // 2. 获取所属板块
                val sectors = StockDataCenter.getSectorsByStock(stockCode)
                val subSector = StockDataCenter.getSubSectorByStock(stockCode, stockName)
                Log.d(TAG, "⏱ 所属板块 ${System.currentTimeMillis()-t0}ms")

                // 3. 获取相似股票
                val similarStocks = if (sectors.isNotEmpty()) {
                    fetchSimilarStocks(sectors.first(), subSector)
                } else emptyList()
                Log.d(TAG, "⏱ 相似股票 ${System.currentTimeMillis()-t0}ms")

                // 4. 获取新闻因子
                val newsFactors = fetchNewsFactors()
                Log.d(TAG, "⏱ 新闻因子 ${System.currentTimeMillis()-t0}ms")

                withContext(Dispatchers.Main) {
                    loadingTv.visibility = View.GONE
                    // 更新 header：板块标签 + 价格/涨跌幅
                    if (leaderData != null) {
                        root.findViewWithTag<TextView>("tvPrice")?.text =
                            " ¥${String.format("%.2f", leaderData.price)}"
                        root.findViewWithTag<TextView>("tvChangePct")?.let { tv ->
                            val sign = if (leaderData.changePercent >= 0) "+" else ""
                            tv.text = " $sign${String.format("%.2f", leaderData.changePercent)}%"
                            tv.setTextColor(if (leaderData.changePercent >= 0)
                                Color.parseColor("#E53935") else Color.parseColor("#43A047"))
                        }
                    }
                    if (sectors.isNotEmpty() && initialSector.isEmpty()) {
                        updateHeaderSectorTags(sectors, subSector)
                    }
                    if (leaderData != null) buildRealtimeSection(leaderData)
                    // 2026-11-16：东财板块龙头接口常不带市值 → 腾讯实时兜底，属性速览要显示「市值 xx亿」
                    ensureMarketCap()
                    buildSectorSection(sectors, subSector)
                    // 2026-11-14 用户口径：新闻只在「重大」时显示 —— 影响强度≥60，或带明确多空(±1)且强度≥50
                    val majorNews = newsFactors.filter {
                        if (it.impactStrength >= 60) true
                        else if (it.sentiment != 0) it.impactStrength >= 50
                        else false
                    }
                    if (majorNews.isNotEmpty()) buildNewsSection(majorNews)
                    buildAIAnalysisSection(leaderData, sectors, subSector, newsFactors)
                    // 相似股票纯参考 → 移到页面末尾（放最后 addView，位于 K线/机构评级之后）
                    if (similarStocks.isNotEmpty())
                        buildSimilarStocksSection(
                            similarStocks,
                            initialSector.ifBlank { sectors.firstOrNull().orEmpty() }
                        )
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    loadingTv.text = "⚠️ 加载失败: ${e.message}"
                }
            }
        }
    }

    /**
     * 市值补齐（2026-11-16）：东财板块龙头接口常不带市值，用腾讯实时（字段45=总市值亿）兜底；
     * 到货后刷新 header 市值标签 + 属性速览卡。
     */
    private suspend fun ensureMarketCap() {
        if (lastMarketCap > 0) return
        runCatching {
            val rt = withContext(Dispatchers.IO) {
                com.chin.stockanalysis.stock.data.sources.TencentStockSource()
                    .fetchRealtime(listOf(stockCode))[stockCode]
            } ?: return@runCatching
            if (rt.marketCap > 0) lastMarketCap = rt.marketCap / 1e8
            if (lastPe <= 0 && rt.pe > 0) lastPe = rt.pe
            if (lastPb <= 0 && rt.pb > 0) lastPb = rt.pb
            if (lastPrice <= 0 && rt.price > 0) lastPrice = rt.price
            root.findViewWithTag<TextView>("capTv")?.text = capText()
            fillAttrBox()
        }.onFailure { Log.w(TAG, "市值补齐失败: ${it.message}") }
    }

    /**
     * 2026-11-16 用户口径：强共振买入前先看**对应大盘**——
     * 传统/高息/能源看上证，科技（688）看科创50、(300/301) 看创业板。
     * 大盘跌破 MA20 且没有买点共振 → 提示不建仓（股价下跌时做T价差补不回持仓亏损）。
     */
    private suspend fun computeBenchLine(): String {
        // 2026-11-16：口径下沉到 `strategy/gate/BenchGate`（唯一实现），
        // 与本页共振卡、自动买入、选股订单节点共用同一份判定，避免两处各算一套而对不上。
        val r = runCatching {
            com.chin.stockanalysis.strategy.gate.BenchGate
                .evaluate(requireContext(), stockCode, stockName)
        }.getOrNull() ?: return ""
        return r.text
    }

    /** 拉取东方财富实时龙头股数据 */
    private suspend fun fetchRealtimeData(): EastMoneyHotSectorSource.LeaderStock? {
        if (initialSector.isEmpty()) return null
        // 尝试通过 sector code 获取实时数据
        try {
            val source = EastMoneyHotSectorSource()
            // 搜索匹配的板块代码
            val allSectors = EastMoneyHotSectorSource.industrySectors +
                    EastMoneyHotSectorSource.conceptSectors
            val sectorMatch = allSectors.find { it.name == initialSector }
            if (sectorMatch != null && sectorMatch.code.isNotEmpty()) {
                // 2026-12-03：原来只取 Top20（按市值），非前20成分直接返回 null。
                // 放大到 100 并优先按涨幅取，尽量覆盖用户点进来的个股。
                val leaders = source.fetchSectorLeaders(sectorMatch.code, 100, "f3")
                val hit = leaders.find { it.code == stockCode } ?: return null
                // 涨停/连板统一用本地日线；东财 f192 是北向持股变动，不是连板数。
                return com.chin.stockanalysis.strategy.trade.LimitStats.correctOne(requireContext(), hit)
            }
        } catch (_: Exception) {}
        return null
    }

    /** 获取新闻因子 */
    private suspend fun fetchNewsFactors(): List<NewsFactorEntity> {
        return try {
            val db = StockDatabase.getInstance(requireContext())
            db.newsFactorDao().getAllActive(100)
                .filter { it.stockCode == stockCode || it.companyName.contains(stockName) }
                .take(5)
        } catch (_: Exception) {
            emptyList()
        }
    }

    /** 获取相似股票（同板块优先主板） */
    private suspend fun fetchSimilarStocks(sectorName: String, subSectorName: String): List<SectorSubDivision.EnrichedStock> {
        val subSectors = SectorSubDivision.getSubSectors(sectorName)
        if (subSectors.isEmpty()) return emptyList()

        // 2026-11-11 a：匹配不到子板块时**绝不兜底取第一个**。
        // 旧逻辑让掌阅科技(数字阅读)匹配失败后取板块首个子板块，于是「相似股票」
        // 变成浪潮信息/工业富联/中兴通讯等完全不搭边的硬件票。
        // ⚠ `contains("")` 恒为 true，subSectorName 为空时必须直接返回空。
        // 宁可整段不显示，也不给错板块的相似股。
        val matched = if (subSectorName.isBlank()) null else
            subSectors.firstOrNull { it.name == subSectorName }
                ?: subSectors.firstOrNull {
                    it.name.contains(subSectorName) || subSectorName.contains(it.name)
                }
        if (matched == null) return emptyList()

        // 同子板块内主板优先
        val main = matched.mainBoardStocks.filter { it.code != stockCode }.take(4)
        val gem = matched.gemKcbStocks.filter { it.code != stockCode }.take(2)
        return main + gem
    }

    // ═══════════════════════════════════════════════════════
    // UI Sections
    // ═══════════════════════════════════════════════════════

    /** 实时行情数据卡片 */
    private fun buildRealtimeSection(data: EastMoneyHotSectorSource.LeaderStock) {
        // 3a：行情到货后回填 header「当前市值」
        if (data.marketCap > 0) {
            lastMarketCap = data.marketCap
            root.findViewWithTag<TextView>("capTv")?.text = capText()
        }
        // 2026-11-13：实时价（本仓分析算浮盈）+ 未带本仓数据时按代码自取
        if (data.price > 0) lastPrice = data.price
        ensureHoldCard()
        val card = createSectionCard()
        card.addView(createSectionTitle("📊 实时行情"))

        val grid = TableLayout(requireContext()).apply {
            isStretchAllColumns = true; setPadding(4, 4, 4, 4)
        }
        val kvPairs = listOf(
            "现价" to String.format("%.2f", data.price),
            "涨跌" to "${if (data.changePercent >= 0) "+" else ""}${String.format("%.2f", data.changePercent)}%",
            "换手率" to if (data.turnoverRate > 0) String.format("%.1f%%", data.turnoverRate) else "—",
            "主力流入" to if (data.mainNetInflow != 0.0) "${if (data.mainNetInflow > 0) "+" else ""}${String.format("%.1f", data.mainNetInflow)}亿" else "—",
            "市值" to if (data.marketCap > 0) "${String.format("%.0f", data.marketCap)}亿" else "—",
            "涨停板" to if (data.isBoard) "🔴 涨停" else "未涨停",
            "连板天数" to when {
                data.limitDays > 0 -> "${data.limitDays}天"
                data.isBoard -> "首板"
                else -> "—"
            },
            "3日流入" to if (data.threeDayInflow > 0) "${String.format("%.1f", data.threeDayInflow)}亿" else "-"
        )

        var count = 0
        var row: TableRow? = null
        for ((label, value) in kvPairs) {
            if (count % 2 == 0) {
                row = TableRow(requireContext())
                grid.addView(row)
            }
            val cell = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.HORIZONTAL
                setPadding(4, 6, 4, 6)
                layoutParams = TableRow.LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
            }
            cell.addView(TextView(requireContext()).apply {
                text = "$label: "; textSize = 11f; setTextColor(Color.parseColor("#999999"))
            })
            cell.addView(TextView(requireContext()).apply {
                text = value; textSize = 12f; setTextColor(Color.parseColor("#333333"))
                setTypeface(null, Typeface.BOLD)
            })
            row?.addView(cell)
            count++
        }
        card.addView(grid)
        quoteHost.addView(card)
    }

    /** 所属板块区域（含趋势 + 热度 + 资金流向）—— 2026-11-16 并入属性速览卡，不再单独建卡/标题 */
    private fun buildSectorSection(sectors: List<String>, subSector: String) {
        if (!this::sectorHost.isInitialized) return
        val card = sectorHost
        card.removeAllViews()
        val tagsLayout = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(4, 6, 4, 4)
            tag = "sectorTags"
        }

        // 2026-11-16：过滤纯英文/拼音板块代码（如 noferro / nonferrous_metals），只留中文板块名
        val showSectors = sectors.filter { isDisplaySector(it) }
        if (isDisplaySector(subSector)) {
            tagsLayout.addView(createTagChip(subSector, "#E65100"))
        }

        for (sector in showSectors.take(3)) {
            if (sector != subSector) {
                tagsLayout.addView(createTagChip(sector, "#1565C0"))
            }
        }

        if (showSectors.isEmpty() && !isDisplaySector(subSector)) {
            tagsLayout.addView(TextView(requireContext()).apply {
                text = "暂无板块数据"; textSize = 12f; setTextColor(Color.parseColor("#B0BEC5"))
            })
        }

        card.addView(tagsLayout)

        // 异步获取板块实时数据（趋势 + 热度 + 资金流向）
        if (sectors.isNotEmpty()) {
            val detailLayout = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(4, 2, 4, 6)
                tag = "sectorDetail"
            }
            val loadingTv = TextView(requireContext()).apply {
                text = "⏳ 板块趋势载入中..."
                textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
                tag = "sectorLoading"
            }
            detailLayout.addView(loadingTv)
            card.addView(detailLayout)

            lifecycleScope.launch(Dispatchers.IO) {
                try {
                    val allSectors = com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.industrySectors +
                            com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.conceptSectors
                    val matched = allSectors.filter { hot ->
                        sectors.any { s -> hot.name.contains(s) || s.contains(hot.name) }
                    }

                    withContext(Dispatchers.Main) {
                        loadingTv.visibility = View.GONE
                        if (matched.isNotEmpty()) {
                            for (hot in matched.take(3)) {
                                val row = LinearLayout(requireContext()).apply {
                                    orientation = LinearLayout.HORIZONTAL
                                    setPadding(4, 4, 4, 4)
                                }
                                row.addView(TextView(requireContext()).apply {
                                    text = hot.name
                                    textSize = 11f; setTextColor(Color.parseColor("#E0E0E0"))
                                    layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
                                })
                                val trendColor = if (hot.changePercent >= 0) "#E53935" else "#43A047"
                                val trendSign = if (hot.changePercent >= 0) "+" else ""
                                row.addView(TextView(requireContext()).apply {
                                    text = "📈 $trendSign${String.format("%.2f", hot.changePercent)}%"
                                    textSize = 11f; setTextColor(Color.parseColor(trendColor))
                                    setPadding(8, 0, 8, 0)
                                })
                                val heatLabel = when {
                                    hot.hotScore >= 80 -> "🔥极热"
                                    hot.hotScore >= 60 -> "🟠活跃"
                                    hot.hotScore >= 40 -> "🟡温和"
                                    else -> "🟢冷清"
                                }
                                row.addView(TextView(requireContext()).apply {
                                    text = heatLabel
                                    textSize = 11f; setTextColor(Color.parseColor("#666666"))
                                    setPadding(8, 0, 8, 0)
                                })
                                val inflowStr = when {
                                    hot.mainNetInflow > 0 -> "+${String.format("%.1f", hot.mainNetInflow / 10000)}亿"
                                    hot.mainNetInflow < 0 -> "${String.format("%.1f", hot.mainNetInflow / 10000)}亿"
                                    else -> "-"
                                }
                                val inflowColor = if (hot.mainNetInflow >= 0) "#E53935" else "#43A047"
                                row.addView(TextView(requireContext()).apply {
                                    text = "💰 $inflowStr"
                                    textSize = 11f; setTextColor(Color.parseColor(inflowColor))
                                })
                                detailLayout.addView(row)
                            }
                        } else {
                            detailLayout.addView(TextView(requireContext()).apply {
                                text = "板块实时数据暂不可用"
                                textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
                            })
                        }
                    }
                } catch (_: Exception) {
                    withContext(Dispatchers.Main) {
                        loadingTv.text = "板块趋势数据载入失败"
                    }
                }
            }
        }

        // 2026-11-16：card 即 sectorHost（已在属性速览卡内），无需再 addView 到 quoteHost
    }

    /** 相似股票区域 */
    private fun buildSimilarStocksSection(
        stocks: List<SectorSubDivision.EnrichedStock>,
        sectorName: String
    ) {
        val card = createSectionCard()
        card.addView(createSectionTitle("🔗 相似股票（同板块·主板优先）"))

        val listLayout = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setPadding(4, 4, 4, 4)
        }

        for ((idx, s) in stocks.withIndex()) {
            val row = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(4, 6, 4, 6)
                if (idx % 2 == 1) setBackgroundColor(Color.parseColor("#F8F9FC"))

                setOnClickListener {
                    // 2026-11-11 a：旧实现传 0.0 价 + 空板块 → 新详情页顶部价与板块全错。
                    // 现在带本机末收盘价与正确板块名（DAO 查询走 IO 线程，Room 禁止主线程）。
                    viewLifecycleOwner.lifecycleScope.launch {
                        val px = withContext(Dispatchers.IO) {
                            runCatching {
                                StockDatabase.getInstance(requireContext())
                                    .dailySnapshotDao().getByCode(s.code, 1)
                                    .firstOrNull()?.close ?: 0.0
                            }.getOrDefault(0.0)
                        }
                        val intent = StockDetailFragment
                            .buildIntent(requireContext(), s.code, s.name, px, 0.0, sectorName)
                        startActivity(intent)
                    }
                }
            }

            // 主板标识
            val boardBadge = if (s.isMainBoard) "🔵" else "🟣"
            row.addView(TextView(requireContext()).apply {
                text = "$boardBadge ${s.name}"
                textSize = 13f; setTextColor(Color.parseColor("#333333"))
                setTypeface(null, Typeface.BOLD)
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
            })
            row.addView(TextView(requireContext()).apply {
                text = s.business.take(15) + if (s.business.length > 15) "..." else ""
                textSize = 11f; setTextColor(Color.parseColor("#888888"))
                maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1.5f)
            })

            listLayout.addView(row)
        }

        card.addView(listLayout)
        quoteHost.addView(card)
    }

    /** 新闻因子区域 */
    private fun buildNewsSection(newsFactors: List<NewsFactorEntity>) {
        val card = createSectionCard()
        card.addView(createSectionTitle("📰 相关新闻情绪（${newsFactors.size}条）"))

        for (news in newsFactors.take(5)) {
            val newsRow = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.HORIZONTAL
                setPadding(4, 6, 4, 6)
                gravity = Gravity.CENTER_VERTICAL
            }
            val sentimentEmoji = when {
                news.sentiment > 0 -> "📈"
                news.sentiment < 0 -> "📉"
                else -> "📊"
            }
            val impactText = when {
                news.impactStrength >= 70 -> "高影响"
                news.impactStrength >= 40 -> "中影响"
                else -> "低影响"
            }
            val sentimentColor = when {
                news.sentiment > 0 -> Color.parseColor("#E53935")
                news.sentiment < 0 -> Color.parseColor("#43A047")
                else -> Color.parseColor("#999999")
            }

            newsRow.addView(TextView(requireContext()).apply {
                text = "$sentimentEmoji $impactText"
                textSize = 10f; setTypeface(null, Typeface.BOLD)
                setTextColor(sentimentColor)
                setPadding(0, 0, 4, 0)
            })
            newsRow.addView(TextView(requireContext()).apply {
                text = news.title.take(40)
                textSize = 11f; setTextColor(Color.parseColor("#333333"))
                maxLines = 2
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
            })

            card.addView(newsRow)
        }

        quoteHost.addView(card)
    }

    /** AI 综合分析区域 — 单次 LLM（StockAnalysisAgent），注入本机量化上下文；失败回落本地 DAG */
    private fun buildAIAnalysisSection(
        leaderData: EastMoneyHotSectorSource.LeaderStock?,
        sectors: List<String>,
        subSector: String,
        newsFactors: List<NewsFactorEntity>
    ) {
        val ctx = requireContext()
        // 2026-11-11 b：四个入参以前一个都没用 → LLM 只能凭空泛谈。
        // 现在把板块/子板块/新闻因子/本地三周期打分拼成量化上下文喂进去，
        // 并明确口径约束（不臆造行情数字、技术位置不判方向）。
        val quantContext = buildString {
            appendLine("【本机量化上下文（零 LLM，确定性数据）】")
            appendLine("标的: $stockName($stockCode)")
            if (sectors.isNotEmpty()) appendLine("所属板块: ${sectors.take(4).joinToString("、")}")
            if (subSector.isNotBlank()) appendLine("细分板块: $subSector")
            appendLine("板块龙头快照: ${if (leaderData != null) "已获取" else "无"}")
            appendLine("关联新闻因子数: ${newsFactors.size}")
            if (localDagReport.isNotBlank()) {
                appendLine("本地三周期打分（stock_deep_analysis）:")
                appendLine(localDagReport.take(1200))
            }
            appendLine("口径约束: 以上为本地确定性结论；技术位置只定买卖点不判方向；")
            appendLine("不要臆造行情数字，也不要把本地打分改写成相反的结论。")
        }
        
        // 2026-11-14 用户澄清：这里说的「智能体」= AI 对话框用的 agent/v2 决策体系
        //（仓位水阀 + 利润质量 + V2 决策矩阵），本地确定性计算、零 LLM、不依赖网络。
        val agentLabel = TextView(ctx).apply {
            text = "⏳ 智能体决策计算中…"
            textSize = 11f
            setTextColor(Color.parseColor("#37474F"))
            setLineSpacing(4f, 1.2f)
            setPadding(4, 4, 4, 10)
            tag = "v2Agent"
        }
        aiQuickHost.addView(agentLabel)
        lifecycleScope.launch(Dispatchers.IO) {
            val txt = runCatching {
                val q = com.chin.stockanalysis.agent.v2.ProfitQualityAnalyzer.analyze(stockCode)
                // 大盘三态（本地日线，口径同 PhaseAlgo.state3）
                val bars = StockDatabase.getInstance(requireContext().applicationContext)
                    .dailySnapshotDao().getByCode("sh000001", 90).sortedBy { it.date }
                    .map {
                        com.chin.stockanalysis.strategy.topology.nodes.PhaseAlgo.Bar(
                            date = it.date, open = it.open.toDouble(), high = it.high.toDouble(),
                            low = it.low.toDouble(), close = it.close.toDouble(),
                            volume = it.volume.toDouble(), turnover = 0.0, marketCap = 0.0
                        )
                    }
                val st3 = if (bars.size >= 25)
                    com.chin.stockanalysis.strategy.topology.nodes.PhaseAlgo.state3(bars).label else "中线"
                val dir = when (st3) {
                    "强势" -> "BULLISH"
                    "跌透" -> "BEARISH"
                    else -> "OSCILLATION"
                }
                val capPct = when (dir) {
                    "BULLISH" -> 90
                    "BEARISH" -> 20
                    else -> 50
                }
                val pe = if (lastPe > 0) lastPe else 0.0
                val pb = if (lastPb > 0) lastPb else 0.0
                val env = com.chin.stockanalysis.agent.v2.MarketEnvironment(
                    direction = dir, strength = if (dir == "BULLISH") 70 else if (dir == "BEARISH") 30 else 50,
                    description = "详情页本地判定：大盘三态=$st3", sellType = "NONE"
                )
                val d = com.chin.stockanalysis.agent.v2.V2DecisionMatrix.evaluate(
                    com.chin.stockanalysis.agent.v2.V2DecisionMatrix.DecisionInput(env, capPct, q, pe, pb)
                )
                buildString {
                    appendLine("🤖 智能体结论（V2 决策矩阵 · 本地零 LLM）")
                    appendLine("动作：${d.action}　仓位建议 ${d.positionPercent}%（大盘三态=$st3）")
                    appendLine("策略：${d.strategy}")
                    appendLine("止损：${d.stopLossRule}")
                    if (!d.tTradingAdvice.isNullOrBlank()) appendLine("做T：${d.tTradingAdvice}")
                    if (!d.riskWarning.isNullOrBlank()) appendLine("风险：${d.riskWarning}")
                    appendLine("利润质量：${q.qualityLevel.name}｜营收同比 ${"%.1f".format(q.revenueYoY)}%｜净利同比 ${"%.1f".format(q.netProfitYoY)}%")
                    if (pe <= 0) appendLine("备注：本页未取到 PE（估值折扣未计入，仓位按基准档）")
                }.trim()
            }.getOrElse { "🤖 智能体结论：数据不足（${it.message ?: "未知"}）" }
            withContext(Dispatchers.Main) {
                if (isAdded) agentLabel.text = txt
            }
        }

        // 先显示加载提示
        val loadingLabel = TextView(ctx).apply {
            text = "⏳ 正在载入 AI 分析..."
            textSize = 12f; setTextColor(Color.parseColor("#888888"))
            setPadding(4, 4, 4, 8)
            tag = "aiQuickLoading"
        }
        aiQuickHost.addView(loadingLabel)

        // 结果容器
        val resultLabel = TextView(ctx).apply {
            textSize = 11f; setTextColor(Color.parseColor("#333333"))
            setLineSpacing(4f, 1.2f)
            setPadding(4, 6, 4, 8)
            visibility = View.GONE
            tag = "aiQuickResult"
        }
        aiQuickHost.addView(resultLabel)

        // 自动触发单次 LLM 分析（带本机量化上下文；不是「快速分析」，也非豆包体系）
        val tLlm = System.currentTimeMillis()
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val agent = com.chin.stockanalysis.agent.stock.StockAnalysisAgent(requireContext().applicationContext)
                val result = agent.analyze(stockCode, stockName, quantContext = quantContext)
                Log.d(TAG, "⏱ LLM智能体分析 ${System.currentTimeMillis()-tLlm}ms success=${result.success}")
                
                withContext(Dispatchers.Main) {
                    loadingLabel.visibility = View.GONE
                    resultLabel.visibility = View.VISIBLE
                    // 格式化显示分析结果
                    val displayText = buildString {
                        if (result.success) {
                            if (result.overallScore > 0) {
                                appendLine("📊 综合评分: ${result.overallScore}/100")
                                appendLine("建议: ${result.recommendation} | 置信度: ${result.confidence}")
                                appendLine()
                                // 各维度结构化结论
                                appendLine("📈 技术面: ${result.technicalScore}/100 — ${scoreVerdict(result.technicalScore)}")
                                appendLine("💼 基本面: ${result.fundamentalScore}/100 — ${scoreVerdict(result.fundamentalScore)}")
                                appendLine("💰 资金面: ${result.fundFlowScore}/100 — ${scoreVerdict(result.fundFlowScore)}")
                                appendLine()
                            }
                            if (result.targetPrice.isNotBlank()) appendLine("🎯 目标价: ${result.targetPrice}")
                            if (result.stopLoss.isNotBlank()) appendLine("🛑 止损位: ${result.stopLoss}")
                            if (result.riskFactors.isNotEmpty()) {
                                appendLine()
                                appendLine("⚠️ 风险因素:")
                                result.riskFactors.forEach { appendLine("  • $it") }
                            }
                            if (result.reasoning.isNotBlank()) {
                                appendLine()
                                // 清理 reasoning 中可能残留的 JSON 碎片
                                val cleanedReasoning = cleanJsonArtifacts(result.reasoning)
                                appendLine(cleanedReasoning)
                            }
                        } else {
                            append("⚠️ AI 分析载入失败: ${cleanJsonArtifacts(result.rawOutput)}")
                            // 2026-11-11 f：LLM 失败不能只留一句错误，回落本地 DAG 报告
                            if (localDagReport.isNotBlank()) {
                                appendLine()
                                appendLine()
                                append("↳ 已回落本地 DAG 深度分析（零 LLM）：")
                                append(localDagReport)
                            }
                        }
                    }
                    resultLabel.text = displayText
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    // 2026-11-11 f：异常时同样回落本地 DAG，避免详情页这一块永久空白
                    if (localDagReport.isNotBlank()) {
                        loadingLabel.visibility = View.GONE
                        resultLabel.visibility = View.VISIBLE
                        resultLabel.text = "⚠️ LLM 不可用（${e.message}），已回落本地 DAG 深度分析（零 LLM）：\n\n" +
                                localDagReport
                    } else {
                        loadingLabel.text = "⚠️ AI 分析载入失败: ${e.message}"
                    }
                }
            }
        }
    }

    // ═══════════════════════════════════════════════════════
    // Helpers
    // ═══════════════════════════════════════════════════════

    private fun createSectionCard(): LinearLayout {
        return LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(12, 10, 12, 10)
            elevation = 2f
            (layoutParams as? LayoutParams)?.setMargins(0, 0, 0, 10)
        }
    }

    /** 2026-11-25 用户要求：卡片内所有文字可复制（在内容挂载后调用） */
    private fun enableTextSelect(root: android.view.View) {
        if (root is TextView) {
            root.setTextIsSelectable(true)
            root.isLongClickable = true
        } else if (root is android.view.ViewGroup) {
            for (k in 0 until root.childCount) enableTextSelect(root.getChildAt(k))
        }
    }

    /** 指标信号同款深色卡片（#121A24 圆角10 细描边），用于属性速览。 */
    private fun createDarkCard(): LinearLayout = LinearLayout(requireContext()).apply {
        orientation = LinearLayout.VERTICAL
        background = android.graphics.drawable.GradientDrawable().apply {
            setColor(Color.parseColor("#121A24"))
            cornerRadius = dpToPx(10).toFloat()
            setStroke(dpToPx(1), Color.parseColor("#1C2530"))
        }
        setPadding(dpToPx(10), dpToPx(8), dpToPx(10), dpToPx(8))
        layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply {
            setMargins(0, 0, 0, dpToPx(8))
        }
    }

    private fun createDarkCardTitle(title: String): TextView = TextView(requireContext()).apply {
        text = title; textSize = 13f
        setTextColor(Color.parseColor("#FFB74D"))
        setPadding(0, 0, 0, dpToPx(4))
    }

    /** 卡片内小节分隔行（用于「本地结论 / LLM 补充」两段共存于一张卡） */
    private fun sectionDivider(title: String): TextView = TextView(requireContext()).apply {
        text = "── $title ──"
        textSize = 10f
        setTextColor(Color.parseColor("#7A8794"))
        setPadding(4, 8, 4, 2)
    }

    private fun createSectionTitle(title: String): TextView {
        return TextView(requireContext()).apply {
            text = title
            textSize = 15f; setTextColor(Color.parseColor("#1A1A2E"))
            setTypeface(null, Typeface.BOLD)
            setPadding(0, 0, 0, 8)
        }
    }

    private fun createTagChip(text: String, colorHex: String): TextView {
        return TextView(requireContext()).apply {
            this.text = text; textSize = 11f
            setTextColor(Color.parseColor(colorHex))
            setBackgroundColor(Color.parseColor(colorHex) and 0x00FFFFFF or 0x20000000) // 20% alpha
            setPadding(10, 3, 10, 3)
            (layoutParams as? LayoutParams)?.setMargins(0, 0, 8, 0)
        }
    }

    /** 根据评分给出一句话结论 */
    private fun scoreVerdict(score: Int): String = when {
        score >= 70 -> "偏多，表现较好"
        score >= 50 -> "中性，观望为主"
        score >= 30 -> "偏弱，注意风险"
        else -> "较差，谨慎操作"
    }

    /** 清理文本中残留的 JSON 碎片（花括号、键值对等），保留可读分析文字 */
    private fun cleanJsonArtifacts(text: String): String {
        return text
            .replace(Regex("```json[\\s\\S]*?```"), "")
            .replace(Regex("\\{\\s*\"[^\"]*\"\\s*:[^}]*\\}"), "")
            .lines()
            .filter { line ->
                val trimmed = line.trim()
                trimmed.isNotBlank() &&
                    !trimmed.matches(Regex("^[{}\\[\\],:]\\s*$")) &&
                    !trimmed.startsWith("\"") &&
                    !trimmed.matches(Regex("^\\d+\\s*[,:]?$"))
            }
            .joinToString("\n")
            .trim()
    }

    /** 2026-11-24：把 APK 本地判定结果显示成可读文本（六维 + 分级 + 市场 + D型）
     *  等级徽章统一走 QuantUiKit.gradeBadge（单一来源）。 */
    private fun buildWaveCardText(
        v: com.chin.stockanalysis.strategy.techsignal.WaveLocalEngine.Verdict
    ): CharSequence {
        val bld = android.text.SpannableStringBuilder()
        // 2026-11-29 用户重设计：去分隔线改留空、去重复折价、级别徽章标红、去emoji
        bld.appendLine("Wave共振 + 六维波谷")
        bld.append("  级别 ")
        bld.append(com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.gradeBadge(listOf("S", "A", "B", "C"), v.grade))
        bld.appendLine(" 当前：${v.grade}｜${v.action}｜综合分 ${v.score}｜买点${if (v.isBuy) "成立" else "不成立"}")
        bld.appendLine("")
        // 六维分别列「达标 / 未达标」信号
        bld.appendLine("  六维波谷 ${v.six.score}分（≥5达标：${if (v.six.ok) "是" else "否"}）")
        val sixDims = listOf(
            "价格波谷" to v.six.priceTrough, "OBV拐头" to v.six.obvOk,
            "MACD绿缩" to v.six.macdOk, "WR" to v.six.wrOk,
            "BB抬升" to v.six.bbOk, "RSI收窄" to v.six.rsiOk, "BIAS回升" to v.six.biasOk)
        bld.appendLine("    达标：${sixDims.filter { it.second }.joinToString("·") { it.first }.ifBlank { "无" }}")
        bld.appendLine("    未达标：${sixDims.filter { !it.second }.joinToString("·") { it.first }.ifBlank { "无" }}")
        bld.appendLine("")
        bld.appendLine("  ${v.reason}")
        bld.appendLine("  ${v.marketState.indexName} ${v.marketState.dev?.let { "%+.2f%%".format(it) } ?: "—"} 闸门=${if (v.marketPass) "放行" else "拒绝"}")
        bld.appendLine("  级别说明：S极好→重仓3成 / A很好→多买2成 / B较好→正常1成 / C普通→小仓观察（折价≥5/4/3%分档）")
        bld.appendLine("")
        bld.append("  转折+次日确认(D型)：${if (v.turningD) "成立（历史胜54.5%/+3.18%）" else "未成立"}")
        return bld  // 不 trimEnd：SpannableStringBuilder.trimEnd 返回普通CharSequence会丢标红span
    }

    private fun yn(b: Boolean) = if (b) "✅" else "❌"

}
